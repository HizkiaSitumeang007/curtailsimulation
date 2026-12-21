from __future__ import annotations

import numpy as np
import pandas as pd


def resample_hourly_profile(values, timestep_minutes: int, hours=None) -> np.ndarray:
    """Resample hourly/custom kW points to simulation interval midpoints."""
    vals = np.asarray(values, dtype=float)
    if vals.ndim != 1 or vals.size == 0 or not np.isfinite(vals).all():
        raise ValueError("Profile must contain finite numeric values.")
    if (vals < 0).any():
        raise ValueError("Profile power values cannot be negative.")
    n = 1440 // timestep_minutes
    target = (np.arange(n) + 0.5) * timestep_minutes / 60.0
    if hours is None:
        source = (np.arange(vals.size) + 0.5) * 24.0 / vals.size
    else:
        source = np.asarray(hours, dtype=float)
        if source.shape != vals.shape or not np.isfinite(source).all():
            raise ValueError("Profile time column must match the power values.")
        order = np.argsort(source)
        source, vals = source[order], vals[order]
    if np.any(source < 0) or np.any(source > 24):
        raise ValueError("Profile time values must be between 0 and 24 hours.")
    if source.size == 1:
        return np.full(n, float(vals[0]))
    return np.interp(target, source, vals, left=float(vals[0]), right=float(vals[-1]))


def profile_from_csv(uploaded_file, value_column: str) -> np.ndarray:
    """Read a profile CSV containing load_kw/pv_kw and optional hour/time column."""
    frame = pd.read_csv(uploaded_file)
    lowered = {str(col).strip().lower(): col for col in frame.columns}
    if value_column.lower() not in lowered:
        raise ValueError(f"CSV must contain a '{value_column}' column.")
    values = pd.to_numeric(frame[lowered[value_column.lower()]], errors="coerce").dropna().to_numpy(float)
    if values.size == 0:
        raise ValueError("No valid numeric power values were found in the CSV.")
    time_col = lowered.get("hour", lowered.get("hours", lowered.get("time")))
    hours = None
    if time_col is not None:
        raw = frame.loc[pd.to_numeric(frame[lowered[value_column.lower()]], errors="coerce").notna(), time_col]
        if pd.api.types.is_numeric_dtype(raw):
            hours = pd.to_numeric(raw, errors="coerce").to_numpy(float)
        else:
            parsed = pd.to_datetime(raw.astype(str), errors="coerce")
            if parsed.notna().all():
                hours = (parsed.dt.hour + parsed.dt.minute / 60.0).to_numpy(float)
            else:
                hours = pd.to_numeric(raw, errors="coerce").to_numpy(float)
        if len(hours) != len(values) or not np.isfinite(hours).all():
            raise ValueError("CSV time values must be numeric hours or readable times.")
    return np.column_stack((hours, values)) if hours is not None else values
