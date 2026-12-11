#!/usr/bin/env python3
"""The tunnel session console: one page on the Pi's screen to check, record, score and calibrate, with buttons, so
nothing needs Ctrl+C or typing (Pi Connect drops both).

    python3 session.py                  # on the Pi: serves http://localhost:8220 and opens it in Chromium
    python3 session.py --fake           # on any machine: the same page, replaying the 9 Dec run 2 as if live

The page shows:
  - READY or what is not: camera free, VDAS found and readable, serial port, disk, clock, the calibration file;
  - the calibration in calibration.json, and what the running tracker is actually using;
  - Start run (fan off: the tracker measures rest for 1 s, the VDAS zeroes for 5 s), then RECORDING, Stop;
    Stream only (the demo: tracker streaming to the laptop's logger, no VDAS); Camera view (track_ball --show);
  - live: tunnel and camera m/s, the logger's MSE for this run, a 60 s chart, ball lost / at the image edge;
  - every recorded run, scored as sent and with the calibration now in the file; Fit gives the K that run wants
    (shifts recomputed from the pixels at the file's MM_PER_PX, arm held), Use applies it;
  - a calibration box: type or paste `k=10.8 mm_per_px=0.155 note=...` (the --set syntax), Apply; Undo;
  - the report: everything above as plain text. Copy puts it on the Pi's clipboard (then Pi Connect's "Copy from
    remote" brings it to the laptop). Also at http://localhost:8220/report.txt.

A running tracker reloads calibration.json within a second, so a new calibration is live without restarting.
Every run leaves, in ~/track_ball_runs: its frames, video and VDAS files, the tracker's and VDAS's terminal output
(session_<id>_*.log), session_<id>.json (files, calibration at start and every change, scores, fit, holds) and
session_<id>_report.txt.
"""
import argparse
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import runfiles as rf  # noqa: E402
import track_ball as tb  # noqa: E402
from aircam import fit as afit  # noqa: E402
from aircam.models import Pendulum  # noqa: E402

PORT = 8220
FAKE_SOURCE = HERE.parent / "data" / "tunnel" / "pi_20261209_usb"
FAKE_FRAMES, FAKE_RUN = "frames_20261209_162406.csv", "run_20261209_162402_aligned.csv"
MIN_FREE_GB = 3.0           # a 5 minute run with video is ~0.5 GB
CHART_S = 60.0
PREVIEW = Path(tempfile.gettempdir()) / "track_ball_preview.jpg"   # the tracker's picture for the page (--preview)
PRESETS_DIR = HERE / "calibrations"     # saved calibrations to choose from (in git: the team shares them)
SPEED_KEYS = ("K", "ARM_MM", "MM_PER_PX", "BETA", "CD_FROM_RE", "CORR", "CAL_REL")   # what a saved one holds: the
                                        # speed's calibration, not the set-up (ball colour, exposure, gain)
ZERO_MAX_MPS = 2.0          # Demo mode: above this the fan is probably on, and a zero then would spoil the run


# ================================================================ processes

class Proc:
    """A child process (tracker or VDAS logger) with its output kept in memory and in a log file."""

    def __init__(self, name, cmd, log_path):
        self.name, self.cmd, self.log_path = name, cmd, log_path
        self.lines = []
        self.log = open(log_path, "a")
        self.log.write(f"$ {' '.join(map(str, cmd))}\n")
        self.p = subprocess.Popen([str(c) for c in cmd], cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, text=True, bufsize=1, start_new_session=True,
                                  env=dict(os.environ, PYTHONUNBUFFERED="1"))
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            line = line.rstrip("\n")
            self.lines.append(line)
            del self.lines[:-500]
            self.log.write(line + "\n")
            self.log.flush()

    def alive(self):
        return self.p.poll() is None

    def find(self, pattern):
        """The last match of a regex in its output, or None."""
        for line in reversed(self.lines):
            m = re.search(pattern, line)
            if m:
                return m
        return None

    def tail(self, n=8):
        return self.lines[-n:]

    def stop(self, wait=60.0):
        """SIGTERM (both scripts then close their files and the video), SIGKILL if it hangs."""
        if self.alive():
            try:
                os.killpg(self.p.pid, signal.SIGTERM)
                self.p.wait(wait)
            except subprocess.TimeoutExpired:
                os.killpg(self.p.pid, signal.SIGKILL)
                self.p.wait(5)
            except ProcessLookupError:
                pass
        time.sleep(0.2)                                 # the reader thread takes the last lines
        self.log.flush()
        self.log.close()


