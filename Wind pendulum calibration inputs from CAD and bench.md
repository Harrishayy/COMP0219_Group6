# Wind pendulum: calibration inputs from CAD and bench

Dec 9, 2026 · @Jeson Ramesh Selvakumar

## Summary

The CAD pendulum is shorter than the 150 mm straw assumed so far: the straw is 85 mm and the hinge-to-ball-centre arm is 114 mm. With that geometry the steady calibration law gives K' ≈ 9.1 m/s and β ≈ 0.42, the still-air natural frequency is about 1.5 Hz (not 1.29 Hz), and air alone damps it to only ζ ≈ 0.03–0.07.

- **Ball Cd is not constant over 2–10 m/s.** The standard sphere curve gives about 0.39 at 2 m/s (Re ≈ 5,300) rising to 0.47 at 10 m/s. A single Cd of 0.47 reads a true 2 m/s as about 1.9 m/s, a 6 % error at the low end.
- **The hub's straw socket matters.** It is about 6 % of the gravity moment and about a fifth of β. The horizontal scale test captures its weight; a sum of parts must include it.
- **Bearing friction sets a dead band.** An assumed 20 µN·m for the two 624ZZ bearings gives ±0.34°, which is about 5 % of the reading at 2 m/s, where the ball only deflects 3.4°.
- **Damping is far below the 0.3–0.5 target.** Reaching it needs added damping (an eddy-current or fluid damper on the rod), not just air.

## Geometry from CAD

The hinge is the rod axis, 145 mm above the base plate, and the ball centre hangs 114 mm below it. Distances along the pendulum are measured from the hinge.

| Item | Value | Note |
| --- | --- | --- |
| Hinge height above base plate | 145 mm | Centre of the frame's Ø13.1 hole |
| Rod and bearings | Ø4 mm rod, about 45 mm long, in two 624ZZ (4 × 13 × 5 mm) | Bearing centres 33.65 mm apart along the rod |
| Straw | ×5 × 85 mm, from 9 to 94 mm | 15 mm inside the socket (9–24 mm), 70 mm in the flow (24–94 mm) |
| Hub socket in the flow | 10 × 10 mm square section, 7–24 mm | Printed PLA, part of the hub |
| Ball | ×40 mm, centre at 114 mm | Assumes the straw tip is glued to the ball's surface. Straw pushed in to the centre gives 94 mm |
| Ball lowest point at rest | 11 mm above the base plate |  |
| Hub sleeve | ×14 × 26.65 mm, bore ×4.2, M3 grub screw | Symmetric about the axis: adds inertia, no gravity moment |
| Swing plane | 28.9 mm in front of the frame's outer face; 12 mm behind the end cheek's outer face | Straw and ball centre lie in it |
| Swing limit | about ±115° | The socket hits the bracket's top spine |

## Mass properties

The estimated gravity moment is m·g·L\_G ≈ 3.36 mN·m (342.8 g·mm), and the inertia about the hinge is about 3.70 × 10⁻⁵ kg·m². The ball carries 90 % of the moment and 95 % of the inertia; the equivalent pendulum length is 108 mm.

| Part | Mass | Arm to hinge | Share of gravity moment |
| --- | --- | --- | --- |
| Ball | 2.7 g (standard 40 mm ball) | 114 mm | 90 % |
| Hub socket, off-axis part | about 1.4 g (PLA, about 80 % fill) | about 15.5 mm | 6 % |
| Straw | about 0.18 g (estimate) | 51.5 mm | 3 % |
| Glue at the ball | about 0.05 g | 94 mm | 1 % |

How to measure them:

