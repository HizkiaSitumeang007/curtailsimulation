import math

import numpy as np
import pytest

from simulation.load_profiles import expand_hourly_load_profile, validate_hourly_load_profile


def test_hourly_profile_expands_stepwise_to_288_five_minute_values():
    hourly = list(range(24))
    expanded = expand_hourly_load_profile(hourly, 5)
    assert len(expanded) == 288
    assert np.all(expanded[:12] == 0)
    assert np.all(expanded[12:24] == 1)
    assert np.all(expanded[276:] == 23)


def test_hourly_profile_preserves_daily_energy_for_all_supported_timesteps():
    hourly = [float(hour) for hour in range(24)]
    expected = sum(hourly)
    for timestep in (5, 10, 15, 30, 60):
        expanded = expand_hourly_load_profile(hourly, timestep)
        daily_kwh = float(expanded.sum() * timestep / 60)
        assert math.isclose(daily_kwh, expected, rel_tol=1e-12)


def test_hourly_profile_requires_24_non_negative_finite_values():
    with pytest.raises(ValueError):
        validate_hourly_load_profile([1, 2])
    with pytest.raises(ValueError):
        validate_hourly_load_profile([0] * 23 + [-1])
    with pytest.raises(ValueError):
        validate_hourly_load_profile([0] * 23 + [float("nan")])


def test_invalid_timestep_is_rejected():
    with pytest.raises(ValueError):
        expand_hourly_load_profile([1] * 24, 7)
