"""Landslide risk per ward (Stage 15): where landslides are likely (Stage 10 susceptibility)
times when (three-day rain, with thresholds learned from the rain that came with catalogued
landslides). Written to PostGIS as a risk run, like flood and heat.

Trigger    The NASA Global Landslide Catalog events in the Stage 10 area whose trigger is rain
           (downpour, continuous rain, rain, monsoon) and whose place is known to 10 km or better
           (an IMD cell is 25 km). For each, IMD rain at its 0.25 degree cell over three IMD days:
           the day before the reported date, the date, and the day after. An IMD day ends at
           08:30 IST, so the day after covers the daytime of the reported date; the window can
           also take in up to a day of rain after the landslide, since the catalogue gives only a
           date.
Levels     Three-day rain at or above the amount that half, a quarter and a tenth of those
           landslides came with: yellow, orange, red, in wards whose Stage 10 susceptibility is
           high. One level lower in moderate wards, two lower in low ones.
           (First design: yellow at the amount 90% of landslides reached. That amount fell on 44%
           of June-September windows, so every hilly ward would be yellow on almost every other
           monsoon day; the levels were moved up one step before the checks below were run.)
Wards      Susceptibility class from the ward's most susceptible 1 km cell in Stage 10's held-out
           run: high in the top 10% of land in its fold, moderate in the top 20% (the two
           shares Stage 10 scored recall on), low below.
Probability  The share of the catalogued landslides that came with no more three-day rain
           than the ward has: how far into landslide rain the ward is, not the chance of a
           landslide. Impact uses it as the weight on people near hillsides (Stage 12).
Checks     Two deadly Mumbai landslides reported in the news and outside the catalogue's years
           (2007-2017), run as hindcasts: 26 July 2005 (Saki Naka) and 18 July 2021 (Chembur and
           Vikhroli).

python -m models.landslide_risk --fetch                              IMD years of the catalogue
python -m models.landslide_risk --thresholds --report docs/landslide_risk.md
python -m models.landslide_risk --date 2021-07-18 --rain observed    a hindcast (TEST)

A run with orange or red wards also computes routes that keep off roads below hillsides.
python -m models.landslide_risk --date today                         TEST unless --live
"""

import argparse
import json
import sys
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache

import numpy as np
import pandas as pd

from api.config import settings
from api.schemas import Hazard, Severity, Trust, WardRisk
from models import flood, impact, landslide, registry, risk
from pipelines.sources import imd

RAIN_TRIGGERS = ("downpour", "continuous_rain", "rain", "monsoon")
GOOD_ENOUGH = ("exact", "1km", "5km", "10km")  # finer than an IMD cell (25 km)
WINDOW = (-1, 0, 1)  # IMD days around the reported date
WINDOW_NAMES = ("day_before", "day_of", "day_after")
LEVEL_SHARES = {"yellow": 0.50, "orange": 0.25, "red": 0.10}  # landslides with at least this rain
FIRST_DESIGN_SHARE = 0.90  # the yellow share first planned; reported, not used
SUSCEPTIBILITY = ((0.90, "high"), (0.80, "moderate"))  # held-out percentile of the ward's top cell
STEP_DOWN = {"high": 0, "moderate": 1, "low": 2}
LEVELS = [Severity.GREEN, Severity.YELLOW, Severity.ORANGE, Severity.RED]
MONSOON = (6, 9)  # June to September
SEASONS = range(2019, 2026)  # IMD on disk at the wards (Stages 1 and 11)
CHECKS = {  # news reports outside the catalogue; wards around the places named
    date(2005, 7, 26): ("Saki Naka, between Kurla and Andheri East", ["L", "K-E"]),
    date(2021, 7, 18): ("Chembur and Vikhroli", ["M-W", "M-E", "S"]),
}
UNIT = "mm in 3 days"
TRUST_OBSERVED = Trust.HIGH
TRIGGER_PATH = settings.processed_dir / "models" / "landslide_trigger.json"


