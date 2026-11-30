"""
tests/test_ml_model_manager.py - Unit tests for app.ml.model_manager,
following the existing in-memory-sqlite + monkeypatch(get_connection)
convention. Artifact files go under pytest's tmp_path, never the real repo.
"""

import sqlite3

import pytest

from app.ml import model_manager


def _make_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE ml_model_metadata (
            model_name            TEXT PRIMARY KEY,
            version               TEXT NOT NULL,
            algorithm             TEXT NOT NULL,
            trained_at            REAL NOT NULL,
            training_sample_count INTEGER,
            feature_list_json     TEXT NOT NULL,
            status                TEXT NOT NULL,
            artifact_path         TEXT NOT NULL,
            extra_json            TEXT
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(model_manager, "get_connection", lambda: conn)
    yield conn
    conn.close()


@pytest.fixture
def artifact_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(model_manager, "ARTIFACT_DIR", tmp_path)
    return tmp_path


def test_get_model_metadata_missing_returns_none(db, artifact_dir):
    assert model_manager.get_model_metadata("does-not-exist") is None


def test_save_and_load_model_roundtrip(db, artifact_dir):
    dummy_model = {"kind": "dummy", "weights": [1, 2, 3]}
    metadata = model_manager.save_model(
        name="test_model",
        model=dummy_model,
        version="1",
        algorithm="DummyAlgo",
        training_sample_count=50,
        feature_names=["a", "b"],
        extra={"feature_means": {"a": 1.0}},
    )

    assert metadata["model_name"] == "test_model"
    assert metadata["version"] == "1"
    assert metadata["status"] == "active"
    assert metadata["feature_list"] == ["a", "b"]
    assert metadata["extra"]["feature_means"] == {"a": 1.0}

    loaded = model_manager.load_model("test_model")
    assert loaded == dummy_model


def test_save_model_replaces_and_removes_previous_artifact(db, artifact_dir):
    model_manager.save_model("test_model", {"v": 1}, "1", "DummyAlgo", 50, ["a"])
    first_metadata = model_manager.get_model_metadata("test_model")
    first_path = first_metadata["artifact_path"]
    assert (artifact_dir / f"test_model_1.joblib").exists()

    model_manager.save_model("test_model", {"v": 2}, "2", "DummyAlgo", 60, ["a"])
    second_metadata = model_manager.get_model_metadata("test_model")

    assert second_metadata["version"] == "2"
    assert not __import__("pathlib").Path(first_path).exists()
    assert model_manager.load_model("test_model") == {"v": 2}


def test_save_model_failure_leaves_previous_model_intact(db, artifact_dir, monkeypatch):
    model_manager.save_model("test_model", {"v": 1}, "1", "DummyAlgo", 50, ["a"])

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(model_manager.joblib, "dump", _boom)

    with pytest.raises(OSError):
        model_manager.save_model("test_model", {"v": 2}, "2", "DummyAlgo", 60, ["a"])

    # The DB row and artifact from the successful first save are untouched.
    metadata = model_manager.get_model_metadata("test_model")
    assert metadata["version"] == "1"
    assert model_manager.load_model("test_model") == {"v": 1}


def test_load_model_missing_artifact_file_marks_failed_and_returns_none(db, artifact_dir):
    metadata = model_manager.save_model("test_model", {"v": 1}, "1", "DummyAlgo", 50, ["a"])
    __import__("pathlib").Path(metadata["artifact_path"]).unlink()

    assert model_manager.load_model("test_model") is None
    assert model_manager.get_model_metadata("test_model")["status"] == "failed"


def test_load_model_inactive_status_returns_none(db, artifact_dir):
    model_manager.save_model("test_model", {"v": 1}, "1", "DummyAlgo", 50, ["a"])
    model_manager.mark_model_status("test_model", "stale")

    assert model_manager.load_model("test_model") is None


def test_list_model_metadata_returns_all_models(db, artifact_dir):
    model_manager.save_model("model_a", {"v": 1}, "1", "DummyAlgo", 50, ["a"])
    model_manager.save_model("model_b", {"v": 1}, "1", "DummyAlgo", 50, ["a"])

    names = sorted(m["model_name"] for m in model_manager.list_model_metadata())
    assert names == ["model_a", "model_b"]