def other_trackers(ours):
    """Tracker or aircam processes not started by this console: they hold the camera."""
    try:
        out = subprocess.run(["pgrep", "-af", r"track_ball\.py|-m aircam"], capture_output=True, text=True,
                             timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = []
    for line in out.splitlines():
        pid, _, cmd = line.partition(" ")
        if pid.isdigit() and int(pid) not in ours and "pgrep" not in cmd and "session.py" not in cmd:
            found.append((int(pid), cmd))
    return found


def find_vdas():
    """(device, readable+writable) for the VDAS box (USB vendor 1781), or (None, False)."""
    for p in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        try:
            if "1781" in (p / "device" / "uevent").read_text().upper():
                dev = "/dev/" + p.name
                return dev, os.access(dev, os.R_OK | os.W_OK)
        except OSError:
            continue
    return None, False


def lock(paths, immutable=True):
    """Finished data can't be written over or deleted by mistake: read-only (chmod 444), and where passwordless
    sudo works (the Pi's default user), immutable (chattr +i: even rm fails; undo with sudo chattr -i).
    Returns how they were locked."""
    paths = [str(p) for p in paths if p and os.path.exists(p)]
    for p in paths:
        try:
            os.chmod(p, 0o444)
        except OSError:
            pass
    if immutable and paths and sys.platform.startswith("linux") and shutil.which("chattr"):
        r = subprocess.run(["sudo", "-n", "chattr", "+i", *paths], capture_output=True, timeout=10)
        if r.returncode == 0:
            return "immutable (chattr +i) and read-only"
    return "read-only (chmod 444)" if paths else "nothing to lock"


def unique(path):
    """path, or path_2, path_3 ... if it exists: a new file never replaces an old one."""
    path = Path(path)
    n = 1
    while path.exists():
        n += 1
        path = path.with_name(f"{path.stem.rsplit('_v', 1)[0]}_v{n}{path.suffix}")
    return path


# ================================================================ the session

class Session:
    def __init__(self, a):
        self.a = a
        self.fake = a.fake
        self.runs_dir = Path(a.runs)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.cal_path = Path(a.calibration)
        self.history = self.runs_dir / "calibration_history.jsonl"
        self.history.touch()
        if not a.fake and sys.platform.startswith("linux") and shutil.which("chattr"):   # appends only, ever
            subprocess.run(["sudo", "-n", "chattr", "+a", str(self.history)], capture_output=True, timeout=10)
        self.lock = threading.RLock()
        self.state, self.mode, self.message = "idle", None, ""
        self.page_mode = "demo" if getattr(a, "demo", False) else "practice"   # demo: their laptop logs; locked
        self._zero_refused_at = 0.0
        self.tracker = self.vdas = None
        self.run = None                     # the run in progress: id, paths, times
        self.live = None                    # rf.Frames / rf.Tunnel readers of the run in progress
        self.paired = []                    # (t, tunnel, camera) for the run in progress
        self.done = 0
        self.last_result = None
        self.fits = {}                      # run id -> fit result
        self.curve = None                   # the last Fit curve
        self.preset_scores, self._preset_key = {}, None     # saved calibration -> run id -> MSE
        self.table = []                     # every run, scored (refreshed in the background)
        self.cache = {}
        self.checks, self.checks_at = [], 0.0
        self.camera_list, self.git_note, self.git_at = None, "", 0.0
        threading.Thread(target=self._background, daemon=True).start()

    # ------------------------------------------------------------ calibration
    def calibration(self):
        try:
            return json.loads(self.cal_path.read_text())
        except (OSError, ValueError) as e:
            return {"error": str(e)}

    def law(self, cal):
        return Pendulum(k=float(cal["K"]), arm_mm=float(cal["ARM_MM"]), beta=float(cal.get("BETA", 0.0)),
                        cd_re=bool(cal.get("CD_FROM_RE", False)), cd_ref=tb.CD_REF, ball_mm=tb.BALL_MM)

    def locked(self):
        if self.page_mode == "demo":
            raise ValueError("Final run demo: the calibration is locked. Switch to Practice to change it.")

    def set_page_mode(self, mode):
        if mode not in ("practice", "demo"):
            raise ValueError("mode is practice or demo")
        with self.lock:
            if self.state in ("starting", "recording", "stopping"):
                raise ValueError("stop first, then switch mode")
            self.page_mode = mode

    def live_video(self, on):
        """The page's Live video switch: the tracker writes its picture at 10 fps while this file exists."""
        flag = Path(f"{PREVIEW}.on")
        if on:
            flag.touch()
            if self.state == "idle":                    # nothing running: start the camera to show (nothing logged)
                self.start("setup")
        else:
            if flag.exists():
                flag.unlink()                           # a switch, not data
            if self.run and self.run.get("mode") == "setup" and self.state in ("starting", "recording"):
                self.stop()

    def set_calibration(self, text, why="typed"):
        """`k=10.8 mm_per_px=0.155 note="…"` -> calibration.json, logged in calibration_history.jsonl."""
        if why not in ("pick", "tag"):                  # a confirmed ball colour and Tag on/off are allowed in Demo too
            self.locked()
        pairs = shlex.split(text.replace("\n", " "))
        if not pairs:
            raise ValueError("nothing to set: type e.g. k=10.8 note=\"run 2 fit\"")
        before = self.cal_path.read_text()
        try:
            new = tb.set_calibration(pairs, self.cal_path)
        except SystemExit as e:                     # tb's message for a bad key or value
            raise ValueError(str(e))
        with open(self.history, "a") as f:
            f.write(json.dumps({"time": time.time(), "why": why, "set": text, "before": json.loads(before),
                                "after": new, "run": self.run["id"] if self.run else None}) + "\n")
        return new

    # ------------------------------------------------------------ saved calibrations
    def presets(self):
        """The saved calibrations in pi/calibrations/, each with whether it is the one in use."""
        cal, out = self.calibration(), []
        for p in sorted(PRESETS_DIR.glob("*.json")):
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError) as e:
                out.append({"id": p.stem, "name": p.stem, "error": str(e)})
                continue
            vals = {k: d.get(k) for k in SPEED_KEYS}
            out.append({"id": p.stem, "name": d.get("name", p.stem), "note": d.get("note", ""), "values": vals,
                        "saved": d.get("saved"), "in_use": all(_same(cal.get(k), vals[k]) for k in SPEED_KEYS),
                        "scores": self.preset_scores.get(p.stem, {})})
        return out

    def use_preset(self, pid):
        """Make a saved calibration the one in use: what the tracker sends from now on. Logged, so Undo works."""
        self.locked()
        p = next((x for x in self.presets() if x["id"] == pid and "values" in x), None)
        if not p:
            raise ValueError(f"no saved calibration {pid!r}")
        text = " ".join(f"{k.lower()}={_setval(v)}" for k, v in p["values"].items())
        return self.set_calibration(f'{text} note="saved calibration: {p["name"]}"', why="preset")

    def save_preset(self, name, note=""):
        """Save the speed values in use as a new named calibration (never replaces one: a taken name gets _v2)."""
        name = " ".join(str(name).split())[:60]
        if not name:
            raise ValueError("give it a name")
        cal = self.calibration()
        if "error" in cal:
            raise ValueError(cal["error"])
        PRESETS_DIR.mkdir(exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "calibration"
        path = unique(PRESETS_DIR / f"{slug}.json")
        d = {"name": name, "note": note or cal.get("note", ""), "saved": time.strftime("%Y-%m-%d %H:%M"),
             **{k: cal.get(k) for k in SPEED_KEYS}}
        with open(path, "x") as f:
            f.write("{\n" + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in d.items()) + "\n}\n")
        self._preset_key = None                         # score it
        return path.stem

    def _score_presets(self, cal):
        """Every saved calibration scored on every run with a VDAS file, as the logger scores (MSE, 2-10 m/s)."""
        rows = [r for r in self.table if r.get("vdas") and "error" not in r]
        files = sorted(PRESETS_DIR.glob("*.json")) if PRESETS_DIR.exists() else []
        key = (json.dumps({k: cal.get(k) for k in ("MM_PER_PX",)}),
               tuple((p.name, p.stat().st_mtime) for p in files), tuple(r["id"] for r in rows))
        if key == self._preset_key:
            return
        scores = {}
        for p in files:
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            c = dict(cal, **{k: d.get(k) for k in SPEED_KEYS})
            per = {}
            for r in rows:
                try:
                    per[r["id"]] = self.evaluate(r["frames"], r["vdas"], cal=c)["with_calibration"].get("mse")
                except Exception:                       # a run that can't be scored is left blank
                    pass
            scores[p.stem] = per
        self.preset_scores, self._preset_key = scores, key

    def undo(self):
        """Put back the calibration from before the last change not yet undone. The history only grows: an undo is
        logged too, so every run's calibration can still be traced."""
        self.locked()
        entries = [json.loads(e) for e in self.history.read_text().splitlines()] if self.history.exists() else []
        undone = {e.get("undoes") for e in entries if e.get("why") == "undo"}
        todo = [e for e in entries if e.get("why") != "undo" and e["time"] not in undone]
        if not todo:
            raise ValueError("nothing to undo")
        last = todo[-1]
        tb.write_calibration(dict(last["before"], updated=time.strftime("%Y-%m-%d %H:%M")), self.cal_path)
        with open(self.history, "a") as f:
            f.write(json.dumps({"time": time.time(), "why": "undo", "undoes": last["time"], "set": last["set"],
                                "after": json.loads(self.cal_path.read_text()),
                                "run": self.run["id"] if self.run and self.state == "recording" else None}) + "\n")

    def versions(self):
        """Every calibration there has been, newest first: the ones committed in git (shared by the team) and every
        change made here (calibration_history.jsonl). Each has an id that restore() takes."""
        try:
            key = (self.history.stat().st_mtime, self.cal_path.stat().st_mtime, self._git_head())
        except OSError:
            key = None
        if key is not None and key == getattr(self, "_versions_key", None):
            return self._versions
        out = []
        entries = [json.loads(e) for e in self.history.read_text().splitlines() if e.strip()] \
            if self.history.exists() else []
        if entries and entries[0].get("before"):
            out.append({"id": "h0b", "time": entries[0]["time"] - 1e-3, "source": "here",
                        "what": "as it was before the first change here", "values": entries[0]["before"]})
        for i, e in enumerate(entries):              # the line number: unique, as the history only grows
            what = {"undo": "undo of: " + str(e.get("set", "")), "restore": str(e.get("set", "")),
                    "fit": "fit: " + str(e.get("set", ""))}.get(e.get("why"), str(e.get("set", "")))
            out.append({"id": f"h{i}", "time": e["time"] + i * 1e-6, "source": "here", "what": what,
                        "run": e.get("run"), "values": e.get("after") or {}})
        for v in self._git_versions():
            out.append(v)
        out.sort(key=lambda v: v["time"], reverse=True)
        current = self.calibration()
        for v in out:
            v["in_use"] = all(v["values"].get(k) == current.get(k) for k in tb.CALIBRATED)
        self._versions_key, self._versions = key, out[:40]
        return self._versions

    def _git_head(self):
        try:
            r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True, timeout=3)
            return r.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def _git_versions(self):
        """calibration.json as each commit left it (only for the repo's own file, not a copy)."""
        if self.cal_path.resolve() != (HERE / "calibration.json").resolve():
            return []
        try:
            log = subprocess.run(["git", "log", "-n", "25", "--format=%H%x09%at%x09%s", "--", "calibration.json"],
                                 cwd=HERE, capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
        out = []
        for line in log.splitlines():
            sha, at, subject = line.split("\t", 2)
            try:
                text = subprocess.run(["git", "show", f"{sha}:./calibration.json"], cwd=HERE, capture_output=True,
                                      text=True, timeout=5).stdout
                values = json.loads(text)
            except (OSError, subprocess.TimeoutExpired, ValueError):
                continue
            out.append({"id": "g" + sha[:10], "time": float(at), "source": "git " + sha[:7], "what": subject,
                        "values": values})
        return out

    def restore(self, vid):
        """Make an earlier calibration the one in use. Logged like any change, so it can be undone too."""
        self.locked()
        v = next((v for v in self.versions() if v["id"] == vid), None)
        if v is None:
            raise ValueError(f"no calibration version {vid}")
        before = self.cal_path.read_text()
        new = json.loads(before)
        new.update({k: v["values"][k] for k in tb.CALIBRATED if k in v["values"]})
        when = time.strftime("%d %b %H:%M", time.localtime(v["time"]))
        new["note"] = f"Restored the version of {when} ({v['source']}). " + str(v["values"].get("note", ""))
        new["updated"] = time.strftime("%Y-%m-%d %H:%M")
        tb.write_calibration(new, self.cal_path)
        with open(self.history, "a") as f:
            f.write(json.dumps({"time": time.time(), "why": "restore", "set": f"restore the version of {when} "
                                f"({v['source']})", "before": json.loads(before), "after": new,
                                "run": self.run["id"] if self.run and self.state == "recording" else None}) + "\n")
        return new

    def git_status(self):
        """Whether calibration.json differs from the last commit (so it still needs committing)."""
        if time.time() - self.git_at < 10:
            return self.git_note
        self.git_at = time.time()
        try:
            r = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", str(self.cal_path)], cwd=HERE,
                               capture_output=True, timeout=3)
            self.git_note = {0: "same as the last commit", 1: "CHANGED since the last commit: commit it from the "
                             "laptop with the --set line (report)"}.get(r.returncode, "not in git")
        except (OSError, subprocess.TimeoutExpired):
            self.git_note = "git not available"
        return self.git_note

    # ------------------------------------------------------------ checks
    def preflight(self, force=False, camera=False):
        if not force and time.time() - self.checks_at < 3:
            return self.checks
        c = []

        def add(name, level, text, action=None):
            c.append({"name": name, "level": level, "text": text, "action": action})

        cal = self.calibration()
        if "error" in cal:
            add("Calibration", "bad", f"{self.cal_path.name} unreadable: {cal['error']}")
        else:
            scale = cal.get("MM_PER_PX")
            add("Calibration", "ok" if scale else "warn",
                f"K {cal.get('K')}, ARM_MM {cal.get('ARM_MM')}, MM_PER_PX {scale or 'not measured (ball width)'}"
                f" — {self.git_status()}")
        ours = {p.p.pid for p in (self.tracker, self.vdas) if p and p.alive()}
        others = [] if self.fake else other_trackers(ours)
        if others:
            add("Camera", "bad", "another tracker holds the camera: " + "; ".join(f"pid {p} {cmd[:60]}"
                                                                             for p, cmd in others), "kill_others")
        elif self.fake:
            add("Camera", "ok", "fake: replaying 9 Dec run 2")
        else:
            if self.camera_list is None or camera:
                self.camera_list = self._list_cameras()
            add("Camera", *self.camera_list)
        if self.fake:
            add("VDAS", "ok", "fake")
            add("Serial", "ok", "fake")
        else:
            dev, ok = find_vdas()
            if dev is None:
                add("VDAS", "warn", "not found on USB: needed for calibration runs (not for Stream only)")
            elif not ok:
                add("VDAS", "bad", f"{dev} not readable: sudo chmod a+rw {dev} (or the udev rule, README)")
            else:
                add("VDAS", "ok", f"{dev}")
            port = tb.PORT
            if not os.path.exists(port):
                add("Serial", "warn", f"{port} missing: no stream to the laptop's logger (dtparam=uart0=on, reboot)")
            elif not os.access(port, os.W_OK):
                add("Serial", "warn", f"{port} not writable (user not in dialout?)")
            else:
                add("Serial", "ok", f"{port} at {tb.BAUD} baud")
        free = shutil.disk_usage(self.runs_dir).free / 1e9
        add("Disk", "ok" if free >= MIN_FREE_GB else ("warn" if free >= 1 else "bad"),
            f"{free:.1f} GB free in {self.runs_dir}")
        year = time.localtime().tm_year
        add("Clock", "ok" if year >= 2026 else "bad", time.strftime("%Y-%m-%d %H:%M:%S") +
            ("" if year >= 2026 else ": wrong, file names and pairing will be off (connect to the network)"))
        ref = Path(tb.REFERENCE_FILE)
        add("Reference", "ok" if ref.exists() or self.fake else "warn",
            "saved" if ref.exists() else "none saved (press S in Camera view once the camera is fixed)")
        clip = shutil.which("wl-copy") or shutil.which("xclip") or shutil.which("pbcopy")
        add("Clipboard", "ok" if clip else "warn", os.path.basename(clip) if clip else
            "no wl-copy: sudo apt install wl-clipboard (for Copy report)")
        self.checks, self.checks_at = c, time.time()
        return c

    def _list_cameras(self):
        exe = shutil.which("rpicam-hello") or shutil.which("libcamera-hello")
        if not exe:
            return ("warn", "rpicam-hello not found: can't check the camera before starting")
        try:
            out = subprocess.run([exe, "--list-cameras"], capture_output=True, text=True, timeout=8)
            text = out.stdout + out.stderr
        except subprocess.TimeoutExpired:
            return ("warn", "camera check timed out (is it in use?)")
        if "imx477" in text:
            return ("ok", "imx477 (HQ camera) found")
        if "No cameras" in text:
            return ("bad", "no camera: it failed to start at boot (sudo reboot); if it stays missing, power off and "
                           "reseat the ribbon cable")
        return ("warn", "camera list: " + " ".join(text.split())[:80])

    def ready(self):
        return not any(c["level"] == "bad" for c in self.preflight())

    # ------------------------------------------------------------ runs
    def start(self, mode="run"):
        """mode: run (tracker --record + VDAS), stream (tracker --record only), demo (tracker --record, no video, the
        picture for the page: their laptop logs), setup (the live picture to click the ball in, no record),
        view (--show, no record)."""
        with self.lock:
            if self.state in ("starting", "recording", "stopping"):
                raise ValueError(f"already {self.state}: stop first")
            checks = self.preflight(force=True)
            bad = [c for c in checks if c["level"] == "bad"]
            if bad:
                raise ValueError("not ready: " + "; ".join(f"{c['name']}: {c['text']}" for c in bad))
            if mode == "demo" and self.fake:
                raise ValueError("Final run demo streams the real camera to their logger: not with --fake")
            if mode == "run" and not self.fake and find_vdas()[0] is None:
                raise ValueError("no VDAS box on USB: plug it into the Pi, or use Stream only")
            rid = time.strftime("%Y%m%d_%H%M%S")
            self.run = {"id": rid, "mode": mode, "started": time.time(), "frames": None, "vdas": None,
                        "calibration_at_start": self.calibration(), "logs": {}}
            self.paired, self.done, self.live, self.message = [], 0, None, ""
            self.state, self.mode = "starting", mode
            logs = {n: self.runs_dir / f"session_{rid}_{n}.log" for n in ("tracker", "vdas")}
            self.run["logs"] = {k: str(v) for k, v in logs.items()}
            if self.fake:
                common = ["--runs", self.runs_dir, "--speed", self.a.fake_speed, "--wall-start", f"{time.time():.3f}"]
                if mode == "run":
                    self.vdas = Proc("vdas", [sys.executable, "-u", __file__, "--fake-vdas",
                                              FAKE_SOURCE / FAKE_RUN, *common], logs["vdas"])
                self.tracker = Proc("tracker", [sys.executable, "-u", __file__, "--fake-tracker",
                                                FAKE_SOURCE / FAKE_FRAMES, "--calibration", self.cal_path, *common],
                                    logs["tracker"])
            else:
                if mode == "run":
                    self.vdas = Proc("vdas", [sys.executable, "-u", HERE / "vdas_log.py"], logs["vdas"])
                cmd = [sys.executable, "-u", HERE / "track_ball.py", "--calibration", self.cal_path]
                cmd += ["--show"] if mode == "view" else ["--live"] if mode == "setup" else ["--record"]
                if mode == "demo":
                    cmd += ["--no-video"]
                if mode != "view":
                    lock_shot = Path(str(PREVIEW)[:-4] + "_lock.jpg")
                    if lock_shot.exists():
                        lock_shot.unlink()              # the last run's picture: a scratch file, not data
                    cmd += ["--preview", PREVIEW]
                self.tracker = Proc("tracker", cmd, logs["tracker"])
            if mode != "run":
                self.vdas = None

    def zero(self):
        """The Zero button: the running tracker measures the ball's rest position again (1 s, fan off, ball still)."""
        with self.lock:
            if self.state not in ("starting", "recording") or not self.tracker or not self.tracker.alive():
                raise ValueError("nothing is tracking: press Stream only, Start run or Camera view first")
            if self.fake:
                raise ValueError("the fake tracker replays a recording: Zero works with the camera")
            lv = self.live_status() or {}
            v = lv.get("camera")
            if self.page_mode == "demo" and v is not None and v > ZERO_MAX_MPS \
                    and time.time() - self._zero_refused_at > 8:
                self._zero_refused_at = time.time()
                raise ValueError(f"the ball reads {v:.1f} m/s: is the fan on? A zero in wind spoils the run. Fan off, "
                                 "tap the pendulum, let it settle. If the fan really is off, press Zero again.")
            self._zero_refused_at = 0.0
            os.kill(self.tracker.p.pid, signal.SIGUSR1)
            self.run.setdefault("zeros", []).append(time.time())

    def pick(self, fx, fy):
        """The page's picture was clicked on the ball: the tracker takes its colour there and zeroes again."""
        fx, fy = float(fx), float(fy)
        if not (0 <= fx <= 1 and 0 <= fy <= 1):
            raise ValueError("click inside the camera picture (the left half)")
        with self.lock:
            if self.state not in ("starting", "recording") or not self.tracker or not self.tracker.alive() \
                    or self.run.get("mode") == "view":
                raise ValueError("start first (Stream), then click the ball in the picture")
            if self.fake:
                raise ValueError("the fake tracker replays a recording: picking works with the camera")
            Path(f"{PREVIEW}.pick").write_text(json.dumps({"fx": fx, "fy": fy}))   # a request, not data
            os.kill(self.tracker.p.pid, signal.SIGUSR2)

    def confirm_pick(self):
        """Set-up's Confirm: keep the clicked colour in calibration.json (if the ball was clicked), end set-up."""
        with self.lock:
            if not self.run or self.run.get("mode") != "setup":
                raise ValueError("Confirm ends Set up: press Set up first")
        picked = self.picked()
        if picked:
            self.set_calibration(f'{picked} note="ball colour picked in the page and confirmed"', why="pick")
        self.stop()
        return picked

    def picked(self):
        """The colour the last click gave, as a --set text, or None (kept: the tracker's output scrolls)."""
        t = self.tracker
        if t and self.run:
            m = t.find(r"--set (lower=\S+ upper=\S+)")
            if m and t.find(r"Picked the ball at"):
                self.run["picked"] = m.group(1)
        return (self.run or {}).get("picked")

    def zero_state(self):
        """What the tracker last said about its rest position: measuring, zeroed, or not still."""
        t = self.tracker
        if not t:
            return None
        m = t.find(r"Zero: measuring|NOT STILL: the ball moved ([0-9.]+) mm|Zeroed: the ball stayed within ([0-9.]+) mm")
        run = self.run or {}
        if not m:               # not said yet, or scrolled out of the last 500 lines: what it said last
            return run.get("zero_state") or {"state": "measuring",
                                              "text": "measuring the rest position (1 s): fan off, ball still"}
        if m.group(0).startswith("Zero:"):
            z = {"state": "measuring", "text": "measuring the rest position (1 s): fan off, ball still"}
        elif m.group(1):
            z = {"state": "moved", "text": f"the ball moved {m.group(1)} mm while it was zeroed: with the fan off "
                                           "and the ball still, press Zero again"}
        else:
            rest = run.get("rest")
            where = f" at ({rest[0]:.0f}, {rest[1]:.0f}) px" if rest else ""
            z = {"state": "ok", "text": f"zeroed{where}: the ball stayed within {m.group(2)} mm",
                 "at": time.strftime("%H:%M:%S")}
            if (run.get("zero_state") or {}).get("state") == "ok":
                z["at"] = run["zero_state"].get("at")    # same zero as before: keep its time
        run["zero_state"] = z
        return z

    def set_tag(self, on):
        """Tag: on/off. On: the ball is measured against the AprilTag on the rig (a camera nudge is taken back off);
        off: against the picture, as before. A running tracker switches within a second. Allowed in Final run demo."""
        state = "on" if on else "off"
        return self.set_calibration(f'tag={"true" if on else "false"} note="Tag {state} (console)"', why="tag")

    def tag_state(self):
        """What the tracker last said about the tag: following (and how far it moved), lost, not found, or off."""
        t = self.tracker
        m = t.find(r"\| (tag [^|]*|tag: [^|]*)$") if t else None
        on = bool(self.calibration().get("TAG"))
        if not m:
            return {"on": on, "ok": None if on else True, "text": "on: waiting for the tracker" if on else "off"}
        text = m.group(1).strip()
        ok = True if text.startswith("tag following") or text == "tag off" else (
            None if text.startswith("tag found") else False)
        return {"on": on, "ok": ok, "text": text}

    def serial_state(self):
        """Whether the running tracker opened the serial port to the laptop's logger."""
        t = self.tracker
        if not t:
            return None
        if t.find(r"NOT STREAMING"):
            return {"ok": False, "text": "NOT streaming: " + t.find(r"NOT STREAMING.*").group(0)[:120]}
        if t.find(r"Streaming speed,uncertainty to"):
            return {"ok": True, "text": f"streaming to {tb.PORT} at {tb.OUTPUT_HZ} lines/s"}
        return {"ok": None, "text": "opening the serial port…"}

    def stop(self):
        with self.lock:
            if self.state not in ("starting", "recording", "failed"):
                raise ValueError("nothing is running")
            self.state = "stopping"
        threading.Thread(target=self._finish, daemon=True).start()

    def _finish(self):
        for p in (self.tracker, self.vdas):
            if p:
                p.stop()
        with self.lock:
            run = self.run
            self._watch()                                # the last file paths and lines
            run["stopped"] = time.time()
            run["tracker_tail"] = self.tracker.tail(12) if self.tracker else []
            run["vdas_tail"] = self.vdas.tail(6) if self.vdas else []
        result = None                                    # the slow part, with the page still answering
        if run.get("frames"):
            frames = Path(run["frames"])
            video = frames.with_name(frames.name.replace("frames_", "video_")[:-4] + ".avi")
            run["video"] = str(video) if video.exists() else None
        if run.get("frames") and run.get("vdas"):
            try:
                student = Path(run["vdas"][: -len("_aligned.csv")] + "_student.csv")
                if not student.exists():                # never over an older file
                    write_student(run["frames"], student)   # for ./aircam fit on the laptop
                run["student"] = str(student)
                result = self.evaluate(run["frames"], run["vdas"], fit=True)
                self.fits[run["id"]] = result.get("fit")
            except Exception as e:                      # a broken file must not lose the run's record
                result = {"error": f"{type(e).__name__}: {e}"}
        run["result"] = result
        changes = []
        if self.history.exists():
            for line in self.history.read_text().splitlines():
                e = json.loads(line)
                if run["started"] <= e["time"] <= run["stopped"]:
                    changes.append(e)
        run["calibration_changes"] = changes
        data = [run.get("frames"), run.get("vdas"), run.get("student"), run.get("video"),
                run.get("video") and run["video"][:-4] + ".csv", *run["logs"].values()]
        run["locked"] = lock(data, immutable=not self.fake)
        manifest = unique(self.runs_dir / f"session_{run['id']}.json")
        with open(manifest, "x") as f:
            f.write(json.dumps(run, indent=1, default=str))
        with self.lock:
            self.last_result = dict(run, manifest=str(manifest))
        report = unique(self.runs_dir / f"session_{run['id']}_report.txt")
        text = self.report()                            # before idle: whoever sees idle finds the report written
        with open(report, "x") as f:
            f.write(text)
        with self.lock:
            self.last_result["report"] = str(report)
            self.state, self.mode, self.tracker, self.vdas, self.live = "idle", None, None, None, None
        lock([manifest, report], immutable=not self.fake)

    def kill_others(self):
        for pid, _ in other_trackers({p.p.pid for p in (self.tracker, self.vdas) if p and p.alive()}):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        time.sleep(1.5)
        self.preflight(force=True)

    def _watch(self):
        """Follow the children's output: file paths, readiness, failures."""
        run = self.run
        if not run or not self.tracker:
            return
        t, v = self.tracker, self.vdas
        m = t.find(r"Recording every frame to (\S+)")
        if m and not run["frames"]:
            run["frames"] = m.group(1)
        if v:
            m = v.find(r"-> (\S+_aligned\.csv)")
            if m and not run["vdas"]:
                run["vdas"] = m.group(1)
            m = v.find(r"zero offset ([-+0-9.]+) Pa")
            run["vdas_zero"] = float(m.group(1)) if m else None
        m = t.find(r"Rest position: \(([-0-9.]+), ([-0-9.]+)\) px\. The ball is ([0-9.]+) px")
        if m:
            run["rest"] = [float(m.group(1)), float(m.group(2))]
            run["ball_px"] = float(m.group(3))
        run["setup_check"] = " ".join(x.strip() for x in t.lines if "SET-UP" in x or "Set-up matches" in x
                                      or x.strip().startswith("- the"))[-300:]
        if self.state == "starting":
            ready_t = run["frames"] or (self.mode == "view" and m) or self.mode == "setup"
            ready_v = v is None or run.get("vdas_zero") is not None
            if ready_t and ready_v:
                self.state = "recording"
                run["recording_from"] = time.time()
        if self.state == "starting" and time.time() - run["started"] > 12:
            why = t.find(r"No ball found.*|NOT STREAMING.*|SET-UP CHANGED.*")
            self.message = ("still starting after 12 s: " + (why.group(0) if why else "see the tracker output") +
                            (" | VDAS: " + v.tail(1)[0] if v and v.tail(1) else ""))
        if v and v.find(r"the fan was running"):
            self.message = "VDAS zeroed with the fan running: Stop, fan off, Start again"
        if self.state in ("starting", "recording"):
            dead = [p for p in (t, v) if p and not p.alive()]
            if dead:
                self.state = "failed"
                self.message = (f"{dead[0].name} stopped by itself: " + " | ".join(dead[0].tail(4)))

    # ------------------------------------------------------------ live
    def _update_live(self):
        run = self.run
        if not run or not run.get("frames"):
            return
        if self.live is None:
            try:
                self.live = {"frames": rf.Frames([run["frames"]]),
                             "tunnel": rf.Tunnel(run["vdas"]) if run.get("vdas") else None}
            except OSError:
                return
        f, g = self.live["frames"], self.live["tunnel"]
        f.read()
        if g is None and run.get("vdas"):
            try:
                self.live["tunnel"] = g = rf.Tunnel(run["vdas"])
            except OSError:
                g = None
        if g:
            g.read()
            nf = len(f.t)
            while self.done < len(g.t) and nf and f.t[-1] > g.t[self.done] + rf.PAIR_S:
                j = rf.nearest_frame(f, g.t[self.done], nf)
                if j is not None:
                    self.paired.append((g.t[self.done], g.v[self.done], f.v[j]))
                self.done += 1

    def live_status(self):
        if not self.live:
            return None
        f, g = self.live["frames"], self.live["tunnel"]
        now = f.t[-1] if f.t else time.time()
        out = {"camera": f.v[-1] if f.v else None, "sigma": f.sigma[-1] if f.sigma else None,
               "tunnel": g.v[-1] if g and g.v else None, "zero": None if not g else g.zero}
        if f.t:
            a = rf_index(f.t, now - 1.0)
            seen = f.x[a:]
            n = max(len(seen), 1)
            out["fps"] = round(len(seen) / max(f.t[-1] - f.t[a], 1e-6), 0) if len(seen) > 1 else 0
            out["lost_pct"] = round(100 * sum(math.isnan(x) for x in seen) / n)
            out["edge_pct"] = round(100 * sum(1 for i in range(a, len(f.t)) if not math.isnan(f.x[i])
                                              and rf.at_edge(f.x[i], f.y[i], f.r[i])) / n)
            out["using"] = f.settings
            last = [v for v in f.v[a:] if not math.isnan(v)]
            out["still"] = len(last) > 20 and float(np.std(last)) < 0.05     # steady reading: the ball isn't moving
        out["disk_gb"] = round(shutil.disk_usage(self.runs_dir).free / 1e9, 1)
        scored = [(t, cam - tun) for t, tun, cam in self.paired if rf.SCORED[0] <= tun <= rf.SCORED[1]]
        out["score"] = summary([e for _, e in scored])
        out["score_30s"] = summary([e for t, e in scored if t > now - 30])
        # chart: the last CHART_S seconds, camera at ~10 points a second
        a = rf_index(f.t, now - CHART_S)
        step = 12
        out["chart"] = {"now": now,
                        "camera": [[round(f.t[i] - now, 2), round(f.v[i], 2)] for i in range(a, len(f.t), step)],
                        "edge": [[round(f.t[i] - now, 2), round(f.v[i], 2)] for i in range(a, len(f.t), step)
                                 if not math.isnan(f.x[i]) and rf.at_edge(f.x[i], f.y[i], f.r[i])]}
        if g:
            b = rf_index(g.t, now - CHART_S)
            out["chart"]["tunnel"] = [[round(g.t[i] - now, 2), round(g.v[i], 2)] for i in range(b, len(g.t))]
            ga = {"t": np.array(g.t), "v": np.array(g.v)}
            fv = np.array(f.v)
            out["holds"] = rf.holds(ga["t"], ga["v"], np.array(f.t), fv)[-8:]
        return out

    # ------------------------------------------------------------ whole runs
    def load(self, frames_path, vdas_path):
        key = (frames_path, vdas_path) + tuple(os.path.getmtime(p) for p in (frames_path, vdas_path))
        if key not in self.cache:
            f = rf.Frames([frames_path])
            f.read()
            g = rf.Tunnel(vdas_path)
            g.read()
            self.cache[key] = (f.arrays(), g.arrays(), f.header)
        return self.cache[key]

    def evaluate(self, frames_path, vdas_path, fit=False, cal=None):
        """A run scored as sent and with the calibration (now in the file, or `cal`), and optionally the K that
        fits it best: shifts from the pixels at the calibration's MM_PER_PX (or the run's own scale), arm held,
        frames with the ball at the image edge left out of the fit."""
        f, g, header = self.load(frames_path, vdas_path)
        cal = cal or self.calibration()
        law = self.law(cal)
        d = rf.shifts(f, cal.get("MM_PER_PX"))
        edge = rf.edge_mask(f["x"], f["y"], f["r"])
        v_cal = rf.held(np.where(np.isfinite(d), tb.correct(law.speed(np.nan_to_num(d)), cal.get("CORR")), np.nan))
        t0, t1 = max(f["t"][0], g["t"][0]), min(f["t"][-1], g["t"][-1])
        inside = (g["t"] >= t0) & (g["t"] <= t1)
        tg, vg = g["t"][inside], g["v"][inside]
        out = {"frames_file": Path(frames_path).name, "vdas_file": Path(vdas_path).name,
               "duration_s": round(float(t1 - t0), 1),
               "edge_pct": round(100 * float(np.mean(edge[np.isfinite(f["x"])])) if np.isfinite(f["x"]).any() else 0, 1),
               "lost_pct": round(100 * float(np.mean(~np.isfinite(f["x"]))), 1),
               "ran_with": {k: header.get(k) for k in ("K", "ARM_MM", "mm_per_px", "MM_PER_PX_SET")},
               "sent": rf.score(tg, vg, f["t"], f["v"]),
               "with_calibration": rf.score(tg, vg, f["t"], v_cal),
               "calibration": {k: cal.get(k) for k in ("K", "ARM_MM", "MM_PER_PX", "BETA", "CORR")},
               "holds": rf.holds(tg, vg, f["t"], v_cal)}
        if fit:
            out["fit"] = self.fit(f, tg, vg, d, edge, cal, law)
        return out

    def fit(self, f, tg, vg, d, edge, cal, law):
        dd = np.where(edge, np.nan, d)
        ok = np.isfinite(dd)
        if ok.sum() < 100:
            return {"error": "too few frames with the ball in view"}
        j = rf.pair(tg, f["t"][ok], max_s=0.2)              # tunnel samples with a good frame near them
        keep = j >= 0
        try:
            r = afit.fit_pendulum(tg[keep], vg[keep], f["t"], dd, arm=float(cal["ARM_MM"]), fit_arm=False, law=law)
        except ValueError as e:
            return {"error": str(e)}
        k = r["model"].k
        scale = cal.get("MM_PER_PX")
        line = f"k={k:.3f}" + (f" mm_per_px={scale:g}" if scale else "") + (" corr=none" if cal.get("CORR") else "")
        # (a curve was fitted on top of the old K: with a new K it would bend the wrong speeds, so Use K drops it)
        return {"K": round(k, 3), "mse": round(r["mse"], 4), "bias": round(r["bias"], 3), "sigma": round(r["sigma"], 3),
                "lag_s": round(r["shift"], 2), "n": r["n"], "arm_mm": cal["ARM_MM"], "mm_per_px": scale,
                "set": line}

    def find_runs(self):
        """Every frames file in the runs folder with the VDAS file that overlaps it most, newest first."""
        vdas = []
        for p in self.runs_dir.glob("run_*_aligned.csv"):
            span = file_span(p)
            if span:
                vdas.append((p, span))
        out = []
        for p in sorted(self.runs_dir.glob("frames_*.csv"), reverse=True):
            span = file_span(p)
            if not span:
                continue
            best, overlap = None, 0.0
            for q, (a, b) in vdas:
                o = min(span[1], b) - max(span[0], a)
                if o > overlap:
                    best, overlap = q, o
            out.append({"id": p.stem.replace("frames_", ""), "frames": str(p), "vdas": str(best) if best else None,
                        "started": span[0], "duration_s": round(span[1] - span[0], 1)})
        return out

    def _background(self):
        """Keep the runs table and the live view fresh without slowing the page."""
        last_key = None
        while True:
            try:
                with self.lock:
                    self._watch()
                    self._update_live()
                cal = self.calibration()
                key = (json.dumps(cal, sort_keys=True), tuple(sorted(
                    (p.name, p.stat().st_mtime) for p in self.runs_dir.glob("*.csv")
                    if p.name.startswith(("frames_", "run_")) and not self._is_live(p))))
                if key != last_key:
                    rows = []
                    for r in self.find_runs():
                        if self._is_live(Path(r["frames"])):
                            continue
                        row = dict(r)
                        if r["vdas"] and "error" not in cal:
                            try:
                                row.update(self.evaluate(r["frames"], r["vdas"]))
                                row["fit"] = self.fits.get(r["id"])
                            except Exception as e:
                                row["error"] = f"{type(e).__name__}: {e}"
                        rows.append(row)
                    self.table, last_key = rows, key
                if "error" not in cal:
                    self._score_presets(cal)
            except Exception as e:                           # keep the page alive whatever a file holds
                self.message = f"background: {type(e).__name__}: {e}"
            time.sleep(0.5)

    def _is_live(self, path):
        return bool(self.run and self.state in ("starting", "recording", "stopping")
                    and str(path) in (self.run.get("frames"), self.run.get("vdas")))

    def curve_points(self, row, cal):
        """A run's camera speeds with the calibration's K and law but no curve, paired with the tunnel as the
        logger pairs them, true speed 2-10 m/s."""
        f, g, _ = self.load(row["frames"], row["vdas"])
        d = rf.shifts(f, cal.get("MM_PER_PX"))
        cam = rf.held(np.where(np.isfinite(d), self.law(cal).speed(np.nan_to_num(d)), np.nan))
        idx = rf.pair(g["t"], f["t"])
        ok = (idx >= 0) & (g["v"] >= 2) & (g["v"] <= 10)
        c, v = cam[idx[ok]], g["v"][ok]
        keep = np.isfinite(c)
        return c[keep], v[keep]

    @staticmethod
    def solve_curve(c, v):
        x = np.clip(c, tb.CORR_LO, tb.CORR_HI) - tb.CORR_MID
        w = np.linalg.lstsq(np.c_[c, c * x, c * x * x], v, rcond=None)[0]
        return [round(float(w[0]), 4), round(float(w[1]), 5), round(float(w[2]), 5)]

    def fit_curve(self, ids):
        """Fit the speed curve on the ticked runs, with K and the law as they are. Each run is also scored with a
        curve fitted on the OTHER ticked runs: that is what the curve will do on a run it has not seen (the demo).
        A curve that only helps the runs it was fitted on learned their friction, not the sensor."""
        cal = self.calibration()
        if "error" in cal:
            raise ValueError(cal["error"])
        rows = [r for r in self.table if r["id"] in set(ids) and r.get("vdas")]
        if not rows:
            raise ValueError("tick at least one run with a VDAS file")
        pts = {r["id"]: self.curve_points(r, cal) for r in rows}
        c = np.concatenate([p[0] for p in pts.values()])
        v = np.concatenate([p[1] for p in pts.values()])
        if len(c) < 100:
            raise ValueError("too few tunnel points at 2-10 m/s in those runs")
        corr = self.solve_curve(c, v)
        mse = lambda cc, vv, k=None: round(float(np.mean((tb.correct(cc, k) - vv) ** 2)), 4)
        per = []
        for rid, (cc, vv) in pts.items():
            others = [p for q, p in pts.items() if q != rid]
            row = {"id": rid, "n": int(len(cc)), "none": mse(cc, vv), "fitted_on_all": mse(cc, vv, corr),
                   "none_8_10": mse(cc[vv >= 7.5], vv[vv >= 7.5]) if (vv >= 7.5).any() else None}
            if others and sum(len(p[0]) for p in others) >= 100:
                k = self.solve_curve(np.concatenate([p[0] for p in others]), np.concatenate([p[1] for p in others]))
                row["unseen"] = mse(cc, vv, k)
                row["unseen_8_10"] = mse(cc[vv >= 7.5], vv[vv >= 7.5], k) if (vv >= 7.5).any() else None
            per.append(row)
        unseen = [r for r in per if "unseen" in r]
        verdict = ("tick two or more runs to see what it does on a run it was not fitted on" if not unseen else
                   "helps on unseen runs" if sum(r["unseen"] for r in unseen) < sum(r["none"] for r in unseen) else
                   "does NOT help on unseen runs: keep it off")
        self.curve = {"corr": corr, "runs": per, "verdict": verdict, "K": cal.get("K"),
                      "set": "corr=" + ",".join(f"{x:g}" for x in corr)}
        return self.curve

    def fit_run(self, rid):
        row = next((r for r in self.table if r["id"] == rid), None)
        if not row or not row.get("vdas"):
            raise ValueError(f"run {rid}: no VDAS file overlaps it, nothing to fit against")
        res = self.evaluate(row["frames"], row["vdas"], fit=True)
        self.fits[rid] = res["fit"]
        row["fit"] = res["fit"]
        return res["fit"]

    # ------------------------------------------------------------ status and report
    def status(self):
        with self.lock:
            cal = self.calibration()
            run = self.run if self.state in ("starting", "recording", "stopping", "failed") else None
            elapsed = time.time() - (run.get("recording_from") or run["started"]) if run else None
            return {
                "time": time.strftime("%H:%M:%S"), "fake": self.fake, "state": self.state, "mode": self.mode,
                "message": self.message, "ready": self.ready(), "checks": self.preflight(),
                "calibration": cal, "calibration_file": str(self.cal_path), "git": self.git_status(),
                "run": None if not run else {k: run.get(k) for k in ("id", "mode", "frames", "vdas", "vdas_zero",
                                                                      "rest", "ball_px", "setup_check")},
                "elapsed": elapsed, "runs_dir": str(self.runs_dir), "curve": getattr(self, "curve", None),
                "zero": self.zero_state() if run else None,
                "page_mode": self.page_mode, "live_video": Path(f"{PREVIEW}.on").exists(),
                "lock_shot": _mtime(str(PREVIEW)[:-4] + "_lock.jpg"), "preview_at": _mtime(PREVIEW),
                "serial": self.serial_state(), "tag": self.tag_state(), "picked": self.picked() if run else None,
                "versions": self.versions(), "presets": self.presets(),
                "tracker_tail": self.tracker.tail(6) if self.tracker else [],
                "vdas_tail": self.vdas.tail(3) if self.vdas else [],
                "live": self.live_status() if run else None,
                "last": None if not self.last_result else {
                    k: self.last_result.get(k) for k in ("id", "mode", "result", "manifest", "frames", "vdas",
                                                         "video", "student", "report", "logs", "tracker_tail",
                                                         "locked")},
                "runs": self.table[:12],
            }

    def report(self):
        """Everything on the page, as plain text: for reading from a screenshot or the clipboard."""
        s = self.status()
        cal = s["calibration"]
        L = [f"SESSION {time.strftime('%Y-%m-%d %H:%M:%S')}  state {s['state'].upper()}"
             + (f" ({s['mode']})" if s["mode"] else "") + ("  FAKE" if s["fake"] else ""),
             "READY" if s["ready"] else "NOT READY"]
        for c in s["checks"]:
            L.append(f"  [{c['level']:4s}] {c['name']}: {c['text']}")
        L.append(f"CALIBRATION {Path(s['calibration_file']).name} (updated {cal.get('updated')}; {s['git']})")
        L.append("  " + "  ".join(f"{k} {cal.get(k)}" for k in ("K", "ARM_MM", "MM_PER_PX", "BETA", "CD_FROM_RE",
                                                                "CAL_REL", "LOWER", "UPPER", "EXPOSURE_US", "GAIN", "CORR")))
        L.append(f"  note: {cal.get('note', '')}")
        if s["run"]:
            r = s["run"]
            L.append(f"RUN {r['id']} {r['mode']}  {s['elapsed'] or 0:.0f} s  frames {name(r['frames'])}  "
                     f"vdas {name(r['vdas'])}  zero {r.get('vdas_zero')} Pa  rest {r.get('rest')}  "
                     f"ball {r.get('ball_px')} px")
            if r.get("setup_check"):
                L.append(f"  setup: {r['setup_check']}")
            lv = s["live"] or {}
            if lv:
                L.append(f"  live: tunnel {fmt(lv.get('tunnel'))}  camera {fmt(lv.get('camera'))} ± "
                         f"{fmt(lv.get('sigma'))}  fps {lv.get('fps')}  lost {lv.get('lost_pct')} %  "
                         f"edge {lv.get('edge_pct')} %")
                L.append(f"  score (as sent): run {fmt_score(lv.get('score'))} | last 30 s {fmt_score(lv.get('score_30s'))}")
                L.append(f"  tracker using: {lv.get('using', '')}")
                for h in lv.get("holds", []):
                    L.append(f"  hold {time.strftime('%H:%M:%S', time.localtime(h[0]))} tunnel {h[1]:.2f} "
                             f"camera {h[2]:.2f} ratio {h[3]:.3f}")
        if s["message"]:
            L.append(f"MESSAGE {s['message']}")
        last = s["last"]
        if last:
            res = last.get("result") or {}
            L.append(f"LAST RUN {last['id']} ({last['mode']}): {name(last.get('frames'))} {name(last.get('vdas'))} "
                     f"video {name(last.get('video'))}  manifest {name(last.get('manifest'))}  files "
                     f"{last.get('locked')}")
            if res.get("error"):
                L.append(f"  error: {res['error']}")
            elif res:
                L.append(f"  sent {fmt_score(res.get('sent'))} | with calibration {fmt_score(res.get('with_calibration'))}"
                         f" | edge {res.get('edge_pct')} %  lost {res.get('lost_pct')} %")
                fitr = res.get("fit") or {}
                if fitr.get("K"):
                    L.append(f"  FIT (arm {fitr['arm_mm']} held, scale {fitr['mm_per_px'] or 'as run'}, frames with the "
                             f"ball at the edge left out): K {fitr['K']}"
                             f"  MSE {fitr['mse']}  bias {fitr['bias']}  sigma {fitr['sigma']}  lag {fitr['lag_s']} s"
                             f"  ->  {fitr['set']}")
                for h in res.get("holds", [])[:14]:
                    L.append(f"  hold {time.strftime('%H:%M:%S', time.localtime(h[0]))} tunnel {h[1]:.2f} "
                             f"camera {h[2]:.2f} ratio {h[3]:.3f}")
            elif last.get("tracker_tail"):
                L.append("  tracker said: " + " | ".join(last["tracker_tail"][-3:]))
        L.append("RUNS (logger score, 2-10 m/s; 'now' = with the calibration in the file)")
        L.append("  id               dur   n    MSE sent  MSE now  bias now  edge%  fit K   fit MSE* vdas"
                 "   (*edge frames left out)")
        for r in s["runs"]:
            if r.get("error"):
                L.append(f"  {r['id']}  error {r['error']}")
                continue
            sent, now, fr = r.get("sent") or {}, r.get("with_calibration") or {}, r.get("fit") or {}
            L.append(f"  {r['id']}  {r['duration_s']:5.0f}  {now.get('n', 0):4d}  {fmt(sent.get('mse')):>8}  "
                     f"{fmt(now.get('mse')):>7}  {fmt(now.get('bias')):>8}  {fmt(r.get('edge_pct'), 1):>5}  "
                     f"{fmt(fr.get('K')):>6}  {fmt(fr.get('mse')):>7}  {name(r.get('vdas')) or '-'}")
        return "\n".join(L) + "\n"


