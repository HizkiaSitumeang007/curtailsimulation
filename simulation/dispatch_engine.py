from __future__ import annotations

import numpy as np
import pandas as pd

from .load_engine import build_load_profile
from .models import SimulationConfig
from .pv_engine import build_pv_profile


def run_simulation(config: SimulationConfig) -> tuple[pd.DataFrame, dict]:
    """Run a full-day AC-bus dispatch simulation at a fixed timestep."""
    config.validate()
    step_min = config.timestep_minutes
    dt_h = step_min / 60.0
    n = 1440 // step_min
    load_kw, load_meta = build_load_profile(config.load, step_min)
    pv_potential_kw, pv_available_kw, inverter_clipping_kw, pv_meta = build_pv_profile(config.pv, step_min)

    battery = config.battery
    grid = config.grid
    battery_enabled = bool(battery.enabled and battery.capacity_kwh > 0)
    energy_kwh = battery.capacity_kwh * battery.initial_soc_pct / 100.0 if battery_enabled else 0.0
    initial_energy_kwh = energy_kwh
    min_energy_kwh = battery.capacity_kwh * battery.min_soc_pct / 100.0 if battery_enabled else 0.0
    max_energy_kwh = battery.capacity_kwh * battery.max_soc_pct / 100.0 if battery_enabled else 0.0

    records = []
    for i in range(n):
        energy_before_kwh = energy_kwh
        pv_kw = float(pv_available_kw[i])
        demand_kw = float(load_kw[i])
        pv_to_load = min(pv_kw, demand_kw)
        surplus_kw = max(pv_kw - demand_kw, 0.0)
        deficit_kw = max(demand_kw - pv_kw, 0.0)

        charge_kw = charge_stored_kw = discharge_kw = 0.0
        grid_export_kw = grid_import_kw = curtailment_kw = unserved_kw = 0.0
        battery_full_curtailment_kw = battery_power_limited_curtailment_kw = 0.0
        export_prohibited_curtailment_kw = export_limit_curtailment_kw = 0.0
        charge_loss_kw = discharge_loss_kw = 0.0

        if surplus_kw > 1e-12:
            if battery_enabled:
                headroom_kwh = max(0.0, max_energy_kwh - energy_kwh)
                max_charge_by_capacity = headroom_kwh / (dt_h * battery.charge_efficiency) if dt_h > 0 else 0.0
                charge_kw = min(surplus_kw, battery.max_charge_kw, max_charge_by_capacity)
                charge_stored_kw = charge_kw * battery.charge_efficiency
                charge_loss_kw = charge_kw - charge_stored_kw
                energy_kwh += charge_stored_kw * dt_h
                energy_kwh = min(max_energy_kwh, max(min_energy_kwh, energy_kwh))

            remaining_surplus_kw = max(0.0, surplus_kw - charge_kw)
            can_export = grid.export_enabled
            export_limit = grid.export_limit_kw if can_export else 0.0
            grid_export_kw = min(remaining_surplus_kw, export_limit) if can_export else 0.0
            curtailment_kw = max(0.0, remaining_surplus_kw - grid_export_kw)

            # Assign one primary limiting condition per curtailed timestep.
            if curtailment_kw > 1e-12:
                battery_full_now = battery_enabled and energy_kwh >= max_energy_kwh - 1e-8
                charge_power_limited = (
                    battery_enabled and charge_kw >= battery.max_charge_kw - 1e-8
                    and battery.max_charge_kw > 0 and not battery_full_now
                )
                if battery_full_now:
                    battery_full_curtailment_kw = curtailment_kw
                elif charge_power_limited:
                    battery_power_limited_curtailment_kw = curtailment_kw
                elif not can_export:
                    export_prohibited_curtailment_kw = curtailment_kw
                else:
                    export_limit_curtailment_kw = curtailment_kw

        elif deficit_kw > 1e-12:
            remaining_deficit_kw = deficit_kw
            if battery_enabled:
                available_above_min_kwh = max(0.0, energy_kwh - min_energy_kwh)
                max_discharge_by_energy = available_above_min_kwh * battery.discharge_efficiency / dt_h
                discharge_kw = min(remaining_deficit_kw, battery.max_discharge_kw, max_discharge_by_energy)
                energy_removed_kw = discharge_kw / battery.discharge_efficiency
                discharge_loss_kw = energy_removed_kw - discharge_kw
                energy_kwh -= energy_removed_kw * dt_h
                energy_kwh = max(min_energy_kwh, min(max_energy_kwh, energy_kwh))
                remaining_deficit_kw -= discharge_kw

            if grid.import_enabled:
                grid_import_kw = remaining_deficit_kw if grid.import_limit_kw is None else min(remaining_deficit_kw, grid.import_limit_kw)
                remaining_deficit_kw -= grid_import_kw
            unserved_kw = max(0.0, remaining_deficit_kw)

        soc_pct = energy_kwh / battery.capacity_kwh * 100.0 if battery_enabled else 0.0
        pv_balance_kw = pv_kw - (pv_to_load + charge_kw + grid_export_kw + curtailment_kw)
        load_balance_kw = demand_kw - (pv_to_load + discharge_kw + grid_import_kw + unserved_kw)
        battery_balance_kwh = (energy_kwh - energy_before_kwh) - (charge_stored_kw - discharge_kw - discharge_loss_kw) * dt_h
        time_h = (i * step_min) / 60.0

        records.append({
            "time_h": time_h,
            "time": f"{int(time_h):02d}:{int(round((time_h % 1) * 60)):02d}",
            "load_kw": demand_kw,
            "pv_potential_kw": float(pv_potential_kw[i]),
            "pv_available_kw": pv_kw,
            "inverter_clipping_kw": float(inverter_clipping_kw[i]),
            "pv_to_load_kw": pv_to_load,
            "battery_charge_kw": charge_kw,
            "battery_charge_stored_kw": charge_stored_kw,
            "battery_charge_loss_kw": charge_loss_kw,
            "battery_discharge_kw": discharge_kw,
            "battery_discharge_loss_kw": discharge_loss_kw,
            "battery_soc_pct": soc_pct,
            "battery_energy_kwh": energy_kwh,
            "battery_loss_kw": charge_loss_kw + discharge_loss_kw,
            "grid_import_kw": grid_import_kw,
            "grid_export_kw": grid_export_kw,
            "curtailment_kw": curtailment_kw,
            "curtailment_battery_full_kw": battery_full_curtailment_kw,
            "curtailment_battery_power_limit_kw": battery_power_limited_curtailment_kw,
            "curtailment_export_prohibited_kw": export_prohibited_curtailment_kw,
            "curtailment_export_limit_kw": export_limit_curtailment_kw,
            "unserved_load_kw": unserved_kw,
            "pv_balance_error_kw": pv_balance_kw,
            "load_balance_error_kw": load_balance_kw,
            "battery_balance_error_kwh": battery_balance_kwh,
        })

    frame = pd.DataFrame.from_records(records)
    kwh = lambda column: float(frame[column].sum() * dt_h)
    pv_ac_kwh = kwh("pv_available_kw")
    pv_to_load_kwh = kwh("pv_to_load_kw")
    battery_charge_input_kwh = kwh("battery_charge_kw")
    battery_charge_stored_kwh = kwh("battery_charge_stored_kw")
    battery_discharge_kwh = kwh("battery_discharge_kw")
    grid_import_kwh = kwh("grid_import_kw")
    grid_export_kwh = kwh("grid_export_kw")
    curtailed_kwh = kwh("curtailment_kw")
    inverter_clipping_kwh = kwh("inverter_clipping_kw")
    unserved_kwh = kwh("unserved_load_kw")
    battery_losses_kwh = kwh("battery_loss_kw")
    load_kwh = kwh("load_kw")
    final_energy_kwh = float(frame["battery_energy_kwh"].iloc[-1])

    summary = {
        **load_meta,
        **pv_meta,
        "pv_ac_generation_kwh": pv_ac_kwh,
        "pv_to_load_kwh": pv_to_load_kwh,
        "battery_charge_input_kwh": battery_charge_input_kwh,
        "battery_charge_stored_kwh": battery_charge_stored_kwh,
        "battery_charge_losses_kwh": kwh("battery_charge_loss_kw"),
        "battery_discharge_to_load_kwh": battery_discharge_kwh,
        "battery_discharge_losses_kwh": kwh("battery_discharge_loss_kw"),
        "battery_losses_kwh": battery_losses_kwh,
        "initial_battery_energy_kwh": initial_energy_kwh,
        "final_battery_energy_kwh": final_energy_kwh,
        "grid_import_kwh": grid_import_kwh,
        "grid_export_kwh": grid_export_kwh,
        "curtailed_kwh": curtailed_kwh,
        "inverter_clipping_kwh": inverter_clipping_kwh,
        "unserved_load_kwh": unserved_kwh,
        "load_kwh": load_kwh,
        "curtailment_battery_full_kwh": kwh("curtailment_battery_full_kw"),
        "curtailment_battery_power_limit_kwh": kwh("curtailment_battery_power_limit_kw"),
        "curtailment_export_prohibited_kwh": kwh("curtailment_export_prohibited_kw"),
        "curtailment_export_limit_kwh": kwh("curtailment_export_limit_kw"),
        "curtailment_ratio_pct": curtailed_kwh / pv_ac_kwh * 100.0 if pv_ac_kwh > 0 else 0.0,
        "pv_self_consumption_ratio_pct": (pv_to_load_kwh + battery_charge_input_kwh) / pv_ac_kwh * 100.0 if pv_ac_kwh > 0 else 0.0,
        "energy_self_sufficiency_pct": (pv_to_load_kwh + battery_discharge_kwh) / load_kwh * 100.0 if load_kwh > 0 else 0.0,
        "max_pv_balance_error_kw": float(frame["pv_balance_error_kw"].abs().max()),
        "max_load_balance_error_kw": float(frame["load_balance_error_kw"].abs().max()),
        "max_battery_balance_error_kwh": float(frame["battery_balance_error_kwh"].abs().max()),
        "final_battery_soc_pct": float(frame["battery_soc_pct"].iloc[-1]),
        "initial_battery_soc_pct": float(battery.initial_soc_pct if battery_enabled else 0.0),
        "timestep_minutes": step_min,
    }
    return frame, summary
