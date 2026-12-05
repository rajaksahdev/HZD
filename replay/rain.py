"""What rain a replay may know at its issue time, per query cell and IST day (pure).

As-of rule:
- Observed rain: hours ending at or before the issue time. ERA5 stands in for what a real
  system would have from gauges and radar; it is finished about 5 days late, so a live system
  could not use it this way (said in docs/replay_cells.md).
- Forecast rain: hours ending after the issue time, from the latest model run issued at least
  FORECAST_LAG before it (a run needs hours to compute and publish).
In 'observed_as_forecast' mode the forecast hours are the observed ERA5 hours: a perfect
forecast, for years without archived runs. It measures no lead time.

Days are IST calendar days (00:00 to 24:00 IST), like the event labels. An hour belongs to the
day in which it ends (rain is the sum over the hour before the stated time).
"""

from datetime import UTC, date, datetime, time, timedelta

import pandas as pd

IST = timedelta(hours=5, minutes=30)
FORECAST_LAG = timedelta(hours=6)
HOURS_PER_DAY = 24


def ist_day_start(day: date) -> datetime:
    """00:00 IST of a day, in UTC."""
    return datetime.combine(day, time(0), tzinfo=UTC) - IST


def ist_day(t: datetime) -> date:
    """The IST day an hour ending at `t` belongs to."""
    return (t.astimezone(UTC) + IST - timedelta(microseconds=1)).date()


def forecast_cutoff(issued: datetime) -> datetime:
    return issued - FORECAST_LAG


def daily(
    observed: pd.DataFrame, forecast: pd.DataFrame, issued: datetime, days: list[date]
) -> pd.DataFrame:
    """Hourly rows (query_cell, time UTC, precip_mm) -> one row per query cell and day with
    observed_mm (hours <= issued), forecast_mm (hours > issued) and missing_hours."""
    obs = observed[observed["time"] <= issued].assign(part="observed")
    fc = forecast[forecast["time"] > issued].assign(part="forecast")
    hours = pd.concat([obs, fc], ignore_index=True)
    hours = hours[hours["precip_mm"].notna()]
    hours["day"] = [ist_day(t) for t in hours["time"]]
    hours = hours[hours["day"].isin(days)]
    hours = hours.drop_duplicates(["query_cell", "time"])
    cells = sorted(set(observed["query_cell"]) | set(forecast["query_cell"]))
    grid = pd.MultiIndex.from_product([cells, days], names=["query_cell", "day"])
    sums = hours.pivot_table(index=["query_cell", "day"], columns="part", values="precip_mm",
                             aggfunc="sum", fill_value=0.0)  # fmt: skip
    counts = hours.groupby(["query_cell", "day"]).size()
    out = pd.DataFrame(index=grid)
    out["observed_mm"] = sums.get("observed", pd.Series(dtype=float)).reindex(grid).fillna(0.0)
    out["forecast_mm"] = sums.get("forecast", pd.Series(dtype=float)).reindex(grid).fillna(0.0)
    out["missing_hours"] = HOURS_PER_DAY - counts.reindex(grid).fillna(0).astype(int)
    out["rain_mm"] = out["observed_mm"] + out["forecast_mm"]
    return out.reset_index()


def three_day(table: pd.DataFrame, days: list[date]) -> pd.DataFrame:
    """Add rain3_mm: the day's rain plus the two days before it (those must be in `days`)."""
    t = table.sort_values(["query_cell", "day"]).copy()
    t["rain3_mm"] = t.groupby("query_cell")["rain_mm"].transform(
        lambda s: s.rolling(3, min_periods=3).sum()
    )
    return t
