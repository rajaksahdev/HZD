"""The warning methods, as a level per res-8 cell and day.

Every method here is "a band per unit and day, minus a fixed step per cell":
- the Stage 29 rule: the unit is the res-5 query cell (rain is per query cell), the band comes
  from rain (IMD classes for flood, the Stage 15 three-day levels for landslide), and the step
  from the cell's terrain (HAND for flood, slope for landslide), exactly as replay.baseline;
- the Mumbai ward models v1: the unit is the ward, the band is the ward's level, no step.
So a cell's level is max(band[day, unit] - step[cell], 0), with step NO_LEVEL for cells the
method never warns. tests/test_evaluation.py checks this against replay.baseline cell by cell.

Rain per event day D (IST calendar day, as the labels):
- IMD: the IMD day ends 08:30 IST, so D's rain is the IMD day D+1 (08:30 on D to 08:30 on D+1),
  and the three-day rain is IMD days D-1, D and D+1 (the Stage 15 window). Both contain hours
  after the morning of D: this is observed rain used as a perfect forecast, an upper bound on
  what a forecast could do, with no lead time.
- ERA5: the IST day's hours, only when all 24 are there; three-day rain is D-2, D-1 and D.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from replay import baseline

NO_LEVEL = 99  # a step no band reaches: the method never warns this cell
HEAVY_MM = 64.5  # IMD "heavy rain" in 24 h, the Stage 5 rule
ORANGE = 2


@dataclass
class Grid:
    """One method in one pack: band and score per day and unit, step per cell."""

    method: str
    hazard: str
    days: pd.DatetimeIndex
    units: list
    band: np.ndarray  # days x units, float: 0-3, NaN where the input is missing
    score: np.ndarray  # days x units: what the band is cut from (for PR-AUC)
    cell_unit: np.ndarray  # per cell: unit index, -1 if none
    cell_step: np.ndarray  # per cell: 0, 1 or NO_LEVEL
    cell_ids: np.ndarray
    people: np.ndarray
    notes: list[str] = field(default_factory=list)

    def row(self, day: date) -> int | None:
        i = self.days.get_indexer([pd.Timestamp(day)])[0]
        return None if i < 0 else int(i)

    def levels(self, day: date, cell_index: np.ndarray) -> np.ndarray:
        """Levels of some cells on a day; NaN where the input is missing."""
        i = self.row(day)
        if i is None:
            return np.full(len(cell_index), np.nan)
        units = self.cell_unit[cell_index]
        band = np.where(units >= 0, self.band[i, np.maximum(units, 0)], 0.0)
        out = np.maximum(band - self.cell_step[cell_index], 0)
        return np.where(np.isnan(band), np.nan, out)

    def unit_score(self, day: date, cell_index: np.ndarray) -> float:
        """The highest score (rain, three-day rain or probability) over these cells' units."""
        i = self.row(day)
        units = self.cell_unit[cell_index]
        units = units[units >= 0]
        if i is None or len(units) == 0:
            return float("nan")
        values = self.score[i, units]
        return float(np.nanmax(values)) if np.isfinite(values).any() else float("nan")

    def pack_day(self) -> pd.DataFrame:
        """Per day: cells and people at orange or above, the share of the pack, and the day's
        score (highest over the units the method can warn). NaN rows where input is missing."""
        n_units = len(self.units)
        counts = np.zeros((n_units, 2))  # cells with step 0 and step 1, per unit
        people = np.zeros((n_units, 2))
        ok = self.cell_unit >= 0
        for step in (0, 1):
            pick = ok & (self.cell_step == step)
            np.add.at(counts[:, step], self.cell_unit[pick], 1)
            np.add.at(people[:, step], self.cell_unit[pick], self.people[pick])
        b = self.band
        orange = (b >= ORANGE).astype(float) @ counts[:, 0] + (b >= ORANGE + 1).astype(
            float
        ) @ counts[:, 1]
        orange_people = (b >= ORANGE).astype(float) @ people[:, 0] + (b >= ORANGE + 1).astype(
            float
        ) @ people[:, 1]
        warnable = counts.sum(axis=1) > 0
        # A day is missing when a unit the method can warn has no input; a pack with no such
        # unit (Mumbai has no 25-degree slopes) is never warned, and missing only without rain.
        if warnable.any():
            missing = np.isnan(b[:, warnable]).any(axis=1)
        else:
            missing = np.isnan(b).all(axis=1)
        score = np.where(warnable, self.score, np.nan)
        with np.errstate(invalid="ignore"):
            top = np.nanmax(np.where(np.isnan(score), -np.inf, score), axis=1)
        top = np.where(np.isinf(top), np.nan, top)
        out = pd.DataFrame(
            {
                "day": self.days.date,
                "orange_cells": orange,
                "orange_people": orange_people,
                "orange_share": orange / max(len(self.cell_ids), 1),
                "score": top,
            }
        )
        out.loc[missing, ["orange_cells", "orange_people", "orange_share", "score"]] = np.nan
        return out


