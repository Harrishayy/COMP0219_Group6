# Lens calibration: the checklist to have open while taking the photos

This follows the course's Week 7 "Lens Calibration Tutorial" (Moodle, Week 7; the same text is the README of
`COMP0219_Tutorials/tutorials/week07_calibration`). Nothing here replaces its steps. It adds the numbers for our
camera, mode and distance, and the checks the tutorial asks for that we skipped on 3 Dec.

What uses the result: `pi/track_ball.py` (`FOCAL_PX`, `CAMERA`, `DISTORTION`) for the distance check at rest, and
`pi/tap_test.py`, which removes the lens's bending with `DISTORTION`. The report is also marked on the calibration
method, so keep the evidence (step 6).

## Why we are redoing it

The 3 Dec calibration (14 photos, fx 1974.4, fy 1982.3, k1 −0.424, RMS 0.83 px) is usable but does not meet the
tutorial on three points:

| Tutorial says | 3 Dec | Fix |
| --- | --- | --- |
| RMS below ~0.5 px is good, above 1 px is wrong. In between, look at each photo's error, delete the outliers, recalibrate | 0.83 px, outliers not removed | Step 5 |
| 15–20 photos covering the list: centre, 4 corners, 4 edges, 4 tilted, 2 tilted and turned | 14 photos, coverage not recorded | Steps 3–4, the photo list |
| Focus at the distance where the object will be, and stay in the sharp range | Board ~456 mm away. The 160 × 256 mm board filled ~83 % of the image width there, so it could not reach the image corners | Step 2: a smaller board at the ball's distance |

The settings were right and stay the same: the 120 fps mode (1332 × 990, 10-bit), the course model (k3 held at 0),
and the course scripts.

## 1. Before you start

- [ ] **Focus is locked** (README, "Keep the focus and the distance the same", step 3) and the pen lines on the
      focus and aperture rings still line up. Calibrate after the focus is final. If the ring turns later,
      calibrate again.
- [ ] **Camera fixed to the plate** in its final place. Keep the camera still and move the board.
- [ ] **Measure D, the working distance:** from the front of the lens to the ball's swing plane, in mm. (CAD note:
      the swing plane is 12 mm behind the end cheek's outer face.) D = ______ mm.
- [ ] Even light, no lamp reflected on the board.

## 2. The board: sized for D

At D the 1332 × 990 image covers about **0.675 D × 0.50 D** (from fx ≈ 1975 px). To reach the image corners, the
whole board, with its border, must be at most about half the image in each direction. With the course's 5 × 8
board held landscape, that gives a **square size of about D / 27**. A square is then about 73 px wide at any D,
which OpenCV finds easily.

| D (mm) | Image covers at D (mm) | Square size (mm) | Print the course PDF at |
| --- | --- | --- | --- |
| 250 | 169 × 125 | 9 | 27 % |
| 300 | 203 × 150 | 11 | 33 % |
| 350 | 236 × 175 | 13 | 38 % |
| 400 | 270 × 200 | 15 | 44 % |
| 450 | 304 × 225 | 17 | 50 % |