- **Gravity moment, directly.** Swing the pendulum to horizontal (it reaches about 115° before the socket meets the spine) and rest the ball's lowest point on a 0.01 g scale. The reading × 114 mm is the moment in g·mm, glue and socket included.
- **Bearing friction from the same test.** Take one reading lowering the ball onto the scale and one lifting it off. Bearing friction makes them differ: friction torque = (difference × g × L) / 2. The average is the friction-free moment.
- **Inertia.** From the still-air tap test: I = m·g·L\_G / (2π·f\_n)².
- **Part masses.** Weigh the ball, the straw cut to length and the hub separately before gluing, then weigh the glued assembly to get the glue.

## Aerodynamic terms

The teammate's corrected law holds for this rig, with the straw term widened to include the socket. K' ≈ 9.11 m/s and β ≈ 0.42 (range 0.37–0.45), against 8.6 m/s for a bare ball.

```latex
v = K' \sqrt{\frac{\tan\theta}{1 + \beta\cos\theta}}, \qquad K' = \sqrt{\frac{2\, m g L_G}{\rho\, C_d A L}}, \qquad \beta = \frac{C_c\, d \int r\,dr + C_s\, w \int r\,dr}{C_d A L}
```

The two integrals run over the parts in the flow: the straw from 24 to 94 mm, and the socket from 7 to 24 mm.

- **Straw:** C\_c ≈ 1.1 for a cylinder across the flow, d = 5 mm. Contributes 0.34 to β.
- **Socket:** C\_s ≈ 2.0 for a square section face-on, w = 10 mm. Contributes 0.08 to β.
- **Ball:** A = 1,257 mm², L = 114 mm, C\_d from the sphere drag curve (table in the next section). Across 2–10 m/s the Reynolds number is 5,300–26,700, and C\_d runs from about 0.39 to 0.47.
- **Sensitivity:** ±0.04 in β moves the reading by about ±1.5 %; ±5 % in C\_d moves it by ±2.5 %.

Because C\_d changes with speed, one fixed C\_d bends the curve. Either solve for v with C\_d(Re) iterated (two or three passes converge), or pin the gain at two tunnel speeds, one low and one high.

## Predicted response, 0–10 m/s

The ball deflects 3.4° at 2 m/s and 56° at 10 m/s. Its natural frequency rises from 1.52 to 2.16 Hz, because drag adds stiffness. Damping from the air stays under 0.08 throughout.

| Wind (m/s) | Re | Ball C\_d | Steady angle | f\_n (Hz) | ζ from air | Dead band | Speed error from dead band |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 0 | – | 0° | 1.52 | 0 | ±0.34° | – |
| 2 | 5,300 | 0.39 | 3.4° | 1.52 | 0.027 | ±0.34° | 4.8 % |
| 3 | 8,000 | 0.41 | 7.9° | 1.53 | 0.041 | ±0.34° | 2.1 % |
| 4 | 10,700 | 0.42 | 14.1° | 1.56 | 0.055 | ±0.32° | 1.2 % |
| 6 | 16,000 | 0.44 | 29.6° | 1.68 | 0.072 | ±0.28° | 0.6 % |
| 8 | 21,300 | 0.46 | 44.5° | 1.90 | 0.074 | ±0.22° | 0.4 % |
| 10 | 26,700 | 0.47 | 56.0° | 2.16 | 0.071 | ±0.17° | 0.4 % |

Model: the CAD geometry and mass estimates above, air density 1.204 kg/m³, C\_d from the Clift–Gauvin sphere correlation, straw C\_c 1.1, socket 2.0, and bearing friction 20 µN·m. The dead band is friction torque divided by the restoring stiffness at that angle; it shrinks as wind adds stiffness.

## Measurement plan

Everything except the ball's C\_d and the tunnel blockage can be measured on the bench. CAD gives a starting value for each, and the bench test replaces it.

