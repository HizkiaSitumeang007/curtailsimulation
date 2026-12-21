from __future__ import annotations

import time
from dataclasses import replace

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from simulation.dispatch_engine import run_simulation
from simulation.models import BatteryConfig, GridConfig, LoadConfig, PVConfig, SimulationConfig
from simulation.profiles import profile_from_csv
from visualization.charts import (
    battery_soc_chart,
    daily_energy_chart,
    daily_sankey_chart,
    instant_sankey_chart,
    power_flow_chart,
    pv_utilization_chart,
    scenario_comparison_chart,
)


st.set_page_config(
    page_title="PV Curtailment Live Simulator",
    page_icon="☀️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap');
    html, body, [class*="css"] { font-family: 'DM Sans', sans-serif; }
    .stApp { background: radial-gradient(ellipse at 10% 0%, rgba(27,72,110,.28), transparent 34%), #08111f; }
    h1, h2, h3 { font-family: 'Space Grotesk', sans-serif !important; letter-spacing: -.03em; }
    .hero {
      padding: 1.25rem 1.5rem; border-radius: 20px; margin-bottom: 1rem;
      background: linear-gradient(120deg, rgba(16,38,62,.96), rgba(18,29,49,.88));
      border: 1px solid rgba(148,163,184,.2);
    }
    .hero-kicker { color:#8db6d7; font-size:.72rem; font-weight:700; letter-spacing:.16em; text-transform:uppercase; }
    .hero-title { color:#f8fafc; font-family:'Space Grotesk',sans-serif; font-size:2rem; font-weight:700; margin:.2rem 0; }
    .hero-sub { color:#b6c8da; font-size:.92rem; }
    [data-testid="stMetric"] {
      background: linear-gradient(145deg, rgba(20,38,59,.95), rgba(13,27,45,.95));
      border: 1px solid rgba(148,163,184,.18); padding: 14px 16px; border-radius: 16px;
    }
    [data-testid="stMetricLabel"] { color:#9fb4c9 !important; }
    [data-testid="stMetricValue"] { color:#f8fafc !important; font-family:'Space Grotesk',sans-serif; }
    div[data-testid="stExpander"] { border:1px solid rgba(148,163,184,.18); border-radius:12px; }
    .status-pill {
      padding:.7rem 1rem; border-radius:12px; background:rgba(30,41,59,.75);
      border:1px solid rgba(148,163,184,.24); color:#e2e8f0; font-weight:700;
    }
    .small-note { color:#9fb4c9; font-size:.82rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _read_upload(upload, expected_column: str):
    if upload is None:
        return None
    try:
        upload.seek(0)
        return profile_from_csv(upload, expected_column)
    except Exception as exc:
        st.sidebar.error(f"CSV error: {exc}")
        return None


def build_config():
    st.sidebar.markdown("## ⚙️ System configuration")
    with st.sidebar.expander("01 · Electrical load", expanded=True):
        connection = st.selectbox("Electrical connection", ["Three Phase", "Single Phase"])
        default_voltage = 400.0 if connection == "Three Phase" else 230.0
        voltage = st.number_input("Voltage (V)", min_value=1.0, max_value=100000.0, value=default_voltage, step=1.0)
        current = st.number_input("Line current (A)", min_value=0.0, max_value=100000.0, value=50.0, step=1.0)
        pf = st.number_input("Power factor", min_value=0.01, max_value=1.0, value=0.95, step=0.01, format="%.2f")
        unbalanced = False
        phase_currents = (current, current, current)
        if connection == "Three Phase":
            unbalanced = st.checkbox("Advanced: unbalanced L1/L2/L3 currents", value=False)
            if unbalanced:
                c1, c2, c3 = st.columns(3)
                with c1:
                    l1 = st.number_input("L1 (A)", 0.0, 100000.0, current, 1.0)
                with c2:
                    l2 = st.number_input("L2 (A)", 0.0, 100000.0, current, 1.0)
                with c3:
                    l3 = st.number_input("L3 (A)", 0.0, 100000.0, current, 1.0)
                phase_currents = (l1, l2, l3)
        operating_mode = st.selectbox(
            "Load profile",
            ["Constant 24h", "Scheduled window", "Custom CSV"],
            help="Scheduled mode runs at rated power between the selected start and end time.",
        )
        start_hour, end_hour = 0.0, 24.0
        load_csv = None
        custom_load = None
        if operating_mode == "Scheduled window":
            start_hour = st.number_input("Load start hour", 0.0, 23.75, 8.0, 0.25)
            end_hour = st.number_input("Load end hour", 0.25, 24.0, 17.0, 0.25)
        elif operating_mode == "Custom CSV":
            st.caption("CSV format: hour,load_kw (or time,load_kw). Values are power in kW.")
            load_csv = st.file_uploader("Upload load profile CSV", type=["csv"], key="load_csv")
            custom_load = _read_upload(load_csv, "load_kw")
    with st.sidebar.expander("02 · Solar PV", expanded=True):
        pv_capacity = st.number_input("Installed PV capacity (kWp)", 0.0, 1000000.0, 150.0, 5.0)
        pv_mode = st.selectbox("GSA input mode", ["Irradiation (GHI/GTI)", "PVOUT specific yield"])
        gsa_value = st.number_input(
            "GSA value (kWh/m²/day or kWh/kWp/day)", 0.0, 20.0,
            5.0 if pv_mode == "Irradiation (GHI/GTI)" else 4.0, 0.1,
        )
        pr = st.number_input("Performance Ratio (PR)", 0.01, 1.2, 0.80, 0.01, format="%.2f")
        inverter_kw = st.number_input("PV inverter AC capacity (kW)", 0.0, 1000000.0, 120.0, 5.0)
        sunrise = st.number_input("Sunrise (hour)", 0.0, 23.75, 6.0, 0.25)
        sunset = st.number_input("Sunset (hour)", 0.25, 24.0, 18.0, 0.25)
        cloud_factor = st.number_input("Cloud / irradiance factor", 0.0, 1.5, 1.0, 0.05, format="%.2f")
        pv_profile_mode = st.selectbox("Intraday PV profile", ["Estimated daylight curve", "Custom CSV"])
        pv_csv = None
        custom_pv = None
        if pv_profile_mode == "Custom CSV":
            st.caption("CSV format: hour,pv_kw (or time,pv_kw). Values are AC-equivalent PV power before inverter clipping.")
            pv_csv = st.file_uploader("Upload PV profile CSV", type=["csv"], key="pv_csv")
            custom_pv = _read_upload(pv_csv, "pv_kw")
    with st.sidebar.expander("03 · Battery energy storage", expanded=True):
        battery_enabled = st.checkbox("Enable battery", value=True)
        battery_capacity = st.number_input("Battery capacity (kWh)", 0.0, 1000000.0, 200.0, 10.0)
        initial_soc = st.number_input("Initial SOC (%)", 0.0, 100.0, 50.0, 1.0)
        min_soc = st.number_input("Minimum SOC (%)", 0.0, 100.0, 10.0, 1.0)
        max_soc = st.number_input("Maximum SOC (%)", 0.0, 100.0, 100.0, 1.0)
        max_charge = st.number_input("Maximum charging power (kW)", 0.0, 100000.0, 50.0, 5.0)
        max_discharge = st.number_input("Maximum discharging power (kW)", 0.0, 100000.0, 50.0, 5.0)
        charge_eff = st.number_input("Charging efficiency (%)", 1.0, 100.0, 95.0, 1.0) / 100.0
        discharge_eff = st.number_input("Discharging efficiency (%)", 1.0, 100.0, 95.0, 1.0) / 100.0
    with st.sidebar.expander("04 · Grid connection", expanded=True):
        grid_import = st.checkbox("Grid import enabled", value=True)
        grid_export = st.checkbox("Grid export enabled", value=False)
        export_limit = st.number_input("Maximum grid export (kW)", 0.0, 1000000.0, 0.0 if not grid_export else 100.0, 5.0)
        import_limited = st.checkbox("Limit grid import", value=False)
        import_limit = st.number_input("Maximum grid import (kW)", 0.0, 1000000.0, 1000.0, 10.0) if import_limited else None
        if not grid_export:
            st.caption("Zero-export mode: surplus that cannot be used or stored will be curtailed.")
    with st.sidebar.expander("05 · Simulation settings", expanded=True):
        timestep = st.selectbox("Timestep resolution", [5, 10, 15, 30, 60], index=0, format_func=lambda x: f"{x} minutes")
        speed = st.selectbox("Playback speed", [1, 2, 5, 10, 30], index=2, format_func=lambda x: f"{x}×")
    load = LoadConfig(
        connection=connection, voltage_v=voltage, current_a=current, power_factor=pf,
        unbalanced=unbalanced, phase_currents_a=phase_currents,
        operating_mode=operating_mode, start_hour=start_hour, end_hour=end_hour,
        custom_profile_kw=custom_load,
    )
    pv = PVConfig(
        capacity_kwp=pv_capacity,
        input_mode="PVOUT specific yield" if pv_mode == "PVOUT specific yield" else "Irradiation (GHI/GTI)",
        gsa_value=gsa_value, performance_ratio=pr, inverter_ac_kw=inverter_kw,
        sunrise_hour=sunrise, sunset_hour=sunset, cloud_factor=cloud_factor,
        custom_profile_kw=custom_pv,
    )
    battery = BatteryConfig(
        enabled=battery_enabled, capacity_kwh=battery_capacity,
        initial_soc_pct=initial_soc, min_soc_pct=min_soc, max_soc_pct=max_soc,
        max_charge_kw=max_charge, max_discharge_kw=max_discharge,
        charge_efficiency=charge_eff, discharge_efficiency=discharge_eff,
    )
    grid = GridConfig(
        import_enabled=grid_import, export_enabled=grid_export,
        export_limit_kw=export_limit, import_limit_kw=import_limit,
    )
    return SimulationConfig(timestep_minutes=timestep, load=load, pv=pv, battery=battery, grid=grid), speed


def _fmt(value, unit=""):
    return f"{value:,.2f}{(' ' + unit) if unit else ''}"


def _status(row):
    if row["unserved_load_kw"] > 1e-6:
        return "⚠️ UNMET LOAD — available PV, battery and grid cannot satisfy demand"
    if row["curtailment_kw"] > 1e-6:
        return "✂️ PV CURTAILMENT ACTIVE"
    if row["battery_charge_kw"] > 1e-6:
        return "🔋 BATTERY CHARGING"
    if row["battery_discharge_kw"] > 1e-6:
        return "🔋 BATTERY DISCHARGING"
    if row["grid_export_kw"] > 1e-6:
        return "↗️ GRID EXPORTING"
    if row["grid_import_kw"] > 1e-6:
        return "↘️ GRID IMPORTING"
    if row["pv_available_kw"] <= 1e-6 and row["load_kw"] <= 1e-6:
        return "🌙 STANDBY / NO LOAD"
    return "☀️ PV SUPPLYING LOAD"


def _scenario_table(config):
    scenarios = [
        ("A · PV only", replace(config, battery=replace(config.battery, enabled=False))),
        ("B · PV + BESS", config),
        ("C · BESS + zero export", replace(config, battery=replace(config.battery, enabled=True),
                                            grid=replace(config.grid, export_enabled=False, export_limit_kw=0.0))),
        ("D · BESS + grid export", replace(config, battery=replace(config.battery, enabled=True),
                                            grid=replace(config.grid, export_enabled=True,
                                                         export_limit_kw=(config.grid.export_limit_kw if config.grid.export_limit_kw > 0 else config.pv.inverter_ac_kw)))),
    ]
    rows = []
    for name, scenario in scenarios:
        _, s = run_simulation(scenario)
        rows.append({
            "Scenario": name,
            "PV generation (kWh)": s["pv_ac_generation_kwh"],
            "Load (kWh)": s["load_kwh"],
            "Grid import (kWh)": s["grid_import_kwh"],
            "Grid export (kWh)": s["grid_export_kwh"],
            "Curtailed (kWh)": s["curtailed_kwh"],
            "PV + BESS to load (kWh)": s["pv_to_load_kwh"] + s["battery_discharge_to_load_kwh"],
            "Curtailment (%)": s["curtailment_ratio_pct"],
        })
    return pd.DataFrame(rows)


def _sync_timeline_cursor():
    """Copy the slider value into the independent simulation cursor."""
    st.session_state.timeline_index = int(st.session_state.timeline_slider)


def main():
    st.markdown(
        """
        <div class="hero">
          <div class="hero-kicker">Energy system digital twin · 24-hour dispatch</div>
          <div class="hero-title">PV Curtailment Live Simulator</div>
          <div class="hero-sub">Model the interaction between electrical load, solar PV, battery storage and grid limits — timestep by timestep.</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    config, playback_speed = build_config()
    try:
        config.validate()
        frame, summary = run_simulation(config)
    except Exception as exc:
        st.error(f"Configuration or simulation error: {exc}")
        st.stop()

    st.sidebar.markdown("---")
    st.sidebar.caption("All plots and KPIs are calculated from the same dispatch result. The generated solar profile is an estimate unless a custom time-series CSV is used.")

    # Keep the simulation cursor separate from the Streamlit slider's widget key.
    # Widget-owned session state must only be changed before the widget is instantiated.
    if "timeline_index" not in st.session_state:
        st.session_state.timeline_index = 0
    if "playing" not in st.session_state:
        st.session_state.playing = False
    if "last_tick" not in st.session_state:
        st.session_state.last_tick = time.monotonic()

    last_index = len(frame) - 1
    if st.session_state.playing:
        now = time.monotonic()
        elapsed = max(0.0, now - st.session_state.last_tick)
        steps = int(elapsed * playback_speed)
        if steps > 0:
            st.session_state.timeline_index = min(
                last_index, st.session_state.timeline_index + steps
            )
            st.session_state.last_tick += steps / playback_speed
        if st.session_state.timeline_index >= last_index:
            st.session_state.playing = False
        else:
            st_autorefresh(interval=250, limit=None, key="pv_live_refresh")

    # Synchronize the widget value BEFORE creating the slider.
    st.session_state.timeline_slider = int(
        min(last_index, max(0, st.session_state.timeline_index))
    )

    st.markdown("### Live operating dashboard")
    st.slider(
        "24-hour simulation timeline",
        min_value=0,
        max_value=last_index,
        step=1,
        format="%d timestep",
        help="Move the timeline manually or use Play to animate the energy system.",
        key="timeline_slider",
        on_change=_sync_timeline_cursor,
    )
    current_index = int(st.session_state.timeline_slider)

    control_cols = st.columns([1, 1, 1, 5])
    with control_cols[0]:
        if st.button("▶ Play", use_container_width=True, disabled=st.session_state.playing):
            st.session_state.playing = True
            st.session_state.last_tick = time.monotonic()
            st.rerun()
    with control_cols[1]:
        if st.button("⏸ Pause", use_container_width=True, disabled=not st.session_state.playing):
            st.session_state.playing = False
            st.rerun()
    with control_cols[2]:
        if st.button("↺ Reset", use_container_width=True):
            st.session_state.playing = False
            st.session_state.timeline_index = 0
            st.session_state.last_tick = time.monotonic()
            st.rerun()
    with control_cols[3]:
        st.markdown(
            f'<div class="status-pill">SIMULATION TIME&nbsp;&nbsp; '
            f'{frame.iloc[current_index]["time"]} &nbsp; / &nbsp; 24:00</div>',
            unsafe_allow_html=True,
        )

    row = frame.iloc[current_index]
    st.info(_status(row))

    kpi = st.columns(4)
    kpi[0].metric("PV AC generation", _fmt(summary["pv_ac_generation_kwh"], "kWh"), f'Peak {_fmt(summary["peak_ac_kw"], "kW")}')
    kpi[1].metric("Load consumption", _fmt(summary["load_kwh"], "kWh"), f'Rated {_fmt(summary["rated_kw"], "kW")}')
    kpi[2].metric("Battery SOC now", _fmt(row["battery_soc_pct"], "%"), f'Final {_fmt(summary["final_battery_soc_pct"], "%")}')
    kpi[3].metric("Curtailed energy", _fmt(summary["curtailed_kwh"], "kWh"), f'{summary["curtailment_ratio_pct"]:.1f}% of PV AC')
    kpi2 = st.columns(4)
    kpi2[0].metric("Grid import", _fmt(summary["grid_import_kwh"], "kWh"))
    kpi2[1].metric("Grid export", _fmt(summary["grid_export_kwh"], "kWh"))
    kpi2[2].metric("PV self-consumption", _fmt(summary["pv_self_consumption_ratio_pct"], "%"))
    kpi2[3].metric("Energy self-sufficiency", _fmt(summary["energy_self_sufficiency_pct"], "%"))

    top_left, top_right = st.columns([1.65, 1])
    with top_left:
        st.plotly_chart(power_flow_chart(frame, current_index), use_container_width=True, config={"displaylogo": False})
    with top_right:
        st.plotly_chart(battery_soc_chart(frame, config.battery.min_soc_pct, config.battery.max_soc_pct, current_index),
                        use_container_width=True, config={"displaylogo": False})
        st.markdown(f"**Instant load:** {_fmt(row['load_kw'], 'kW')} &nbsp; · &nbsp; **PV available:** {_fmt(row['pv_available_kw'], 'kW')}")
        st.markdown(f"**Battery charge:** {_fmt(row['battery_charge_kw'], 'kW')} &nbsp; · &nbsp; **Battery discharge:** {_fmt(row['battery_discharge_kw'], 'kW')}")
    lower_left, lower_right = st.columns(2)
    with lower_left:
        st.plotly_chart(pv_utilization_chart(summary), use_container_width=True, config={"displaylogo": False})
    with lower_right:
        st.plotly_chart(instant_sankey_chart(row), use_container_width=True, config={"displaylogo": False})
    st.plotly_chart(daily_sankey_chart(summary), use_container_width=True, config={"displaylogo": False})
    st.plotly_chart(daily_energy_chart(summary), use_container_width=True, config={"displaylogo": False})

    tabs = st.tabs(["Scenario comparison", "Engineering details", "Simulation data"])
    with tabs[0]:
        st.markdown("#### Compare operating strategies")
        st.caption("Each scenario is re-simulated with the same load and PV profile. The export-enabled case uses the configured limit, or inverter capacity when no positive export limit is set.")
        try:
            scenarios = _scenario_table(config)
            st.dataframe(scenarios.style.format({
                "PV generation (kWh)": "{:,.1f}", "Load (kWh)": "{:,.1f}",
                "Grid import (kWh)": "{:,.1f}", "Grid export (kWh)": "{:,.1f}",
                "Curtailed (kWh)": "{:,.1f}", "PV + BESS to load (kWh)": "{:,.1f}",
                "Curtailment (%)": "{:.1f}%",
            }), use_container_width=True, hide_index=True)
            st.plotly_chart(scenario_comparison_chart(scenarios), use_container_width=True, config={"displaylogo": False})
        except Exception as exc:
            st.warning(f"Scenario comparison unavailable: {exc}")

    with tabs[1]:
        st.markdown("#### Electrical load calculation")
        st.write(f"Connection: **{config.load.connection}** · Voltage: **{config.load.voltage_v:.1f} V** · PF: **{config.load.power_factor:.2f}**")
        if config.load.connection == "Single Phase":
            st.latex(r"P=\frac{V\times I\times PF}{1000}")
        elif config.load.unbalanced:
            st.latex(r"P=\frac{V_{LN}\times PF\times(I_{L1}+I_{L2}+I_{L3})}{1000}")
            st.caption("Unbalanced 3-phase mode uses the sum of phase-to-neutral apparent powers and a common power factor.")
        else:
            st.latex(r"P=\frac{\sqrt{3}\times V_{LL}\times I\times PF}{1000}")
        st.write(f"Calculated active power: **{summary['rated_kw']:.3f} kW** · Apparent power: **{summary['rated_kva']:.3f} kVA**")
        st.write(f"Daily consumption: **{summary['load_kwh']:.2f} kWh** · 30-day estimate: **{summary['monthly_kwh']:.2f} kWh**")
        st.divider()
        st.markdown("#### PV yield assumptions")
        if config.pv.input_mode == "PVOUT specific yield":
            st.write(f"PVOUT mode: {config.pv.capacity_kwp:.2f} kWp × {config.pv.gsa_value:.2f} kWh/kWp/day × cloud factor {config.pv.cloud_factor:.2f}. PR is not applied again.")
        else:
            st.write(f"Irradiation mode: {config.pv.capacity_kwp:.2f} kWp × {config.pv.gsa_value:.2f} kWh/m²/day × PR {config.pv.performance_ratio:.2f} × cloud factor {config.pv.cloud_factor:.2f}.")
        st.write(f"Potential PV energy before inverter clipping: **{summary['potential_kwh']:.2f} kWh**")
        st.write(f"Actual AC PV energy: **{summary['pv_ac_generation_kwh']:.2f} kWh** · Inverter clipping: **{summary['inverter_clipping_kwh']:.2f} kWh**")
        st.caption(f"Intraday profile: {summary['profile_source']}. A generated profile is an estimated shape, not measured hourly GSA/weather data.")
        st.divider()
        st.markdown("#### Dispatch and energy-balance validation")
        st.write(f"Maximum PV bus balance error: **{summary['max_pv_balance_error_kw']:.10f} kW**")
        st.write(f"Maximum load balance error: **{summary['max_load_balance_error_kw']:.10f} kW**")
        st.write(f"Maximum battery state-energy balance error: **{summary['max_battery_balance_error_kwh']:.12f} kWh**")
        st.write(f"Unserved load: **{summary['unserved_load_kwh']:.4f} kWh**")
        st.write(f"Battery conversion losses: **{summary['battery_losses_kwh']:.2f} kWh**")
        if (summary["max_pv_balance_error_kw"] < 1e-7
                and summary["max_load_balance_error_kw"] < 1e-7
                and summary["max_battery_balance_error_kwh"] < 1e-7):
            st.success("Power balance checks passed for every timestep.")
        else:
            st.error("A power-balance discrepancy was detected. Review the simulation engine.")
        reasons = pd.DataFrame([
            ("Battery reached maximum SOC", summary["curtailment_battery_full_kwh"]),
            ("Battery charging power limit", summary["curtailment_battery_power_limit_kwh"]),
            ("Grid export prohibited", summary["curtailment_export_prohibited_kwh"]),
            ("Grid export limit reached", summary["curtailment_export_limit_kwh"]),
        ], columns=["Primary curtailment condition", "Energy (kWh)"])
        st.dataframe(reasons.style.format({"Energy (kWh)": "{:,.3f}"}), use_container_width=True, hide_index=True)
        st.caption("Curtailment cause labels use one primary limiting condition per timestep to avoid double-counting the same curtailed energy. Inverter clipping is reported separately.")

    with tabs[2]:
        st.markdown("#### Timestep-level simulation data")
        st.caption("Power columns are kW. Energy for each row is power × timestep duration.")
        st.dataframe(frame, use_container_width=True, height=420)
        csv = frame.to_csv(index=False).encode("utf-8")
        st.download_button("⬇ Download simulation CSV", csv, "pv_curtailment_simulation.csv", "text/csv")
        st.caption("Monthly consumption is a 30-day extrapolation of the simulated day, not a calendar-month forecast.")


if __name__ == "__main__":
    main()
