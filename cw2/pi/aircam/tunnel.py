"""aircam tunnel: one command on the laptop for a calibration session in the wind tunnel.

    ./aircam tunnel comp0219@<the Pi's address>     # the first time; the address is remembered
    ./aircam tunnel                                 # after that

  1. Starts `track_ball.py --record` on the Pi over ssh (fan off: it measures the rest position first) and shows
     its set-up check. If the tracker is already running there, it is left alone.
  2. Opens the Wind Tunnel Logger. Record the protocol, save the run (more than one if you like), close the window.
  3. Stops the tracker and fetches the frames file it saved into cw2/data/tunnel/.
  4. Fits K and ARM_MM from the runs just saved and that file (`aircam fit <runs> --frames <file>`), and writes
     every frame beside the true speed.

Without an address it still opens the logger and fits afterwards, from the lines the logger received.
`./aircam tunnel --fetch` only fetches the Pi's newest frames file.
"""
from __future__ import annotations

import argparse
import subprocess
import time
from pathlib import Path

CW2 = Path(__file__).resolve().parents[2]
CW1 = CW2.parent / "cw1"
RUNS = CW1 / "data" / "tunnel"              # where the Wind Tunnel Logger saves
FRAMES = CW2 / "data" / "tunnel"            # where the Pi's frames files are fetched to
REMEMBER = Path("~/.aircam-pi").expanduser()
# One connection is kept open for ten minutes, so a password is asked for once, not at every step.
SSH = ["-o", "ConnectTimeout=6", "-o", "ControlMaster=auto", "-o", "ControlPath=~/.ssh/aircam-%C",
       "-o", "ControlPersist=10m"]

# These run on the Pi, fed to `sh -s`. The repo there is ~/COMP0219_Group6 (the README's clone is ~/sensors).
START = """
for d in ~/COMP0219_Group6 ~/sensors; do [ -f $d/cw2/pi/track_ball.py ] && cd $d/cw2/pi && break; done
[ -f track_ball.py ] || { echo "NO-REPO"; exit 0; }
pgrep -f 'python3.*track_ball[.]py' >/dev/null && { echo "ALREADY-RUNNING"; exit 0; }
nohup python3 -u track_ball.py --record > ~/track_ball.log 2>&1 < /dev/null &
sleep 6
cat ~/track_ball.log
pgrep -f 'python3.*track_ball[.]py' >/dev/null || echo "STOPPED"
"""
# Not Ctrl+C's signal: a program started in the background by a script ignores that one. The frames file is written
# out every second, and the runs are saved by now, so nothing of them is lost.
STOP = "pkill -f 'python3.*track_ball[.]py --record' && echo 'tracker stopped'\n"
NEWEST = "ls -t ~/track_ball_runs/frames_*.csv 2>/dev/null | head -n 1\n"


def on_pi(pi: str, script: str) -> str:
    """Run a few shell lines on the Pi and return what they printed ('' if the Pi could not be reached)."""
    Path("~/.ssh").expanduser().mkdir(mode=0o700, exist_ok=True)
    r = subprocess.run(["ssh", *SSH, pi, "sh -s"], input=script, text=True, stdout=subprocess.PIPE)
    if r.returncode == 255:
        print(f"Cannot reach the Pi at {pi} (is it on this network? does `ssh {pi}` work?).")
    return r.stdout


def start(pi: str) -> bool:
    """Start the tracker on the Pi, recording. True if this started it (so this should stop it)."""
    out = on_pi(pi, START)
    if "ALREADY-RUNNING" in out:
        print("track_ball.py is already running on the Pi: left as it is. (Was it started with --record?)")
        return False
    if "NO-REPO" in out:
        print("No cw2/pi/track_ball.py on the Pi in ~/COMP0219_Group6 or ~/sensors.")
        return False
    print("".join(f"  Pi: {line}\n" for line in out.splitlines() if line != "STOPPED"), end="")
    if "unrecognized arguments" in out:
        print("The Pi's copy is older than --record: `git pull` there, then run this again.")
    elif "STOPPED" in out or not out:
        print("The tracker did not stay running on the Pi: see the lines above, or ~/track_ball.log there.")
    else:
        return True
    return False


def fetch(pi: str) -> Path | None:
    """Copy the Pi's newest frames file into cw2/data/tunnel/."""
    name = on_pi(pi, NEWEST).strip()
    if not name:
        print("No frames file on the Pi (~/track_ball_runs/): was the tracker started with --record?")
        return None
    FRAMES.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["scp", "-q", *SSH, f"{pi}:{name}", str(FRAMES)]).returncode:
        print(f"Could not copy {name} from the Pi.")
        return None
    print(f"Fetched {FRAMES / Path(name).name}")
    return FRAMES / Path(name).name


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aircam tunnel", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pi", nargs="?", help="the Pi as ssh takes it, e.g. comp0219@192.168.1.23 (remembered)")
    ap.add_argument("--fetch", action="store_true", help="only fetch the Pi's newest frames file")
    a = ap.parse_args(argv)
    if a.pi:
        REMEMBER.write_text(a.pi + "\n")
    pi = a.pi or (REMEMBER.read_text().strip() if REMEMBER.exists() else None)
    if a.fetch:
        if not pi:
            raise SystemExit("which Pi? ./aircam tunnel --fetch comp0219@<its address>")
        return 0 if fetch(pi) else 1

    started = False
    if pi:
        input("Fan off and the ball hanging still? Press Return to start the tracker on the Pi. ")
        started = start(pi)
    else:
        print("No Pi address given, so start the tracker there yourself: python3 track_ball.py --record\n"
              "(Give the address once and this is done for you: ./aircam tunnel comp0219@<its address>)")
    print("Opening the Wind Tunnel Logger: record the protocol, save the run, then close its window.")
    since = time.time()
    try:
        subprocess.run(["pnpm", "-C", str(CW1), "logger"])
    except FileNotFoundError:
        raise SystemExit("pnpm is not installed: the logger is started with `pnpm -C cw1 logger`")
    if started:
        print("  Pi: " + (on_pi(pi, STOP).strip() or "the tracker had already stopped"))
    frames = fetch(pi) if pi else None

    runs = sorted(str(p) for p in RUNS.glob("*_aligned.csv") if p.stat().st_mtime >= since)
    if not runs:
        print(f"No run was saved in {RUNS} this time, so there is nothing to fit.")
        return 1
    if frames:
        fit = ["fit", *runs, "--frames", str(frames)]
    else:
        import track_ball
        print(f"No frames file, so fitting from the logger's lines, taking the K {track_ball.K} and ARM_MM "
              f"{track_ball.ARM_MM} in this laptop's pi/track_ball.py as what the Pi ran with.")
        fit = ["fit", *runs, "--k", str(track_ball.K), "--arm", str(track_ball.ARM_MM), "--beta", str(track_ball.BETA)]
        fit += ["--cd-re"] if track_ball.CD_FROM_RE else []
    print("./aircam " + " ".join(fit))
    from .__main__ import main as aircam
    aircam(fit)
    return 0