# --- Rain at the catalogued landslides ------------------------------------------------------


def trigger_events() -> pd.DataFrame:
    table = landslide.glc_events()
    keep = table["trigger"].isin(RAIN_TRIGGERS) & table["accuracy"].isin(GOOD_ENOUGH)
    return table[keep].sort_values("date").reset_index(drop=True)


def fetch(events: pd.DataFrame) -> list[int]:
    """Download the IMD years the events need (one all-India file per year)."""
    years = sorted({d.year for d in events["date"]})
    for year in years:
        imd.fetch(date(year, 6, 1))
    return years


@lru_cache(maxsize=32)
def imd_year(year: int):
    data = imd._open(date(year, 6, 1))
    if data is None:
        raise FileNotFoundError(f"IMD {year} missing. Run: python -m models.landslide_risk --fetch")
    rain = data["rain"].load()
    return rain.where(rain >= 0)


def cell_series(year: int, lat: float, lon: float) -> pd.Series:
    """Daily IMD rain (mm) for one year at the 0.25 degree cell holding a point."""
    return imd_year(year).sel(lat=lat, lon=lon, method="nearest").to_series()


def three_day(series: pd.Series) -> pd.Series:
    """Rain over the IMD days before, on and after each date."""
    return series.rolling(len(WINDOW), center=True).sum()