def _same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) < 1e-9
    return (list(a) if isinstance(a, (list, tuple)) else a) == (list(b) if isinstance(b, (list, tuple)) else b)


def _setval(v):
    """A value in --set syntax."""
    if v is None:
        return "none"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return ",".join(f"{x:g}" for x in v)
    return f"{v:g}" if isinstance(v, float) else str(v)


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def rf_index(ts, t):
    import bisect
    return bisect.bisect_left(ts, t)


def summary(errors):
    if not errors:
        return {"n": 0, "mse": None, "bias": None, "sigma": None}
    e = np.array(errors)
    return {"n": int(e.size), "mse": float(np.mean(e * e)), "bias": float(e.mean()), "sigma": float(e.std())}


def fmt(x, nd=2):
    return "-" if x is None or (isinstance(x, float) and not math.isfinite(x)) else f"{x:.{nd}f}"


def fmt_score(s):
    return "-" if not s or not s.get("n") else f"MSE {s['mse']:.3f} bias {s['bias']:+.3f} sigma {s['sigma']:.3f} n {s['n']}"


def name(p):
    return Path(p).name if p else None


def file_span(path):
    """First and last timestamp of a growing or finished CSV, read from its ends."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096).decode(errors="ignore").splitlines()
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(size - 4096, 0))
            tail = f.read().decode(errors="ignore").splitlines()
    except OSError:
        return None
    first = next((float(x.split(",")[0]) for x in head if x[:1].isdigit()), None)
    last = next((float(x.split(",")[0]) for x in reversed(tail) if x[:1].isdigit() and "," in x), None)
    return (first, last) if first and last else None


def write_student(frames_path, student):
    """<run>_student.csv: each frame's sent speed at its time, as vdas_log.py --pair writes it."""
    with open(frames_path) as src, open(student, "x") as dst:
        dst.write("timestamp_epoch,value_mps\n")
        for line in src:
            c = line.split(",")
            if line[:1].isdigit() and len(c) > 5 and c[5]:
                dst.write(f"{c[0]},{c[5]}\n")