# --- Rain per query cell and event day -------------------------------------------------------


def _wide(table: pd.DataFrame, value: str, days: pd.DatetimeIndex) -> pd.DataFrame:
    """Day x query cell over a continuous daily range two days either side of `days`, so that
    shift(k) moves by k calendar days."""
    w = table.pivot_table(index="day", columns="query_cell", values=value, aggfunc="first")
    w.index = pd.to_datetime(w.index)
    full = pd.date_range(days.min() - pd.Timedelta(days=2), days.max() + pd.Timedelta(days=2))
    return w.reindex(full)


def imd_rain(imd: pd.DataFrame, days: pd.DatetimeIndex) -> dict[str, pd.DataFrame]:
    """rain (day D = IMD day D+1), rain3 (IMD D-1..D+1), heavy (max of IMD D and D+1)."""
    w = _wide(imd, "rain_mm", days)
    nxt, prev = w.shift(-1), w.shift(1)
    rain3 = prev + w + nxt  # NaN unless all three are there
    heavy = np.fmax(w, nxt).where(w.notna() & nxt.notna())
    return {k: v.reindex(days) for k, v in {"rain": nxt, "rain3": rain3, "heavy": heavy}.items()}


def era5_rain(era5: pd.DataFrame, days: pd.DatetimeIndex) -> dict[str, pd.DataFrame]:
    """rain (the IST day, only with 24 hours), rain3 (D-2..D)."""
    full = era5.assign(rain_mm=era5["rain_mm"].where(era5["hours"] >= 24))
    w = _wide(full, "rain_mm", days)
    rain3 = w.shift(2) + w.shift(1) + w
    return {"rain": w.reindex(days), "rain3": rain3.reindex(days)}


# --- Steps per cell (exactly replay.baseline) ------------------------------------------------


def flood_step(hand_p10_m) -> np.ndarray:
    h = np.asarray(hand_p10_m, dtype=float)
    step = np.where(h > baseline.LOW_LYING_M, 1, 0)
    return np.where(h > baseline.HIGH_M, NO_LEVEL, step)  # NaN HAND keeps the level


def landslide_step(slope_deg) -> np.ndarray:
    s = np.asarray(slope_deg, dtype=float)
    step = np.where(np.isnan(s) | (s < baseline.STEEP_DEG), 1, 0)
    return np.where(s < baseline.FLAT_DEG, NO_LEVEL, step)  # NaN slope drops one level


def band_of(values: pd.DataFrame, edges) -> np.ndarray:
    v = values.to_numpy(dtype=float)
    return np.where(np.isnan(v), np.nan, baseline.band(v, edges))


# --- The methods -----------------------------------------------------------------------------


def _grid(method, hazard, days, units, band, score, cells, unit_col, step, notes=()) -> Grid:
    index = {u: i for i, u in enumerate(units)}
    unit = np.array([index.get(u, -1) for u in cells[unit_col]], dtype=int)
    return Grid(
        method=method,
        hazard=hazard,
        days=days,
        units=list(units),
        band=np.asarray(band, dtype=float),
        score=np.asarray(score, dtype=float),
        cell_unit=unit,
        cell_step=np.asarray(step, dtype=int),
        cell_ids=cells["cell_id"].to_numpy(),
        people=cells["population"].to_numpy(dtype=float),
        notes=list(notes),
    )


def rule(hazard: str, source: str, cells: pd.DataFrame, rain: dict, days) -> Grid:
    """The Stage 29 rule on IMD or ERA5 rain."""
    units = list(rain["rain"].columns)
    if hazard == "flood":
        values, step = rain["rain"], flood_step(cells["hand_p10_m"])
        band = band_of(values, baseline.FLOOD_MM)
    else:
        values, step = rain["rain3"], landslide_step(cells["slope_mean_deg"])
        band = band_of(values, baseline.SLIDE_MM)
    return _grid(
        f"rule_{source}",
        hazard,
        days,
        units,
        band,
        values.to_numpy(float),
        cells,
        "query_cell",
        step,
    )


