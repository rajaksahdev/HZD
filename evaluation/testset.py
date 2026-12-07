"""The frozen test set: dates, seasons and the fingerprint of its labelled events."""

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd
import yaml

PATH = Path(__file__).parent / "testset.yaml"


@dataclass(frozen=True)
class TestSet:
    dev: tuple[date, date]
    test: tuple[date, date]
    season_months: tuple[int, int]
    hazards: dict[str, tuple[str, ...]]
    holdout_folds: tuple[str, ...]
    fingerprint: str | None
    test_event_days: dict

    def kind_to_hazard(self) -> dict[str, str]:
        return {k: h for h, kinds in self.hazards.items() for k in kinds}

    def in_test(self, day: date) -> bool:
        return self.test[0] <= day <= self.test[1]

    def in_season(self, day: date) -> bool:
        return self.season_months[0] <= day.month <= self.season_months[1]

    def season_days(self) -> list[date]:
        """Every June-September day of the test years."""
        out = []
        for year in range(self.test[0].year, self.test[1].year + 1):
            first = date(year, self.season_months[0], 1)
            last = date(year, self.season_months[1] + 1, 1)
            out += [d.date() for d in pd.date_range(first, last, inclusive="left")]
        return [d for d in out if self.in_test(d)]


def _date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def raw() -> dict:
    return yaml.safe_load(PATH.read_text(encoding="utf-8"))


def load() -> TestSet:
    r = raw()
    return TestSet(
        dev=(_date(r["dev"][0]), _date(r["dev"][1])),
        test=(_date(r["test"][0]), _date(r["test"][1])),
        season_months=tuple(r["season_months"]),
        hazards={h: tuple(k) for h, k in r["hazards"].items()},
        holdout_folds=tuple(r["holdout_folds"]),
        fingerprint=r.get("fingerprint"),
        test_event_days=r.get("test_event_days") or {},
    )


def fingerprint(events: pd.DataFrame, ts: TestSet) -> tuple[str, dict]:
    """sha256 over the labelled test-period events ("pack|day|hazard|event_id", sorted), and the
    distinct event days per pack and hazard. `events` has region_id, day, kind, event_id."""
    kinds = ts.kind_to_hazard()
    e = events[events["kind"].isin(kinds) & events["day"].notna()].copy()
    e = e[[ts.in_test(d) for d in e["day"]]]
    e["hazard"] = e["kind"].map(kinds)
    lines = sorted(
        f"{r.region_id}|{r.day.isoformat()}|{r.hazard}|{r.event_id}" for r in e.itertuples()
    )
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    days: dict[str, dict[str, int]] = {}
    for (pack, hazard), g in e.groupby(["region_id", "hazard"]):
        days.setdefault(pack, {})[hazard] = int(g["day"].nunique())
    return digest, days


def freeze(events: pd.DataFrame, reason: str | None = None) -> dict:
    """Write the fingerprint into testset.yaml. A second freeze needs a reason, kept in
    `changes`. The rest of the file is kept as written."""
    ts = load()
    digest, days = fingerprint(events, ts)
    text = PATH.read_text(encoding="utf-8")
    if ts.fingerprint and ts.fingerprint != digest and not reason:
        raise ValueError("the test set is frozen; pass --reason to change it on purpose")
    head = text.split("\nfingerprint:", 1)[0]
    r = raw()
    changes = list(r.get("changes") or [])
    if ts.fingerprint and ts.fingerprint != digest:
        changes.append({"on": date.today().isoformat(), "from": ts.fingerprint, "reason": reason})
    tail = yaml.safe_dump(
        {"fingerprint": digest, "test_event_days": days, "changes": changes},
        sort_keys=False,
        allow_unicode=True,
    )
    PATH.write_text(head + "\n" + tail, encoding="utf-8")
    return {"fingerprint": digest, "test_event_days": days}
