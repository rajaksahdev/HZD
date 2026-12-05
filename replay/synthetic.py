"""Synthetic scenarios (Stage 29a): a real event's rain changed in a known way (pure).

- scale: every rain hour times a factor ("what if it had rained 1.5 times as hard").
- shift_days: the weather arrives N days later (N >= 0, so no future data is ever used).
- shift_dir: the weather moves one query cell (about 20 km at res 5) towards a compass
  direction: each cell takes the rain of its neighbour on the opposite side; a cell whose
  neighbour is outside the pack keeps its own rain.

A replay with any of these is `synthetic` and, like every replay, TEST. It tests the pipeline
against a known answer (twice the rain cannot lower a level) and is never a training example.
"""

import math
from datetime import timedelta

import h3
import pandas as pd

BEARINGS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}


def scale(hours: pd.DataFrame, factor: float) -> pd.DataFrame:
    if factor <= 0:
        raise ValueError("scale must be positive")
    return hours.assign(precip_mm=hours["precip_mm"] * factor)


def shift_time(hours: pd.DataFrame, days: int) -> pd.DataFrame:
    if days < 0:
        raise ValueError("shift_days must be 0 or more: a negative shift would use the future")
    return hours.assign(time=hours["time"] + timedelta(days=days))


def _bearing(a: str, b: str) -> float:
    (lat1, lon1), (lat2, lon2) = h3.cell_to_latlng(a), h3.cell_to_latlng(b)
    dx = (lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return math.degrees(math.atan2(dx, lat2 - lat1)) % 360


def upwind(cells: list[str], direction: str) -> dict[str, str]:
    """cell -> the neighbour whose rain it takes when the weather moves towards `direction`."""
    if direction not in BEARINGS:
        raise ValueError(f"direction must be one of {', '.join(BEARINGS)}")
    source_bearing = (BEARINGS[direction] + 180) % 360
    known = set(cells)
    out = {}
    for cell in cells:
        ring = [n for n in h3.grid_ring(cell, 1) if n in known]
        if not ring:
            out[cell] = cell
            continue
        diff = [abs((_bearing(cell, n) - source_bearing + 180) % 360 - 180) for n in ring]
        best = min(range(len(ring)), key=diff.__getitem__)
        out[cell] = ring[best] if diff[best] <= 45 else cell
    return out


def shift_space(hours: pd.DataFrame, direction: str) -> pd.DataFrame:
    mapping = upwind(sorted(hours["query_cell"].unique()), direction)
    parts = [
        hours[hours["query_cell"] == src].assign(query_cell=cell) for cell, src in mapping.items()
    ]
    return pd.concat(parts, ignore_index=True) if parts else hours
