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
    assert s.calibration()["K"] == 9.11 and s.calibration()["MM_PER_PX"] == 0.155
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
        assert status["state"] == "idle" and status["ready"] and status["calibration"]["K"] == 9.11
        assert "READY" in urllib.request.urlopen(url + "/report.txt").read().decode()
        req = urllib.request.Request(url + "/api/stop", data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 400 and "nothing is running" in e.value.read().decode()
    finally:
        server.shutdown()
