"""Score every method in every pack on the frozen test set (read only)."""

import time

import numpy as np
import pandas as pd

import regions
from evaluation import data, methods, scores, testset

FLOOD_METHODS = ("rule_imd", "rule_era5", "heavy_rain_imd", "ward_flood_v1", "flood_v2")
SLIDE_METHODS = (
    "rule_imd",
    "rule_era5",
    "slope_only",
    "ward_landslide_v1",
    "local_p99",
    "landslide_v2",
)
METHODS = {"flood": FLOOD_METHODS, "landslide": SLIDE_METHODS}
WARD_PACK = "mumbai"


def grids_for(pack: str, cells, imd, era5, days) -> list[methods.Grid]:
    imd_r, era5_r = methods.imd_rain(imd, days), methods.era5_rain(era5, days)
    if imd.empty:  # outside India (Nepal, 30b): no IMD methods; slope only follows ERA5's days
        return [
            methods.rule("flood", "era5", cells, era5_r, days),
            methods.rule("landslide", "era5", cells, era5_r, days),
            methods.slope_only(cells, era5_r, days),
            *landslide_v2_grids(pack, cells, imd, era5, days),
        ]
    out = [
        methods.rule("flood", "imd", cells, imd_r, days),
        methods.rule("flood", "era5", cells, era5_r, days),
        methods.heavy_rain(cells, imd_r, days),
        methods.rule("landslide", "imd", cells, imd_r, days),
        methods.rule("landslide", "era5", cells, era5_r, days),
        methods.slope_only(cells, imd_r, days),
    ]
    out += landslide_v2_grids(pack, cells, imd, era5, days)
    if pack == WARD_PACK:
        out += [
            methods.ward_flood_v1(cells, imd, days),
            methods.ward_landslide_v1(cells, imd, days),
            methods.flood_v2(cells, imd, days),
        ]
    return out


def landslide_v2_grids(pack: str, cells, imd, era5, days) -> list[methods.Grid]:
    """Stage 32a: the local-percentile yardstick and landslide v2 (region holdout), on the
    pack's own rain source (IMD in India, ERA5 in Nepal). Skipped when v2 is not trained."""
    from models import landslide_v2 as v2

    if not v2.MODEL_PATH.exists() or pack not in v2.load()["folds"]:
        return []
    daily = methods.landslide_daily(imd, era5, v2.load()["sources"][pack])
    if daily.empty:
        return []
    return [
        methods.local_p99(pack, cells, daily, days),
        methods.landslide_v2(pack, cells, daily, days),
    ]


def evaluate(packs: list[str] | None = None, log=print) -> dict:
    ts = testset.load()
    kinds = ts.kind_to_hazard()
    season_days = ts.season_days()
    stored = data.stored_replays()
    out = {
        "testset": {
            "dev": [str(d) for d in ts.dev],
            "test": [str(d) for d in ts.test],
            "fingerprint": ts.fingerprint,
        },
        "packs": {},
        "events": [],
    }
    with data.live() as conn:
        all_events = data.events(conn)
        for pack in packs or regions.names():
            t0 = time.time()
            cells = data.cells(conn, pack)
            if cells.empty:
                log(f"{pack}: not built, skipped")
                continue
            qcs = sorted(cells["query_cell"].dropna().unique())
            imd, era5 = data.imd(conn, qcs), data.era5(conn, qcs)
            ev = data.event_cells(conn, pack)
            titles = all_events.set_index("event_id")["title"]
            ev["title"] = ev["event_id"].map(titles)
            ev["hazard"] = ev["kind"].map(kinds)
            ev = ev.dropna(subset=["hazard"])
            ruled = data.ruled_out(conn, pack)
            days = methods.day_index(list(season_days) + list(ev["day"].unique()))
            cell_pos = {c: i for i, c in enumerate(cells["cell_id"])}
            result = {}
            for grid in grids_for(pack, cells, imd, era5, days):
                hz = grid.hazard
                hev = ev[ev["hazard"] == hz]
                test_days = {d for d in hev["day"].unique() if ts.in_test(d)}
                pack_day = grid.pack_day()
                rows = scores.event_days(grid, hev, pack_day, cell_pos)
                rows["split"] = ["test" if ts.in_test(d) else "dev" for d in rows["day"]]
                test_rows = rows[rows["split"] == "test"]
                r = {
                    "events": scores.pod(test_rows),
                    "season": scores.season(pack_day, season_days, test_days),
                    "pr_auc": scores.pr_auc(pack_day, season_days, test_days),
                    "notes": grid.notes,
                    "_blocks": test_rows[test_rows["hit"].notna()]["hit"].astype(int).tolist(),
                }
                if pack == WARD_PACK and hz == "flood":
                    pos = hev[[ts.in_test(d) for d in hev["day"]]][["day", "cell_id"]]
                    neg = ruled[
                        (ruled["kind"].map(kinds) == hz).to_numpy()
                        & np.array([ts.in_test(d) for d in ruled["day"]], dtype=bool)
                    ]
                    r["cells"] = scores.cells(grid, pos, neg[["day", "cell_id"]], cell_pos)
                result.setdefault(hz, {})[grid.method] = r
                for e in rows.to_dict("records"):
                    out["events"].append({"pack": pack, "hazard": hz, "method": grid.method, **e})
            for hz in METHODS:
                lead = scores.lead_table(stored, pack, hz, ts.in_test)
                result.setdefault(hz, {})["_lead"] = lead.to_dict("records")
            out["packs"][pack] = {
                "cells": int(len(cells)),
                "people": float(cells["population"].sum()),
                "result": result,
            }
            log(f"{pack}: {len(cells):,} cells, {len(days):,} days, {time.time() - t0:.0f} s")
    out["pooled"] = pooled(out)
    return out


def pooled(out: dict) -> dict:
    """Per hazard and method: event days hit over all packs, with a day-block interval."""
    res = {}
    for hz, names in METHODS.items():
        for m in names:
            blocks = []
            for p in out["packs"].values():
                r = p["result"].get(hz, {}).get(m)
                if r:
                    blocks += r["_blocks"]
            b = np.column_stack([blocks, np.ones(len(blocks))]) if blocks else []
            lo, hi = scores.interval(b, lambda s: s[0] / s[1] if s[1] else float("nan"))
            res.setdefault(hz, {})[m] = {
                "scored": len(blocks),
                "hits": int(sum(blocks)),
                "pod": (sum(blocks) / len(blocks)) if blocks else float("nan"),
                "pod_90": [lo, hi],
            }
    return res


def events_frame(out: dict) -> pd.DataFrame:
    return pd.DataFrame(out["events"])
