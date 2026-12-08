"""Hazard-aware walking routes (Stage 35): from every populated res-8 cell to its nearest safe
shelter and safe hospital, keeping off hazardous roads where any other way exists.

python -m models.routing --pack mumbai      build the network, route every profile, store
python -m models.routing --all

**Network.** The pack's OSM roads (Stage 27b) as a walking network: every highway type people
can walk on (no motorways, roads under construction or proposed), both directions, joined where
ways share a node. Straight pieces longer than SEG_M are split so each piece is judged on its
own terrain.

**Profiles (accepted 2026-12-08), built ahead of time so a phone needs no connection:**
- `none`: nothing avoided;
- `flood` (packs with flood or glof): a road piece whose midpoint is less than FLOOD_HAND_M
  above the nearest drainage, or inside a glacial-lake corridor (Stage 32b);
- `landslide` (packs with landslide): a piece on a slope of STEEP_DEG or more, or with ground
  of STEEP_DEG or more above it within ABOVE_M.
A flagged piece costs PENALTY times its walking time, so a route avoids it whenever any other
way exists; when none does, the route takes the least exposed way and records the metres it
spends on flagged road (`flagged_m`), instead of leaving people without a route.

**Walking time.** Tobler's hiking function on the DEM: 6 exp(-3.5 |grade + 0.05|) km/h, about
5 km/h on the flat, slower uphill and on steep descents. Heights are interpolated between pixel
centres, and each grade is taken over at least MIN_RUN_M, one 30 m pixel. It is a fit to
healthy hikers; older people, children and people carrying loads walk slower.

**Destinations** (Stage 34): safe shelters and safe hospitals. Where the nearest safe shelter is
more than LEAST_EXPOSED_MIN minutes away (or unreachable), the cell also gets a route to the
nearest least exposed place (passes the flood and road checks, not the landslide rule), never
called safe, and only when it is quicker to reach than the safe shelter.

Decision support: not an instruction to go anywhere, and nothing here reaches the alert engine.
"""

import argparse
import bisect
import json
import math
import sys
from dataclasses import dataclass

import h3
import numpy as np
import pandas as pd
import shapely
from scipy import sparse
from scipy.sparse import csgraph
from scipy.spatial import cKDTree
from sqlalchemy import text

import regions
from models import safe_places as sp

FLOOD_HAND_M = 3.0
STEEP_DEG = 25.0
ABOVE_M = 100.0
PENALTY = 1000.0
SEG_M = 50.0
MIN_RUN_M = 30.0  # a grade is measured over at least one DEM pixel (see minutes)
LEAST_EXPOSED_MIN = 60.0
SNAP_MAX_M = 2000.0
MIN_COMPONENT = 200  # nodes: smaller road islands are not snapped to
SIMPLIFY_DEG = 0.0001  # about 11 m
M_PER_DEG = sp.M_PER_DEG
NOT_WALKABLE = {
    "motorway", "motorway_link", "construction", "proposed", "elevator", "busway", "bus_stop",
    "stop", "services", "corridor", "raceway", "platform", "abandoned", "disused",
}  # fmt: skip
PROFILES = ("none", "flood", "landslide")


# --- Pure pieces ---------------------------------------------------------------------------------


def tobler_kmh(grade):
    """Walking speed (km/h) on a grade (rise / run): Tobler (1993)."""
    return 6.0 * np.exp(-3.5 * np.abs(np.asarray(grade, dtype=float) + 0.05))


def profiles_for(hazards) -> list[str]:
    hz = set(hazards)
    out = ["none"]
    if hz & {"flood", "glof"}:
        out.append("flood")
    if "landslide" in hz:
        out.append("landslide")
    return out


