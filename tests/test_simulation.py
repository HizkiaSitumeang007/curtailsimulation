import math

import numpy as np

from simulation.dispatch_engine import run_simulation
from simulation.load_engine import calculate_load_power
from simulation.models import BatteryConfig, GridConfig, LoadConfig, PVConfig, SimulationConfig


def make_config(**overrides):
    config = SimulationConfig(
        timestep_minutes=60,
        load=LoadConfig(connection="Single Phase", voltage_v=230, current_a=0, power_factor=1.0),
        pv=PVConfig(
            capacity_kwp=100,
            input_mode="PVOUT specific yield",
            gsa_value=5,
            performance_ratio=0.8,
            inverter_ac_kw=1000,
            sunrise_hour=6,
            sunset_hour=18,
        ),
        battery=BatteryConfig(
            enabled=False,
            capacity_kwh=100,
            initial_soc_pct=50,
            min_soc_pct=10,
            max_soc_pct=100,
            max_charge_kw=50,
            max_discharge_kw=50,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
        ),
        grid=GridConfig(import_enabled=True, export_enabled=False, export_limit_kw=0),
    )
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


def test_single_phase_50a_load_calculation():
    active, apparent, current = calculate_load_power(
        LoadConfig(connection="Single Phase", voltage_v=230, current_a=50, power_factor=0.95)
    )
    assert math.isclose(active, 10.925, rel_tol=1e-9)
    assert math.isclose(apparent, 11.5, rel_tol=1e-9)
    assert current == 50


def test_three_phase_50a_load_calculation():
    active, apparent, current = calculate_load_power(
        LoadConfig(connection="Three Phase", voltage_v=400, current_a=50, power_factor=0.95)
    )
    expected = math.sqrt(3) * 400 * 50 * 0.95 / 1000
    assert math.isclose(active, expected, rel_tol=1e-9)
    assert math.isclose(apparent, math.sqrt(3) * 400 * 50 / 1000, rel_tol=1e-9)
    assert current == 50


def test_constant_single_phase_load_for_24_hours():
    config = make_config(
        load=LoadConfig(connection="Single Phase", voltage_v=230, current_a=50, power_factor=1.0)
    )
    frame, summary = run_simulation(config)
    assert np.allclose(frame["load_kw"], 11.5)
    assert math.isclose(summary["load_kwh"], 276.0, rel_tol=1e-9)
    assert math.isclose(summary["monthly_kwh"], 8280.0, rel_tol=1e-9)


def test_pv_and_load_power_balances_close():
    config = make_config(
        load=LoadConfig(connection="Three Phase", voltage_v=400, current_a=50, power_factor=0.95),
        battery=BatteryConfig(enabled=True, capacity_kwh=200, initial_soc_pct=50,
                              min_soc_pct=10, max_soc_pct=100, max_charge_kw=50,
                              max_discharge_kw=50, charge_efficiency=0.95,
                              discharge_efficiency=0.95),
        grid=GridConfig(import_enabled=True, export_enabled=False, export_limit_kw=0),
    )
    frame, summary = run_simulation(config)
    assert summary["max_pv_balance_error_kw"] < 1e-7
    assert summary["max_load_balance_error_kw"] < 1e-7
    assert summary["max_battery_balance_error_kwh"] < 1e-7
    assert not ((frame["grid_import_kw"] > 1e-9) & (frame["grid_export_kw"] > 1e-9)).any()
    assert (frame["curtailment_kw"] >= 0).all()
    assert (frame["battery_soc_pct"] >= 10 - 1e-9).all()
    assert (frame["battery_soc_pct"] <= 100 + 1e-9).all()