def to_clipboard(text):
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["pbcopy"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text, text=True, timeout=3, check=True)
                return cmd[0]
            except (OSError, subprocess.SubprocessError):
                continue
    return None


# ================================================================ the web page

class Handler(BaseHTTPRequestHandler):
    session = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, kind="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s = self.session
        if self.path in ("/", "/index.html"):
            self._send(200, (HERE / "session.html").read_text(), "text/html")
        elif self.path.startswith("/api/status"):
            self._send(200, json.dumps(s.status(), default=float))
        elif self.path.startswith(("/preview.jpg", "/preview_lock.jpg")):
            path = PREVIEW if self.path.startswith("/preview.jpg") else Path(str(PREVIEW)[:-4] + "_lock.jpg")
            try:
                self._send(200, path.read_bytes(), "image/jpeg")
            except OSError:
                self._send(404, "no picture yet", "text/plain")
        elif self.path.startswith("/report.txt"):
            self._send(200, s.report(), "text/plain")
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        s = self.session
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        action = self.path.rstrip("/").split("/")[-1]
        try:
            if action == "start":
                s.start(body.get("mode", "run"))
                out = {"ok": True}
            elif action == "stop":
                s.stop()
                out = {"ok": True}
            elif action == "setcal":
                out = {"ok": True, "calibration": s.set_calibration(body.get("text", ""))}
            elif action == "applyfit":
                s.locked()
                fitr = s.fits.get(body.get("id")) or s.fit_run(body.get("id"))
                if not fitr or not fitr.get("set"):
                    raise ValueError("no fit for that run")
                out = {"ok": True, "calibration": s.set_calibration(
                    f"{fitr['set']} note=\"fit of run {body.get('id')}: MSE {fitr['mse']}\"", why="fit")}
            elif action == "usepreset":
                out = {"ok": True, "calibration": s.use_preset(body.get("id"))}
            elif action == "savepreset":
                out = {"ok": True, "id": s.save_preset(body.get("name", ""), body.get("note", ""))}
            elif action == "fitcurve":
                out = {"ok": True, "curve": s.fit_curve(body.get("ids") or [])}
            elif action == "applycurve":
                s.locked()
                c = getattr(s, "curve", None)
                if not c:
                    raise ValueError("Fit curve first")
                if c["K"] != s.calibration().get("K"):
                    raise ValueError("K changed since the curve was fitted: Fit curve again")
                ids = ", ".join(r["id"] for r in c["runs"])
                out = {"ok": True, "calibration": s.set_calibration(
                    f"{c['set']} note=\"speed curve fitted on {ids}: {c['verdict']}\"", why="curve")}
            elif action == "pagemode":
                s.set_page_mode(body.get("mode"))
                out = {"ok": True}
            elif action == "tag":
                out = {"ok": True, "calibration": s.set_tag(bool(body.get("on")))}
            elif action == "livevideo":
                s.live_video(bool(body.get("on")))
                out = {"ok": True}
            elif action == "confirm":
                out = {"ok": True, "saved": s.confirm_pick()}
            elif action == "pick":
                s.pick(body.get("fx"), body.get("fy"))
                out = {"ok": True}
            elif action == "zero":
                s.zero()
                out = {"ok": True}
            elif action == "restore":
                out = {"ok": True, "calibration": s.restore(body.get("id"))}
            elif action == "undo":
                s.undo()
                out = {"ok": True}
            elif action == "fit":
                out = {"ok": True, "fit": s.fit_run(body.get("id"))}
            elif action == "check":
                s.preflight(force=True, camera=s.state == "idle")
                out = {"ok": True}
            elif action == "kill_others":
                s.kill_others()
                out = {"ok": True}
            elif action == "copy":
                tool = to_clipboard(s.report())
                out = {"ok": bool(tool), "tool": tool, "text": s.report()}
            else:
                raise ValueError(f"unknown action {action}")
            self._send(200, json.dumps(out, default=float))
        except ValueError as e:
            self._send(400, json.dumps({"ok": False, "error": str(e)}))
        except Exception as e:
            self._send(500, json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}))


