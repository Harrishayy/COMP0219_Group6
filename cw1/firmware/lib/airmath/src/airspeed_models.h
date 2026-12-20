// Transducer model: maps the measured feature (drag force) to airspeed.
#pragma once

namespace airmath {

// Force/pressure transducers: v = sqrt(k * (x - x0) / rho), clamped at 0.
//   drag plate:  x = force [N],          k = 2 / (Cd * A)
//   pitot tap:   x = dynamic pressure,   k = 2
float speed_sqrt_density(float feature, float k, float x0, float rho);

}  // namespace airmath