def heavy_rain(cells: pd.DataFrame, rain: dict, days) -> Grid:
    """Stage 5 heavy-rain rule: a warning (counted as orange) on every cell of a query cell with
    64.5 mm or more in either IMD 24 h window around the day. No terrain step."""
    values = rain["heavy"]
    v = values.to_numpy(float)
    band = np.where(np.isnan(v), np.nan, np.where(v >= HEAVY_MM, ORANGE, 0))
    return _grid(
        "heavy_rain_imd",
        "flood",
        days,
        list(values.columns),
        band,
        v,
        cells,
        "query_cell",
        np.zeros(len(cells), dtype=int),
    )


def slope_only(cells: pd.DataFrame, rain: dict, days) -> Grid:
    """Landslide baseline: every cell at 25 degrees or steeper is at orange every day, whatever
    the rain. Days follow the IMD record so the day count matches the rule (ERA5's outside
    India, where there is no IMD)."""
    values = rain["rain3"]
    present = values.notna().to_numpy()
    band = np.where(present, ORANGE, np.nan)
    step = np.where(np.asarray(cells["slope_mean_deg"], float) >= baseline.STEEP_DEG, 0, NO_LEVEL)
    return _grid(
        "slope_only",
        "landslide",
        days,
        list(values.columns),
        band,
        np.where(present, 1.0, np.nan),
        cells,
        "query_cell",
        step,
    )


def ward_query_cells(cells: pd.DataFrame) -> pd.Series:
    """Each Mumbai ward's query cell: the one most of its cells are in."""
    c = cells.dropna(subset=["ward_id"])
    return c.groupby("ward_id")["query_cell"].agg(lambda s: s.mode().iloc[0])


def ward_rain_fn(imd: pd.DataFrame, wards: pd.Series):
    """rain(day) -> IMD rain per ward for the IMD day `day`, as models.flood expects."""
    table = imd.pivot_table(index="day", columns="query_cell", values="rain_mm", aggfunc="first")
    lookup = {d: row for d, row in table.iterrows()}

    def rain(day: date) -> pd.Series | None:
        row = lookup.get(day)
        if row is None:
            return None
        values = row.reindex(wards.to_numpy()).to_numpy(dtype=float)
        if np.isnan(values).any():
            return None
        return pd.Series(values, index=wards.index, dtype=float)

    return rain


def ward_flood_v1(cells: pd.DataFrame, imd: pd.DataFrame, days) -> Grid:
    """Mumbai flood model v1 (Stage 5 XGBoost, registered 'flood' v1) per ward, on IMD rain at
    the ward's query cell; the level from the Stage 6 probability bands."""
    from models import flood, risk

    model, meta = flood.load_final()
    wards = ward_query_cells(cells)
    rain = ward_rain_fn(imd, wards)
    grid = pd.DataFrame(
        [(d.date(), w) for d in days for w in wards.index], columns=["date", "ward_id"]
    )
    table = flood.build(grid, rain=rain)
    prob = pd.Series(np.nan, index=pd.MultiIndex.from_frame(grid))
    if len(table):
        p = model.predict_proba(table[meta["features"]])[:, 1]
        prob.loc[list(zip(table["date"], table["ward_id"], strict=True))] = p
    wide = prob.unstack("ward_id").reindex(index=days.date, columns=wards.index)
    p = wide.to_numpy(float)
    edges = sorted(b for b, _ in risk.SEVERITY_BANDS)
    band = np.where(np.isnan(p), np.nan, np.searchsorted(edges, np.nan_to_num(p), side="right"))
    return _grid(
        "ward_flood_v1",
        "flood",
        days,
        list(wards.index),
        band,
        p,
        cells,
        "ward_id",
        np.zeros(len(cells), dtype=int),
        ["Trained on every labelled Mumbai flood day (2005-2025): in-sample here."],
    )


def flood_v2(cells: pd.DataFrame, imd: pd.DataFrame, days) -> Grid:
    """Mumbai flood model v2 (Stage 31) per query cell: the day part's probability from IMD
    rain, the two IMD days before and the tide, cut into levels; the cell part's HAND steps."""
    from models import flood_v2 as v2

    model = v2.load()
    rf = v2.rain_features(imd, days)
    units = list(rf["rain_mm"].columns)
    tide = v2.tide_highs(days).reindex(days).to_numpy(float)
    values = {
        "rain_mm": rf["rain_mm"].to_numpy(float),
        "prior2_mm": rf["prior2_mm"].to_numpy(float),
        "tide_high_m": np.repeat(tide[:, None], len(units), axis=1),
    }
    p = v2.probability(model, values)
    hs = model["hand_steps"]
    train = model["training"]
    return _grid(
        "flood_v2",
        "flood",
        days,
        units,
        v2.band(p, model["levels"]),
        p,
        cells,
        "query_cell",
        v2.steps(cells["hand_p10_m"], hs["h0"], hs["h1"]),
        [
            f"Fitted on June-September {train['period'][0][:4]}-{train['period'][1][:4]} only "
            f"({train['flood_days']} reported flood days): out of sample on the test set."
        ],
    )