def steep_above(dem, slope, transform, radius_m: float = ABOVE_M, steep: float = STEEP_DEG):
    """Raster: True where ground within radius_m that stands higher than the pixel is `steep`
    degrees or steeper (pure)."""
    rows, cols = dem.shape
    lat_mid = transform.f + transform.e * rows / 2
    dy = abs(transform.e) * M_PER_DEG
    dx = abs(transform.a) * M_PER_DEG * math.cos(math.radians(lat_mid))
    nr, nc = int(math.ceil(radius_m / dy)), int(math.ceil(radius_m / dx))
    is_steep = slope >= steep
    out = np.zeros(dem.shape, dtype=bool)
    for i in range(-nr, nr + 1):
        for j in range(-nc, nc + 1):
            if (i, j) == (0, 0) or (i * dy) ** 2 + (j * dx) ** 2 > radius_m**2:
                continue
            # neighbour (r + i, c + j) for every pixel (r, c) inside the raster
            r0, r1 = max(0, -i), min(rows, rows - i)
            c0, c1 = max(0, -j), min(cols, cols - j)
            here = dem[r0:r1, c0:c1]
            there = dem[r0 + i : r1 + i, c0 + j : c1 + j]
            out[r0:r1, c0:c1] |= (there > here) & is_steep[r0 + i : r1 + i, c0 + j : c1 + j]
    return out


def sample(raster, transform, lat, lon, fill=np.nan):
    """Raster values at many points; `fill` outside the raster (pure)."""
    r = np.floor((np.asarray(lat) - transform.f) / transform.e).astype(np.int64)
    c = np.floor((np.asarray(lon) - transform.c) / transform.a).astype(np.int64)
    ok = (r >= 0) & (r < raster.shape[0]) & (c >= 0) & (c < raster.shape[1])
    out = np.full(r.shape, fill, dtype=np.result_type(raster.dtype, type(fill)))
    out[ok] = raster[r[ok], c[ok]]
    return out


def metres(lat1, lon1, lat2, lon2):
    """Local equirectangular distance in metres (pure; fine below a few km)."""
    lat1, lon1, lat2, lon2 = (np.asarray(a, dtype=float) for a in (lat1, lon1, lat2, lon2))
    k = np.cos(np.radians((lat1 + lat2) / 2))
    return np.hypot((lon2 - lon1) * k, lat2 - lat1) * M_PER_DEG


# --- Network -------------------------------------------------------------------------------------


@dataclass
class Network:
    lat: np.ndarray  # per node
    lon: np.ndarray
    elev: np.ndarray
    u: np.ndarray  # per undirected edge
    v: np.ndarray
    length_m: np.ndarray
    flags: dict  # profile -> bool per edge
    edge_ix: sparse.csr_matrix  # [a, b] = edge index + 1, both directions
    component_ok: np.ndarray  # per node: in a component of MIN_COMPONENT nodes or more

    def minutes(self, a, b):
        """Walking minutes from node a to node b along their edge (arrays)."""
        lm = metres(self.lat[a], self.lon[a], self.lat[b], self.lon[b])
        rise = np.nan_to_num(self.elev[b] - self.elev[a])
        # Over a run shorter than a pixel the DEM cannot tell a slope (a 2 m piece could
        # "climb" 10 m between two pixels), so the run is at least MIN_RUN_M. The rises along a
        # route still add up to its real climb.
        return lm / 1000.0 / tobler_kmh(rise / np.maximum(lm, MIN_RUN_M)) * 60.0


