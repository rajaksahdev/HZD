"""Stage 15: landslide risk per ward from susceptibility and three-day rain. Offline."""

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from api.schemas import Hazard, Severity, Trust
from models import landslide_risk as lr

LIMITS = {"yellow": 100.0, "orange": 200.0, "red": 300.0}


def test_levels_step_down_with_lower_susceptibility():
    assert lr.level(99, "high", LIMITS) == Severity.GREEN
    assert lr.level(100, "high", LIMITS) == Severity.YELLOW
    assert lr.level(250, "high", LIMITS) == Severity.ORANGE
    assert lr.level(300, "high", LIMITS) == Severity.RED
    assert lr.level(300, "moderate", LIMITS) == Severity.ORANGE
    assert lr.level(250, "moderate", LIMITS) == Severity.YELLOW
    assert lr.level(300, "low", LIMITS) == Severity.YELLOW
    assert lr.level(250, "low", LIMITS) == Severity.GREEN


def test_susceptibility_classes_follow_stage_10_shares():
    assert lr.susceptibility_class(0.97) == "high"
    assert lr.susceptibility_class(0.90) == "high"
    assert lr.susceptibility_class(0.85) == "moderate"
    assert lr.susceptibility_class(0.5) == "low"


def test_share_below_is_the_share_of_landslides_with_no_more_rain():
    events = [10.0, 50.0, 120.0, 300.0]
    assert lr.share_below(5, events) == 0
    assert lr.share_below(120, events) == 0.75  # 10, 50 and 120 mm
    assert lr.share_below(1000, events) == 1
    assert lr.share_below(50, []) == 0


def test_fit_puts_levels_at_the_rain_half_a_quarter_and_a_tenth_of_landslides_had():
    days = [date(2010, 7, 1) + timedelta(days=i) for i in range(100)]
    rain = pd.DataFrame({"date": days, "rain3": [float(i) for i in range(1, 101)]})
    model = lr.fit(rain)
    assert model["limits"]["yellow"] == pytest.approx(50.5, abs=0.05)
    assert model["limits"]["orange"] == pytest.approx(75.25, abs=0.05)
    assert model["limits"]["red"] == pytest.approx(90.1, abs=0.05)
    assert model["events"] == 100 and model["years"] == [2010, 2010]


def test_event_rain_sums_the_day_before_of_and_after(monkeypatch):
    series = pd.Series(
        [1.0, 10.0, 20.0, 40.0, 2.0], index=pd.date_range("2013-07-08", periods=5, freq="D")
    )
    monkeypatch.setattr(lr, "cell_series", lambda year, lat, lon: series)
    events = pd.DataFrame(
        {
            "date": [date(2013, 7, 10)],
            "lat": [19.02],
            "lon": [72.87],
            "trigger": ["downpour"],
            "title": ["Antop Hill"],
        }
    )
    row = lr.event_rain(events).iloc[0]
    assert (row["day_before"], row["day_of"], row["day_after"]) == (10, 20, 40)
    assert row["rain3"] == 70


def test_ward_rain_needs_all_three_windows():
    day = date(2021, 7, 18)
    full = {day + timedelta(days=k): pd.Series({"S": 100.0, "A": 10.0}) for k in (-1, 0, 1)}
    assert lr.ward_rain(day, full.get).to_dict() == {"S": 300.0, "A": 30.0}
    partial = dict(full)
    partial.pop(day + timedelta(days=1))
    assert lr.ward_rain(day, partial.get) is None


class FakeRain:
    """Stands in for risk.RainInputs: 120 mm a day in S, 5 mm in A."""

    def __init__(self, day, mode):
        self.day, self.mode = day, mode

    def __call__(self, window):
        return pd.Series({"S": 120.0, "A": 5.0, "E": 120.0})

    def data_time(self):
        return datetime(2021, 7, 19, 3, 0, tzinfo=UTC)

    def describe(self):
        return "17 Jul IMD, 18 Jul IMD, 19 Jul IMD"

    def trust(self):
        return None


def test_a_run_rates_each_ward_and_is_marked_test(monkeypatch):
    lr.load.cache_clear()
    monkeypatch.setattr(lr, "load", lambda: {"limits": LIMITS, "event_rain": [50, 150, 400]})
    monkeypatch.setattr(lr, "ward_classes", lambda: pd.Series({"S": "high", "E": "moderate"}))
    monkeypatch.setattr(lr.risk, "RainInputs", FakeRain)
    monkeypatch.setattr(lr.registry, "label", lambda name, short=None: f"{short} v1")
    now = datetime(2021, 7, 19, 6, 0, tzinfo=UTC)
    result = lr.compute(date(2021, 7, 18), "observed", now=now)
    rows = {r.ward_id: r for r in result["risks"]}
    assert rows["S"].hazard == Hazard.LANDSLIDE and rows["S"].value == 360
    assert rows["S"].severity == Severity.RED and rows["S"].unit == lr.UNIT
    assert rows["E"].severity == Severity.ORANGE  # moderate: one level lower
    assert rows["A"].severity == Severity.GREEN  # 15 mm, and a low ward (not in the classes)
    assert rows["S"].probability == pytest.approx(2 / 3, abs=1e-4) and rows["S"].trust == Trust.HIGH
    run = result["run"]
    assert run["is_test"] and run["run_id"].startswith("landslide-observed-20210718-")
    assert run["model"] == "landslide_xgb v1 + trigger v1" and len(run["model"]) <= 64
    assert run["rain_source"] == "observed" and "100 / 200 / 300 mm" in run["note"]


def test_saving_the_same_levels_keeps_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "TRIGGER_PATH", tmp_path / "trigger.json")
    first = {"created_at": "t1", "limits": LIMITS}
    assert lr.save(first) == first
    assert lr.save({"created_at": "t2", "limits": LIMITS})["created_at"] == "t1"
    changed = {"created_at": "t3", "limits": {**LIMITS, "red": 310.0}}
    assert lr.save(changed)["created_at"] == "t3"
    lr.load.cache_clear()
