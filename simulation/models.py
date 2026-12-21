import math
from dataclasses import dataclass, field
from typing import Optional, Sequence


@dataclass
class LoadConfig:
    connection: str = "Three Phase"
    voltage_v: float = 400.0
    current_a: float = 50.0
    power_factor: float = 0.95
    unbalanced: bool = False
    phase_currents_a: tuple[float, float, float] = (50.0, 50.0, 50.0)
    operating_mode: str = "Constant 24h"
    start_hour: float = 0.0
    end_hour: float = 24.0
    custom_profile_kw: Optional[Sequence[float]] = None
    manual_hourly_profile_kw: Optional[Sequence[float]] = None


@dataclass
class PVConfig:
    capacity_kwp: float = 150.0
    input_mode: str = "Irradiation (GHI/GTI)"
    gsa_value: float = 5.0
    performance_ratio: float = 0.80
    inverter_ac_kw: float = 120.0
    sunrise_hour: float = 6.0
    sunset_hour: float = 18.0
    cloud_factor: float = 1.0
    custom_profile_kw: Optional[Sequence[float]] = None


@dataclass
class BatteryConfig:
    enabled: bool = True
    capacity_kwh: float = 200.0
    initial_soc_pct: float = 50.0
    min_soc_pct: float = 10.0
    max_soc_pct: float = 100.0
    max_charge_kw: float = 50.0
    max_discharge_kw: float = 50.0
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95


@dataclass
class GridConfig:
    import_enabled: bool = True
    export_enabled: bool = False
    export_limit_kw: float = 0.0
    import_limit_kw: Optional[float] = None


@dataclass
class SimulationConfig:
    timestep_minutes: int = 5
    load: LoadConfig = field(default_factory=LoadConfig)
    pv: PVConfig = field(default_factory=PVConfig)
    battery: BatteryConfig = field(default_factory=BatteryConfig)
    grid: GridConfig = field(default_factory=GridConfig)

    def validate(self) -> None:
        if self.timestep_minutes <= 0 or 1440 % self.timestep_minutes != 0:
            raise ValueError("Timestep must be a positive divisor of 1440 minutes.")
        if not 0 < self.load.power_factor <= 1:
            raise ValueError("Power factor must be greater than 0 and at most 1.")
        if self.load.voltage_v <= 0 or self.load.current_a < 0:
            raise ValueError("Voltage must be positive and current cannot be negative.")
        if self.load.operating_mode == "Manual Hourly Profile":
            profile = self.load.manual_hourly_profile_kw
            if profile is None or len(profile) != 24:
                raise ValueError("Manual hourly load profile must contain exactly 24 values.")
            if any(not math.isfinite(float(value)) or float(value) < 0 for value in profile):
                raise ValueError("Manual hourly load values must be finite and non-negative.")
        if self.load.unbalanced and any(float(value) < 0 for value in self.load.phase_currents_a):
            raise ValueError("Phase currents cannot be negative.")
        if self.pv.capacity_kwp < 0 or self.pv.inverter_ac_kw < 0:
            raise ValueError("PV and inverter capacities cannot be negative.")
        if self.pv.gsa_value < 0 or not 0 < self.pv.performance_ratio <= 1.2:
            raise ValueError("Check GSA value and performance ratio.")
        if not 0 <= self.battery.min_soc_pct <= self.battery.initial_soc_pct <= self.battery.max_soc_pct <= 100:
            raise ValueError("Battery SOC must satisfy min <= initial <= max and remain within 0–100%.")
        if self.battery.capacity_kwh < 0 or self.battery.max_charge_kw < 0 or self.battery.max_discharge_kw < 0:
            raise ValueError("Battery capacity and power limits cannot be negative.")
        if not 0 < self.battery.charge_efficiency <= 1 or not 0 < self.battery.discharge_efficiency <= 1:
            raise ValueError("Battery efficiencies must be greater than 0 and at most 1.")
        if self.grid.export_limit_kw < 0:
            raise ValueError("Grid export limit cannot be negative.")
        if self.grid.import_limit_kw is not None and self.grid.import_limit_kw < 0:
            raise ValueError("Grid import limit cannot be negative.")
        if not 0 <= self.pv.sunrise_hour < 24 or not 0 < self.pv.sunset_hour <= 24 or self.pv.sunset_hour <= self.pv.sunrise_hour:
            raise ValueError("Sunset must be later than sunrise and within the 24-hour day.")
        if not 0 <= self.pv.cloud_factor <= 1.5:
            raise ValueError("Cloud adjustment factor must be between 0 and 1.5.")
