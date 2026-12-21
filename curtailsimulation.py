from __future__ import annotations

import hashlib
import time
from dataclasses import replace

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from simulation.dispatch_engine import run_simulation
from simulation.models import BatteryConfig, GridConfig, LoadConfig, PVConfig, SimulationConfig
from simulation.profiles import profile_from_csv
from simulation.load_profiles import validate_hourly_load_profile
from simulation.project_store import ProjectStore
from simulation.project_library import resolve_project_selection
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


def _hourly_load_frame(values=None):
    values = list(values) if values is not None else [0.0] * 24
    if len(values) != 24:
        values = [0.0] * 24
    return pd.DataFrame({
        "Hour": [f"{hour:02d}:00" for hour in range(24)],
        "Load (kW)": [float(value) for value in values],
    })


def _apply_pending_project():
    """Hydrate pending project/widget values before their widgets are created."""
    name_sync = st.session_state.pop("_pending_project_name_sync", None)
    if name_sync:
        st.session_state["project_update_name"] = name_sync["name"]
        st.session_state["project_rename_name"] = name_sync["name"]
        if "location" in name_sync:
            st.session_state["project_update_location"] = name_sync["location"]

    pending = st.session_state.pop("_pending_project", None)
    if not pending:
        return

    config = pending["config"]
    load, pv, battery, grid = config.load, config.pv, config.battery, config.grid
    revision = int(st.session_state.get("_profile_revision", 0)) + 1
    st.session_state["_profile_revision"] = revision
    st.session_state["_manual_upload_fingerprint"] = None
    editor_revision = int(st.session_state.get("_manual_editor_revision", 0)) + 1
    st.session_state["_manual_editor_revision"] = editor_revision
    st.session_state["_saved_load_profile"] = (
        list(load.custom_profile_kw) if load.custom_profile_kw is not None else None
    )
    st.session_state["_saved_manual_hourly"] = (
        list(load.manual_hourly_profile_kw) if load.manual_hourly_profile_kw is not None else None
    )
    st.session_state["_saved_pv_profile"] = (
        list(pv.custom_profile_kw) if pv.custom_profile_kw is not None else None
    )

    values = {
        "load_connection": load.connection,
        "load_voltage": float(load.voltage_v),
        "load_current": float(load.current_a),
        "load_pf": float(load.power_factor),
        "load_unbalanced": bool(load.unbalanced),
        "load_l1": float(load.phase_currents_a[0]),
        "load_l2": float(load.phase_currents_a[1]),
        "load_l3": float(load.phase_currents_a[2]),
        "load_operating_mode": load.operating_mode,
        "load_start_hour": float(load.start_hour),
        "load_end_hour": float(load.end_hour),
        "pv_capacity": float(pv.capacity_kwp),
        "pv_mode": pv.input_mode,
        "pv_gsa_value": float(pv.gsa_value),
        "pv_pr": float(pv.performance_ratio),
        "pv_inverter_kw": float(pv.inverter_ac_kw),
        "pv_sunrise": float(pv.sunrise_hour),
        "pv_sunset": float(pv.sunset_hour),
        "pv_cloud_factor": float(pv.cloud_factor),
        "pv_profile_mode": "Custom CSV" if pv.custom_profile_kw is not None else "Estimated daylight curve",
        "battery_enabled": bool(battery.enabled),
        "battery_capacity": float(battery.capacity_kwh),
        "battery_initial_soc": float(battery.initial_soc_pct),
        "battery_min_soc": float(battery.min_soc_pct),
        "battery_max_soc": float(battery.max_soc_pct),
        "battery_max_charge": float(battery.max_charge_kw),
        "battery_max_discharge": float(battery.max_discharge_kw),
        "battery_charge_eff": float(battery.charge_efficiency * 100),
        "battery_discharge_eff": float(battery.discharge_efficiency * 100),
        "grid_import_enabled": bool(grid.import_enabled),
        "grid_export_enabled": bool(grid.export_enabled),
        "grid_export_limit": float(grid.export_limit_kw),
        "grid_limit_import": grid.import_limit_kw is not None,
        "grid_import_limit": float(grid.import_limit_kw if grid.import_limit_kw is not None else 1000.0),
        "simulation_timestep": int(config.timestep_minutes),
        "playback_speed": int(st.session_state.get("playback_speed", 5)),
        "_manual_hourly_data": _hourly_load_frame(load.manual_hourly_profile_kw),
        "project_update_name": pending["name"],
        "project_update_location": pending["location"],
        "project_rename_name": pending["name"],
        "project_update_confirm": False,
        "project_delete_confirm": False,
    }
    for key, value in values.items():
        st.session_state[key] = value

    st.session_state["active_project_id"] = pending["id"]
    st.session_state["active_project_name"] = pending["name"]
    st.session_state["active_project_location"] = pending["location"]
    # This widget key is assigned before Project Library renders its selectbox.
    st.session_state["project_library_selected_id"] = pending["id"]
    st.session_state["timeline_index"] = 0
    st.session_state["timeline_slider"] = 0
    st.session_state["playing"] = False
    st.session_state["last_tick"] = time.monotonic()


