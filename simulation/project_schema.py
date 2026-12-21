"""Versioned JSON serialization for saved simulation projects."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from .models import BatteryConfig, GridConfig, LoadConfig, PVConfig, SimulationConfig

SCHEMA_VERSION = 1


def _json_value(value: Any) -> Any:
    """Convert dataclass-compatible values (tuples, NumPy arrays, scalars) to JSON types."""
    if hasattr(value, "tolist"):
        return _json_value(value.tolist())
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if hasattr(value, "item"):
        return value.item()
    return value


def config_to_dict(config: SimulationConfig) -> dict[str, Any]:
    """Serialize every simulation input, including embedded custom profiles."""
    return _json_value(asdict(config))


def config_from_dict(payload: dict[str, Any]) -> SimulationConfig:
    """Build and validate a SimulationConfig from a saved JSON-compatible dictionary."""
    if not isinstance(payload, dict):
        raise ValueError("Project configuration must be a JSON object.")

    load_data = dict(payload.get("load") or {})
    pv_data = dict(payload.get("pv") or {})
    battery_data = dict(payload.get("battery") or {})
    grid_data = dict(payload.get("grid") or {})

    if load_data.get("phase_currents_a") is not None:
        load_data["phase_currents_a"] = tuple(load_data["phase_currents_a"])
    for key in ("custom_profile_kw", "manual_hourly_profile_kw"):
        if load_data.get(key) is not None:
            load_data[key] = list(load_data[key])
    if pv_data.get("custom_profile_kw") is not None:
        pv_data["custom_profile_kw"] = list(pv_data["custom_profile_kw"])

    config = SimulationConfig(
        timestep_minutes=int(payload.get("timestep_minutes", 5)),
        load=LoadConfig(**load_data),
        pv=PVConfig(**pv_data),
        battery=BatteryConfig(**battery_data),
        grid=GridConfig(**grid_data),
    )
    config.validate()
    return config


def project_to_dict(name: str, location: str, config: SimulationConfig) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "name": str(name).strip(),
        "location": str(location).strip(),
        "config": config_to_dict(config),
    }


def project_from_dict(payload: dict[str, Any]) -> tuple[str, str, SimulationConfig]:
    if not isinstance(payload, dict):
        raise ValueError("Project file must contain a JSON object.")
    version = int(payload.get("schema_version", 0))
    if version != SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported project schema version {version}; expected {SCHEMA_VERSION}."
        )
    name = str(payload.get("name", "")).strip()
    if not name:
        raise ValueError("Project name cannot be empty.")
    location = str(payload.get("location", "")).strip()
    config = config_from_dict(payload.get("config") or {})
    return name, location, config
