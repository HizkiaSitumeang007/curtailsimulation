from __future__ import annotations

import plotly.graph_objects as go
import pandas as pd


COLORS = {
    "pv": "#F6B93B",
    "load": "#38BDF8",
    "battery": "#22C55E",
    "grid": "#A78BFA",
    "curtail": "#FB7185",
}


def _base_layout(fig, title: str, height: int = 390):
    fig.update_layout(
        title={"text": title, "x": 0.02, "xanchor": "left", "font": {"size": 17}},
        height=height, margin={"l": 18, "r": 18, "t": 58, "b": 28},
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Inter, Arial, sans-serif", "color": "#DCE6F1", "size": 11},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
        hovermode="x unified",
    )
    fig.update_xaxes(showgrid=False, zeroline=False, title=None)
    fig.update_yaxes(gridcolor="rgba(148,163,184,0.15)", zerolinecolor="rgba(148,163,184,0.35)")
    return fig


def power_flow_chart(frame: pd.DataFrame, cursor_index: int):
    fig = go.Figure()
    traces = [
        ("pv_available_kw", "PV available AC", COLORS["pv"], "tozeroy", 3),
        ("load_kw", "Load", COLORS["load"], None, 2.5),
        ("battery_charge_kw", "Battery charging", COLORS["battery"], None, 2),
        ("battery_discharge_kw", "Battery discharging", "#86EFAC", None, 2),
        ("grid_import_kw", "Grid import", COLORS["grid"], None, 2),
        ("grid_export_kw", "Grid export", "#C4B5FD", None, 2),
        ("curtailment_kw", "Curtailment", COLORS["curtail"], None, 2),
    ]
    for column, label, color, fill, width in traces:
        values = frame[column].copy()
        if column in ("battery_discharge_kw", "grid_export_kw"):
            values = -values
        fig.add_trace(go.Scatter(x=frame["time_h"], y=values, name=label, mode="lines",
                                 line={"color": color, "width": width}, fill=fill,
                                 fillcolor="rgba(246,185,59,0.08)" if fill else None))
    cursor = frame.iloc[max(0, min(cursor_index, len(frame) - 1))]
    fig.add_vline(x=float(cursor["time_h"]), line_width=1.5, line_dash="dash", line_color="#F8FAFC")
    fig.add_annotation(x=float(cursor["time_h"]), y=1.04, yref="paper", text=f'{cursor["time"]}',
                       showarrow=False, bgcolor="rgba(15,23,42,0.85)", bordercolor="#64748B",
                       font={"color": "#FFFFFF", "size": 10})
    fig.update_yaxes(title="Power (kW)", zeroline=True)
    fig.update_xaxes(title="Time of day", tickmode="array", tickvals=list(range(0, 25, 2)),
                     ticktext=[f"{h:02d}:00" for h in range(0, 25, 2)], range=[0, 24])
    return _base_layout(fig, "24-Hour Power Dispatch", 440)


def battery_soc_chart(frame: pd.DataFrame, min_soc: float, max_soc: float, cursor_index: int):
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=frame["time_h"], y=frame["battery_soc_pct"], mode="lines",
                             name="Battery SOC", line={"color": COLORS["battery"], "width": 3},
                             fill="tozeroy", fillcolor="rgba(34,197,94,0.12)"))
    fig.add_hline(y=min_soc, line_dash="dot", line_color="#FB7185", annotation_text="Minimum SOC")
    fig.add_hline(y=max_soc, line_dash="dot", line_color="#F6B93B", annotation_text="Maximum SOC")
    cursor = frame.iloc[max(0, min(cursor_index, len(frame) - 1))]
    fig.add_vline(x=float(cursor["time_h"]), line_dash="dash", line_color="#F8FAFC")
    fig.update_yaxes(title="State of charge (%)", range=[0, 105])
    fig.update_xaxes(title="Time of day", range=[0, 24], tickmode="array",
                     tickvals=list(range(0, 25, 2)), ticktext=[f"{h:02d}:00" for h in range(0, 25, 2)])
    return _base_layout(fig, "Battery State of Charge", 330)


def pv_utilization_chart(summary: dict):
    labels = ["Direct to load", "Battery charge input", "Grid export", "Curtailed"]
    values = [summary["pv_to_load_kwh"], summary["battery_charge_input_kwh"],
              summary["grid_export_kwh"], summary["curtailed_kwh"]]
    colors = [COLORS["load"], COLORS["battery"], COLORS["grid"], COLORS["curtail"]]
    fig = go.Figure(go.Pie(labels=labels, values=values, hole=0.64, sort=False,
                           marker={"colors": colors, "line": {"color": "#0B1220", "width": 2}},
                           textinfo="label+percent",
                           hovertemplate="%{label}<br>%{value:.1f} kWh (%{percent})<extra></extra>"))
    fig.add_annotation(text=f'{summary["pv_ac_generation_kwh"]:.1f}<br><span style="font-size:11px">kWh AC PV</span>',
                       x=0.5, y=0.5, showarrow=False, font={"size": 20, "color": "#F8FAFC"})
    return _base_layout(fig, "PV Energy Utilization", 370)