def build_config():
    profile_revision = int(st.session_state.get("_profile_revision", 0))
    manual_editor_revision = int(st.session_state.get("_manual_editor_revision", 0))
    st.sidebar.markdown("## ⚙️ System configuration")
    with st.sidebar.expander("01 · Electrical load", expanded=True):
        connection = st.selectbox("Electrical connection", ["Three Phase", "Single Phase"], key="load_connection")
        default_voltage = 400.0 if connection == "Three Phase" else 230.0
        voltage = st.number_input("Voltage (V)", min_value=1.0, max_value=100000.0, value=default_voltage, step=1.0, key="load_voltage")
        current = st.number_input("Line current (A)", min_value=0.0, max_value=100000.0, value=50.0, step=1.0, key="load_current")
        pf = st.number_input("Power factor", min_value=0.01, max_value=1.0, value=0.95, step=0.01, format="%.2f", key="load_pf")
        unbalanced = False
        phase_currents = (
            float(st.session_state.get("load_l1", current)),
            float(st.session_state.get("load_l2", current)),
            float(st.session_state.get("load_l3", current)),
        )
        if connection == "Three Phase":
            unbalanced = st.checkbox("Advanced: unbalanced L1/L2/L3 currents", value=False, key="load_unbalanced")
            if unbalanced:
                c1, c2, c3 = st.columns(3)
                with c1:
                    l1 = st.number_input("L1 (A)", 0.0, 100000.0, current, 1.0, key="load_l1")
                with c2:
                    l2 = st.number_input("L2 (A)", 0.0, 100000.0, current, 1.0, key="load_l2")
                with c3:
                    l3 = st.number_input("L3 (A)", 0.0, 100000.0, current, 1.0, key="load_l3")
                phase_currents = (l1, l2, l3)
        operating_mode = st.selectbox(
            "Load profile",
            ["Constant 24h", "Scheduled window", "Manual Hourly Profile", "Custom CSV"],
            help="Manual mode uses 24 editable hourly kW values, held constant within each hour.",
            key="load_operating_mode",
        )
        start_hour = float(st.session_state.get("load_start_hour", 0.0))
        end_hour = float(st.session_state.get("load_end_hour", 24.0))
        load_csv = None
        custom_load = None
        manual_hourly = st.session_state.get("_saved_manual_hourly")
        if operating_mode == "Scheduled window":
            start_hour = st.number_input("Load start hour", 0.0, 23.75, 8.0, 0.25, key="load_start_hour")
            end_hour = st.number_input("Load end hour", 0.25, 24.0, 17.0, 0.25, key="load_end_hour")
        elif operating_mode == "Manual Hourly Profile":
            st.caption("Enter the average active load for each clock hour. Each value stays flat for that hour.")
            manual_upload = st.file_uploader(
                "Import hourly load CSV (24 rows, load_kw column)",
                type=["csv"],
                key=f"manual_load_csv_{profile_revision}",
            )
            if manual_upload is not None:
                raw_csv = manual_upload.getvalue()
                upload_fingerprint = f"{profile_revision}:{hashlib.sha256(raw_csv).hexdigest()}"
                if st.session_state.get("_manual_upload_fingerprint") != upload_fingerprint:
                    st.session_state["_manual_upload_fingerprint"] = upload_fingerprint
                    try:
                        imported = profile_from_csv(manual_upload, "load_kw")
                        if getattr(imported, "ndim", 1) == 2:
                            imported_values = [float(row[1]) for row in sorted(imported, key=lambda row: row[0])]
                        else:
                            imported_values = [float(value) for value in imported]
                        imported_values = validate_hourly_load_profile(imported_values)
                        st.session_state["_manual_hourly_data"] = _hourly_load_frame(imported_values)
                        manual_editor_revision += 1
                        st.session_state["_manual_editor_revision"] = manual_editor_revision
                        st.sidebar.success("24-hour load profile imported.")
                    except Exception as exc:
                        st.sidebar.error(f"Hourly load CSV error: {exc}")

            default_hourly = st.session_state.get(
                "_manual_hourly_data",
                _hourly_load_frame(st.session_state.get("_saved_manual_hourly")),
            )
            manual_table = st.data_editor(
                default_hourly,
                key=f"manual_hourly_editor_{manual_editor_revision}",
                use_container_width=True,
                hide_index=True,
                num_rows="fixed",
                column_config={
                    "Hour": st.column_config.TextColumn("Hour", disabled=True),
                    "Load (kW)": st.column_config.NumberColumn("Load (kW)", min_value=0.0, step=0.1, format="%.2f"),
                },
            )
            try:
                manual_hourly = validate_hourly_load_profile(manual_table["Load (kW)"].tolist())
                # Persist the returned DataFrame under a non-widget key. Streamlit
                # owns the separate manual_hourly_editor_<revision> key internally.
                st.session_state["_manual_hourly_data"] = manual_table.copy()
                st.session_state["_saved_manual_hourly"] = list(manual_hourly)
                daily_load = sum(manual_hourly)
                st.caption(
                    f"Daily: {daily_load:,.2f} kWh · Average: {daily_load / 24:,.2f} kW · "
                    f"Peak: {max(manual_hourly):,.2f} kW"
                )
                st.line_chart(manual_table.set_index("Hour")["Load (kW)"], height=180)
                hourly_export = pd.DataFrame({
                    "hour": list(range(24)),
                    "load_kw": manual_hourly,
                }).to_csv(index=False).encode("utf-8")
                st.download_button(
                    "Download hourly load CSV",
                    hourly_export,
                    "hourly_load_profile.csv",
                    "text/csv",
                    key="download_hourly_load_csv",
                )
            except Exception as exc:
                st.sidebar.error(f"Manual hourly load profile: {exc}")
                manual_hourly = None
        elif operating_mode == "Custom CSV":
            st.caption("CSV format: hour,load_kw (or time,load_kw). Values are power in kW.")
            load_csv = st.file_uploader(
                "Upload load profile CSV",
                type=["csv"],
                key=f"load_csv_{profile_revision}",
            )
            uploaded_load = _read_upload(load_csv, "load_kw")
            custom_load = uploaded_load if uploaded_load is not None else st.session_state.get("_saved_load_profile")
    with st.sidebar.expander("02 · Solar PV", expanded=True):
        pv_capacity = st.number_input("Installed PV capacity (kWp)", 0.0, 1000000.0, 150.0, 5.0, key="pv_capacity")
        pv_mode = st.selectbox("GSA input mode", ["Irradiation (GHI/GTI)", "PVOUT specific yield"], key="pv_mode")
        gsa_value = st.number_input(
            "GSA value (kWh/m²/day or kWh/kWp/day)", 0.0, 20.0,
            5.0 if pv_mode == "Irradiation (GHI/GTI)" else 4.0, 0.1, key="pv_gsa_value",
        )
        pr = st.number_input("Performance Ratio (PR)", 0.01, 1.2, 0.80, 0.01, format="%.2f", key="pv_pr")
        inverter_kw = st.number_input("PV inverter AC capacity (kW)", 0.0, 1000000.0, 120.0, 5.0, key="pv_inverter_kw")
        sunrise = st.number_input("Sunrise (hour)", 0.0, 23.75, 6.0, 0.25, key="pv_sunrise")
        sunset = st.number_input("Sunset (hour)", 0.25, 24.0, 18.0, 0.25, key="pv_sunset")
        cloud_factor = st.number_input("Cloud / irradiance factor", 0.0, 1.5, 1.0, 0.05, format="%.2f", key="pv_cloud_factor")
        pv_profile_mode = st.selectbox("Intraday PV profile", ["Estimated daylight curve", "Custom CSV"], key="pv_profile_mode")
        pv_csv = None
        custom_pv = None
        if pv_profile_mode == "Custom CSV":
            st.caption("CSV format: hour,pv_kw (or time,pv_kw). Values are AC-equivalent PV power before inverter clipping.")
            pv_csv = st.file_uploader("Upload PV profile CSV", type=["csv"], key=f"pv_csv_{profile_revision}")
            uploaded_pv = _read_upload(pv_csv, "pv_kw")
            custom_pv = uploaded_pv if uploaded_pv is not None else st.session_state.get("_saved_pv_profile")
    with st.sidebar.expander("03 · Battery energy storage", expanded=True):
        battery_enabled = st.checkbox("Enable battery", value=True, key="battery_enabled")
        battery_capacity = st.number_input("Battery capacity (kWh)", 0.0, 1000000.0, 200.0, 10.0, key="battery_capacity")
        initial_soc = st.number_input("Initial SOC (%)", 0.0, 100.0, 50.0, 1.0, key="battery_initial_soc")
        min_soc = st.number_input("Minimum SOC (%)", 0.0, 100.0, 10.0, 1.0, key="battery_min_soc")
        max_soc = st.number_input("Maximum SOC (%)", 0.0, 100.0, 100.0, 1.0, key="battery_max_soc")
        max_charge = st.number_input("Maximum charging power (kW)", 0.0, 100000.0, 50.0, 5.0, key="battery_max_charge")
        max_discharge = st.number_input("Maximum discharging power (kW)", 0.0, 100000.0, 50.0, 5.0, key="battery_max_discharge")
        charge_eff = st.number_input("Charging efficiency (%)", 1.0, 100.0, 95.0, 1.0, key="battery_charge_eff") / 100.0
        discharge_eff = st.number_input("Discharging efficiency (%)", 1.0, 100.0, 95.0, 1.0, key="battery_discharge_eff") / 100.0
    with st.sidebar.expander("04 · Grid connection", expanded=True):
        grid_import = st.checkbox("Grid import enabled", value=True, key="grid_import_enabled")
        grid_export = st.checkbox("Grid export enabled", value=False, key="grid_export_enabled")
        export_limit = st.number_input("Maximum grid export (kW)", 0.0, 1000000.0, 0.0 if not grid_export else 100.0, 5.0, key="grid_export_limit")
        import_limited = st.checkbox("Limit grid import", value=False, key="grid_limit_import")
        import_limit = st.number_input("Maximum grid import (kW)", 0.0, 1000000.0, 1000.0, 10.0, key="grid_import_limit") if import_limited else None
        if not grid_export:
            st.caption("Zero-export mode: surplus that cannot be used or stored will be curtailed.")
    with st.sidebar.expander("05 · Simulation settings", expanded=True):
        timestep = st.selectbox("Timestep resolution", [5, 10, 15, 30, 60], index=0, format_func=lambda x: f"{x} minutes", key="simulation_timestep")
        speed = st.selectbox("Playback speed", [1, 2, 5, 10, 30], index=2, format_func=lambda x: f"{x}×", key="playback_speed")
    load = LoadConfig(
        connection=connection, voltage_v=voltage, current_a=current, power_factor=pf,
        unbalanced=unbalanced, phase_currents_a=phase_currents,
        operating_mode=operating_mode, start_hour=start_hour, end_hour=end_hour,
        custom_profile_kw=custom_load,
        manual_hourly_profile_kw=manual_hourly,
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


def _project_manager(config: SimulationConfig):
    """Render an unlimited, searchable project library and project actions."""
    try:
        store = ProjectStore()
        database_info = store.database_status()
    except Exception as exc:
        st.error(f"Project database is unavailable: {exc}")
        st.caption(
            "Check CURTAILSIM_DB_PATH and the hosting platform's persistent storage. "
            "Existing project databases are not reset automatically."
        )
        return

    # Consume navigation requests and deferred widget resets before rendering widgets.
    if st.session_state.pop("_pending_project_delete_confirm_reset", False):
        st.session_state["project_delete_confirm"] = False
    requested_id = st.session_state.pop("_pending_project_selection_id", None)
    clear_search = st.session_state.pop("_pending_project_search_clear", False)
    if requested_id is not None or clear_search:
        st.session_state["project_library_search"] = ""

    with st.expander("🗂️ Saved Project Library", expanded=True):
        total_projects = store.count_projects()
        selected_label = st.session_state.get("active_project_name", "No project loaded")
        header_cols = st.columns(3)
        header_cols[0].metric("Total saved projects", f"{total_projects:,}")
        header_cols[1].metric("Currently loaded", selected_label)
        active_record = (
            store.get_project(st.session_state.get("active_project_id"))
            if st.session_state.get("active_project_id")
            else None
        )
        last_updated = active_record["updated_at"] if active_record else "—"
        header_cols[2].metric("Last saved / updated", last_updated)

        st.caption(
            "Semua project tersimpan ditampilkan di tabel ini. Tidak ada batas 6 project; "
            "gunakan pencarian dan scroll tabel untuk menjelajahi seluruh koleksi."
        )
        search = st.text_input(
            "Search projects by name or location",
            placeholder="Contoh: Pulau 5, Parangtritis, Jakarta, Mangga Dua",
            key="project_library_search",
        )
        projects = store.list_projects(search=search)
        filtered_count = len(projects)
        st.caption(f"Showing {filtered_count:,} of {total_projects:,} saved projects.")

        if projects:
            table_rows = [
                {
                    "Project Name": item["name"],
                    "Location": item["location"] or "—",
                    "Last Updated": item["updated_at"],
                    "Created": item["created_at"],
                    "Project ID": item["id"][:8],
                }
                for item in projects
            ]
            st.dataframe(
                pd.DataFrame(table_rows),
                use_container_width=True,
                hide_index=True,
                height=360,
                column_config={
                    "Project Name": st.column_config.TextColumn("Project Name", width="large"),
                    "Location": st.column_config.TextColumn("Location", width="medium"),
                    "Last Updated": st.column_config.TextColumn("Last Updated", width="medium"),
                    "Created": st.column_config.TextColumn("Created", width="medium"),
                    "Project ID": st.column_config.TextColumn("Project ID", width="small"),
                },
            )

            labels = {
                item["id"]: (
                    f'{item["name"]} — {item["location"] or "Location not set"} '
                    f'[{item["id"][:8]}]'
                )
                for item in projects
            }
            current_id = st.session_state.get("project_library_selected_id")
            selected_default = resolve_project_selection(
                projects,
                requested_id=requested_id,
                current_id=current_id,
            )
            # Set the widget value before the selectbox is instantiated this run.
            st.session_state["project_library_selected_id"] = selected_default
            selected_id = st.selectbox(
                "Select a project to load or export",
                options=[item["id"] for item in projects],
                format_func=lambda project_id: labels[project_id],
                key="project_library_selected_id",
            )
            selected_project = store.get_project(selected_id)

            action_cols = st.columns([1.2, 1, 3])
            with action_cols[0]:
                if st.button(
                    "Load selected project",
                    key="project_library_load_button",
                    use_container_width=True,
                ):
                    st.session_state["_pending_project"] = {
                        "id": selected_project["id"],
                        "name": selected_project["name"],
                        "location": selected_project["location"],
                        "config": selected_project["config"],
                    }
                    st.rerun()
            with action_cols[1]:
                export_json = store.export_project(selected_id)
                st.download_button(
                    "Export JSON",
                    export_json,
                    file_name=f'project_{selected_id[:8]}.json',
                    mime="application/json",
                    key="project_library_export_button",
                    use_container_width=True,
                )
            with action_cols[2]:
                st.caption(
                    f'Selected: **{selected_project["name"]}** · '
                    f'Last updated: {selected_project["updated_at"]}'
                )
        else:
            selected_id = None
            selected_project = None
            st.session_state.pop("project_library_selected_id", None)
            if search.strip():
                st.info("No projects match this search. Clear the search to see the full library.")
            else:
                st.info("Belum ada project tersimpan. Simpan konfigurasi pertama di bawah.")

        st.caption(
            f'Database: {database_info["path"]} · '
            f'Status: {database_info["connection"]} · '
            f'Records: {database_info["total_projects"]:,}'
        )

        st.divider()
        st.markdown("#### Save current configuration as a new project")
        with st.form("project_save_new_form"):
            new_name = st.text_input("Project name", key="project_new_name")
            new_location = st.text_input("Project location", key="project_new_location")
            save_new = st.form_submit_button("Save new project")
        if save_new:
            try:
                project_id = store.create_project(new_name, new_location, config)
                st.session_state["active_project_id"] = project_id
                st.session_state["active_project_name"] = new_name.strip()
                st.session_state["active_project_location"] = new_location.strip()
                st.session_state["_pending_project_selection_id"] = project_id
                st.session_state["_pending_project_search_clear"] = True
                st.session_state["project_update_confirm"] = False
                st.session_state["project_delete_confirm"] = False
                st.session_state["_pending_project_name_sync"] = {
                    "name": new_name.strip(),
                    "location": new_location.strip(),
                }
                st.success(f"Project saved and selected ({project_id[:8]}).")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not save project: {exc}")

        active_id = st.session_state.get("active_project_id")
        active_project = store.get_project(active_id) if active_id else None
        if active_project:
            st.divider()
            st.markdown(
                f'**Active project:** {active_project["name"]} · '
                f'{active_project["location"] or "Location not set"}'
            )

            with st.form("project_update_form"):
                update_name = st.text_input(
                    "Project name",
                    value=active_project["name"],
                    key="project_update_name",
                )
                update_location = st.text_input(
                    "Project location",
                    value=active_project["location"],
                    key="project_update_location",
                )
                confirm_update = st.checkbox(
                    "I confirm that the saved project will be overwritten with the current settings.",
                    key="project_update_confirm",
                )
                update_saved = st.form_submit_button("Update active project")
            if update_saved:
                if not confirm_update:
                    st.warning("Tick the confirmation box before updating the saved project.")
                else:
                    try:
                        store.update_project(active_id, update_name, update_location, config)
                        st.session_state["_pending_project_selection_id"] = active_id
                        st.session_state["_pending_project_search_clear"] = True
                        st.success("Saved project updated.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not update project: {exc}")

            with st.form("project_duplicate_form"):
                duplicate_name = st.text_input("Name for duplicate", key="project_duplicate_name")
                duplicate_submit = st.form_submit_button("Duplicate active project")
            if duplicate_submit:
                try:
                    duplicate_id = store.duplicate_project(active_id, duplicate_name)
                    duplicate_record = store.get_project(duplicate_id)
                    st.session_state["active_project_id"] = duplicate_id
                    st.session_state["active_project_name"] = duplicate_record["name"]
                    st.session_state["active_project_location"] = duplicate_record["location"]
                    st.session_state["_pending_project_name_sync"] = {
                        "name": duplicate_record["name"],
                        "location": duplicate_record["location"],
                    }
                    st.session_state["_pending_project_selection_id"] = duplicate_id
                    st.session_state["_pending_project_search_clear"] = True
                    st.success(f'Project duplicated and selected ({duplicate_id[:8]}).')
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not duplicate project: {exc}")

            with st.form("project_rename_form"):
                rename_name = st.text_input("New project name", key="project_rename_name")
                rename_submit = st.form_submit_button("Rename active project")
            if rename_submit:
                try:
                    store.rename_project(active_id, rename_name)
                    st.session_state["_pending_project_name_sync"] = {
                        "name": rename_name.strip(),
                        "location": active_project["location"],
                    }
                    st.session_state["_pending_project_selection_id"] = active_id
                    st.session_state["_pending_project_search_clear"] = True
                    st.success("Project renamed.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not rename project: {exc}")

            confirm_delete = st.checkbox(
                "I understand this permanently deletes the active saved project.",
                key="project_delete_confirm",
            )
            if st.button(
                "Delete active project",
                key="project_delete_button",
                disabled=not confirm_delete,
            ):
                try:
                    store.delete_project(active_id)
                    st.session_state.pop("active_project_id", None)
                    st.session_state.pop("active_project_name", None)
                    st.session_state.pop("active_project_location", None)
                    remaining = store.list_projects()
                    next_id = remaining[0]["id"] if remaining else None
                    st.session_state["_pending_project_selection_id"] = next_id
                    st.session_state["_pending_project_search_clear"] = True
                    st.session_state["_pending_project_delete_confirm_reset"] = True
                    st.success("Project deleted.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not delete project: {exc}")

        st.divider()
        st.markdown("#### Import project backup")
        project_upload = st.file_uploader(
            "Choose a previously exported project JSON",
            type=["json"],
            key="project_import_json",
        )
        if project_upload is not None and st.button(
            "Import project as a new saved project",
            key="project_import_button",
        ):
            try:
                imported_id = store.import_project(project_upload.getvalue().decode("utf-8"))
                imported_record = store.get_project(imported_id)
                st.session_state["active_project_id"] = imported_id
                st.session_state["active_project_name"] = imported_record["name"]
                st.session_state["active_project_location"] = imported_record["location"]
                st.session_state["_pending_project"] = {
                    "id": imported_record["id"],
                    "name": imported_record["name"],
                    "location": imported_record["location"],
                    "config": imported_record["config"],
                }
                st.session_state["_pending_project_selection_id"] = imported_id
                st.session_state["_pending_project_search_clear"] = True
                st.success(f"Project imported and selected ({imported_id[:8]}).")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not import project: {exc}")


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
    _apply_pending_project()
    config, playback_speed = build_config()
    _project_manager(config)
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
        if config.load.operating_mode == "Manual Hourly Profile":
            st.info(
                f"Manual profile overrides current-based load estimation. "
                f"Peak load: **{summary['rated_kw']:.3f} kW** · "
                f"Equivalent peak apparent power: **{summary['rated_kva']:.3f} kVA**."
            )
        else:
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
