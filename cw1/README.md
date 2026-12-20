# Contact-based airspeed sensor (COMP0219 Coursework 1, Group 6)

A hollow hemisphere (Ø86 mm, open side to the wind) on a load cell sits in the mini wind tunnel. An STM32
Nucleo-F411RE turns the drag force into airspeed over 2–10 m/s on the board, corrected for air density, and streams
one float per line at 200 Hz over 115200 baud. The default calibration was fitted to the white tunnel's VDAS runs of
4 Nov 2026.

<img width="2365" height="1330" alt="Photo of the sensor" src="https://github.com/user-attachments/assets/3ad81d89-04d9-4268-8d14-4f4530ca2899" />

## Files

```
firmware/                 PlatformIO project (Arduino core for STM32)
  src/apps/airspeed.cpp   the sensor firmware; the other apps are bench tools (i2c_scan, env_monitor, loadcell_test)
  include/                pin map (board_config.h), calibration defaults (calibration.h), saved calibration profiles
  lib/airmath/            air density, the drag model and the filters, unit-tested natively
  lib/drivers/            load cell (M5Stack Weight I2C or NAU7802), MCP9808, SHT40, IKS4A1, TMP36, LM35
calibration/              Python toolkit (python -m calib) and the calibration dashboard it serves
  profiles/, runs/        saved calibrations and the dashboard recordings they were fitted to
scripts/                  the pnpm launcher, the wiring check, the report figures
tools/wind-tunnel-logger/ the course's Wind Tunnel Logger, unmodified
data/tunnel/              Wind Tunnel Logger runs of 29 Oct, 4 Nov and 5 Nov
docs/datasheets/          datasheets shown in the dashboard
```

## Running it

You need Python 3.10+, Node 18+ with pnpm, and PlatformIO (`pip install platformio`).

```bash
cd firmware && pio run -e airspeed -t upload && cd ..   # flash the sensor (same as airspeed_drag_plate)
pnpm dev            # dashboard on the board at http://localhost:8765 (creates .venv on first run)
pnpm dev:sim        # dashboard on the simulator
pnpm logger         # the Wind Tunnel Logger; runs are saved in data/tunnel/
pnpm flash <name>   # flash a saved calibration profile and read the board back to check it
```

Before each run, zero the load cell with the fan off: press the blue USER button (or send `TARE`). The board does
not zero itself at power-on.

## How it works

Each 5 ms tick the board reads the drag force F and computes `v = √(sqrt_k · (F − sqrt_x0) / ρ)`, with
`sqrt_k = 2/(Cd·A)`. The speed then goes through a median of 3 (spikes), a lead term (`lead_tau`) and a
2nd-order Butterworth low-pass (0.75 Hz by default) or an EMA. Air density ρ comes from one chosen thermometer
(MCP9808 by default), the LPS22DF barometer and the SHT40's humidity, read every 250 ms between ticks; missing
inputs fall back to 101325 Pa, dry air or 15 °C.

## Serial protocol

115200 baud, 8N1, over the ST-LINK virtual COM port. Lines starting with `#` are information, never data.

| Command | Reply |
| --- | --- |
| `MODE V` / `MODE D` | Speed only (default), or debug CSV `n,feature,rho,temp_c,pressure_pa,v` (`v` last, so the logger reads it in either mode) |
| `GET` | `#cal {json}`: every parameter, ρ and T |
| `SET <name> <value>` | Change a parameter in RAM (lost on reset), e.g. `SET lpf_hz 2` |
| `TARE` | Zero the load cell from the next 0.5 s |
| `ENV`, `STATS`, `HELP` | Environment readings, timing and dropped ticks, the command list |

## Tests

```bash
cd firmware && pio test -e native     # lib/airmath
pnpm test                             # calibration toolkit and the wiring check
```
