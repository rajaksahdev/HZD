"""The baseline risk rule per res-8 cell (Stage 29a): the yardstick later models must beat.

Flood: IMD's daily rain classes on the cell's day rain: heavy (64.5 mm) yellow, very heavy
(115.6 mm) orange, extremely heavy (204.5 mm) red. Then terrain: a cell whose low ground
(10th percentile HAND) is within LOW_LYING_M of the drainage keeps the level; up to HIGH_M it
drops one level; above that it gets no flood level. Cells without HAND keep the level.

Landslide: the Stage 15 three-day rain levels (124 / 222 / 313 mm: the rain that half, a
quarter and a tenth of 48 catalogued Maharashtra landslides came with), then slope: under
FLAT_DEG no landslide level, under STEEP_DEG one level lower, steeper keeps it. Cells without
slope drop one level. The levels were fitted in Maharashtra, not Uttarakhand.

Levels: 0 green, 1 yellow, 2 orange, 3 red.
"""

import numpy as np

FLOOD_MM = (64.5, 115.6, 204.5)
SLIDE_MM = (124.0, 222.0, 313.0)
LOW_LYING_M = 5.0  # as pipelines.static.LOW_LYING_M (Stage 3)
HIGH_M = 20.0
FLAT_DEG = 15.0  # as models.impact.HILL_SLOPE_DEG (Stage 12)
STEEP_DEG = 25.0


def band(value, edges) -> np.ndarray:
    """0-3: how many of the edges the value reaches. NaN -> 0."""
    v = np.nan_to_num(np.asarray(value, dtype=float), nan=-1.0)
    return np.searchsorted(np.asarray(edges), v, side="right").astype(int)


def flood_level(rain_mm, hand_p10_m) -> np.ndarray:
    level = band(rain_mm, FLOOD_MM)
    hand = np.asarray(hand_p10_m, dtype=float)
    level = np.where(hand > LOW_LYING_M, np.maximum(level - 1, 0), level)
    return np.where(hand > HIGH_M, 0, level)


def landslide_level(rain3_mm, slope_deg) -> np.ndarray:
    level = band(rain3_mm, SLIDE_MM)
    slope = np.asarray(slope_deg, dtype=float)
    level = np.where(np.isnan(slope) | (slope < STEEP_DEG), np.maximum(level - 1, 0), level)
    return np.where(slope < FLAT_DEG, 0, level)
