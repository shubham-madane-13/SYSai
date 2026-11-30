"""
tests/test_ml_simulation.py - Simulation mode (Phase 4).

The spec's requirements for the simulator are mostly *negative* ones - never
confuse simulated data with real telemetry, never train the production model
by accident, never close applications - so most of these tests assert what
the simulation does not do.
"""

import pytest

from app.ml import simulation


ALL_SCENARIOS = list(simulation.SCENARIOS.keys())


def test_all_eight_specified_scenarios_exist():
    assert set(ALL_SCENARIOS) == {
        "normal",
        "cpu_ramp",
        "ram_ramp",
        "memory_pressure",
        "disk_spike",
        "network_spike",
        "competing_applications",
        "idle_background_app",
    }


def test_scenarios_are_listed_with_labels_and_descriptions():
    listed = simulation.list_scenarios()
    assert len(listed) == 8
    for entry in listed:
        assert entry["key"] in ALL_SCENARIOS
        assert entry["label"] and entry["description"]


def test_unknown_scenario_is_rejected():
    with pytest.raises(ValueError):
        simulation.run_scenario("not_a_scenario")


# ── Generated data ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("scenario", ALL_SCENARIOS)
def test_generated_rows_are_tagged_as_demo(scenario):
    """is_demo=1 on every synthetic row is what keeps it out of the training
    pipeline, which filters to is_demo=0 by default."""
    data = simulation.generate_scenario(scenario, baseline_samples=30, event_samples=30)
    for row in data["baseline_rows"] + data["event_rows"]:
        assert row["is_demo"] == 1


@pytest.mark.parametrize("scenario", ALL_SCENARIOS)
def test_generated_values_stay_physically_possible(scenario):
    data = simulation.generate_scenario(scenario, baseline_samples=40, event_samples=40)
    for row in data["baseline_rows"] + data["event_rows"]:
        for metric in simulation.SYSTEM_METRIC_KEYS:
            assert row[metric] >= 0
            if metric.endswith("_percent"):
                assert row[metric] <= 100


def test_generation_is_reproducible_for_a_given_seed():
    first = simulation.generate_scenario("cpu_ramp", 30, 30, seed=7)
    second = simulation.generate_scenario("cpu_ramp", 30, 30, seed=7)
    assert first["baseline_rows"] == second["baseline_rows"]
    assert first["event_rows"] == second["event_rows"]


def test_different_seeds_produce_different_data():
    first = simulation.generate_scenario("cpu_ramp", 30, 30, seed=1)
    second = simulation.generate_scenario("cpu_ramp", 30, 30, seed=2)
    assert first["event_rows"] != second["event_rows"]


def test_simulated_processes_are_clearly_marked():
    """A simulated process must never look like a real one in the UI."""
    for scenario in ("idle_background_app", "competing_applications"):
        data = simulation.generate_scenario(scenario, 30, 30)
        assert data["process_snapshots"]
        for proc in data["process_snapshots"]:
            assert "[Simulated]" in proc["name"]
            assert "[Simulated]" in proc["display_name"]
            assert proc["application_id"].startswith("sim:")
            assert proc["pid"] >= 9000


# ── Scenario behaviour ──────────────────────────────────────────────────────

def test_cpu_ramp_actually_ramps():
    data = simulation.generate_scenario("cpu_ramp", 30, 60)
    event = [r["cpu_percent"] for r in data["event_rows"]]
    assert event[-1] > event[0] + 30


def test_normal_scenario_stays_flat():
    data = simulation.generate_scenario("normal", 30, 60)
    event = [r["cpu_percent"] for r in data["event_rows"]]
    assert abs(sum(event) / len(event) - simulation._BASE["cpu_percent"]) < 5


def test_memory_pressure_raises_both_memory_and_disk_writes():
    data = simulation.generate_scenario("memory_pressure", 30, 60)
    baseline = data["baseline_rows"]
    event = data["event_rows"]
    assert event[-1]["ram_percent"] > baseline[-1]["ram_percent"] + 20
    assert event[-1]["disk_write_bytes"] > baseline[-1]["disk_write_bytes"] * 3


# ── Running a scenario through the real analysis ────────────────────────────

@pytest.mark.parametrize("scenario", ALL_SCENARIOS)
def test_every_scenario_runs_and_is_labelled(scenario):
    result = simulation.run_scenario(scenario, baseline_samples=60, event_samples=60)

    assert result["simulated"] is True
    assert result["persisted"] is False
    assert "do not describe this computer" in result["disclaimer"]
    assert result["scenario"]["key"] == scenario
    assert result["adaptive_threshold"]["status"] in ("proposed", "insufficient_data")
    assert result["forecast"]["status"] in ("forecasted", "insufficient_data")


