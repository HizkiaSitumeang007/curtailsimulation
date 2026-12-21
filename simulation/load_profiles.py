"""Utilities for validating and expanding editable hourly load profiles."""
from __future__ import annotations

import numpy as np


def validate_hourly_load_profile(values) -> list[float]:
    try:
        profile = np.asarray(values, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError("Hourly load profile must contain numeric kW values.") from exc
    if profile.ndim != 1 or profile.size != 24:
        raise ValueError("Manual hourly load profile must contain exactly 24 values.")
    if not np.isfinite(profile).all():
        raise ValueError("Hourly load values must be finite numbers.")
    if (profile < 0).any():
        raise ValueError("Hourly load values cannot be negative.")
    return [float(value) for value in profile]


def expand_hourly_load_profile(values, timestep_minutes: int) -> np.ndarray:
    """Repeat each hour's kW value over its timesteps; never interpolate between hours."""
    profile = validate_hourly_load_profile(values)
    if timestep_minutes <= 0 or 60 % timestep_minutes != 0:
        raise ValueError("Timestep must divide evenly into one hour.")
    repeats = 60 // timestep_minutes
    return np.repeat(np.asarray(profile, dtype=float), repeats)
