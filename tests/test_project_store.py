import json

from simulation.models import BatteryConfig, GridConfig, LoadConfig, PVConfig, SimulationConfig
from simulation.project_store import ProjectStore


def sample_config():
    return SimulationConfig(
        timestep_minutes=5,
        load=LoadConfig(
            operating_mode="Manual Hourly Profile",
            manual_hourly_profile_kw=[float(hour) for hour in range(24)],
        ),
        pv=PVConfig(capacity_kwp=100, inverter_ac_kw=80, custom_profile_kw=[0.0, 5.0, 0.0]),
        battery=BatteryConfig(capacity_kwh=200),
        grid=GridConfig(export_enabled=True, export_limit_kw=25),
    )


def test_project_crud_duplicate_and_persistent_reload(tmp_path):
    database = tmp_path / "projects.sqlite3"
    store = ProjectStore(database)
    config = sample_config()

    project_id = store.create_project("Pulau 5", "Pulau Lima", config)
    loaded = store.get_project(project_id)
    assert loaded is not None
    assert loaded["config"].pv.capacity_kwp == 100
    assert loaded["config"].load.manual_hourly_profile_kw == [float(hour) for hour in range(24)]
    assert loaded["config"].pv.custom_profile_kw == [0.0, 5.0, 0.0]

    duplicate_id = store.duplicate_project(project_id, "Pulau 5 Copy")
    assert store.get_project(duplicate_id)["name"] == "Pulau 5 Copy"

    store.rename_project(duplicate_id, "Pulau 5 Backup")
    assert store.get_project(duplicate_id)["name"] == "Pulau 5 Backup"

    restarted_store = ProjectStore(database)
    assert restarted_store.get_project(project_id)["location"] == "Pulau Lima"

    restarted_store.delete_project(duplicate_id)
    assert restarted_store.get_project(duplicate_id) is None


def test_project_json_export_import_round_trip(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    original_id = store.create_project("Parangtritis", "DIY", sample_config())
    exported = store.export_project(original_id)
    assert json.loads(exported)["schema_version"] == 1

    imported_id = store.import_project(exported)
    imported = store.get_project(imported_id)
    assert imported["name"] == "Parangtritis"
    assert imported["config"].load.manual_hourly_profile_kw[12] == 12.0


def test_duplicate_project_name_is_allowed_without_overwriting(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    first = store.create_project("Same", "", sample_config())
    second = store.create_project("Same", "", sample_config())
    assert first != second
    assert len(store.list_projects()) == 2



def test_project_update_persists_configuration_and_metadata(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    project_id = store.create_project("Before", "Site A", sample_config())
    revised = sample_config()
    revised.pv.capacity_kwp = 250
    store.update_project(project_id, "After", "Site B", revised)

    loaded = store.get_project(project_id)
    assert loaded["name"] == "After"
    assert loaded["location"] == "Site B"
    assert loaded["config"].pv.capacity_kwp == 250
    assert loaded["created_at"] is not None
    assert loaded["updated_at"] is not None
