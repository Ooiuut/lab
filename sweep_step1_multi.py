"""
Step 1 sweep (extended): sweep over group_size (k), densities d, sizes N, and sigma (for probabilistic).

  For each (group_size, N, d, [sigma]), find the minimal n x n grid-of-cliques that embeds the QUBO,
  then record #hardware nodes = n^2 * group_size. Produces a CSV and plots grouped by group_size.
"""

import argparse
import time
import csv
import math
from typing import Optional, Tuple, List

import numpy as np
import networkx as nx
import matplotlib.pyplot as plt
import pandas as pd
from minorminer import find_embedding
from concurrent.futures import ProcessPoolExecutor, as_completed

from qubo_graph_strict import generate_qubo_graph
from grid_of_cliques_2d import build_grid_of_cliques


def try_min_n_embed(H: nx.Graph, group_size: int, n_start: int = 3, n_max: int = 50, seed: Optional[int] = 0) -> Tuple[Optional[int], Optional[dict]]:
    """Return the minimal n whose grid-of-cliques can embed H, else (None, None)."""
    for n in range(n_start, n_max + 1):
        G_hw = build_grid_of_cliques(n=n, group_size=group_size)
        emb = find_embedding(H.edges, G_hw.edges, random_seed=seed)
        if emb:
            return n, emb
    return None, None


def parse_list(arg: str, typ=float) -> List:
    return [typ(x) for x in arg.split(",") if x.strip() != ""]


def run_single_case(
    N_I: int,
    N_O: int,
    N: int,
    d: float,
    sigma: float,
    mode: str,
    dist: str,
    seed: int,
    n_start: int,
    n_max: int,
):
    """Run a single (N_I, N_O, N, d, sigma) case and return one CSV row as a dict."""
    # Generate logical QUBO graph
    H = generate_qubo_graph(
        N=N,
        d=float(d),
        mode=mode,
        dist=dist,
        sigma=float(sigma),
        seed=seed,
    )

    # Starting linear dimension as ceil(sqrt(N / N_O); if user supplies a larger n_start,
    # respect that as a lower bound. Default n_start=1 means we effectively just use the formula.
    start_linear = math.ceil((N / N_O) ** 0.5)
    if n_start is not None:
        start_linear = max(start_linear, n_start)

    t0 = time.time()
    # Use N_O as the per-tile group_size parameter in the hardware graph
    n_min, _ = try_min_n_embed(
        H,
        group_size=N_O,
        n_start=start_linear,
        n_max=n_max,
        seed=seed,
    )
    elapsed = time.time() - t0

    success = n_min is not None
    if success:
        N_T = n_min ** 2
        crosspoints = N_T * N_I * N_O
    else:
        N_T = None
        crosspoints = None

    row = {
        "mode": mode,
        "dist": dist,
        "sigma": float(sigma),
        "N": int(N),
        "density": float(d),
        "seed": int(seed),
        "N_I": int(N_I),
        "N_O": int(N_O),
        "n_min": int(n_min) if n_min is not None else "",
        "N_T": int(N_T) if N_T is not None else "",
        "crosspoints": int(crosspoints) if crosspoints is not None else "",
        "elapsed_s": round(elapsed, 3),
        "success": int(success),
    }

    print(
        f"[N_I={N_I}, N_O={N_O}] N={N:>3} d={d:.2f} sigma={sigma:.2f} "
        f"-> n_min={n_min} N_T={N_T} crosspoints={crosspoints} ({elapsed:.2f}s)"
    )

    return row