| Parameter | From CAD or estimate | How to measure |
| --- | --- | --- |
| Arm L, hinge to ball centre | 114 mm | Ruler on the built part, then the arm from the tap-test circle fit, converted with the swing-plane scale |
| Hinge position in the image | Rod axis | Tap-test circle fit; cross-check against the rod end in the end cheek (camera notes below) |
| Ball mass and diameter | 2.7 g, 40 mm | 0.01 g scale, calipers |
| Straw mass, diameter, length | about 0.18 g, ×5 × 85 mm | Scale and calipers before gluing |
| Gravity moment m·g·L\_G | about 3.36 mN·m | Horizontal scale test, lowering and lifting (Mass properties) |
| Bearing friction torque | about 20 µN·m (assumed) | Half the difference of the two scale readings; a straight-line ring-down with a different rest point each time confirms stiction |
| Natural frequency f\_n and inertia | 1.52 Hz, 3.70 × 10⁻⁵ kg·m² | Still-air tap test to 15–20°; I = m·g·L\_G / (2π·f\_n)² |
| Damping ζ | 0.03–0.07 from air | Tap test still air (bearings only), then in the tunnel at 2–3 speeds |
| Air density ρ | 1.204 kg/m³ at 20 °C, 1013 hPa | Thermometer and barometer on the day; ρ = p / (287.05 × T) |
| Ball C\_d(Re) | 0.39–0.47 | Moving air only: steady holds at 2, 4 or 5, and 8 m/s pin the gain and its trend |
| Straw and socket drag, β | 0.42 (0.37–0.45) | Not separable on the bench; absorbed by the tunnel holds |
| Camera intrinsics | – | Already measured: fx 1974, k1 −0.42, k2 −0.04 |
| Tunnel blockage | about 6 % of a 300 × 300 mm section | Measure the test section; pitot at ball-centre height, beside the rig |

The teammate's two other bench tests suit this rig as they stand:

- **Tilt test.** Tilt the rig about an axis parallel to the camera's optical axis, so the swing stays in the image plane. The tracker should read the tilt angle exactly.
- **Known-force test.** Run the thread horizontally from the ball centre, 114 mm from the hinge. Then tan θ = F × 114 mm / (m·g·L\_G), which checks the gravity moment independently of the scale test.

If the scale test shows friction well above 20 µN·m, try the bearings with shields removed and the grease cleaned out before calibrating. Shielded, greased 624s can run several times higher.

## Camera and tunnel notes

The swing plane sits 12 mm behind the end cheek's outer face. Measure the working distance to that face and add 12 mm.

- **Rod end as a hinge check.** The rod end shows in the end cheek's ×10 hole, 14 mm nearer the camera than the swing plane. It appears shifted from the true hinge by (hinge's distance from the optical axis) × 14 / (D − 14). That is about 3 mm at D = 300 mm with the hinge 60 mm off-axis. The circle fit is the reference; the rod end is a sanity check, best with the hinge near the image centre.
- **Scale reference.** The frame and bracket are 29–41 mm off the swing plane, so their image scale differs by about 10 %. Use the ball's 40 mm diameter, which lies in the swing plane, or a target placed in that plane.
- **Blockage.** Frontal area facing the flow is about 5,500 mm²:
  - bracket 2,000 mm²
  - frame 1,500 mm²
  - ball 1,260 mm²
  - base plate edge 600 mm²
  - straw and socket 520 mm²

  In a 300 × 300 mm section that is about 6 %, enough to raise the local speed by a few per cent. Put the pitot at the ball centre's height (31 mm above the base plate at rest), level with the ball but off to one side, out of its wake.

## Caveats

The geometry was read from pendulum\_design in Fusion on 26–28 November 2026; later changes to that file are not reflected here.

- Straw, socket and glue masses are estimates.
- The 20 µN·m bearing friction is an assumption. The bench tests above replace these values.
- Ball C\_d comes from a smooth-sphere correlation in steady flow. The ball's seam and the tunnel's turbulence will shift it, which is why the tunnel holds are still needed.
- The predicted response uses the same physics as the pendulum camera simulator. Its socket drag and mass values differ slightly, so its steady angles sit 0.1–0.5° above this table.
