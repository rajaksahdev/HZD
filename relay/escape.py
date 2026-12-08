"""Following an escape route on the phone (Stage 39): where am I on the line, how far is left,
which way to walk. The reference the app's Kotlin core (android/core Escape.kt) must match on the
vectors from scripts/android_vectors.py.

Decided 2026-12-08 ("follow the line"): a you-are-here dot, an arrow toward the line a little
ahead, distance and minutes left, the next turn, and an off-route warning that offers the nearest
route again from the phone's own cell. No voice. The position comes from the phone's GPS and is
never sent anywhere.

Everything is computed in local metres around the route's first point (an equirectangular
projection: under 0.1% error over the few kilometres of a walking route).
"""

import math

R = 6_371_008.8  # mean Earth radius, m
OFF_ROUTE_M = 40.0  # farther than this from the line: off route (GPS in a city is ~10-30 m)
ARRIVED_M = 25.0  # this close to the end: arrived
AHEAD_M = 30.0  # the arrow points at the line this far ahead of the nearest point
TURN_DEG = 35.0  # a change of direction at least this sharp is a turn


def to_local(lat: float, lon: float, lat0: float, lon0: float) -> tuple[float, float]:
    """(x east, y north) in metres from (lat0, lon0)."""
    return (math.radians(lon - lon0) * R * math.cos(math.radians(lat0)),
            math.radians(lat - lat0) * R)  # fmt: skip


def from_local(x: float, y: float, lat0: float, lon0: float) -> tuple[float, float]:
    return (lat0 + math.degrees(y / R),
            lon0 + math.degrees(x / (R * math.cos(math.radians(lat0)))))  # fmt: skip


def _heading(a, b) -> float:
    """Compass degrees (0 north, 90 east) from a to b."""
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360.0


def _turn(h1: float, h2: float) -> float:
    """Signed change of heading in (-180, 180]: positive turns right."""
    d = (h2 - h1) % 360.0
    return d - 360.0 if d > 180.0 else d


def guide(line: list[tuple[float, float]], lat: float, lon: float, walk_min: float) -> dict:
    """Where a person at (lat, lon) stands on a route `line` of (lat, lon) points that takes
    `walk_min` minutes in all.

    along_m / left_m / total_m: metres walked / left / in all along the line from its nearest
    point; off_m: metres from the line; left_min: minutes left, in proportion to the route's
    walking time (so hills count as the route did); bearing: compass degrees from the person to
    the line AHEAD_M beyond the nearest point; next_turn_m and turn: the next turn ahead (None
    if none before the end); state: arrived, off_route or on_route."""
    if len(line) < 2:
        raise ValueError("a route needs two points")
    lat0, lon0 = line[0]
    pts = [to_local(a, b, lat0, lon0) for a, b in line]
    me = to_local(lat, lon, lat0, lon0)
    cum = [0.0]
    for a, b in zip(pts, pts[1:], strict=False):
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = cum[-1]

    best_d, best_i, best_t = math.inf, 0, 0.0
    for i in range(len(pts) - 1):
        (ax, ay), (bx, by) = pts[i], pts[i + 1]
        dx, dy = bx - ax, by - ay
        len2 = dx * dx + dy * dy
        t = (
            0.0
            if len2 == 0.0
            else min(1.0, max(0.0, ((me[0] - ax) * dx + (me[1] - ay) * dy) / len2))
        )
        d = math.hypot(ax + t * dx - me[0], ay + t * dy - me[1])
        if d < best_d:
            best_d, best_i, best_t = d, i, t
    along = cum[best_i] + best_t * (cum[best_i + 1] - cum[best_i])
    left = total - along

    target = point_at(pts, cum, min(total, along + AHEAD_M))
    if math.hypot(target[0] - me[0], target[1] - me[1]) < 1e-9:
        bearing = 0.0
    else:
        bearing = _heading(me, target)

    next_turn_m, turn = None, None
    for k in range(best_i + 1, len(pts) - 1):
        if cum[k] <= along or cum[k] == cum[k - 1] or cum[k + 1] == cum[k]:
            continue
        change = _turn(_heading(pts[k - 1], pts[k]), _heading(pts[k], pts[k + 1]))
        if abs(change) >= TURN_DEG:
            next_turn_m, turn = cum[k] - along, "right" if change > 0 else "left"
            break

    end_d = math.hypot(pts[-1][0] - me[0], pts[-1][1] - me[1])
    if end_d <= ARRIVED_M:
        state = "arrived"
    elif best_d > OFF_ROUTE_M:
        state = "off_route"
    else:
        state = "on_route"
    return {
        "along_m": along,
        "left_m": left,
        "total_m": total,
        "off_m": best_d,
        "left_min": walk_min * left / total if total > 0 else 0.0,
        "bearing": bearing,
        "next_turn_m": next_turn_m,
        "turn": turn,
        "state": state,
    }


def point_at(pts: list[tuple[float, float]], cum: list[float], s: float) -> tuple[float, float]:
    """The point `s` metres along a line of local points with cumulative lengths `cum`."""
    if s <= 0:
        return pts[0]
    for i in range(len(pts) - 1):
        if cum[i + 1] >= s:
            seg = cum[i + 1] - cum[i]
            t = 0.0 if seg == 0.0 else (s - cum[i]) / seg
            return (pts[i][0] + t * (pts[i + 1][0] - pts[i][0]),
                    pts[i][1] + t * (pts[i + 1][1] - pts[i][1]))  # fmt: skip
    return pts[-1]
