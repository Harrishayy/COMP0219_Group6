# COMP0219 airspeed sensors (Group 6)

Two airspeed sensors for the course's mini wind tunnel. Both estimate 2–10 m/s, stream one value per line at 200 Hz
over 115200 baud, and were scored by MSE against the tunnel's pitot with the Wind Tunnel Logger.

| | [`cw1/`](cw1/README.md): Coursework 1 | [`cw2/`](cw2/README.md): Coursework 2 |
| --- | --- | --- |
| Sensing | Contact: a drag body on a load cell | Contactless: a camera tracking a ping pong ball pendulum |
| Runs on | Nucleo-F411RE (C++, PlatformIO) | Raspberry Pi 5 + HQ camera (Python, OpenCV) |

Each coursework is self-contained: `cd cw1` or `cd cw2` first. The Wind Tunnel Logger is in
`cw1/tools/wind-tunnel-logger` (unmodified; `pnpm -C cw1 logger`).
