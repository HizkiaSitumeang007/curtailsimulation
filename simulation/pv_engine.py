from __future__ import annotations

import numpy as np

from .models import PVConfig
from .profiles import resample_hourly_profile


def build_pv_profile(pv: PVConfig, timestep_minutes: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    """Return potential AC-equivalent PV, inverter AC output, clipping and metadata.

    GSA PVOUT specific yield is treated as already performance-adjusted. Irradiation
    input is multiplied by PR once. The intraday curve is estimated unless a custom
    hourly CSV is supplied.
    """
    n = 1440 // timestep_minutes
    dt_h = timestep_minutes / 60.0
    hours = (np.arange(n) + 0.5) * dt_h
    if pv.input_mode == "PVOUT specific yield":
        daily_target = pv.capacity_kwp * pv.gsa_value * pv.cloud_factor
        pr_applied = False
    else:
        daily_target = pv.capacity_kwp * pv.gsa_value * pv.performance_ratio * pv.cloud_factor
        pr_applied = True

    if pv.custom_profile_kw is not None:
        custom = np.asarray(pv.custom_profile_kw, dtype=float)
        if custom.ndim == 2 and custom.shape[1] == 2:
            potential = resample_hourly_profile(custom[:, 1], timestep_minutes, custom[:, 0])
        else:
            potential = resample_hourly_profile(custom, timestep_minutes)
        daily_target = float(potential.sum() * dt_h)
        pr_applied = False
        profile_source = "Custom CSV (kW values used as entered)"
    else:
        daylight = np.zeros(n, dtype=float)
        daylight_mask = (hours >= pv.sunrise_hour) & (hours <= pv.sunset_hour)
        duration = pv.sunset_hour - pv.sunrise_hour
        x = (hours[daylight_mask] - pv.sunrise_hour) / duration
        daylight[daylight_mask] = np.sin(np.pi * np.clip(x, 0.0, 1.0)) ** 1.55
        energy_shape = float(daylight.sum() * dt_h)
        if energy_shape <= 0 or daily_target <= 0:
            potential = np.zeros(n, dtype=float)
        else:
            potential = daylight * (daily_target / energy_shape)
        profile_source = "Estimated bell-shaped daylight profile"

    actual = np.minimum(potential, max(0.0, pv.inverter_ac_kw))
    clipping = np.maximum(potential - actual, 0.0)
    metadata = {
        "daily_target_kwh": float(daily_target),
        "potential_kwh": float(potential.sum() * dt_h),
        "actual_ac_kwh": float(actual.sum() * dt_h),
        "inverter_clipping_kwh": float(clipping.sum() * dt_h),
        "peak_potential_kw": float(potential.max(initial=0.0)),
        "peak_ac_kw": float(actual.max(initial=0.0)),
        "pr_applied": pr_applied,
        "profile_source": profile_source,
    }
    return potential, actual, clipping, metadata
