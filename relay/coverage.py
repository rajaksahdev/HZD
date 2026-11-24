"""How far an alert spreads phone to phone when the mobile network is down (Stage 21).

The scene: a 500 m x 500 m patch of the city with the network down, and a tower (or a relief
team) still reaching the phones along its western edge. People stand on a grid with some
jitter, `spacing` metres apart. A share of them, `adoption`, have the app; only they relay.
Phones within `range_m` of each other can pass a packet (Bluetooth Low Energy is about
10-50 m in streets and buildings, Wi-Fi Direct up to about 100 m in the open). A packet travels
at most `hop_limit` hops.

Coverage is the share of app users the alert reaches. Hops are counted with a breadth-first
search over the "within range" graph (SciPy for the sweep; tests check it matches NetworkX).
With a typical 5 s per hop (scan and advertise intervals), hops also give an arrival time.

python -m relay.coverage --report docs/relay.md --figures docs/relay
python -m relay.coverage --quick         # a small sweep, for the demo
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import shortest_path
from scipy.spatial import cKDTree

SIDE = 500.0  # metres
EDGE = 25.0  # phones this close to the western edge get the alert from the network
SECONDS_PER_HOP = 5
SPACINGS = (5, 10, 20, 40)  # metres between people: about 40,000 to 625 people per km2
ADOPTIONS = (0.05, 0.10, 0.20, 0.40)
RANGES = (10, 25, 50, 100)
HOP_LIMITS = (2, 4, 8, 16, 32, 999)
UNLIMITED = 999


@dataclass
class Scene:
    positions: np.ndarray  # app users only, metres
    people: int  # everyone in the patch
    seeds: np.ndarray  # indices of app users reached by the network


def scene(spacing: float, adoption: float, seed: int, side: float = SIDE) -> Scene:
    rng = np.random.default_rng(seed)
    axis = np.arange(spacing / 2, side, spacing)
    grid = np.array(np.meshgrid(axis, axis)).reshape(2, -1).T
    grid = np.clip(grid + rng.uniform(-spacing / 2, spacing / 2, grid.shape), 0, side)
    app = grid[rng.random(len(grid)) < adoption]
    return Scene(app, len(grid), np.flatnonzero(app[:, 0] < EDGE))


def hops(sc: Scene, range_m: float) -> np.ndarray:
    """Hops from the network to every app user (inf if never reached); seeds are 0."""
    n = len(sc.positions)
    if n == 0 or len(sc.seeds) == 0:
        return np.full(n, np.inf)
    pairs = cKDTree(sc.positions).query_pairs(range_m, output_type="ndarray")
    source = n  # one extra node joined to every seed
    rows = np.concatenate([pairs[:, 0], np.full(len(sc.seeds), source)])
    cols = np.concatenate([pairs[:, 1], sc.seeds])
    graph = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n + 1, n + 1)).tocsr()
    dist = shortest_path(graph, directed=False, unweighted=True, indices=source)
    return dist[:n] - 1


def summarise(h: np.ndarray, limit: int) -> dict:
    n = len(h)
    reached = h <= limit
    cover = float(reached.mean()) if n else 0.0
    finite = np.sort(h[reached])
    need = int(np.ceil(0.9 * n))
    to90 = float(finite[need - 1]) if n and len(finite) >= need else np.nan
    return {
        "coverage": cover,
        "reached": int(reached.sum()),
        "hops_to_90": to90,
        "max_hops": float(finite[-1]) if len(finite) else np.nan,
    }


def sweep(
    spacings=SPACINGS, adoptions=ADOPTIONS, ranges=RANGES, limits=HOP_LIMITS, seeds=5
) -> pd.DataFrame:
    rows = []
    for spacing in spacings:
        for adoption in adoptions:
            for seed in range(seeds):
                sc = scene(spacing, adoption, seed)
                for range_m in ranges:
                    h = hops(sc, range_m)
                    for limit in limits:
                        rows.append(
                            {
                                "spacing": spacing,
                                "adoption": adoption,
                                "range": range_m,
                                "hop_limit": limit,
                                "seed": seed,
                                "people": sc.people,
                                "app_users": len(sc.positions),
                                **summarise(h, limit),
                            }
                        )
    return pd.DataFrame(rows)


def table(results: pd.DataFrame) -> pd.DataFrame:
    """Mean and spread over seeds for each setting."""
    keys = ["spacing", "adoption", "range", "hop_limit"]
    g = results.groupby(keys)
    out = g.agg(
        coverage=("coverage", "mean"),
        coverage_sd=("coverage", "std"),
        app_users=("app_users", "mean"),
        hops_to_90=("hops_to_90", "median"),
    ).reset_index()
    return out


# --- Figures ----------------------------------------------------------------------------------


def figures(t: pd.DataFrame, folder: Path) -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    folder.mkdir(parents=True, exist_ok=True)
    out = []
    free = t[t["hop_limit"] == UNLIMITED]
    plots = [
        (
            "coverage_by_range",
            "Radio range (m)",
            "range",
            "adoption",
            {"spacing": 10},
            "People 10 m apart, no hop limit",
            lambda v: f"{v:.0%} have the app",
        ),
        (
            "coverage_by_spacing",
            "Metres between people",
            "spacing",
            "range",
            {"adoption": 0.2},
            "20% have the app, no hop limit",
            lambda v: f"{v} m range",
        ),
    ]
    for name, xlabel, x, series, fixed, title, legend in plots:
        fig, ax = plt.subplots(figsize=(6.4, 4))
        part = free
        for k, v in fixed.items():
            part = part[part[k] == v]
        for value, line in part.groupby(series):
            ax.errorbar(
                line[x],
                line["coverage"],
                yerr=line["coverage_sd"].fillna(0),
                marker="o",
                capsize=3,
                label=legend(value),
            )
        ax.set_xlabel(xlabel)
        ax.set_ylabel("Share of app users reached")
        ax.set_ylim(0, 1.02)
        ax.set_xticks(sorted(part[x].unique()))
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y:.0%}"))
        ax.set_title(title)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8)
        for ext in ("png", "svg"):
            path = folder / f"{name}.{ext}"
            fig.savefig(path, dpi=150, bbox_inches="tight")
            out.append(path)
        plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 4))
    part = t[(t["spacing"] == 10) & (t["adoption"] == 0.2)]
    for range_m, line in part.groupby("range"):
        ax.plot(
            line["hop_limit"].clip(upper=64),
            line["coverage"],
            marker="o",
            label=f"{range_m} m range",
        )
    ax.set_xscale("log", base=2)
    ax.set_xticks([2, 4, 8, 16, 32, 64])
    ax.set_xticklabels(["2", "4", "8", "16", "32", "no limit"])
    ax.set_xlabel("Hop limit")
    ax.set_ylabel("Share of app users reached")
    ax.set_ylim(0, 1.02)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y:.0%}"))
    ax.set_title("People 10 m apart, 20% have the app")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    for ext in ("png", "svg"):
        path = folder / f"coverage_by_hop_limit.{ext}"
        fig.savefig(path, dpi=150, bbox_inches="tight")
        out.append(path)
    plt.close(fig)
    return out


def markdown(t: pd.DataFrame) -> str:
    free = t[t["hop_limit"] == UNLIMITED]
    lines = [
        "| People apart | App users | " + " | ".join(f"{r} m" for r in RANGES) + " |",
        "|---|---|" + "---|" * len(RANGES),
    ]
    for spacing in SPACINGS:
        for adoption in ADOPTIONS:
            row = free[(free["spacing"] == spacing) & (free["adoption"] == adoption)]
            if row.empty:
                continue
            cells = []
            for r in RANGES:
                v = row[row["range"] == r]
                if v.empty:
                    cells.append("")
                    continue
                cov, h90 = v["coverage"].iloc[0], v["hops_to_90"].iloc[0]
                cells.append(f"{cov:.0%}" + (f" ({h90:.0f} hops)" if not np.isnan(h90) else ""))
            lines.append(
                f"| {spacing} m | {adoption:.0%} ({row['app_users'].iloc[0]:.0f}) | "
                + " | ".join(cells)
                + " |"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--quick", action="store_true", help="two seeds, fewer settings")
    parser.add_argument("--figures", type=Path)
    parser.add_argument("--report", type=Path, help="write the coverage table (markdown)")
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.quick:
        results = sweep(spacings=(10, 20), adoptions=(0.1, 0.2), ranges=(25, 50, 100), seeds=2)
    else:
        results = sweep()
    t = table(results)
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        t.to_csv(args.csv, index=False)
    if args.figures:
        for path in figures(t, args.figures):
            print(f"figure: {path}")
    text = markdown(t)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n", "utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