def landslide_daily(imd: pd.DataFrame, era5: pd.DataFrame, source: str) -> pd.DataFrame:
    """The daily rain table the Stage 32a model reads: IMD days, or ERA5 IST days with all 24
    hours."""
    if source == "imd":
        return imd
    full = era5[era5["hours"] >= 24]
    return full[["query_cell", "day", "rain_mm"]]


def landslide_v2(pack: str, cells: pd.DataFrame, daily: pd.DataFrame, days) -> Grid:
    """Landslide model v2 (Stage 32a): the chance from rain against the cell's own normal, by
    the model fitted **without this pack** (region holdout), minus the Stage 29 slope step."""
    from models import landslide_v2 as v2

    model = v2.load()
    fold = model["folds"][pack]
    source = model["sources"][pack]
    s = v2.sums(daily, source, days)
    r = v2.ratios(s, v2.normals_frame(model, pack))
    p = v2.probability(fold, {k: v.to_numpy(float) for k, v in r.items()})
    return _grid(
        "landslide_v2",
        "landslide",
        days,
        list(s["rain3"].columns),
        monotone_band(p, fold["levels"]),
        p,
        cells,
        "query_cell",
        landslide_step(cells["slope_mean_deg"]),
        [
            f"Region holdout: scored by the model fitted on {', '.join(fold['packs'])} "
            f"({source.upper()} rain against each cell's 2000-2014 normal)."
        ],
    )


def local_p99(pack: str, cells: pd.DataFrame, daily: pd.DataFrame, days) -> Grid:
    """Untrained yardstick for Stage 32a: three-day rain against the cell's own 95th / 99th /
    1.5 x 99th percentile (2000-2014), minus the Stage 29 slope step. No labels are used."""
    from models import landslide_v2 as v2

    model = v2.load()
    source = model["sources"][pack]
    s = v2.sums(daily, source, days)
    norm = v2.normals_frame(model, pack)
    ratio = (s["rain3"] / norm.reindex(s["rain3"].columns)["p99_3"].to_numpy()).to_numpy(float)
    return _grid(
        "local_p99",
        "landslide",
        days,
        list(s["rain3"].columns),
        v2.local_band(s, norm),
        ratio,
        cells,
        "query_cell",
        landslide_step(cells["slope_mean_deg"]),
        [f"{source.upper()} three-day rain against the cell's own 2000-2014 percentiles."],
    )


def monotone_band(p, cuts: dict) -> np.ndarray:
    from models import monotone

    return monotone.band(p, cuts)


def ward_landslide_v1(cells: pd.DataFrame, imd: pd.DataFrame, days) -> Grid:
    """Mumbai landslide risk v1 (Stage 15) per ward: three-day IMD rain at the ward's query cell
    against the trigger levels, stepped down by the ward's susceptibility class."""
    from models import landslide_risk as lr

    limits = lr.load()["limits"]
    classes = lr.ward_classes()
    wards = ward_query_cells(cells)
    rain = ward_rain_fn(imd, wards)
    band = np.full((len(days), len(wards)), np.nan)
    score = np.full_like(band, np.nan)
    for i, d in enumerate(days.date):
        r3 = lr.ward_rain(d, rain)
        if r3 is None:
            continue
        for j, w in enumerate(wards.index):
            v = float(r3[w])
            score[i, j] = v
            band[i, j] = max(0, lr.rain_level(v, limits) - lr.STEP_DOWN[classes.get(w, "low")])
    return _grid(
        "ward_landslide_v1",
        "landslide",
        days,
        list(wards.index),
        band,
        score,
        cells,
        "ward_id",
        np.zeros(len(cells), dtype=int),
        [
            "Its rain levels were fitted on Maharashtra landslides of 2007-2017, Mumbai's "
            "among them: in-sample for Mumbai."
        ],
    )


def day_index(days) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(sorted({pd.Timestamp(d) for d in days}))


def around(days, back: int = 0, ahead: int = 0) -> list[date]:
    return sorted({d + timedelta(days=k) for d in days for k in range(-back, ahead + 1)})
