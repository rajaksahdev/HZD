"""Model versions in MLflow (Stage 15).

Every model HazardLens trains is a registered MLflow model. Each training command logs a new
version when it saves a model whose files differ from the current version: the files
themselves, the settings it was trained with and the held-out scores it reported. The alias
`current` points at the version the risk runs load, and every run names that version in its
`model` field (for example "flood_xgb v2").

Store      A local SQLite file and artifact folder under data/mlflow/ (not in Git, like the
           rest of data/). Nothing is sent anywhere. Browse it with:
           mlflow ui --backend-store-uri sqlite:///data/mlflow/mlflow.db
Versions   A version is a set of files, identified by their SHA-256. Logging files that match
           the current version adds nothing, so a command can be rerun safely.
Index      data/mlflow/current.json mirrors the current version of each model, so a risk run
           can name its version without loading MLflow (slow to import).

python -m models.registry --sync    register model files trained before Stage 15 (no scores)
python -m models.registry --list    every version, newest first, with its scores
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from api.config import ROOT, settings

STORE = settings.data_dir / "mlflow"
EXPERIMENT = "hazardlens-models"
ALIAS = "current"
MODELS_DIR = settings.processed_dir / "models"
# name -> (files in data/processed/models, what it is, the command and report that train it)
MODELS = {
    "flood": (
        ("flood_xgb.json", "flood_xgb_meta.json"),
        "XGBoost flood probability per ward-day (Stage 5)",
        "python -m models.flood --test-from 2024 --report docs/flood_model.md",
    ),
    "tide": (
        ("tide_harmonics.json",),
        "Harmonic tide at Mumbai (Stage 5)",
        "python -m models.tide --fit 2023-01-01 2024-12-31 --check 2025-01-01 2025-10-31",
    ),
    "rain_correction": (
        ("rain_quantile_map.json",),
        "Quantile map correcting the multi-model rain forecast (Stage 4)",
        "python -m models.forecast --train ... --test ... --report docs/forecast_skill.md",
    ),
    "heat": (
        ("heat.json",),
        "Heat levels and forecast correction (Stage 9)",
        "python -m models.heat --train ... --validate ... --test ... --report docs/heat.md",
    ),
    "landslide": (
        ("landslide_xgb.json", "landslide_xgb_meta.json"),
        "XGBoost landslide susceptibility on 1 km cells (Stage 10)",
        "python -m models.landslide --report docs/landslide.md",
    ),
    "landslide_trigger": (
        ("landslide_trigger.json",),
        "Three-day rain thresholds from catalogued landslides (Stage 15)",
        "python -m models.landslide_risk --thresholds --report docs/landslide_risk.md",
    ),
    "blend": (
        ("blend.json",),
        "Six-model forecast blend and trust levels (Stage 11)",
        "python -m models.blend --report docs/blend.md",
    ),
    "baseline_rule": (
        ("baseline_rule.json",),
        "Stage 29 rain rule per res-8 cell, the yardstick on the frozen test set (Stage 30)",
        "python -m evaluation --card all --register",
    ),
    "flood_v2": (
        ("flood_v2.json",),
        "Mumbai flood model v2: reported-flood chance per query cell, HAND cut per cell (Stage 31)",
        "python -m models.flood_v2 --train && python -m evaluation --card all --register",
    ),
    "landslide_v2": (
        ("landslide_v2.json",),
        "Landslide model v2: rain against each cell's own normal, region holdout (Stage 32a)",
        "python -m models.landslide_v2 --train && python -m evaluation --card all --register",
    ),
}


def tracking_uri() -> str:
    return "sqlite:///" + (STORE / "mlflow.db").as_posix()


def index_path() -> Path:
    return STORE / "current.json"


def files_of(name: str) -> list[Path]:
    return [MODELS_DIR / f for f in MODELS[name][0]]


def fingerprint(paths: list[Path]) -> str:
    """SHA-256 over the files' names and contents, in a fixed order."""
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.name):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def flat(values: dict, prefix: str = "") -> dict[str, str]:
    """Scalar settings as MLflow params (strings of at most 500 characters)."""
    out = {}
    for key, value in values.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out |= flat(value, name + ".")
        elif isinstance(value, list | tuple) and len(str(value)) > 500:
            out[name] = f"{len(value)} items"
        else:
            out[name] = str(value)[:500]
    return out


def finite(metrics: dict) -> dict[str, float]:
    out = {}
    for key, value in (metrics or {}).items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out[key] = number
    return out


def git_commit() -> str | None:
    try:
        found = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
        )
    except OSError:
        return None
    return found.stdout.strip() or None


def _client():
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow
    from mlflow import MlflowClient

    STORE.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(tracking_uri())
    if mlflow.get_experiment_by_name(EXPERIMENT) is None:
        mlflow.create_experiment(EXPERIMENT, artifact_location=(STORE / "artifacts").as_uri())
    mlflow.set_experiment(EXPERIMENT)
    return mlflow, MlflowClient()


