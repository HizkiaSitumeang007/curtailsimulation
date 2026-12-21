# PV Curtailment Live Simulator

An interactive 24-hour PV, load, battery and grid dispatch simulator built with Streamlit and Plotly.

## Features

- Single-phase and balanced three-phase load calculations, including optional unbalanced L1/L2/L3 current input.
- Constant, scheduled and CSV-based load profiles.
- Solar PV daily-yield estimation from either GSA-style irradiation (GHI/GTI) or PVOUT specific yield.
- Adjustable sunrise/sunset profile, cloud factor, PR and PV inverter AC power limit.
- Battery SOC tracking with min/max SOC, charge/discharge power limits and separate conversion efficiencies.
- Grid import/export enablement and export/import limits, including zero-export operation.
- Timestep-based 24-hour dispatch with PV curtailment and inverter clipping reported separately.
- Live timeline playback, Plotly power-flow charts, battery SOC, Sankey energy diagrams and scenario comparison.
- Timestep CSV export and automated engineering tests.

## Run locally

Python 3.10 or newer is recommended.

    python -m venv .venv

Windows:

    .venv\Scripts\activate

macOS / Linux:

    source .venv/bin/activate

Install dependencies:

    pip install -r requirements.txt

Start the dashboard:

    streamlit run curtailsimulation.py

## CSV profile formats

Load profile CSV:

    hour,load_kw
    0,12
    1,12
    2,12

PV profile CSV:

    hour,pv_kw
    0,0
    1,0
    6,5
    12,80
    18,0
    24,0

A CSV may use a time column instead of hour. Values are kW. Hour values must be between 0 and 24. When no time column is supplied, rows are evenly distributed over the day. The PV custom profile is treated as AC-equivalent potential power before the configured inverter clipping limit and is used as entered.

## Engineering calculation notes

### Load

Single phase:

    P(kW) = V x I x PF / 1000

Balanced three phase:

    P(kW) = sqrt(3) x V_LL x I x PF / 1000

For the optional unbalanced mode, the application sums three phase-to-neutral apparent powers using V_phase = V_LL / sqrt(3) and applies the configured common power factor.

### PV energy target

- Irradiation mode: PV capacity × daily irradiation × PR × cloud factor.
- PVOUT specific-yield mode: PV capacity × PVOUT specific yield × cloud factor. PR is not applied again because PVOUT specific yield is treated as already performance-adjusted.

When no PV CSV is uploaded, a normalized bell-shaped daylight curve distributes the daily energy target over the selected sunrise/sunset interval. This is an estimated intraday profile, not measured hourly GSA data or a weather forecast.

### Dispatch priority

During PV surplus:

1. PV supplies the load.
2. Remaining PV charges the battery within SOC and charge-power limits.
3. Remaining power exports to the grid within the configured export limit.
4. Any remaining surplus is curtailed.

During PV deficit:

1. PV supplies the load.
2. The battery discharges within SOC and discharge-power limits.
3. The grid imports the remaining demand, subject to its import limit.
4. Any residual demand is recorded as unserved load.

Battery charge/discharge efficiencies are applied to stored energy. All dispatch powers are AC-side kW; energy is integrated as power × timestep duration.

### Curtailment versus inverter clipping

- **Curtailment** is PV power available at the inverter AC dispatch bus that cannot be consumed, stored or exported.
- **Inverter clipping** is the potential PV AC-equivalent profile above the configured inverter AC output limit. It is shown separately and is not included in the dispatch-bus curtailment balance.

Curtailment reason labels assign one primary limiting condition to each curtailed timestep to avoid double-counting. They are diagnostic labels rather than a multi-cause causal decomposition.

### KPI definitions

- PV self-consumption = (PV directly consumed by load + PV energy sent to battery at the AC bus) / actual PV AC generation.
- Energy self-sufficiency = (PV directly consumed by load + battery discharge delivered to load) / total load consumption.
- Curtailment ratio = curtailed energy / actual PV AC generation after inverter clipping.

The monthly load value is a 30-day extrapolation of the simulated daily profile.

## Run tests

    pip install pytest
    pytest -q

The tests check electrical load formulas, 24-hour energy, dispatch balances, battery SOC limits, charging limits, export limits and inverter clipping.

## V2 project manager and manual hourly load

V2 adds a local project library and an editable 24-hour load profile.

### Project manager

- Save, load, update, duplicate, rename, and delete complete simulation projects.
- Export and import portable JSON project backups.
- Stored configuration includes load, PV, battery, grid, timestep, and embedded custom profile data.
- SQLite storage defaults to `data/projects.sqlite3` (ignored by Git).
- Set `CURTAILSIM_DB_PATH` to choose a persistent database location. On hosting platforms with ephemeral filesystems, configure a persistent volume or use JSON export/import backups.

### Manual hourly load profile

Select **Manual Hourly Profile** in the load profile selector. Enter 24 values in kW. Each value is held constant during its clock hour and expanded stepwise to the simulation timestep (for example, 288 records at 5-minute resolution). Values are not linearly interpolated. Hourly CSV import/export is available in the editor.


## V3 — unlimited searchable Project Library

V3 replaces the compact project-only dropdown view with a complete searchable library:

- Displays every saved project in a scrollable table; no six-project cap or SQL row limit.
- Shows total saved records, filtered count, currently loaded project, and update timestamp.
- Searches case-insensitively across project name and location.
- Automatically selects and reveals new, duplicated, and imported projects after the next Streamlit rerun.
- Provides active SQLite database path, integrity/connection status, and record count.

### V2 database compatibility

V3 deliberately keeps the V2 database path logic and SQLite schema unchanged:
- `CURTAILSIM_DB_PATH` continues to override the database location.
- Without an override, the database remains `data/projects.sqlite3` under the repository root.
- Existing V2 project IDs, configurations, hourly profiles, custom CSV-derived profiles, and timestamps are retained. No automatic database reset or migration is performed.
- On hosted deployments, mount the same persistent volume/path used by V2 before switching to V3.