def open_browser(url):
    for exe in ("chromium-browser", "chromium", "google-chrome"):
        if shutil.which(exe):
            subprocess.Popen([exe, f"--app={url}", "--new-window", "--password-store=basic",   # no keyring prompt
                              "--start-maximized"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return exe
    if shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "xdg-open"
    return None


# ================================================================ --fake: the 9 Dec run 2, replayed as if live

def fake_child(a):
    """Stand-ins for track_ball.py --record and vdas_log.py that print the same lines and write the same files,
    from a recorded run, starting 50 s into it, with times moved to now."""
    stop = {"now": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    speed = a.speed
    src = Path(a.fake_tracker or a.fake_vdas)
    lines = src.read_text().splitlines()
    rows = [x for x in lines if x[:1].isdigit()]
    t_src0 = float(rows[0].split(",")[0]) + 50.0
    if a.fake_vdas:                         # line both feeders up on the frames' start
        frames0 = float(next(x for x in (FAKE_SOURCE / FAKE_FRAMES).read_text().splitlines()
                             if x[:1].isdigit()).split(",")[0]) + 50.0
        t_src0 = frames0
    wall0 = a.wall_start
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(wall0))
    runs = Path(a.runs)
    if a.fake_tracker:
        print("Measuring the rest position: keep the fan off.")
        time.sleep(1.0 / speed)
        head = next(x for x in lines if x.startswith("# track_ball"))
        meta = rf.header_values(head)
        print(f"Rest position: ({meta['rest_x']}, {meta['rest_y']}) px. The ball is {meta['ball_px']} px across, "
              "421 mm from the camera; its edge is 21.3 px wide (smaller = sharper).")
        print("  Set-up matches the reference of 2026-12-09 16:20: same place, distance, focus and camera settings.")
        print(f"  1 px = {meta['mm_per_px']:.3f} mm (this run's ball width). Tracking.")
        print("  Zeroed: the ball stayed within 0.3 mm while the rest was measured.")
        out = runs / f"frames_{stamp}.csv"
        print(f"Recording every frame to {out}")
    else:
        out = runs / f"run_{stamp}_aligned.csv"
        print(f"/dev/hidraw0  rho 1.2041 kg/m3  -> {out}\nFAN OFF: zeroing 5 s ...")
        time.sleep(5.0 / speed)
        print("zero offset -5.43 Pa from 21 samples. Recording.")
    begin = wall0 + 6.0 / speed             # both feeders map source time t_src0 to this wall time
    with open(out, "w") as f:
        f.write(f"# FAKE replay of {src.name} by session.py --fake (rehearsal): not a real run\n")   # readers skip it
        f.write(lines[0] + "\n" if not lines[0].startswith("#") else "time_epoch,x_px,y_px,r_px,shift_mm,speed_mps,"
                                                                     "uncertainty_mps\n")
        if a.fake_tracker:
            f.write(next(x for x in lines if x.startswith("# track_ball")) + " FAKE=1\n")
        todo = [x for x in rows if float(x.split(",")[0]) >= t_src0]
        i, last_print = 0, time.time()
        while i < len(todo) and not stop["now"]:
            src_now = t_src0 + max(time.time() - begin, -1.0) * speed
            while i < len(todo) and float(todo[i].split(",")[0]) <= src_now:
                c = todo[i].split(",")
                c[0] = f"{begin + (float(c[0]) - t_src0) / speed:.6f}"
                f.write(",".join(c) + "\n")
                i += 1
            if time.time() - last_print >= 1:
                f.flush()
                last_print = time.time()
                c = todo[max(i - 1, 0)].split(",")
                if a.fake_tracker:
                    print(f"{float(c[5]):5.2f} ± {float(c[6]):4.2f} m/s  shift {float(c[4] or 0):5.1f} mm  size +0.0 %"
                          f"  sd 0.05 m/s | 120 frames/s, skipped 0, 1.00 ms each, ball in 100 %")
                else:
                    print(f"{time.strftime('%H:%M:%S')}  {float(c[1]):6.2f} m/s  dp {float(c[5]):+6.1f} Pa")
            time.sleep(0.05)
    print(f"Saved {out}" if a.fake_tracker else f"\nsaved {i} samples to {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--runs", default=tb.RECORD_DIR, help="where runs are saved (default %(default)s)")
    ap.add_argument("--calibration", default=tb.CALIBRATION_FILE)
    ap.add_argument("--no-browser", action="store_true", help="don't open the page")
    ap.add_argument("--demo", action="store_true", help="open in Final run demo (the calibration locked, Stream to the "
                    "logger); the page can switch back to Practice")
    ap.add_argument("--fake", action="store_true", help="replay the 9 Dec run 2 instead of the camera and VDAS "
                    "(runs saved in a scratch folder, calibration in a copy)")
    ap.add_argument("--fake-speed", type=float, default=1.0)
    ap.add_argument("--fake-tracker", help=argparse.SUPPRESS)
    ap.add_argument("--fake-vdas", help=argparse.SUPPRESS)
    ap.add_argument("--speed", type=float, default=1.0, help=argparse.SUPPRESS)
    ap.add_argument("--wall-start", type=float, default=0.0, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.fake_tracker or a.fake_vdas:
        return fake_child(a)
    if a.fake:
        scratch = Path(os.environ.get("TMPDIR", "/tmp")) / "session_fake"
        scratch.mkdir(exist_ok=True)
        if a.runs == tb.RECORD_DIR:
            a.runs = str(scratch / "runs")
        real = [Path(tb.RECORD_DIR).resolve(), (HERE.parent / "data").resolve()]
        if any(Path(a.runs).resolve() == r or r in Path(a.runs).resolve().parents for r in real):
            raise SystemExit(f"--fake never writes into {a.runs}: that is where real runs are kept")
            Path(a.runs).mkdir(exist_ok=True)
            for name_ in (FAKE_FRAMES, FAKE_RUN):          # 9 Dec run 2, as if recorded earlier
                if not (Path(a.runs) / name_).exists():
                    shutil.copy(FAKE_SOURCE / name_, a.runs)
        if a.calibration == tb.CALIBRATION_FILE:
            copy = scratch / "calibration.json"
            if not copy.exists():
                shutil.copy(tb.CALIBRATION_FILE, copy)
            a.calibration = str(copy)
    Handler.session = Session(a)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    except OSError:
        raise SystemExit(f"Port {a.port} is taken: the console is probably already running. Open "
                         f"http://localhost:{a.port}, or stop the old one: pkill -f session.py")

    def interrupt(*_):                                  # pkill or a closed terminal: stop the run cleanly too
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    url = f"http://localhost:{a.port}"
    print(f"Session console at {url}   (runs in {a.runs}, calibration {a.calibration})")
    if not a.no_browser:
        exe = open_browser(url)
        print(f"Opened it with {exe}." if exe else "Open it in a browser.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        s = Handler.session
        if s.state in ("starting", "recording", "failed"):
            print("Stopping the run in progress ...")
            s.stop()
            while s.state == "stopping":
                time.sleep(0.2)


if __name__ == "__main__":
    main()
