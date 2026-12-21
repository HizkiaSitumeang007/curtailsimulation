import json
import sqlite3

from simulation.project_library import resolve_project_selection
from simulation.project_schema import SCHEMA_VERSION, config_to_dict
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



def test_project_library_has_no_six_project_limit(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    thresholds = (1, 6, 7, 10, 50, 100)
    created = 0
    for target in thresholds:
        while created < target:
            store.create_project(
                f"Project {created + 1}",
                f"Location {created + 1}",
                sample_config(),
            )
            created += 1
        projects = store.list_projects()
        assert len(projects) == target
        assert store.count_projects() == target
        assert len({project["id"] for project in projects}) == target


def test_project_search_matches_name_and_location_case_insensitively(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    first = store.create_project("Pulau 5", "Pulau Lima", sample_config())
    second = store.create_project("Pantai Parangtritis", "Yogyakarta", sample_config())
    store.create_project("Pasar Pagi", "Jakarta", sample_config())

    assert [row["id"] for row in store.list_projects("pUlAu")] == [first]
    assert [row["id"] for row in store.list_projects("YOGYAKARTA")] == [second]
    assert store.count_projects("a") == 3
    assert store.count_projects("not-found") == 0
    assert len(store.list_projects()) == 3


def test_project_search_treats_sql_wildcards_as_literal_text(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    literal = store.create_project("PV 100% Demo", "Site A", sample_config())
    store.create_project("PV 1000 Demo", "Site B", sample_config())

    assert [row["id"] for row in store.list_projects("100%")] == [literal]


def test_newly_created_imported_and_duplicated_projects_are_immediately_listed(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    first = store.create_project("Initial", "Site A", sample_config())
    assert first in {row["id"] for row in store.list_projects()}

    duplicate = store.duplicate_project(first, "Initial Copy")
    assert duplicate in {row["id"] for row in store.list_projects()}

    imported = store.import_project(store.export_project(first))
    assert imported in {row["id"] for row in store.list_projects()}
    assert store.count_projects() == 3


def test_project_selection_prefers_new_project_then_current_then_first():
    projects = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    assert resolve_project_selection(projects, requested_id="c", current_id="a") == "c"
    assert resolve_project_selection(projects, requested_id="missing", current_id="b") == "b"
    assert resolve_project_selection(projects, requested_id="missing", current_id="missing") == "a"
    assert resolve_project_selection([], requested_id="a", current_id="b") is None


def test_v2_sqlite_database_is_reused_without_changing_project_ids_or_timestamps(tmp_path):
    database = tmp_path / "v2_projects.sqlite3"
    original_id = "v2-existing-project-id"
    created_at = "2026-12-20T08:00:00+00:00"
    updated_at = "2026-12-21T09:00:00+00:00"
    payload = json.dumps(config_to_dict(sample_config()), separators=(",", ":"))

    # Recreate the unchanged V2 schema and one pre-existing record.
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                location TEXT NOT NULL DEFAULT '',
                schema_version INTEGER NOT NULL,
                config_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO projects VALUES (?, ?, ?, ?, ?, ?, ?)",
            (original_id, "Pulau 5", "Pulau Lima", SCHEMA_VERSION, payload, created_at, updated_at),
        )

    store = ProjectStore(database)
    loaded = store.get_project(original_id)
    assert loaded is not None
    assert loaded["id"] == original_id
    assert loaded["created_at"] == created_at
    assert loaded["updated_at"] == updated_at
    assert loaded["config"].pv.capacity_kwp == 100

    status = store.database_status()
    assert status["exists"] is True
    assert status["connection"] == "connected"
    assert status["total_projects"] == 1
    assert status["path"] == str(database.resolve())
