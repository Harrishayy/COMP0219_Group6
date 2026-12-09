"""The calibration map: how far the ball has moved from rest (d, mm) to airspeed (m/s).

The instrument is a ping pong ball on a straw, hung from a hinge between two pillars. In steady air the wind's push
and the pendulum's weight balance about the hinge. The camera measures the chord d the ball's centre has moved from
where it hangs in still air, d = 2·arm·sin(θ/2), which needs no pivot position in the image and stays sensitive at
large angles (at 55° the chord still grows at 0.88 of the arc, where the horizontal shift alone grows at 0.57).

The plain law (the default) is v = k·√tan θ: a bare ball, whose drag ½ρ·Cd·A·v² balances its weight, with one
fixed Cd. A bare 2.7 g, 40 mm ball has k = √(2·m·g / (ρ·Cd·A)) ≈ 8.6 m/s.

The full law adds the straw and the ball's drag curve:

    v = k·√( tan θ / (Cd(v)/cd_ref + β·cos θ) )

- β is the drag of the straw and the hub (in the flow, below the hinge) relative to the ball's at cd_ref. Only the
  flow across the straw pushes on it, (v·cos θ)², so its share falls as the ball swings up: hence the cos θ.
- Cd(v) follows the smooth sphere's drag curve (`sphere_cd`): 0.39 at 2 m/s, 0.47 at 10 m/s for a 40 mm ball.
  It depends on v, so `speed` solves for it in a few passes.
- k = √(2·m·g·L_G / (ρ·cd_ref·A·arm)), with m·g·L_G the pendulum's whole weight moment about the hinge.

With β = 0 and cd_re off it is the plain law. k and arm are fitted from a tunnel run (`aircam fit`); β and the
drag curve are set from the rig's geometry. The map has `speed(d)`, its inverse `reading(v)` and `dreading_dv(v)`
(the Kalman filter uses the slope to put its process noise in m/s terms).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np

THETA_MAX = math.radians(80.0)      # past this the ball is near the downstream pillar: clamp, do not extrapolate
NU_AIR = 1.516e-5                   # air's kinematic viscosity at 20 °C, m²/s


def sphere_cd(v, ball_mm: float = 40.0):
    """A smooth sphere's drag coefficient at airspeed v (m/s): Clift and Gauvin's fit to the standard drag curve,
    good to Re 3·10⁵. The Reynolds number is held at 1 or more, so v = 0 gives a large finite Cd."""
    re = np.maximum(np.asarray(v, float) * ball_mm / 1000.0 / NU_AIR, 1.0)
    return 24.0 / re * (1.0 + 0.15 * re ** 0.687) + 0.42 / (1.0 + 42500.0 * re ** -1.16)


@dataclass
class Pendulum:
    k: float = 8.6                  # m/s at tan θ = 1 (plain law); the gain at cd_ref (full law)
    arm_mm: float = 150.0           # hinge to ball centre
    d0: float = 0.0                 # reading in still air (setup measures the rest position, so 0)
    beta: float = 0.0               # straw and hub drag relative to the ball's at cd_ref (0: a bare ball)
    cd_re: bool = False             # follow the sphere's drag curve, Cd(v), instead of a fixed Cd
    cd_ref: float = 0.47            # the ball's Cd that k and beta are quoted at
    ball_mm: float = 40.0           # the ball's diameter, for its Reynolds number
    type: str = field(default="pendulum", init=False)

    PASSES = 5                      # passes that solve for Cd(v): from 2 to 10 m/s they agree to 1e-4 m/s

    @property
    def plain(self) -> bool:
        return self.beta == 0.0 and not self.cd_re

    def theta(self, d):
        s = np.clip((np.asarray(d, float) - self.d0) / (2.0 * self.arm_mm), 0.0, math.sin(THETA_MAX / 2))
        return 2.0 * np.arcsin(s)

    def drag_ratio(self, v):
        """Cd(v)/cd_ref: 1 with a fixed Cd."""
        return sphere_cd(v, self.ball_mm) / self.cd_ref if self.cd_re else 1.0

    def speed(self, d):
        th = self.theta(d)
        tan, cos = np.tan(th), np.cos(th)
        v = self.k * np.sqrt(tan / (1.0 + self.beta * cos))
        for _ in range(self.PASSES if self.cd_re else 0):
            v = self.k * np.sqrt(tan / (self.drag_ratio(v) + self.beta * cos))
        return v

    def reading(self, v):
        v = np.maximum(np.asarray(v, float), 0.0)
        a = (v / self.k) ** 2 * self.drag_ratio(v)
        th = np.arctan(a + (v / self.k) ** 2 * self.beta)
        for _ in range(0 if self.beta == 0.0 else 10):     # tan θ = (v/k)²·(Cd/cd_ref + β·cos θ)
            th = np.arctan(a + (v / self.k) ** 2 * self.beta * np.cos(th))
        th = np.minimum(th, THETA_MAX)
        return self.d0 + 2.0 * self.arm_mm * np.sin(th / 2.0)

    def dreading_dv(self, v):
        if not self.plain:                                  # the full law: by central difference
            v = np.maximum(np.asarray(v, float), 1e-3)
            h = 1e-4 * np.maximum(v, 1.0)
            return (self.reading(v + h) - self.reading(v - h)) / (2.0 * h)
        s = np.maximum(np.asarray(v, float), 1e-6) / self.k
        th = np.arctan(s * s)
        return self.arm_mm * np.cos(th / 2.0) * (2.0 * s / self.k) / (1.0 + s ** 4)


def to_dict(m) -> dict:
    d = asdict(m)
    d["type"] = m.type
    return d


def from_dict(d: dict):
    d = dict(d)
    kind = d.pop("type", "pendulum")
    if kind == "pendulum":
        return Pendulum(**d)
    raise ValueError(f"unknown map type {kind!r}")
