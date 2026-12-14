#!/usr/bin/env python3
"""Remake the guide's pictures in img/ (run from anywhere, on the laptop):

    python3 cw2/guide/make_screenshots.py

- The session console, from `session.py --fake` (a replay of 9 Dec run 2 in a scratch folder: no camera picture,
  and Final run demo can't stream), shot in headless Chromium.
- The Wind Tunnel Logger in its simulated mode (--demo), drawn off screen with cw1's .venv (PySide6), with its
  settings and logs in a scratch folder so nothing of yours changes.
- Two real camera frames from the 10 Dec tunnel video.

Needs: playwright (+ `playwright install chromium`) and Pillow for this python3, cw1/.venv with the logger's
requirements (`pnpm -C cw1 logger` once), cw2/.venv, ffmpeg.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

GUIDE = Path(__file__).resolve().parent
CW2 = GUIDE.parent
REPO = CW2.parent
IMG = GUIDE / "img"
PORT = 8239
VIDEO = CW2 / "data/tunnel/pi_20261210_usb/mp4/video_20261210_111428.mp4"

LOGGER_SHOT = r'''
import os, sys
sys.path.insert(0, sys.argv[1])
from wind_tunnel_logger import app as A
from PySide6 import QtWidgets, QtCore
import pyqtgraph as pg
out, scratch = sys.argv[2], sys.argv[3]
qa = QtWidgets.QApplication([])
pg.setConfigOptions(antialias=True)
settings = QtCore.QSettings(os.path.join(scratch, "settings.ini"), QtCore.QSettings.Format.IniFormat)
w = A.MainWindow(A.load_config(A.APPDATA / "config.yaml"), settings, A.Path(scratch) / "logs",
                 simulated=True, fake_student=True)
w.resize(1400, 860); w.show()
QtCore.QTimer.singleShot(3000, lambda: w.grab().save(f"{out}/logger-idle.png"))
QtCore.QTimer.singleShot(4000, w.btn_log.click)
QtCore.QTimer.singleShot(40000, lambda: (w.grab().save(f"{out}/logger-logging.png"), qa.exit(0)))
qa.exec()
os._exit(0)
'''


def save(src, dst, box=None, width=1400):
    im = Image.open(src).convert("RGB")
    if box:
        im = im.crop(box)
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    im.save(IMG / dst, quality=85, optimize=True)


def console(raw):
    env = dict(os.environ, TMPDIR=str(raw))         # --fake's scratch folder goes here, not in the real one
    p = subprocess.Popen([CW2 / ".venv/bin/python", "session.py", "--fake", "--no-browser", "--port", str(PORT)],
                         cwd=CW2 / "pi", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(4)
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pg = b.new_page(viewport={"width": 1680, "height": 920}, device_scale_factor=1.5)
            pg.goto(f"http://localhost:{PORT}")
            pg.wait_for_timeout(3000)
            pg.click("#m-practice"); pg.wait_for_timeout(2000)
            pg.click("#checks-sum"); pg.wait_for_timeout(1000)
            pg.screenshot(path=raw / "console-checks.png")
            pg.click("#checks-sum"); pg.wait_for_timeout(500)
            pg.click("#b-run"); pg.wait_for_timeout(50000)          # into the replay's high speeds
            pg.screenshot(path=raw / "console-recording.png")
            pg.click("#b-stop"); pg.wait_for_timeout(15000)
            pg.click("details.dd.practice-only > summary"); pg.wait_for_timeout(2000)
            pg.screenshot(path=raw / "console-runs.png")
            pg.click("details.dd.practice-only > summary"); pg.wait_for_timeout(500)
            pg.click("details.dd:first-of-type > summary"); pg.wait_for_timeout(1500)
            pg.screenshot(path=raw / "console-calibration.png")
            pg.click("details.dd:first-of-type > summary"); pg.wait_for_timeout(500)
            pg.click("#m-demo"); pg.wait_for_timeout(2000)
            pg.screenshot(path=raw / "console-final-demo.png")
            b.close()
    finally:
        p.terminate()


def main():
    IMG.mkdir(exist_ok=True)
    raw = Path(tempfile.mkdtemp(prefix="guide_shots_"))
    console(raw)
    (raw / "logger").mkdir()
    subprocess.run([REPO / "cw1/.venv/bin/python", "-c", LOGGER_SHOT, REPO / "cw1/tools/wind-tunnel-logger",
                    raw, raw / "logger"], env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), check=True)
    for t, name in ((3, "cam-rest"), (75, "cam-wind")):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", VIDEO, "-frames:v", "1",
                        raw / f"{name}.jpg"], check=True)
        save(raw / f"{name}.jpg", f"{name}.jpg")
    for n in ("console-final-demo", "console-recording", "console-checks", "logger-idle", "logger-logging"):
        save(raw / f"{n}.png", f"{n}.jpg")
    runs = Image.open(raw / "console-runs.png")
    save(raw / "console-runs.png", "console-runs.jpg", (1300, 0, runs.width, 330), 1000)     # the Runs dropdown
    save(raw / "console-calibration.png", "console-calibration.jpg", (1170, 60, 2270, 920), 1100)
    print(f"Pictures in {IMG} (raw shots in {raw})")


if __name__ == "__main__":
    sys.exit(main())