def daily_energy_chart(summary: dict):
    labels = ["PV AC", "Load", "Battery charge", "Battery discharge", "Grid import",
              "Grid export", "Curtailment", "Inverter clipping"]
    values = [summary["pv_ac_generation_kwh"], summary["load_kwh"],
              summary["battery_charge_input_kwh"], summary["battery_discharge_to_load_kwh"],
              summary["grid_import_kwh"], summary["grid_export_kwh"], summary["curtailed_kwh"],
              summary["inverter_clipping_kwh"]]
    colors = [COLORS["pv"], COLORS["load"], COLORS["battery"], "#86EFAC",
              COLORS["grid"], "#C4B5FD", COLORS["curtail"], "#F97316"]
    fig = go.Figure(go.Bar(x=labels, y=values, marker_color=colors, text=[f"{v:.1f}" for v in values],
                           textposition="outside", cliponaxis=False,
                           hovertemplate="%{x}<br>%{y:.2f} kWh<extra></extra>"))
    fig.update_yaxes(title="Energy (kWh)", rangemode="tozero")
    fig.update_xaxes(tickangle=-25)
    return _base_layout(fig, "Daily Energy Summary", 370)


def _sankey(labels, links, title: str, height: int = 340):
    filtered = [item for item in links if item[2] > 1e-7]
    if not filtered:
        fig = go.Figure()
        fig.add_annotation(text="No energy flow to display for this interval.", x=0.5, y=0.5, showarrow=False)
        return _base_layout(fig, title, height)
    sources, targets, values, colors = zip(*filtered)
    node_colors = [COLORS["pv"], COLORS["load"], COLORS["battery"], COLORS["grid"],
                   COLORS["curtail"], "#F97316", "#64748B", "#CBD5E1"]
    fig = go.Figure(go.Sankey(
        arrangement="snap",
        node={"label": labels, "pad": 20, "thickness": 17,
              "line": {"color": "rgba(255,255,255,0.2)", "width": 0.5},
              "color": node_colors[:len(labels)]},
        link={"source": sources, "target": targets, "value": values, "color": colors,
              "hovertemplate": "%{source.label} → %{target.label}<br>%{value:.2f}<extra></extra>"},
    ))
    return _base_layout(fig, title, height)


def daily_sankey_chart(summary: dict):
    labels = ["PV AC", "Load", "Battery", "Grid", "Curtailment", "Battery losses",
              "Initial battery reserve", "Final battery reserve"]
    links = [
        (0, 1, summary["pv_to_load_kwh"], "rgba(56,189,248,0.55)"),
        (0, 2, summary["battery_charge_stored_kwh"], "rgba(34,197,94,0.55)"),
        (0, 3, summary["grid_export_kwh"], "rgba(167,139,250,0.55)"),
        (0, 4, summary["curtailed_kwh"], "rgba(251,113,133,0.65)"),
        (0, 5, summary["battery_charge_losses_kwh"], "rgba(249,115,22,0.55)"),
        (2, 1, summary["battery_discharge_to_load_kwh"], "rgba(134,239,172,0.55)"),
        (2, 5, summary["battery_discharge_losses_kwh"], "rgba(249,115,22,0.55)"),
        (6, 2, summary["initial_battery_energy_kwh"], "rgba(100,116,139,0.45)"),
        (2, 7, summary["final_battery_energy_kwh"], "rgba(203,213,225,0.45)"),
        (3, 1, summary["grid_import_kwh"], "rgba(196,181,253,0.55)"),
    ]
    return _sankey(labels, links, "Daily Energy Flow", 390)


def instant_sankey_chart(row):
    labels = ["PV", "Load", "Battery", "Grid", "Curtailment", "Battery losses"]
    links = [
        (0, 1, float(row["pv_to_load_kw"]), "rgba(56,189,248,0.55)"),
        (0, 2, float(row["battery_charge_stored_kw"]), "rgba(34,197,94,0.55)"),
        (0, 3, float(row["grid_export_kw"]), "rgba(167,139,250,0.55)"),
        (0, 4, float(row["curtailment_kw"]), "rgba(251,113,133,0.65)"),
        (0, 5, float(row["battery_charge_loss_kw"]), "rgba(249,115,22,0.55)"),
        (2, 1, float(row["battery_discharge_kw"]), "rgba(134,239,172,0.55)"),
        (2, 5, float(row["battery_discharge_loss_kw"]), "rgba(249,115,22,0.55)"),
        (3, 1, float(row["grid_import_kw"]), "rgba(196,181,253,0.55)"),
    ]
    return _sankey(labels, links, f'Instant Power Flow at {row["time"]} (kW)', 340)


def scenario_comparison_chart(frame: pd.DataFrame):
    metrics = ["Curtailment", "Grid import", "Grid export", "Load served by PV+BESS"]
    fig = go.Figure()
    for _, row in frame.iterrows():
        fig.add_trace(go.Bar(name=row["Scenario"], x=metrics,
                             y=[row["Curtailed (kWh)"], row["Grid import (kWh)"],
                                row["Grid export (kWh)"], row["PV + BESS to load (kWh)"]]))
    fig.update_layout(barmode="group")
    fig.update_yaxes(title="Energy (kWh)", rangemode="tozero")
    return _base_layout(fig, "Scenario Comparison", 400)