- [ ] Print `chessboard_5x8_34mm_A4.pdf` at the scale in the table ("Custom scale" in the print dialog, not "Fit
      to page"). The board keeps 5 × 8 squares, so `chessboard_size = (4, 7)` stays the same in all scripts.
- [ ] **Matt paper**, glued or taped along all four edges to something stiff and flat (foam board, a clipboard).
      A wavy sheet is the most likely cause of the 3 Dec errors, which were spread evenly over all photos.
- [ ] **Measure the square size:** the width of 5 squares with a ruler, divided by 5. Square size = ______ mm.
      (Our first print came out at 32 mm, not the PDF's 34 mm, so always measure.)

## 3. Set up the scripts on the Pi

The course repo is on the Pi at `~/COMP0219_Tutorials/tutorials/week07_calibration`. Pi Connect drops Shift, so
paste these lines (pbcopy, then "Paste to remote") rather than typing them.

```bash
cd ~/COMP0219_Tutorials/tutorials/week07_calibration
mv calibration_images calibration_images_20261203      # keep the 3 Dec photos; the scripts number on from old ones
grep -n "^CAPTURE_SIZE\|^SENSOR\|^CHESSBOARD_SIZE\|^chessboard_size\|^square_size" calibration_gui.py calibration_cap.py calibration.py
```

The grep must show, in `calibration_gui.py` (and `calibration_cap.py` if you use it):
`CAPTURE_SIZE = (1332, 990)` and `SENSOR = {"output_size": (1332, 990), "bit_depth": 10}`, and
`chessboard_size`/`CHESSBOARD_SIZE = (4, 7)` everywhere. Then set the square size you measured (example: 11.0):

```bash
sed -i 's/^square_size = .*/square_size = 11.0/' calibration.py
```

## 4. Take the photos: `python calibration_gui.py`

Run it on the Pi desktop (Pi Connect screen sharing). Keep **Motion check** on. Hold the board at about D: stay in
the range where the preview is sharp, and do not refocus. Check the terminal: it prints the sensor mode in use, which
must be the 1332 × 990 10-bit mode.

Tick each photo as you take it. Aim for all 9 cells of the **Board positions** panel green.

| # | Where the board is, and how it is held | Done |
| --- | --- | --- |
| 1 | Centre, facing the camera, near (larger) | [ ] |
| 2 | Centre, facing the camera, at D | [ ] |
| 3 | Centre, facing the camera, far (smaller) | [ ] |
| 4 | Top-left corner, facing the camera, outer squares almost touching the corner | [ ] |
| 5 | Top-right corner | [ ] |
| 6 | Bottom-left corner | [ ] |
| 7 | Bottom-right corner | [ ] |
| 8 | Left edge, facing the camera | [ ] |
| 9 | Right edge | [ ] |
| 10 | Top edge | [ ] |
| 11 | Bottom edge | [ ] |
| 12 | Centre, tilted 30–45°, top edge away from the camera | [ ] |
| 13 | Centre, tilted 30–45°, bottom edge away | [ ] |
| 14 | Centre, tilted 30–45°, left edge away | [ ] |
| 15 | Centre, tilted 30–45°, right edge away | [ ] |
| 16 | Tilted and turned 20–30° in the image, upper-left part of the image | [ ] |
| 17 | Tilted and turned 20–30° in the image, lower-right part of the image | [ ] |

Rules for every photo:
- The whole board, with some white border, is in the image.
- It is sharp: hold it still until the status says "ready".
- It is tilted no more than ~60°.
- The status says "hold still" or "No chessboard"? Then wait or move the board; do not force a save.

While you shoot, watch the running estimate from photo 4 on:
- fx should settle near 1975–1990, and fx and fy should agree within ~1 %. The window warns if they differ by more
  than 10 %: add tilted photos and corner photos.
- Tick **Undistorted view** at the end. The board's edges should look straight everywhere in the image.

Press `u` to undo a bad photo, `q` to quit.

## 5. Calibrate, then clean up the photos

```bash
python calibration.py --images calibration_images --nogui 2>&1 | tee ~/lens_calibration_log.txt
```

Then check, in this order (the tutorial's "Check your own calibration"):

- [ ] "The chessboard was found in N of M photos": N at least 15.
- [ ] Open `calibration_output/calibration_images/*_corners_detected.jpg`: every dot sits exactly where four
      squares meet.
- [ ] Per-photo errors: any photo with about twice the median error or more, or above 1 px, is an outlier. Move it
      out of `calibration_images/` (into `calibration_images_rejected/`, so it is kept for the report), run the
      command again, and note it in the table below.
- [ ] Still at least 12 photos, and the 17-photo list still covered. If a type is gone (a corner, a tilt), take
      that photo again.
- [ ] The undistorted image (`*_undistorted.jpg`): straight board edges look straight.

The numbers to accept:

| Check | Target | Course's own HQ-camera result |
| --- | --- | --- |
| RMS over all photos | ≤ 0.5 px good; up to ~0.65 px acceptable; > 1 px wrong | 0.636 px (after deleting 2 of 22) |
| fx, fy | within 1 % of each other | 1986.4, 1989.4 (0.15 %) |
| fx | within ~3 % of 1986. The 1332 × 990 mode is also 2 × 2 binned, so its pixels are the same size as at 2028 × 1520 | 1986.4 |
| cx, cy | within ~30 px of the image centre (666, 495) | 7 px and 25 px off centre |
| k1 | negative (barrel). Our 3 Dec value was −0.42; the course's −0.49 is at full field of view, so smaller here is expected | −0.491 |
| Deleting a photo | moves fx by under ~1 % | 0.5 % |

If the RMS stays between 0.65 and 1 px with no single outlier, the board is the usual cause: check that it is flat,
and that the photos are sharp at that distance.

## 6. Save the result and the evidence

On the laptop (the Pi's address is the one `./aircam tunnel` uses):

```bash
mkdir -p cw2/evidence/lens-calibration-YYYY-MM-DD
scp -r comp0219@PI:COMP0219_Tutorials/tutorials/week07_calibration/calibration_output/calibration_images \
       comp0219@PI:lens_calibration_log.txt cw2/evidence/lens-calibration-YYYY-MM-DD/
```

That folder holds `calibration_data.npz`, the corner pictures, the undistorted picture and the printed log: the
figures and table for the report.

Then put the numbers into `pi/track_ball.py`: `FOCAL_PX` (fx), `CAMERA` (fx, fy, cx, cy), `DISTORTION`
(k1, k2, p1, p2, 0), and update the comment above them (date, number of photos, RMS). Commit, pull on the Pi, and
save a new reference (S in `--show`), because the distance check uses `FOCAL_PX`.

## Results

| Date | D (mm) | Square (mm) | Photos used (found) | Removed (why) | RMS (px) | fx | fy | cx | cy | k1 | k2 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 3 Dec 2026 | ~456 (board) | 32 | 14 | none | 0.831 | 1974.4 | 1982.3 | 647 | 496 | −0.424 | −0.043 |
| | | | | | | | | | | | |