def event_rain(events: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for e in events.itertuples():
        series = cell_series(e.date.year, e.lat, e.lon)
        days = [pd.Timestamp(e.date + timedelta(days=k)) for k in WINDOW]
        values = [series.get(d, np.nan) for d in days]
        rows.append(
            {
                "date": e.date,
                "lat": e.lat,
                "lon": e.lon,
                "trigger": e.trigger,
                "title": e.title,
                **dict(zip(WINDOW_NAMES, values, strict=True)),
                "rain3": float(np.sum(values)) if np.isfinite(values).all() else np.nan,
            }
        )
    return pd.DataFrame(rows)


def background(events: pd.DataFrame) -> pd.Series:
    """Three-day rain over every June-September window at the events' cells, in the events'
    years: how often the thresholds are reached without a reported landslide."""
    cells = events.assign(lat=events["lat"].round(2), lon=events["lon"].round(2))
    cells = cells.drop_duplicates(["lat", "lon"])
    years = sorted({d.year for d in events["date"]})
    out = []
    for year in years:
        for c in cells.itertuples():
            r3 = three_day(cell_series(year, c.lat, c.lon))
            out.append(r3[(r3.index.month >= MONSOON[0]) & (r3.index.month <= MONSOON[1])])
    return pd.concat(out).dropna()


def fit(rain: pd.DataFrame) -> dict:
    values = np.sort(rain["rain3"].dropna().to_numpy())
    limits = {k: round(float(np.quantile(values, 1 - s)), 1) for k, s in LEVEL_SHARES.items()}
    return {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "limits": limits,
        "level_shares": LEVEL_SHARES,
        "event_rain": [round(float(v), 1) for v in values],
        "events": int(len(values)),
        "years": [int(min(d.year for d in rain["date"])), int(max(d.year for d in rain["date"]))],
        "window": "IMD days before, on and after the reported date (mm)",
        "susceptibility": {k: v for v, k in SUSCEPTIBILITY},
    }


def save(model: dict) -> dict:
    """Write the levels, unless only the time would change: then the saved file (and its model
    version) stays as it is. Returns what is on disk."""
    if TRIGGER_PATH.exists():
        old = json.loads(TRIGGER_PATH.read_text(encoding="utf-8"))
        if {**old, "created_at": None} == {**model, "created_at": None}:
            return old
    TRIGGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    TRIGGER_PATH.write_text(json.dumps(model, indent=1), encoding="utf-8")
    load.cache_clear()
    return model


@lru_cache(maxsize=1)
def load() -> dict:
    if not TRIGGER_PATH.exists():
        raise FileNotFoundError(
            f"{TRIGGER_PATH} not found. Run: python -m models.landslide_risk --thresholds"
        )
    return json.loads(TRIGGER_PATH.read_text(encoding="utf-8"))


# --- Levels ---------------------------------------------------------------------------------


def susceptibility_class(percentile: float) -> str:
    for floor, name in SUSCEPTIBILITY:
        if percentile >= floor:
            return name
    return "low"


@lru_cache(maxsize=1)
def ward_classes() -> pd.Series:
    if not landslide.WARDS_PATH.exists():
        raise FileNotFoundError(
            f"{landslide.WARDS_PATH} not found. Run: python -m models.landslide --report ..."
        )
    table = pd.read_csv(landslide.WARDS_PATH).set_index("ward_id")
    return table["top_percentile"].map(susceptibility_class)


def rain_level(rain3: float, limits: dict) -> int:
    """0 green, 1 yellow, 2 orange, 3 red, from three-day rain alone."""
    return sum(rain3 >= limits[k] for k in ("yellow", "orange", "red"))


def level(rain3: float, klass: str, limits: dict) -> Severity:
    return LEVELS[max(0, rain_level(rain3, limits) - STEP_DOWN[klass])]


def share_below(rain3: float, event_values: list[float]) -> float:
    """Share of the catalogued landslides that came with no more three-day rain than this."""
    values = np.asarray(event_values)
    return float((values <= rain3).mean()) if len(values) else 0.0


# --- The run --------------------------------------------------------------------------------


def ward_rain(day: date, rain) -> pd.Series | None:
    """Three-day rain per ward: IMD windows ending 08:30 IST on day-1, day and day+1."""
    parts = [rain(day + timedelta(days=k)) for k in WINDOW]
    if any(p is None for p in parts):
        return None
    return sum(parts)


def compute(day: date, mode: str, now: datetime | None = None, live: bool = False) -> dict:
    now = now or datetime.now(UTC)
    trigger = load()
    classes = ward_classes()
    rain = risk.RainInputs(day, mode)
    rain3 = ward_rain(day, rain)
    if rain3 is None:
        sources = "imd" if mode == "observed" else "imd,openmeteo"
        raise RuntimeError(
            f"rain missing for the three days around {day}. Run first: python -m pipelines.run "
            f"--start {day - timedelta(days=1)} --end {day + timedelta(days=1)} --sources {sources}"
        )
    trust = rain.trust() if mode == "forecast" else None
    run_id = f"landslide-{mode}-{day:%Y%m%d}-{now:%Y%m%dT%H%M%SZ}"
    valid_from, valid_to = risk.valid_window(day)
    data_time = rain.data_time()
    age = max(0, int((now - data_time).total_seconds() // 60))
    risks = []
    for ward in rain3.index:
        klass = classes.get(ward, "low")
        value = float(rain3[ward])
        if trust is not None:
            ward_trust = trust[ward]
        else:
            ward_trust = TRUST_OBSERVED if mode == "observed" else Trust.LOW
        risks.append(
            WardRisk(
                ward_id=ward,
                hazard=Hazard.LANDSLIDE,
                valid_from=valid_from,
                valid_to=valid_to,
                probability=round(share_below(value, trigger["event_rain"]), 4),
                severity=level(value, klass, trigger["limits"]),
                trust=ward_trust,
                run_id=run_id,
                data_age_minutes=age,
                value=round(value, 1),
                unit=UNIT,
            )
        )
    limits = trigger["limits"]
    model = registry.label("landslide", "landslide_xgb") + " + "
    model += registry.label("landslide_trigger", "trigger")
    note = (
        f"Rain inputs: {rain.describe()}. Three-day rain levels {limits['yellow']:.0f} / "
        f"{limits['orange']:.0f} / {limits['red']:.0f} mm in high-susceptibility wards, one "
        "level lower in moderate and two in low ones."
    )
    if mode == "forecast":
        note += " " + risk.trust_note(trust)
    run = {
        "run_id": run_id,
        "issued_at": now,
        "data_time": data_time,
        "rain_source": mode,
        "model": model[:64],
        "is_test": not (live and mode == "forecast"),
        "note": note[:500],
    }
    return {"run": run, "risks": risks}


# --- Report ---------------------------------------------------------------------------------


def season_days(limits: dict) -> pd.DataFrame:
    """Per ward and level, the June-September days a season in SEASONS reaching it (observed
    IMD rain at the ward)."""
    classes = ward_classes()
    rows = []
    for year in SEASONS:
        days = pd.date_range(f"{year}-06-01", f"{year}-09-30").date
        for day in days:
            rain3 = ward_rain(day, flood.imd_at_wards)
            if rain3 is None:
                continue
            for ward, value in rain3.items():
                rows.append(
                    {
                        "year": year,
                        "ward_id": ward,
                        "level": level(float(value), classes.get(ward, "low"), limits).value,
                    }
                )
    return pd.DataFrame(rows)


def check_rows(limits: dict, event_values: list[float]) -> list[dict]:
    classes = ward_classes()
    out = []
    for day, (place, wards) in CHECKS.items():
        rain3 = ward_rain(day, flood.imd_at_wards)
        for ward in wards:
            value = None if rain3 is None else float(rain3[ward])
            out.append(
                {
                    "date": day,
                    "place": place,
                    "ward_id": ward,
                    "class": classes.get(ward, "low"),
                    "rain3": value,
                    "share": None if value is None else share_below(value, event_values),
                    "level": None
                    if value is None
                    else level(value, classes.get(ward, "low"), limits).value,
                }
            )
    return out


def _row(cells: list) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def report(model: dict, rain: pd.DataFrame, bg: pd.DataFrame, days: pd.DataFrame, checks) -> str:
    limits = model["limits"]
    first = float(np.quantile(model["event_rain"], 1 - FIRST_DESIGN_SHARE))
    exceed = {k: float((bg >= v).mean()) for k, v in limits.items()}
    seen = {k: (rain["rain3"] >= v).mean() for k, v in limits.items()}
    classes = ward_classes()
    lines = [
        "# Landslide risk per ward: susceptibility and a rain trigger",
        "",
        "Generated by `python -m models.landslide_risk --thresholds --report "
        "docs/landslide_risk.md`. Do not edit by hand.",
        "",
        "## Result",
        "",
        f"- **Levels** (three-day rain, high-susceptibility wards): yellow from "
        f"{limits['yellow']:.0f} mm, orange from {limits['orange']:.0f} mm, red from "
        f"{limits['red']:.0f} mm: the rain that half, a quarter and a tenth of {model['events']} "
        f"catalogued landslides ({model['years'][0]}-{model['years'][1]}) came with. One level "
        "lower in moderate wards, two lower in low ones.",
        f"- **How often without a reported landslide:** June-September three-day windows at the "
        f"same cells and years reached those amounts {exceed['yellow']:.1%}, "
        f"{exceed['orange']:.1%} and {exceed['red']:.1%} of the time, against "
        f"{seen['yellow']:.0%}, {seen['orange']:.0%} and {seen['red']:.0%} of landslides. Rain at "
        f"the yellow level is {seen['yellow'] / exceed['yellow']:.1f} times as common around a "
        f"landslide as on an ordinary monsoon day; at red, "
        f"{seen['red'] / exceed['red']:.1f} times. A real but weak signal: most heavy-rain days "
        "bring no reported landslide, and some landslides come with little rain.",
        "- **First design changed:** yellow was planned at the rain 90% of landslides reached "
        f"({first:.0f} mm), reached on {(bg >= first).mean():.0%} of monsoon windows. The levels "
        "were moved up one step before the two checks below were run.",
    ]
    mean_days = days.groupby(["ward_id", "year", "level"]).size().unstack(fill_value=0)
    per_ward = mean_days.groupby("ward_id").mean()
    high = [w for w in per_ward.index if classes.get(w) == "high"]
    if high:
        typical = per_ward.loc[high].mean()
        lines.append(
            f"- **Days a season, high-susceptibility wards** (IMD at the wards, June-September "
            f"{SEASONS[0]}-{SEASONS[-1]}): on average "
            + ", ".join(f"{typical.get(k, 0):.1f} {k}" for k in ("yellow", "orange", "red"))
            + " days of 122."
        )
    lines += [
        "- **Checks** (news reports outside the catalogue's years, not used to set the levels):",
    ]
    for c in checks:
        if c["rain3"] is None:
            lines.append(f"  - {c['date']:%d %b %Y}, ward {c['ward_id']}: no IMD rain on disk.")
        else:
            lines.append(
                f"  - {c['date']:%d %b %Y} ({c['place']}), ward {c['ward_id']} "
                f"({c['class']} susceptibility): {c['rain3']:.0f} mm in three days, at or "
                f"above the rain of {c['share']:.0%} of catalogued landslides; level "
                f"**{c['level']}**."
            )
    lines += [
        "  Both were among the wettest days on record in Mumbai, so any rain rule flags them. "
        "They show that the levels reach red when they should, not that they tell landslide "
        "days from other wet days.",
        "",
        "## Setup",
        "",
        f"- **Landslides:** NASA Global Landslide Catalog events in the Stage 10 area "
        f"(72.75-73.85 E, 17.8-19.8 N) triggered by rain ({', '.join(RAIN_TRIGGERS)}) and "
        f"located to 10 km or better: {model['events']}. A news catalogue: it reports "
        "landslides that hit homes, roads and railways.",
        "- **Rain:** IMD gridded daily rain (0.25 degree) at each landslide's cell, summed over "
        "the IMD days before, on and after the reported date. IMD days end at 08:30 IST, so this "
        "covers about 08:30 two days before to 08:30 the day after: the whole reported day, "
        "and possibly some rain after the landslide.",
        "- **A run** sums the same three IMD windows at each ward's point (Stage 6 rain: "
        "observed IMD, or the corrected forecast for windows not yet observed). Ward rain is "
        "interpolated from the 0.25 degree grid, which smooths the peaks a little against the "
        "cell values the levels were set on.",
        "- **Susceptibility classes** (Stage 10, held-out percentile of the ward's most "
        "susceptible 1 km cell): high from the top 10% of land, moderate from the top 20%.",
        "",
        "| Class | Wards |",
        "| --- | --- |",
    ]
    for name in ("high", "moderate", "low"):
        wards = sorted(classes[classes == name].index)
        lines.append(_row([name, ", ".join(wards) or "none"]))
    lines += [
        "",
        "## Rain at the catalogued landslides",
        "",
        "| Date | Place | Day before | Date | Day after | Three days |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rain.sort_values("date").itertuples():
        lines.append(
            _row(
                [
                    f"{r.date:%Y-%m-%d}",
                    str(r.title).replace("|", "/")[:60],
                    f"{r.day_before:.0f}",
                    f"{r.day_of:.0f}",
                    f"{r.day_after:.0f}",
                    f"{r.rain3:.0f}",
                ]
            )
        )
    lines += [
        "",
        f"## Days a season at each level ({SEASONS[0]}-{SEASONS[-1]}, June-September)",
        "",
        "| Ward | Class | Yellow | Orange | Red |",
        "| --- | --- | --- | --- | --- |",
    ]
    for ward in sorted(per_ward.index, key=lambda w: (STEP_DOWN[classes.get(w, "low")], w)):
        row = per_ward.loc[ward]
        lines.append(
            _row(
                [ward, classes.get(ward, "low")]
                + [f"{row.get(k, 0):.1f}" for k in ("yellow", "orange", "red")]
            )
        )
    lines += [
        "",
        "## Limits",
        "",
        "- The levels say how landslide-like the rain is in a ward that has hillsides, not the "
        "chance of a landslide: a news catalogue has no count of the slopes that held.",
        "- Three-day rain only. Longer wet spells, soil moisture, construction and drainage "
        "are not in it. Several low-rain events in the catalogue are walls or buildings giving "
        "way (Bhandup and Antop Hill, June 2010; Kalwa, August 2010), which rain cannot warn of.",
        "- Susceptibility is on 1 km cells, so a ward is high if any of its cells is; the "
        "impact counts only people within about 60 m of a hillside (slope 15 degrees or more on "
        "the DEM smoothed over 150 m, so towers do not count as hills).",
        "- No landslide alerts yet: the Stage 13 engine sends flood and heat alerts only. With "
        "no record of the slopes that held, no false-alarm target can be set.",
        "",
        "Catalogue citation: Kirschbaum, D. B. et al. (2010), A global landslide catalog for "
        "hazard applications, Natural Hazards 52. IMD gridded rainfall: Pai, D. S. et al. "
        "(2014), Mausam 65.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Landslide risk per ward (Stage 15).")
    parser.add_argument("--fetch", action="store_true", help="IMD years of the catalogue")
    parser.add_argument("--thresholds", action="store_true", help="learn the rain levels")
    parser.add_argument("--report", help="with --thresholds: write the Markdown report")
    parser.add_argument("--date", help="IST date for a run, YYYY-MM-DD or 'today'")
    parser.add_argument("--rain", choices=risk.MODES, default="forecast")
    parser.add_argument("--live", action="store_true", help="do not mark a forecast run TEST")
    args = parser.parse_args(argv)
    if not (args.fetch or args.thresholds or args.date):
        parser.error("give --fetch, --thresholds or --date")

    events = trigger_events()
    if args.fetch:
        print(f"{len(events)} rain-triggered landslides; IMD years {fetch(events)}")
    if args.thresholds:
        rain = event_rain(events)
        model = save(fit(rain))
        bg = background(events)
        limits = model["limits"]
        metrics = {f"limit_{k}_mm": v for k, v in limits.items()}
        metrics |= {f"background_share_{k}": float((bg >= v).mean()) for k, v in limits.items()}
        metrics["events"] = model["events"]
        print(f"{model['events']} landslides; levels {limits} mm in three days")
        if args.report:
            days = season_days(limits)
            text = report(model, rain, bg, days, check_rows(limits, model["event_rain"]))
            with open(args.report, "w", encoding="utf-8") as out:
                out.write(text)
            print(f"Wrote {args.report}")
        version = registry.log(
            "landslide_trigger",
            params={k: v for k, v in model.items() if k != "event_rain"},
            metrics=metrics,
            report=args.report,
        )
        print(f"Registered landslide_trigger v{version}")
    if args.date:
        today = datetime.now(risk.IST).date()
        day = today if args.date == "today" else date.fromisoformat(args.date)
        try:
            result = compute(day, args.rain, live=args.live)
        except (RuntimeError, FileNotFoundError) as exc:
            print(exc)
            return 1
        run_id = risk.save(result)
        counts = pd.Series([r.severity.value for r in result["risks"]]).value_counts().to_dict()
        values = [r.value for r in result["risks"]]
        print(f"Saved run {run_id} ({'TEST' if result['run']['is_test'] else 'LIVE'})")
        print(f"Three-day rain {min(values):.0f} to {max(values):.0f} mm; {counts}")
        hot = any(r.severity in impact.AVOID_LEVELS for r in result["risks"])
        if hot and impact.inputs_ready():  # routes that keep off roads below hillsides
            rows = impact.routes(impact.Inputs.load(), run_id)
            impact.save_routes(rows)
            print(impact.routes_summary(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