def do_sweep(
    out_csv: str,
    group_sizes: List[int],
    N_list: List[int],
    densities: List[float],
    mode: str,
    dist: str,
    sigma_list: List[float],
    seed: int,
    n_start: int,
    n_max: int,
    num_workers: int,
    NI_list: List[int],
):
    fieldnames = [
        "mode",
        "dist",
        "sigma",
        "N",
        "density",
        "seed",
        "N_I",
        "N_O",
        "n_min",
        "N_T",
        "crosspoints",
        "elapsed_s",
        "success",
    ]

    # Pair N_I and N_O (group_sizes) to define crossbar configurations
    crossbars: List[Tuple[int, int]] = list(zip(NI_list, group_sizes))

    # Build list of all parameter combinations (tasks)
    tasks: List[Tuple[int, int, int, float, float, str, str, int, int, int]] = []
    for N_I, N_O in crossbars:
        for N in N_list:
            for d in densities:
                sigmas = sigma_list if mode == "probabilistic" else [0.0]
                for sigma in sigmas:
                    tasks.append((N_I, N_O, N, d, sigma, mode, dist, seed, n_start, n_max))

    print(f"Total cases: {len(tasks)}")

    with open(out_csv, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        # Parallel execution using a process pool
        with ProcessPoolExecutor(max_workers=num_workers) as executor:
            futures = [
                executor.submit(run_single_case, *params)
                for params in tasks
            ]

            for fut in as_completed(futures):
                row = fut.result()
                writer.writerow(row)
                f.flush()

    return out_csv


def make_plots(csv_path: str, mode: str):
    df = pd.read_csv(csv_path)
    df = df[df["success"] == 1]

    if mode == "deterministic":
        sub = df[df["mode"] == "deterministic"]
        if sub.empty:
            print("No successful results to plot for deterministic.")
            return

        # Unique (N_I, N_O) pairs
        pairs = sorted({(int(row.N_I), int(row.N_O)) for row in sub.itertuples()})
        for (N_I, N_O) in pairs:
            dd = sub[(sub["N_I"] == N_I) & (sub["N_O"] == N_O)]
            if dd.empty:
                continue
            plt.figure(figsize=(9, 6))
            for d in sorted(dd["density"].unique()):
                cur = dd[dd["density"] == d].sort_values("N")
                plt.plot(cur["N"], cur["crosspoints"], marker="o", label=f"d={d:.2f}")
            plt.xlabel("QUBO size N (number of spins)")
            plt.ylabel("# crosspoint devices (N_T * N_I * N_O)")
            plt.title(f"Deterministic connectivity — N_I={N_I}, N_O={N_O}")
            plt.legend(ncol=2)
            plt.grid(True, alpha=0.3)
            plt.tight_layout()
            plt.savefig(f"det_NI{N_I}_NO{N_O}.png", dpi=220, bbox_inches="tight")
            plt.close()

    else:
        sub = df[df["mode"] == "probabilistic"]
        if sub.empty:
            print("No successful results to plot for probabilistic.")
            return

        pairs = sorted({(int(row.N_I), int(row.N_O)) for row in sub.itertuples()})
        for (N_I, N_O) in pairs:
            for sigma in sorted(sub["sigma"].unique()):
                dd = sub[(sub["N_I"] == N_I) & (sub["N_O"] == N_O) & (sub["sigma"] == sigma)]
                if dd.empty:
                    continue
                plt.figure(figsize=(9, 6))
                for d in sorted(dd["density"].unique()):
                    cur = dd[dd["density"] == d].sort_values("N")
                    plt.plot(cur["N"], cur["crosspoints"], marker="o", label=f"d={d:.2f}")
                plt.xlabel("QUBO size N (number of spins)")
                plt.ylabel("# crosspoint devices (N_T * N_I * N_O)")
                plt.title(f"Probabilistic — N_I={N_I}, N_O={N_O}, sigma={sigma}")
                plt.legend(ncol=2)
                plt.grid(True, alpha=0.3)
                plt.tight_layout()
                out = f"prob_NI{N_I}_NO{N_O}_sigma{str(sigma).replace('.', 'p')}.png"
                plt.savefig(out, dpi=220, bbox_inches="tight")
                plt.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=str, default="sweep_step1_multi.csv", help="Output CSV path")
    # group_sizes now represents N_O (output dimension), paired with NI_list for N_I
    parser.add_argument("--group_sizes", type=str, default="64,64,128,128")
    parser.add_argument("--NI_list", type=str, default="64,128,128,256")
    parser.add_argument("--N_list", type=str, default="100,200,300,400,500,600,700,800,900,1000")
    parser.add_argument("--densities", type=str, default="0.1,0.3,0.5,0.7,0.9")
    parser.add_argument("--mode", type=str, choices=["deterministic", "probabilistic"], default="deterministic")
    parser.add_argument("--dist", type=str, choices=["uniform", "normal"], default="uniform")
    parser.add_argument("--sigma_list", type=str, default="0.05,0.12,0.20")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--n_start", type=int, default=1)
    parser.add_argument("--n_max", type=int, default=50)
    parser.add_argument("--num_workers", type=int, default=4, help="Number of worker processes for parallel sweep")
    parser.add_argument("--make_plots", action="store_true")
    args = parser.parse_args()

    group_sizes = parse_list(args.group_sizes, int)
    N_list = parse_list(args.N_list, int)
    densities = parse_list(args.densities, float)
    sigma_list = parse_list(args.sigma_list, float)
    NI_list = parse_list(args.NI_list, int)

    do_sweep(
        out_csv=args.out,
        group_sizes=group_sizes,
        N_list=N_list,
        densities=densities,
        mode=args.mode,
        dist=args.dist,
        sigma_list=sigma_list,
        seed=args.seed,
        n_start=args.n_start,
        n_max=args.n_max,
        num_workers=args.num_workers,
        NI_list=NI_list,
    )

    if args.make_plots:
        make_plots(args.out, mode=args.mode)


if __name__ == "__main__":
    main()
