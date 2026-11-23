"""Stage 15: model versions in MLflow, in a throwaway store (never data/mlflow)."""

import json

import pytest

from models import registry


@pytest.fixture
def store(tmp_path, monkeypatch):
    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.setattr(registry, "STORE", tmp_path / "mlflow")
    monkeypatch.setattr(registry, "MODELS_DIR", models)
    monkeypatch.setattr(
        registry, "MODELS", {"toy": (("toy.json", "toy_meta.json"), "a toy model", "python -m toy")}
    )
    (models / "toy.json").write_text('{"w": 1}', encoding="utf-8")
    (models / "toy_meta.json").write_text('{"created_at": "t0", "trees": 3}', encoding="utf-8")
    return models


def test_fingerprint_changes_with_contents_not_order(store):
    a, b = store / "toy.json", store / "toy_meta.json"
    first = registry.fingerprint([a, b])
    assert registry.fingerprint([b, a]) == first
    a.write_text('{"w": 2}', encoding="utf-8")
    assert registry.fingerprint([a, b]) != first


def test_params_are_flat_strings_and_metrics_finite():
    params = registry.flat({"a": 1, "b": {"c": [1, 2]}, "long": list(range(400))})
    assert params == {"a": "1", "b.c": "[1, 2]", "long": "400 items"}
    assert registry.finite({"x": 0.5, "y": float("nan"), "z": "n/a", "n": 3}) == {
        "x": 0.5,
        "n": 3.0,
    }


def test_versions_follow_the_files_and_runs_name_them(store):
    assert registry.label("toy") == "toy (unregistered)"
    v1 = registry.log("toy", params={"trees": 3}, metrics={"csi": 0.4, "far": float("nan")})
    assert v1 == 1
    assert registry.log("toy") == 1  # same files: no new version
    assert registry.label("toy", "toy_xgb") == "toy_xgb v1"

    (store / "toy.json").write_text('{"w": 2}', encoding="utf-8")
    assert registry.label("toy") == "toy (unregistered)"  # retrained, not yet logged
    assert registry.log("toy", metrics={"csi": 0.5}) == 2
    assert registry.label("toy") == "toy v2"

    found = registry.versions()
    assert [(v["version"], v["current"]) for v in found] == [(2, True), (1, False)]
    assert found[1]["metrics"] == {"csi": 0.4}
    index = json.loads(registry.index_path().read_text(encoding="utf-8"))
    assert index["toy"]["version"] == 2 and index["toy"]["metrics"] == {"csi": 0.5}


def test_missing_files_are_an_error(store):
    (store / "toy.json").unlink()
    with pytest.raises(FileNotFoundError):
        registry.log("toy")
