from __future__ import annotations

import math
import numpy as np

from .models import LoadConfig
from .load_profiles import expand_hourly_load_profile
from .profiles import resample_hourly_profile


def calculate_load_power(load: LoadConfig) -> tuple[float, float, float]:
    """Return (active kW, apparent kVA, representative current A)."""
    pf = float(load.power_factor)
    if load.connection == "Single Phase":
        apparent = load.voltage_v * load.current_a / 1000.0
        active = apparent * pf
        return active, apparent, load.current_a
    if load.unbalanced:
        phase_voltage = load.voltage_v / math.sqrt(3.0)
        currents = load.phase_currents_a
        apparent = sum(phase_voltage * float(i) for i in currents) / 1000.0
        active = apparent * pf
        representative_current = sum(float(i) for i in currents) / 3.0
        return active, apparent, representative_current
    apparent = math.sqrt(3.0) * load.voltage_v * load.current_a / 1000.0
    return apparent * pf, apparent, load.current_a


def build_load_profile(load: LoadConfig, timestep_minutes: int) -> tuple[np.ndarray, dict]:
    rated_kw, rated_kva, representative_current = calculate_load_power(load)
    n = 1440 // timestep_minutes
    hours = (np.arange(n) + 0.5) * timestep_minutes / 60.0
    if load.operating_mode == "Constant 24h":
        profile = np.full(n, rated_kw)
    elif load.operating_mode == "Scheduled window":
        start, end = float(load.start_hour), float(load.end_hour)
        if start == end:
            active = np.zeros(n, dtype=bool)
        elif end > start:
            active = (hours >= start) & (hours < end)
        else:
            active = (hours >= start) | (hours < end)
        profile = np.where(active, rated_kw, 0.0)
    elif load.operating_mode == "Manual Hourly Profile":
        if load.manual_hourly_profile_kw is None:
            raise ValueError("Enter all 24 hourly load values to use Manual Hourly Profile mode.")
        profile = expand_hourly_load_profile(load.manual_hourly_profile_kw, timestep_minutes)
    elif load.operating_mode == "Custom CSV":
        if load.custom_profile_kw is None:
            raise ValueError("Upload a load CSV profile to use Custom CSV mode.")
        custom = np.asarray(load.custom_profile_kw, dtype=float)
        if custom.ndim == 2 and custom.shape[1] == 2:
            profile = resample_hourly_profile(custom[:, 1], timestep_minutes, custom[:, 0])
        else:
            profile = resample_hourly_profile(custom, timestep_minutes)
    else:
        raise ValueError(f"Unsupported load operating mode: {load.operating_mode}")
    if load.operating_mode == "Manual Hourly Profile":
        # The edited hourly profile is the load definition; its peak is the
        # meaningful rated-power reference for dashboard KPIs.
        rated_kw = float(np.max(profile)) if profile.size else 0.0
        rated_kva = rated_kw / float(load.power_factor)
        if load.connection == "Single Phase":
            representative_current = rated_kw * 1000.0 / (load.voltage_v * load.power_factor)
        else:
            representative_current = (
                rated_kw * 1000.0 / (math.sqrt(3.0) * load.voltage_v * load.power_factor)
            )

    return profile, {
        "rated_kw": rated_kw,
        "rated_kva": rated_kva,
        "representative_current_a": representative_current,
        "daily_kwh": float(profile.sum() * timestep_minutes / 60.0),
        "monthly_kwh": float(profile.sum() * timestep_minutes / 60.0 * 30.0),
    }
