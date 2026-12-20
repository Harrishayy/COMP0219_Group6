// Calibration constants for the drag-plate firmware.
//
// Defaults live here. Fitted values go in calibration_generated.h (same macro names),
// which overrides these when present. Every CAL_<NAME> is also a live parameter:
// "SET <name> <value>" over serial changes it in RAM, "GET" prints them all.
//
// A build can instead boot with a saved calibration profile (profiles/<name>/calibration_profile.h,
// written by `python -m calib tunnel-fit`). Its env defines CAL_PROFILE and puts that folder on the
// include path, and the profile then replaces calibration_generated.h. See the
// airspeed_drag_plate_<profile> envs in platformio.ini. The file name is fixed, not a macro, so the
// build notices when a refit changes the profile.
#pragma once

#if defined(CAL_PROFILE)
#include "calibration_profile.h"
#elif __has_include("calibration_generated.h")
#include "calibration_generated.h"
#endif

// ---- Transducer -------------------------------------------------------------------------
// The drag plate on the load cell (feature = force [N]) is the only transducer. Generated headers and
// calibration profiles also define AIRSPEED_METHOD; any other value is a build error.
#define METHOD_DRAG_PLATE 3
#ifndef AIRSPEED_METHOD
#define AIRSPEED_METHOD METHOD_DRAG_PLATE
#endif
#if AIRSPEED_METHOD != METHOD_DRAG_PLATE
#error "AIRSPEED_METHOD must be METHOD_DRAG_PLATE"
#endif

// ---- Square-root model for the drag plate: v = sqrt(sqrt_k * (F - sqrt_x0) / rho) --------
// sqrt_k = 2 / (Cd * A) in the load cell's units. The default is the tunnel calibration of 4 Nov 2026 (white
// tunnel, VDAS ground truth, two runs 2-10 m/s; each run on its own gave the same 145): F is still in the
// placeholder units of CAL_LC_N_PER_COUNT 1e-5, so rescaling the cell needs sqrt_k * lc_n_per_count kept fixed.
// The zero is the fan-off TARE (sqrt_x0 0): TARE with the fan off before every run. Theory for our body, the
// hollow hemisphere open to the wind (86 mm outside, 80 mm inside; Cd 1.42 on 58.1 cm²,
// Cd*A = 82.5 cm²), is 242.5: the "uncalibrated" fallback (dashboard Calibration picker, or the
// airspeed_drag_plate_uncalibrated env). It must stay equal to the toolkit's default
// (calibration/calib/models.py, test_chain.py checks).
#ifndef CAL_SQRT_K
#define CAL_SQRT_K 145.1f
#endif
#ifndef CAL_SQRT_X0
#define CAL_SQRT_X0 0.0f
#endif

// ---- Load cell: force = (counts - lc_offset) * lc_n_per_count ----------------------------
#ifndef CAL_LC_OFFSET
#define CAL_LC_OFFSET 0.0f  // counts; "TARE" re-measures it at runtime
#endif
#ifndef CAL_LC_N_PER_COUNT
#define CAL_LC_N_PER_COUNT 1.0e-5f  // placeholder; measure with loadcell_test and a known mass
#endif

// ---- Output conditioning -----------------------------------------------------------------
#ifndef CAL_LEAD_TAU
#define CAL_LEAD_TAU 0.0f  // s; first-order lead to cancel the plate's lag, 0 = off
#endif
#ifndef CAL_FILTER_KIND
#define CAL_FILTER_KIND 0.0f  // output smoother: 0 = Butterworth on lpf_hz, 1 = EMA on ema_alpha
#endif
#ifndef CAL_LPF_HZ
#define CAL_LPF_HZ 0.75f  // 2nd-order Butterworth cutoff on the output; >= 100 disables it. 0.75 Hz (~0.3 s
                          // delay) kills the plate's 15.7 Hz ringing and stays under the VDAS's 0.4-0.5 s lag
#endif
#ifndef CAL_EMA_ALPHA
#define CAL_EMA_ALPHA 0.2f  // EMA: y = alpha*x + (1-alpha)*y_prev, 0 < alpha <= 1; 1 = pass-through
#endif

// ---- Air temperature: which thermometer feeds the density, and each one's offset --------
// The thermometers are calibrated one by one and never combined. temp_source numbers them:
// 0 MCP9808, 1 SHT40, 2 STTS22H, 3 LPS22DF (die), 4 TMP36, 5 LM35. Offsets are in C, added
// to the raw reading (reference minus raw, from the dashboard's calibrate step).
#ifndef CAL_TEMP_SOURCE
#define CAL_TEMP_SOURCE 0.0f
#endif
#ifndef CAL_MCP9808_OFFSET
#define CAL_MCP9808_OFFSET 0.0f
#endif
#ifndef CAL_SHT40_OFFSET
#define CAL_SHT40_OFFSET 0.0f
#endif
#ifndef CAL_STTS22H_OFFSET
#define CAL_STTS22H_OFFSET 0.0f
#endif
#ifndef CAL_LPS22DF_OFFSET
#define CAL_LPS22DF_OFFSET 0.0f
#endif
#ifndef CAL_TMP36_OFFSET
#define CAL_TMP36_OFFSET 0.0f
#endif
#ifndef CAL_LM35_OFFSET
#define CAL_LM35_OFFSET 0.0f
#endif
// Pa; the density uses this constant whenever the LPS22DF barometer is not reading. Set it from the lab
// barometer or a nearby weather station's station pressure (not the sea-level figure).
#ifndef CAL_PRESSURE_REF_PA
#define CAL_PRESSURE_REF_PA 101325.0f
#endif

#include "env_sensors.h"
// The air-temperature settings above as EnvSensors takes them.
inline EnvCalibration default_env_calibration() {
  EnvCalibration c;
  c.source = static_cast<uint8_t>(CAL_TEMP_SOURCE);
  const float offsets[kNumThermometers] = {CAL_MCP9808_OFFSET, CAL_SHT40_OFFSET, CAL_STTS22H_OFFSET,
                                           CAL_LPS22DF_OFFSET, CAL_TMP36_OFFSET,  CAL_LM35_OFFSET};
  for (uint8_t i = 0; i < kNumThermometers; ++i) c.offset_c[i] = offsets[i];
  c.pressure_pa = CAL_PRESSURE_REF_PA;
  return c;
}