def test_battery_full_zero_export_causes_curtailment():
    battery = BatteryConfig(enabled=True, capacity_kwh=10, initial_soc_pct=100,
                            min_soc_pct=0, max_soc_pct=100, max_charge_kw=10,
                            max_discharge_kw=10, charge_efficiency=0.95,
                            discharge_efficiency=0.95)
    config = make_config(battery=battery, grid=GridConfig(import_enabled=True, export_enabled=False))
    _, summary = run_simulation(config)
    assert summary["curtailed_kwh"] > 0
    assert summary["grid_export_kwh"] == 0
    assert summary["curtailment_battery_full_kwh"] > 0


def test_grid_export_avoids_curtailment_when_capacity_is_sufficient():
    battery = BatteryConfig(enabled=False, capacity_kwh=10, initial_soc_pct=50,
                            min_soc_pct=0, max_soc_pct=100, max_charge_kw=10,
                            max_discharge_kw=10, charge_efficiency=0.95,
                            discharge_efficiency=0.95)
    config = make_config(battery=battery, grid=GridConfig(import_enabled=True, export_enabled=True, export_limit_kw=1000))
    _, summary = run_simulation(config)
    assert summary["grid_export_kwh"] > 0
    assert summary["curtailed_kwh"] < 1e-8


def test_battery_charge_power_limit_is_enforced():
    battery = BatteryConfig(enabled=True, capacity_kwh=1000, initial_soc_pct=0,
                            min_soc_pct=0, max_soc_pct=100, max_charge_kw=5,
                            max_discharge_kw=5, charge_efficiency=0.95,
                            discharge_efficiency=0.95)
    config = make_config(battery=battery)
    frame, summary = run_simulation(config)
    assert frame["battery_charge_kw"].max() <= 5 + 1e-9
    assert summary["curtailment_battery_power_limit_kwh"] > 0


def test_battery_never_discharges_below_minimum_soc():
    battery = BatteryConfig(enabled=True, capacity_kwh=10, initial_soc_pct=100,
                            min_soc_pct=50, max_soc_pct=100, max_charge_kw=10,
                            max_discharge_kw=50, charge_efficiency=0.95,
                            discharge_efficiency=0.95)
    load = LoadConfig(connection="Single Phase", voltage_v=230, current_a=100, power_factor=1.0)
    config = make_config(load=load, pv=PVConfig(capacity_kwp=0, input_mode="PVOUT specific yield",
                                                gsa_value=0, inverter_ac_kw=100))
    config.battery = battery
    config.grid = GridConfig(import_enabled=False, export_enabled=False)
    frame, summary = run_simulation(config)
    assert frame["battery_soc_pct"].min() >= 50 - 1e-9
    assert summary["unserved_load_kwh"] > 0


def test_grid_export_limit_is_enforced():
    config = make_config(
        battery=BatteryConfig(enabled=False, capacity_kwh=0, initial_soc_pct=0,
                              min_soc_pct=0, max_soc_pct=100, max_charge_kw=0,
                              max_discharge_kw=0),
        grid=GridConfig(import_enabled=True, export_enabled=True, export_limit_kw=5),
    )
    frame, summary = run_simulation(config)
    assert frame["grid_export_kw"].max() <= 5 + 1e-9
    assert summary["curtailed_kwh"] > 0
    assert summary["curtailment_export_limit_kwh"] > 0


def test_inverter_clipping_is_separate_from_curtailment():
    pv = PVConfig(capacity_kwp=100, input_mode="PVOUT specific yield",
                  gsa_value=5, inverter_ac_kw=10, sunrise_hour=6, sunset_hour=18)
    config = make_config(pv=pv, battery=BatteryConfig(enabled=False, capacity_kwh=0,
                                                       initial_soc_pct=0, min_soc_pct=0,
                                                       max_soc_pct=100, max_charge_kw=0,
                                                       max_discharge_kw=0),
                         grid=GridConfig(import_enabled=True, export_enabled=True, export_limit_kw=1000))
    _, summary = run_simulation(config)
    assert summary["inverter_clipping_kwh"] > 0
    assert summary["curtailed_kwh"] < 1e-8