def network(lines, edge_flags) -> Network:
    """Build the walking network from road linestrings (lon, lat). `edge_flags(mid_lat,
    mid_lon) -> {profile: bool array}` judges each piece by its midpoint, and
    `edge_flags.elevation(lat, lon)` gives node heights (pure apart from those two)."""
    coords, idx = shapely.get_coordinates(lines, return_index=True)
    same = idx[1:] == idx[:-1]
    a, b = coords[:-1][same], coords[1:][same]
    seg = metres(a[:, 1], a[:, 0], b[:, 1], b[:, 0])
    keep = seg > 0.01
    a, b, seg = a[keep], b[keep], seg[keep]
    n = np.maximum(np.ceil(seg / SEG_M).astype(np.int64), 1)
    of = np.repeat(np.arange(len(n)), n + 1)
    starts = np.concatenate([[0], np.cumsum(n + 1)[:-1]])
    j = np.arange(of.size) - np.repeat(starts, n + 1)
    frac = j / n[of]
    pts = a[of] + frac[:, None] * (b - a)[of]
    q = np.round(pts * 1e7).astype(np.int64) + 2**31
    key = (q[:, 0].astype(np.uint64) << np.uint64(32)) | q[:, 1].astype(np.uint64)
    _, first, inv = np.unique(key, return_index=True, return_inverse=True)
    lon, lat = pts[first, 0], pts[first, 1]
    p = np.flatnonzero(j < n[of])  # every point but a segment's last starts an edge
    u, v = inv[p], inv[p + 1]
    lo, hi = np.minimum(u, v), np.maximum(u, v)
    mask = lo != hi
    lo, hi = lo[mask], hi[mask]
    pair = np.unique(np.stack([lo, hi], axis=1), axis=0)
    u, v = pair[:, 0], pair[:, 1]
    length = metres(lat[u], lon[u], lat[v], lon[v])
    flags = edge_flags((lat[u] + lat[v]) / 2, (lon[u] + lon[v]) / 2)
    nn = len(lat)
    e = np.arange(len(u)) + 1
    edge_ix = sparse.csr_matrix(
        (np.concatenate([e, e]), (np.concatenate([u, v]), np.concatenate([v, u]))), shape=(nn, nn)
    )
    _, label = csgraph.connected_components(edge_ix, directed=False)
    sizes = np.bincount(label)
    elev = edge_flags.elevation(lat, lon)
    return Network(lat, lon, elev, u, v, length, flags, edge_ix, sizes[label] >= MIN_COMPONENT)


def reverse_costs(net: Network, profile: str) -> sparse.csr_matrix:
    """R[b, a] = cost of walking a -> b, so a search from the destinations over R gives every
    node's cost to its nearest destination in the walking direction."""
    fwd = net.minutes(net.u, net.v)
    back = net.minutes(net.v, net.u)
    pen = np.where(net.flags.get(profile, np.zeros(len(net.u), bool)), PENALTY, 1.0)
    data = np.concatenate([fwd * pen, back * pen])
    rows = np.concatenate([net.v, net.u])
    cols = np.concatenate([net.u, net.v])
    return sparse.csr_matrix((data, (rows, cols)), shape=(len(net.lat),) * 2)


