"""session.py: a whole run through the console (fake tracker and VDAS replaying 9 Dec run 2 at 20x), the page's API,
calibration changes and undo, and what a run leaves behind."""
import json
import shutil
import threading
import time
import types
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import session

pytestmark = pytest.mark.skipif(not (session.FAKE_SOURCE / session.FAKE_FRAMES).exists(),
                                reason="9 Dec recordings not here")


def wait_for(cond, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def console(tmp_path):
    cal = tmp_path / "calibration.json"
    shutil.copy(session.tb.CALIBRATION_FILE, cal)
    a = types.SimpleNamespace(fake=True, runs=str(tmp_path / "runs"), calibration=str(cal), fake_speed=20.0)
    s = session.Session(a)
    yield s
    for p in (s.tracker, s.vdas):
        if p:
            p.stop(wait=5)


def test_a_run_from_start_to_report(console):
    s = console
    k0 = s.calibration()["K"]
    assert s.ready()
    s.start("run")
    with pytest.raises(ValueError):
        s.start("run")                                       # one run at a time
    assert wait_for(lambda: s.state == "recording"), s.message
    assert wait_for(lambda: s.live_status() and s.live_status()["score"]["n"] > 50)
    s.set_calibration('mm_per_px=0.155 note="hinge geometry"')
    time.sleep(1.0)
    s.stop()
    assert wait_for(lambda: s.state == "idle", 40)
    run_id = s.last_result["id"]
    runs = s.runs_dir
    manifest = json.loads((runs / f"session_{run_id}.json").read_text())
    for key in ("frames", "vdas", "student"):
        assert (runs / manifest[key].split("/")[-1]).exists()
    assert manifest["calibration_at_start"]["MM_PER_PX"] is None
    assert [c["after"]["MM_PER_PX"] for c in manifest["calibration_changes"]] == [0.155]
    res = manifest["result"]
    assert res["sent"]["n"] > 100 and res["fit"]["K"] > 5 and res["fit"]["set"].startswith("k=")
    assert (runs / f"session_{run_id}_report.txt").read_text().count("FIT (arm") == 1
    assert "zero offset" in (runs / f"session_{run_id}_vdas.log").read_text()
    # nothing of a finished run can be written over: all read-only
    import os
    for f in runs.iterdir():
        if f.name != "calibration_history.jsonl":
            assert not os.access(f, os.W_OK), f.name
    assert manifest["locked"].startswith("read-only")
    with pytest.raises(PermissionError):
        open(runs / manifest["frames"].split("/")[-1], "a")
    # Use its K, then undo twice: back to the file as it started
    s.set_calibration(res["fit"]["set"] + ' note="fit"', why="fit")
    assert s.calibration()["K"] == res["fit"]["K"]
    s.undo()
    assert s.calibration()["K"] == k0 and s.calibration()["MM_PER_PX"] == 0.155
    s.undo()
    assert s.calibration()["MM_PER_PX"] is None
    with pytest.raises(ValueError):
        s.undo()
    history = (runs / "calibration_history.jsonl").read_text().splitlines()
    assert len(history) == 4                                 # changes and undos are all kept
    with pytest.raises(ValueError):
        s.set_calibration("focal=3")


def test_the_page_answers_and_a_bad_request_says_why(console):
    session.Handler.session = console
    server = ThreadingHTTPServer(("127.0.0.1", 0), session.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urllib.request.urlopen(url + "/").read().decode()
        assert "Start run" in page
        status = json.loads(urllib.request.urlopen(url + "/api/status").read())
        assert status["state"] == "idle" and status["ready"]
        assert status["calibration"]["K"] == console.calibration()["K"]
        assert "READY" in urllib.request.urlopen(url + "/report.txt").read().decode()
        req = urllib.request.Request(url + "/api/stop", data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 400 and "nothing is running" in e.value.read().decode()
    finally:
        server.shutdown()


def test_old_calibrations_can_be_put_back_and_zero_needs_a_camera(console):
    s = console
    k0 = s.calibration()["K"]
    s.set_calibration('k=10.8 note="first fit"')
    s.set_calibration('k=11.5 mm_per_px=0.15 note="second fit"')
    vs = s.versions()
    here = [v for v in vs if v["source"] == "here"]
    assert [v["values"]["K"] for v in here] == [11.5, 10.8, k0]          # newest first, and the one before them
    assert here[0]["in_use"] and not here[1]["in_use"]
    s.restore(here[1]["id"])                                               # back to the first fit
    assert s.calibration()["K"] == 10.8 and s.calibration()["MM_PER_PX"] is None
    assert "Restored" in s.calibration()["note"]
    assert [v for v in s.versions() if v["in_use"]][0]["values"]["K"] == 10.8
    s.undo()                                                               # a restore can be undone too
    assert s.calibration()["K"] == 11.5
    with pytest.raises(ValueError):
        s.restore("nope")
    with pytest.raises(ValueError):
        s.zero()                                                           # nothing tracking
    s.start("stream")
    assert wait_for(lambda: s.state == "recording"), s.message
    with pytest.raises(ValueError, match="fake"):
        s.zero()
    st = s.status()
    assert st["runs_dir"] == str(s.runs_dir) and st["zero"]["state"] in ("measuring", "ok") and st["versions"]
    s.stop()
    assert wait_for(lambda: s.state == "idle", 40)
    assert s.status()["last"]["report"].endswith("_report.txt")


def test_a_fake_run_is_marked_and_never_reaches_the_real_runs_or_the_logger(console, monkeypatch):
    s = console
    with pytest.raises(ValueError, match="not with --fake"):
        s.start("demo")                                     # Demo streams the real camera only
    s.start("stream")
    assert wait_for(lambda: s.state == "recording"), s.message
    frames = s.runs_dir / s.run["frames"].split("/")[-1]
    assert wait_for(lambda: "# track_ball" in frames.read_text())          # the header is written a moment after the start
    first = frames.read_text().splitlines()
    assert first[0].startswith("# FAKE replay") and any("FAKE=1" in x for x in first if x.startswith("# track_ball"))
    s.stop()
    assert wait_for(lambda: s.state == "idle", 40)
    import sys
    monkeypatch.setattr(sys, "argv", ["session.py", "--fake", "--no-browser", "--runs", session.tb.RECORD_DIR + "/x"])
    with pytest.raises(SystemExit, match="never writes"):
        session.main()


def test_demo_mode_locks_the_calibration(console):
    s = console
    s.set_page_mode("demo")
    for change in (lambda: s.set_calibration("k=10"), s.undo, lambda: s.restore("h0b")):
        with pytest.raises(ValueError, match="locked"):
            change()
    assert s.status()["page_mode"] == "demo"
    s.set_page_mode("practice")
    s.set_calibration('k=10 note="practice again"')
    assert s.calibration()["K"] == 10


def test_picking_needs_a_running_camera(console):
    with pytest.raises(ValueError, match="start first"):
        console.pick(0.5, 0.5)
    with pytest.raises(ValueError, match="left half"):
        console.pick(1.5, 0.5)


def test_confirm_ends_set_up_and_keeps_a_picked_colour_even_in_demo(console, monkeypatch):
    s = console
    with pytest.raises(ValueError, match="Set up first"):
        s.confirm_pick()
    s.set_page_mode("demo")
    s.run = {"id": "20261210_120000", "mode": "setup", "picked": "lower=101,100,40 upper=121,255,255"}
    monkeypatch.setattr(s, "stop", lambda: None)
    assert s.confirm_pick().startswith("lower=101")
    assert s.calibration()["LOWER"] == [101, 100, 40]


def test_live_video_starts_the_camera_when_nothing_runs(console, monkeypatch):
    s, started, stopped = console, [], []
    monkeypatch.setattr(s, "start", lambda mode: started.append(mode))
    monkeypatch.setattr(s, "stop", lambda: stopped.append(1))
    s.live_video(True)
    assert started == ["setup"]
    s.run, s.state = {"mode": "setup"}, "recording"
    s.live_video(False)
    assert stopped == [1]


def test_fit_curve_scores_unseen_runs_and_use_curve_writes_it(console):
    s = console
    src = session.HERE.parent / "data/tunnel/pi_20261210_usb/track_ball_runs"
    if not src.exists():
        pytest.skip("the 10 Dec recordings are not here")
    for name in ("frames_20261210_111428.csv", "run_20261210_111425_aligned.csv",
                 "frames_20261210_111637.csv", "run_20261210_111634_aligned.csv"):
        (s.runs_dir / name).write_bytes((src / name).read_bytes())     # copies: the originals stay read-only
    assert wait_for(lambda: any(r.get("vdas") and "with_calibration" in r for r in s.table), 30)
    ids = [r["id"] for r in s.table if r.get("vdas")]
    assert len(ids) == 2
    c = s.fit_curve(ids)
    assert len(c["corr"]) == 3 and all("unseen" in r for r in c["runs"])
    assert c["set"].startswith("corr=")
    s.set_calibration(c["set"] + ' note="test"', why="curve")
    assert len(s.calibration()["CORR"]) == 3
    row = next(r for r in s.table if r["id"] == ids[0])
    after = s.evaluate(row["frames"], row["vdas"])
    assert after["calibration"]["CORR"] == s.calibration()["CORR"]
    s.set_page_mode("demo")
    with pytest.raises(ValueError, match="locked"):
        s.set_calibration("corr=none")


def test_saved_calibrations_are_scored_used_and_never_replaced(console, tmp_path, monkeypatch):
    s = console
    monkeypatch.setattr(session, "PRESETS_DIR", tmp_path / "calibrations")
    for f in (session.HERE / "calibrations").glob("*.json"):
        (tmp_path / "calibrations").mkdir(exist_ok=True)
        (tmp_path / "calibrations" / f.name).write_text(f.read_text())
    names = {p["id"]: p for p in s.presets()}
    assert "1-cad-k9-11" in names and names["4-k9-11-curve-10-dec"]["values"]["CORR"]

    lower = s.calibration()["LOWER"]
    s.use_preset("2-fit-10-dec-k9-42")
    assert s.calibration()["K"] == 9.42 and s.calibration()["LOWER"] == lower          # the set-up is kept
    assert [p["id"] for p in s.presets() if p["in_use"]] == ["2-fit-10-dec-k9-42"]
    s.use_preset("4-k9-11-curve-10-dec")
    assert s.calibration()["CORR"] == [0.99762, 0.01317, 0.00452]
    s.undo()
    assert s.calibration()["K"] == 9.42 and s.calibration()["CORR"] is None

    s.set_calibration('k=9.05 note="tweak"')
    first, second = s.save_preset("My tweak"), s.save_preset("My tweak")
    assert first == "my-tweak" and second != first                     # a taken name is never written over
    assert json.loads((tmp_path / "calibrations" / "my-tweak.json").read_text())["K"] == 9.05

    src = session.HERE.parent / "data/tunnel/pi_20261210_usb/track_ball_runs"
    if src.exists():
        for name in ("frames_20261210_111428.csv", "run_20261210_111425_aligned.csv"):
            (s.runs_dir / name).write_bytes((src / name).read_bytes())
        assert wait_for(lambda: s.presets()[0]["scores"].get("20261210_111428") is not None, 40)

    s.set_page_mode("demo")
    with pytest.raises(ValueError, match="locked"):
        s.use_preset("1-cad-k9-11")


def test_tag_on_and_off_works_in_demo_and_shows_in_the_status(console):
    """The fallback must be one click, also in Final run demo: Tag off = the ball against the picture, as before."""
    s = console
    s.set_page_mode("demo")
    assert s.status()["tag"]["on"] is False
    s.set_tag(True)
    assert s.calibration()["TAG"] is True and s.status()["tag"]["on"] is True
    s.set_tag(False)
    assert s.calibration()["TAG"] is False
    history = [json.loads(line) for line in open(s.history)]
    assert [h["why"] for h in history[-2:]] == ["tag", "tag"]
    with pytest.raises(ValueError, match="locked"):              # everything else stays locked
        s.set_calibration("k=9.5")
    s.set_page_mode("practice")
