#include "airspeed_models.h"

#include <cmath>

namespace airmath {

float speed_sqrt_density(float feature, float k, float x0, float rho) {
  if (!(rho > 0.0f)) return 0.0f;
  float arg = k * (feature - x0) / rho;
  return arg > 0.0f ? std::sqrt(arg) : 0.0f;
}

}  // namespace airmath