def accumulate(pred: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """Sum of `weight` along each node's path to its root in the predecessor tree (pointer
    jumping; roots and unreachable nodes have pred < 0) (pure)."""
    n = len(pred)
    idx = np.arange(n)
    root = pred < 0
    anc = np.where(root, idx, pred)
    total = np.where(root, 0.0, weight).astype(float)  # sum from x up to anc[x], exclusive
    while not np.array_equal(anc[anc], anc):
        total = total + total[anc]
        anc = anc[anc]
    return total


def tree_sums(net: Network, pred: np.ndarray, profile: str) -> dict[str, np.ndarray]:
    """Road km, walking minutes and flagged metres from every node to its destination."""
    has = pred >= 0
    x = np.flatnonzero(has)
    y = pred[x]
    eix = np.asarray(net.edge_ix[x, y]).ravel() - 1
    w_m = np.zeros(len(pred))
    w_min = np.zeros(len(pred))
    w_flag = np.zeros(len(pred))
    w_m[x] = net.length_m[eix]
    w_min[x] = net.minutes(x, y)
    w_flag[x] = net.length_m[eix] * net.flags.get(profile, np.zeros(len(net.u), bool))[eix]
    return {
        "road_km": accumulate(pred, w_m) / 1000.0,
        "walk_min": accumulate(pred, w_min),
        "flagged_m": accumulate(pred, w_flag),
    }


def path(pred: list, start: int) -> list[int]:
    out = [start]
    while pred[out[-1]] >= 0:
        out.append(pred[out[-1]])
    return out


class Tree:
    """The routes of one search (a profile and a kind) share their ends: from the node where
    two routes meet, the rest of the way is the same. Each route is stored only up to the first
    node an earlier route already holds, as a fragment that points into that route's fragment
    (fragment index, vertex index). Packs stay small when hundreds of cells walk to one far
    shelter, and every full line is still exact: `line(f)` follows the pointers (pure)."""

    def __init__(self, tol: float = SIMPLIFY_DEG):
        self.tol = tol
        self.frags: list[list] = []  # [coords [(lon, lat)], next (frag, vertex) or None]
        self.held: dict[int, tuple[int, int]] = {}  # node -> (fragment, vertex at or after it)

    def add(self, start, nodes: list[int], xy, end) -> int:
        k = next((i for i, n in enumerate(nodes) if n in self.held), None)
        head = nodes if k is None else nodes[: k + 1]
        coords = [start] + [xy(n) for n in head] + ([end] if k is None else [])
        kept = list(shapely.LineString(coords).simplify(self.tol).coords)
        if len(kept) < 2:
            kept = [coords[0], coords[-1]]
        pos, j = [], 0
        for i, c in enumerate(coords):
            if j < len(kept) and c == kept[j]:
                pos.append(i)
                j += 1
        fid = len(self.frags)
        self.frags.append([kept, None if k is None else self.held[nodes[k]]])
        for t, n in enumerate(head if k is None else head[:-1]):
            self.held[n] = (fid, min(bisect.bisect_left(pos, t + 1), len(kept) - 1))
        return fid

    def line(self, fid: int) -> list[tuple[float, float]]:
        coords, nxt = list(self.frags[fid][0]), self.frags[fid][1]
        while nxt is not None:
            j, p = nxt
            more = self.frags[j][0][p:]
            if more and coords and more[0] == coords[-1]:
                more = more[1:]
            coords += more
            nxt = self.frags[j][1]
        return coords


# --- Inputs and hazard flags ---------------------------------------------------------------------


class Flags:
    """Judges road pieces for a pack from its rasters and lake corridor cells."""

    def __init__(self, terrain: dict, lake_cells: set[str], profiles: list[str]):
        self.t = terrain
        self.lake_cells = lake_cells
        self.profiles = profiles
        self.steep = None
        if "landslide" in profiles:
            slope = terrain["slope"]
            self.steep = (slope >= STEEP_DEG) | steep_above(
                terrain["dem_filled"], slope, terrain["transform"]
            )

    def elevation(self, lat, lon):
        """Bilinear height between pixel centres (nearest-pixel steps make false climbs)."""
        from scipy.ndimage import map_coordinates

        tr = self.t["transform"]
        rows = (np.asarray(lat) - tr.f) / tr.e - 0.5
        cols = (np.asarray(lon) - tr.c) / tr.a - 0.5
        return map_coordinates(self.t["dem_filled"], [rows, cols], order=1, cval=np.nan)

    def __call__(self, lat, lon) -> dict:
        tr = self.t["transform"]
        out = {}
        if "flood" in self.profiles:
            hand = sample(self.t["hand"], tr, lat, lon)
            low = np.nan_to_num(hand, nan=np.inf) < FLOOD_HAND_M
            if self.lake_cells:
                cells = [
                    h3.latlng_to_cell(a, b, sp.CELL_RES) for a, b in zip(lat, lon, strict=True)
                ]
                low |= np.fromiter((c in self.lake_cells for c in cells), bool, len(cells))
            out["flood"] = low
        if "landslide" in self.profiles:
            out["landslide"] = sample(self.steep, tr, lat, lon, fill=False).astype(bool)
        return out


def read_roads(conn, pack: str):
    rows = conn.execute(
        text("SELECT highway, ST_AsBinary(geometry) FROM osm_roads WHERE region_id = :r"),
        {"r": pack},
    ).fetchall()
    walk = [bytes(g) for h, g in rows if h not in NOT_WALKABLE]
    return shapely.from_wkb(walk)


def read_places(conn, pack: str) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT place_id, category, shelter, safe, flood_safe, reachable, exposure, "
            "ST_Y(geometry), ST_X(geometry) FROM safe_places WHERE region_id = :r"
        ),
        {"r": pack},
    ).fetchall()
    cols = ["place_id", "category", "shelter", "safe", "flood_safe", "reachable", "exposure",
            "lat", "lon"]  # fmt: skip
    return pd.DataFrame(rows, columns=cols)


