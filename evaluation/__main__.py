"""python -m evaluation --freeze [--reason ...] | --card all [--register] [--pack NAME ...]"""

import argparse
import json
import sys

from evaluation import card, data, ensemble, run, testset, upstream


def rule_file() -> dict:
    """The rule's settings as a file, so the registry can version it like a trained model. The
    test set's fingerprint is in it: scores on a refrozen test set are a new version (30b)."""
    from models import registry
    from replay import baseline

    settings = {
        "flood_mm": list(baseline.FLOOD_MM),
        "slide_mm": list(baseline.SLIDE_MM),
        "low_lying_m": baseline.LOW_LYING_M,
        "high_m": baseline.HIGH_M,
        "flat_deg": baseline.FLAT_DEG,
        "steep_deg": baseline.STEEP_DEG,
        "code": "replay/baseline.py",
        "scored_on_testset": testset.load().fingerprint,
    }
    path = registry.MODELS_DIR / "baseline_rule.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return settings


def v2_card(out: dict, board: dict, registered: dict, register: bool):
    """Mumbai flood model v2's card (Stage 31), registered as its own model with its Mumbai
    test scores. The card names the version it is stored as."""
    from models import flood_v2, registry

    current = registered.get("flood_v2", {}).get("version")
    version = f"flood_v2 v{current}" if current else "flood_v2 (not registered)"
    if not register:
        return card.write_v2_card(out, board, version)
    r = board["packs"]["mumbai"]["result"]["flood"]["flood_v2"]
    metrics = {
        "mumbai_test_hits": r["events"]["hits"],
        "mumbai_test_pod": r["events"]["pod"],
        "mumbai_hit_warned_share": r["events"]["hit_median_warned_share"],
        "mumbai_season_warn_rate": r["season"]["warn_rate"],
        "mumbai_pr_auc": r["pr_auc"]["pr_auc"],
    }
    path = card.write_v2_card(out, board, f"flood_v2 v{(current or 0) + 1}")
    model = flood_v2.load()
    params = {
        "trained_on": model["training"]["period"],
        "scored_on_testset": testset.load().fingerprint,
        "levels": model["levels"],
        "hand_steps": {k: model["hand_steps"][k] for k in ("h0", "h1")},
    }
    n = registry.log(
        "flood_v2", params=params, metrics=metrics, command=card.V2_COMMAND, report=path
    )
    return card.write_v2_card(out, board, f"flood_v2 v{n}")


def landslide_card(out: dict, board: dict, registered: dict, register: bool):
    """Landslide model v2's card (Stage 32a), registered with its hill-pack test scores."""
    from models import landslide_v2, registry

    current = registered.get("landslide_v2", {}).get("version")
    if not register:
        v = f"landslide_v2 v{current}" if current else "landslide_v2 (not registered)"
        return card.write_landslide_v2_card(out, board, v)
    r = board["pooled"]["landslide"]["landslide_v2"]
    ok = card.ls_targets(board)
    metrics = {"test_hits": r["hits"], "test_scored": r["scored"], "test_pod": r["pod"],
               "packs_ranked_better_than_rule": ok["better_ranked"]}  # fmt: skip
    model = landslide_v2.load()
    params = {
        "trained_on": model["training"]["labels"],
        "normals": model["training"]["normals"],
        "scored_on_testset": testset.load().fingerprint,
        "levels_final": model["final"]["levels"],
    }
    path = card.write_landslide_v2_card(out, board, f"landslide_v2 v{(current or 0) + 1}")
    n = registry.log(
        "landslide_v2", params=params, metrics=metrics, command=card.LS_COMMAND, report=path
    )
    return card.write_landslide_v2_card(out, board, f"landslide_v2 v{n}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evaluation", description=__doc__)
    p.add_argument("--freeze", action="store_true", help="write the test-set fingerprint")
    p.add_argument("--reason", help="why the frozen test set changes (needed after the first)")
    p.add_argument("--card", choices=["all"], help="score every method and write the cards")
    p.add_argument("--pack", action="append", help="only these packs (no cards written)")
    p.add_argument("--register", action="store_true", help="store the cards in MLflow")
    a = p.parse_args(argv)

    if a.freeze:
        with data.live() as conn:
            frozen = testset.freeze(data.events(conn), a.reason)
        print(json.dumps(frozen, indent=1))
        return 0

    ts = testset.load()
    with data.live() as conn:
        digest, _ = testset.fingerprint(data.events(conn), ts)
    if digest != ts.fingerprint:
        print(
            "The labelled test events changed since the test set was frozen "
            f"({(ts.fingerprint or 'none')[:12]} -> {digest[:12]}). Scores would not compare. "
            "Freeze again on purpose: python -m evaluation --freeze --reason '...'"
        )
        return 1

    out = run.evaluate(a.pack)
    board = card.clean(out)
    if a.pack:
        print(json.dumps(board["pooled"], indent=1))
        return 0
    if not a.card:
        p.error("give --card all (or --pack to look without writing)")

    from models import registry

    version = "baseline_rule (not registered)"
    registered = registry.read_index()
    if a.register:
        settings = rule_file()
        # Cards are written first with the coming version, then stored with it.
        current = registered.get("baseline_rule", {}).get("version")
        version = f"baseline_rule v{current or 1}"
    paths = [card.write_card(h, out, board, version) for h in ("flood", "landslide")]
    path = card.write_scoreboard(board)
    if a.register:
        metrics = {
            f"{h}_{m}_pod": v["pod"] for h, ms in board["pooled"].items() for m, v in ms.items()
        }
        n = registry.log(
            "baseline_rule",
            params=settings,
            metrics=metrics,
            command=card.COMMAND,
            report=[*paths, path],
        )
        registered = registry.read_index()
        if f"v{n}" not in version:  # a new version: rewrite the cards with its number
            version = f"baseline_rule v{n}"
            paths = [card.write_card(h, out, board, version) for h in ("flood", "landslide")]
    paths.append(v2_card(out, board, registered, a.register))
    paths.append(landslide_card(out, board, registry.read_index(), a.register))
    paths.append(upstream.run())
    if ensemble.ens.SCENARIO_PATH.exists():  # Stage 33, once python -m models.ensemble --fit ran
        paths.append(ensemble.run())
    registered = registry.read_index()
    index = card.write_index(board, registered)
    for written in [*paths, path, index]:
        print(f"wrote {written.relative_to(card.ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
