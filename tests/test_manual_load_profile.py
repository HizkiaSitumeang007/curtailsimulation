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



def test_load_engine_uses_manual_values_as_one_hour_steps():
    from simulation.load_engine import build_load_profile
    from simulation.models import LoadConfig

    values = [float(hour * 5) for hour in range(24)]
    profile, metadata = build_load_profile(
        LoadConfig(
            operating_mode="Manual Hourly Profile",
            manual_hourly_profile_kw=values,
        ),
        5,
    )
    assert len(profile) == 288
    assert np.all(profile[:12] == 0)
    assert np.all(profile[12:24] == 5)
    assert math.isclose(metadata["daily_kwh"], sum(values), rel_tol=1e-12)
    assert metadata["rated_kw"] == max(values)


def test_full_simulation_accepts_manual_hourly_profile():
    from simulation.dispatch_engine import run_simulation
    from simulation.models import BatteryConfig, GridConfig, LoadConfig, PVConfig, SimulationConfig

    values = [10.0] * 24
    config = SimulationConfig(
        timestep_minutes=15,
        load=LoadConfig(
            operating_mode="Manual Hourly Profile",
            manual_hourly_profile_kw=values,
        ),
        pv=PVConfig(capacity_kwp=0, gsa_value=0, inverter_ac_kw=0),
        battery=BatteryConfig(enabled=False, capacity_kwh=0, initial_soc_pct=0,
                              min_soc_pct=0, max_soc_pct=100, max_charge_kw=0,
                              max_discharge_kw=0),
        grid=GridConfig(import_enabled=True, export_enabled=False),
    )
    frame, summary = run_simulation(config)
    assert len(frame) == 96
    assert np.allclose(frame["load_kw"], 10.0)
    assert math.isclose(summary["load_kwh"], 240.0, rel_tol=1e-12)