# --- Routing -------------------------------------------------------------------------------------


class Snapper:
    def __init__(self, net: Network):
        self.k = math.cos(math.radians(float(np.nanmean(net.lat))))
        self.ids = np.flatnonzero(net.component_ok)
        xy = np.c_[net.lon[self.ids] * self.k, net.lat[self.ids]] * M_PER_DEG
        self.tree = cKDTree(xy)

    def __call__(self, lat, lon):
        d, i = self.tree.query(np.c_[np.asarray(lon) * self.k, np.asarray(lat)] * M_PER_DEG)
        return self.ids[i], d


def route_to(net, snap, profile, places: pd.DataFrame, origins: pd.DataFrame, kind: str):
    """Rows for every origin cell that reaches one of `places`, and the route fragments."""
    if places.empty or origins.empty:
        return [], []
    pnode, pd_m = snap(places["lat"].to_numpy(), places["lon"].to_numpy())
    ok = pd_m <= sp.ROAD_SEARCH_M
    node_place = {}
    for nd, pid in zip(pnode[ok], places["place_id"].to_numpy()[ok], strict=True):
        node_place.setdefault(int(nd), pid)
    if not node_place:
        return [], []
    sources = np.fromiter(node_place, np.int64)
    _, pred, src = csgraph.dijkstra(
        reverse_costs(net, profile), indices=sources, min_only=True, return_predecessors=True
    )
    sums = tree_sums(net, pred, profile)
    pred_l = pred.tolist()
    plat = dict(zip(places["place_id"], places["lat"], strict=True))
    plon = dict(zip(places["place_id"], places["lon"], strict=True))
    rows = []
    tree = Tree()
    lon_l, lat_l = net.lon.tolist(), net.lat.tolist()

    def xy(n):
        return (lon_l[n], lat_l[n])

    for o in origins.itertuples():
        node = int(o.node)
        if src[node] < 0 or o.snap_m > SNAP_MAX_M:
            continue
        pid = node_place[int(src[node])]
        fid = tree.add((o.lon, o.lat), path(pred_l, node), xy, (plon[pid], plat[pid]))
        line = shapely.LineString(tree.line(fid))
        rows.append({"frag": fid,
            "cell_id": o.cell_id, "profile": profile, "kind": kind, "place_id": pid,
            "road_km": round(float(sums["road_km"][node]), 3),
            "walk_min": round(float(sums["walk_min"][node]), 1),
            "flagged_m": round(float(sums["flagged_m"][node]), 1),
            "snap_m": round(float(o.snap_m), 1), "wkb": shapely.to_wkb(line),
        })  # fmt: skip
    frags = [
        {
            "profile": profile,
            "kind": kind,
            "frag": i,
            "wkb": shapely.to_wkb(shapely.LineString(c)),
            "next_frag": None if n is None else n[0],
            "next_pos": None if n is None else n[1],
        }
        for i, (c, n) in enumerate(tree.frags)
    ]
    return rows, frags