def read_index() -> dict:
    try:
        return json.loads(index_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write_index(name: str, entry: dict) -> None:
    index = read_index()
    index[name] = entry
    STORE.mkdir(parents=True, exist_ok=True)
    index_path().write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")


def log(
    name: str,
    params: dict | None = None,
    metrics: dict | None = None,
    command: str | None = None,
    report: str | Path | list | None = None,
) -> int:
    """Register the model's files as a new version unless they match the current one. Sets the
    `current` alias and returns the version number."""
    paths = files_of(name)
    missing = [p for p in paths if not p.exists()]
    if missing:
        raise FileNotFoundError(f"{missing[0]} not found; train the model first")
    sha = fingerprint(paths)
    mlflow, client = _client()
    from mlflow.exceptions import MlflowException

    try:
        client.get_registered_model(name)
    except MlflowException:
        client.create_registered_model(name, description=MODELS[name][1])
    try:
        current = client.get_model_version_by_alias(name, ALIAS)
    except MlflowException:
        current = None
    if current is not None and current.tags.get("sha256") == sha:
        _write_index(name, _entry(current, sha))
        return int(current.version)

    tags = {"sha256": sha, "command": command or MODELS[name][2], "git_commit": git_commit()}
    tags = {k: v for k, v in tags.items() if v}
    with mlflow.start_run(run_name=f"{name} {datetime.now(UTC):%Y-%m-%d %H:%M}") as run:
        mlflow.set_tags({**tags, "model": name})
        if params:
            mlflow.log_params(flat(params))
        scores = finite(metrics)
        if scores:
            mlflow.log_metrics(scores)
        for path in paths:
            mlflow.log_artifact(str(path), artifact_path="model")
        for one in report if isinstance(report, list) else [report]:
            if one and Path(one).exists():
                mlflow.log_artifact(str(one), artifact_path="report")
    version = client.create_model_version(
        name, f"runs:/{run.info.run_id}/model", run_id=run.info.run_id, tags=tags
    )
    client.set_registered_model_alias(name, ALIAS, version.version)
    _write_index(name, _entry(version, sha, scores))
    return int(version.version)


def _entry(version, sha: str, scores: dict | None = None) -> dict:
    return {
        "version": int(version.version),
        "sha256": sha,
        "run_id": version.run_id,
        "created_at": datetime.fromtimestamp(version.creation_timestamp / 1000, UTC).isoformat(),
        **({"metrics": scores} if scores else {}),
    }


def label(name: str, short: str | None = None) -> str:
    """'flood_xgb v2' when the files on disk are the current version, else 'flood_xgb
    (unregistered)'. Reads only the index, so a risk run does not load MLflow."""
    short = short or name
    entry = read_index().get(name)
    paths = files_of(name)
    if entry and all(p.exists() for p in paths) and entry["sha256"] == fingerprint(paths):
        return f"{short} v{entry['version']}"
    return f"{short} (unregistered)"


def versions() -> list[dict]:
    """Every version of every model, newest first."""
    mlflow, client = _client()
    out = []
    for model in client.search_registered_models():
        aliased = {int(v) for v in model.aliases.values()} if model.aliases else set()
        for v in client.search_model_versions(f"name = '{model.name}'"):
            run = client.get_run(v.run_id) if v.run_id else None
            out.append(
                {
                    "name": model.name,
                    "version": int(v.version),
                    "current": int(v.version) in aliased,
                    "created_at": datetime.fromtimestamp(v.creation_timestamp / 1000, UTC),
                    "sha256": v.tags.get("sha256", ""),
                    "metrics": run.data.metrics if run else {},
                }
            )
    return sorted(out, key=lambda r: (r["name"], -r["version"]))


def sync() -> dict[str, int | None]:
    """Register every model file on disk, with its saved settings but no scores."""
    out = {}
    for name in MODELS:
        paths = files_of(name)
        if not all(p.exists() for p in paths):
            out[name] = None
            continue
        params = {}
        for path in paths:
            if path.name.endswith("_meta.json") or len(paths) == 1:
                saved = json.loads(path.read_text(encoding="utf-8"))
                params |= {k: v for k, v in saved.items() if not isinstance(v, dict)}
        out[name] = log(name, params=params)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Model versions in MLflow (Stage 15).")
    parser.add_argument("--sync", action="store_true", help="register model files on disk")
    parser.add_argument("--list", action="store_true", help="list every version")
    args = parser.parse_args(argv)
    if not (args.sync or args.list):
        parser.error("give --sync and/or --list")
    if args.sync:
        for name, version in sync().items():
            print(f"{name:18} {'not trained yet' if version is None else f'v{version}'}")
    if args.list:
        for v in versions():
            scores = ", ".join(f"{k} {val:.3g}" for k, val in sorted(v["metrics"].items())[:6])
            mark = " (current)" if v["current"] else ""
            print(
                f"{v['name']:18} v{v['version']}{mark:10} {v['created_at']:%Y-%m-%d %H:%M} "
                f"{v['sha256'][:10]}  {scores or 'no scores logged'}"
            )
        print(f"Browse: mlflow ui --backend-store-uri {tracking_uri()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