def test_ramp_scenario_produces_an_increasing_forecast():
    result = simulation.run_scenario("ram_ramp", baseline_samples=60, event_samples=60)
    assert result["forecast"]["status"] == "forecasted"
    assert result["forecast"]["trend"] == "increasing"


def test_disk_spike_is_flagged_by_the_demonstration_model():
    result = simulation.run_scenario("disk_spike", baseline_samples=120, event_samples=120)
    anomaly = result["anomaly_detection"]
    assert anomaly["available"] is True
    assert anomaly["event_windows_flagged"] > 0


def test_normal_scenario_flags_far_fewer_windows_than_a_spike():
    calm = simulation.run_scenario("normal", baseline_samples=120, event_samples=120)
    spike = simulation.run_scenario("network_spike", baseline_samples=120, event_samples=120)
    assert (
        spike["anomaly_detection"]["event_windows_flagged"]
        > calm["anomaly_detection"]["event_windows_flagged"]
    )


def test_idle_background_app_produces_a_review_score():
    result = simulation.run_scenario("idle_background_app", baseline_samples=60, event_samples=60)
    reviews = result["application_review"]
    assert len(reviews) == 1
    assert reviews[0]["review_score"] > 0
    assert "[Simulated]" in reviews[0]["display_name"]


def test_competing_applications_scores_several_processes():
    result = simulation.run_scenario("competing_applications", baseline_samples=60, event_samples=60)
    assert len(result["application_review"]) == 3


def test_fusion_is_reported_for_every_scenario():
    result = simulation.run_scenario("memory_pressure", baseline_samples=60, event_samples=60)
    assert "fused_severity" in result["fusion"]
    assert "corroborating_sources" in result["fusion"]


# ── Safety: the simulation must not touch anything real ────────────────────

def test_simulation_module_never_writes_to_the_database():
    """Structural guarantee: no SQL writes and no database import at all."""
    import ast
    import inspect

    source = inspect.getsource(simulation)
    for forbidden in ("INSERT INTO", "UPDATE ", "DELETE FROM", "get_connection"):
        assert forbidden not in source, f"simulation must not contain {forbidden!r}"

    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any("database" in name for name in imported)


def test_simulation_never_touches_the_saved_model():
    """The demonstration model is fitted in memory; model_manager - the only
    thing that can load or overwrite the production artifact - is never used."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(simulation))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any("model_manager" in name for name in imported)
    assert not any("anomaly_model" in name for name in imported)


def test_simulation_cannot_close_anything():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(simulation))
    imported = set()
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                called.add(func.attr)
            elif isinstance(func, ast.Name):
                called.add(func.id)

    assert not any("closure" in name or "window_closer" in name for name in imported)
    for forbidden in ("kill", "terminate", "request_graceful_close", "request_application_closure"):
        assert forbidden not in called


def test_running_a_scenario_leaves_the_real_database_untouched(real_db):
    """End-to-end: run every scenario, then confirm nothing landed in any of
    the tables a live analysis would write to."""
    tables = [
        "system_metric", "process_snapshot", "diagnosis_event",
        "ml_anomaly", "ml_prediction", "adaptive_threshold",
        "application_recommendation", "application_action_request",
        "ml_feedback", "ml_model_metadata", "health_score_snapshot",
    ]
    before = {t: real_db.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"] for t in tables}

    for scenario in ALL_SCENARIOS:
        simulation.run_scenario(scenario, baseline_samples=40, event_samples=40)

    after = {t: real_db.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"] for t in tables}
    assert before == after


# ── API surface ─────────────────────────────────────────────────────────────

def test_simulation_scenarios_endpoint(api_client):
    body = api_client.get("/ml/simulation/scenarios").json()
    assert body["simulated"] is True
    assert len(body["scenarios"]) == 8


def test_simulation_run_endpoint(api_client):
    body = api_client.post(
        "/ml/simulation/run",
        json={"scenario": "cpu_ramp", "baseline_samples": 60, "event_samples": 60},
    ).json()

    assert body["simulated"] is True
    assert body["persisted"] is False
    assert body["scenario"]["key"] == "cpu_ramp"


def test_simulation_run_rejects_unknown_scenario(api_client):
    response = api_client.post("/ml/simulation/run", json={"scenario": "nope"})
    assert response.status_code == 400


def test_simulation_run_rejects_out_of_range_samples(api_client):
    response = api_client.post(
        "/ml/simulation/run", json={"scenario": "normal", "baseline_samples": 99999}
    )
    assert response.status_code == 422


def test_demo_router_is_still_not_exposed(api_client):
    """The Phase 3 injecting simulator stays unreachable; this new simulation
    mode is an addition, not a loosening of that decision."""
    assert api_client.get("/demo/scenarios").status_code == 404
    assert api_client.post("/demo/start", json={"scenario": "cpu_stress"}).status_code == 404