def build(pack_name: str) -> dict:
    import time

    from api.db import engine, init_db

    init_db()
    pack = regions.load(pack_name)
    profiles = profiles_for(pack.hazards)
    t0 = time.time()
    terrain = sp.read_rasters(pack_name)
    lakes = sp.corridor_cells(pack) if "flood" in profiles else set()
    with engine.connect() as conn:
        lines = read_roads(conn, pack_name)
        places = read_places(conn, pack_name)
        cells = sp.read_cells(conn, pack_name)
    if places.empty:
        raise SystemExit(f"no safe places for {pack_name}: run python -m models.safe_places first")
    net = network(lines, Flags(terrain, lakes, profiles))
    snap = Snapper(net)
    origins = cells[cells["people"] > 0].copy()
    origins["node"], origins["snap_m"] = snap(origins["lat"].to_numpy(), origins["lon"].to_numpy())
    shelters = places[places["safe"] & places["shelter"]]
    hospitals = places[places["safe"] & (places["category"] == "hospital")]
    pool = places[places["shelter"] & ~places["safe"] & places["flood_safe"] & places["reachable"]]
    rows, frags = [], []
    for prof in profiles:
        got, f = route_to(net, snap, prof, shelters, origins, "shelter")
        rows += got
        frags += f
        h, f = route_to(net, snap, prof, hospitals, origins, "hospital")
        rows += h
        frags += f
        near = {r["cell_id"] for r in got if r["walk_min"] <= LEAST_EXPOSED_MIN}
        far = origins[~origins["cell_id"].isin(near)]
        best = {r["cell_id"]: r["walk_min"] for r in got}
        least, f = route_to(net, snap, prof, pool, far, "least_exposed")
        rows += [r for r in least if r["walk_min"] < best.get(r["cell_id"], math.inf)]
        frags += f
    store(engine, pack_name, rows, frags)
    out = summary(rows, origins, profiles)
    out["network"] = {"nodes": len(net.lat), "edges": len(net.u),
                      "flagged_share": {p: round(float(f.mean()), 3)
                                        for p, f in net.flags.items()}}  # fmt: skip
    out["seconds"] = round(time.time() - t0)
    return out


def store(engine, pack: str, rows: list[dict], frags: list[dict]) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM cell_routes WHERE region_id = :r"), {"r": pack})
        conn.execute(text("DELETE FROM route_fragments WHERE region_id = :r"), {"r": pack})
        if frags:
            conn.execute(
                text(
                    "INSERT INTO route_fragments (region_id, profile, kind, frag, next_frag, "
                    "next_pos, geometry) VALUES (:r, :profile, :kind, :frag, :next_frag, "
                    ":next_pos, ST_GeomFromWKB(:wkb, 4326))"
                ),
                [{"r": pack, **f} for f in frags],
            )
        if rows:
            conn.execute(
                text(
                    "INSERT INTO cell_routes (region_id, cell_id, profile, kind, place_id, "
                    "road_km, walk_min, flagged_m, snap_m, frag, geometry) VALUES (:r, "
                    ":cell_id, :profile, :kind, :place_id, :road_km, :walk_min, :flagged_m, "
                    ":snap_m, :frag, ST_GeomFromWKB(:wkb, 4326))"
                ),
                [{"r": pack, **r} for r in rows],
            )


def summary(rows: list[dict], origins: pd.DataFrame, profiles: list[str]) -> dict:
    people = dict(zip(origins["cell_id"], origins["people"], strict=True))
    total = float(origins["people"].sum())
    out = {"cells": len(origins), "people": int(total)}
    for prof in profiles:
        sh = [r for r in rows if r["profile"] == prof and r["kind"] == "shelter"]
        le = [r for r in rows if r["profile"] == prof and r["kind"] == "least_exposed"]
        mins = np.array([r["walk_min"] for r in sh]) if sh else np.array([np.nan])
        p30 = sum(people[r["cell_id"]] for r in sh if r["walk_min"] <= 30)
        p60 = sum(people[r["cell_id"]] for r in sh if r["walk_min"] <= LEAST_EXPOSED_MIN)
        crossing = sum(people[r["cell_id"]] for r in sh if r["flagged_m"] > 0)
        out[prof] = {
            "cells_routed": len(sh),
            "median_walk_min": round(float(np.nanmedian(mins)), 1),
            "people_within_30_min": round(p30 / total, 3) if total else None,
            "people_within_60_min": round(p60 / total, 3) if total else None,
            "people_on_routes_crossing_flagged_road": round(crossing / total, 3) if total else None,
            "least_exposed_routes": len(le),
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m models.routing", description=__doc__)
    parser.add_argument("--pack", choices=regions.names())
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    if not (args.pack or args.all):
        parser.print_help()
        return 1
    for name in regions.names() if args.all else [args.pack]:
        print(name, json.dumps(build(name)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
