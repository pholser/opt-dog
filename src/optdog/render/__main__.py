"""Render a parsed judging program, and optionally the greedy schedule for the same show.

    python -m optdog.render data/parsed/bradshaw/2026-09-12-sir-francis-drake-kennel-club
    python -m optdog.render <show dir> --greedy --html schedule.html
    python -m optdog.render <show dir> --greedy-only --text
    python -m optdog.render <show dir> --solve --compare          # published vs 3c, side by side
    python -m optdog.render <show dir> --solve formation --compare ring --out cmp.txt
    python -m optdog.render <show dir> --saved --compare          # the same, from data/solved

With --html, writes the chart; with --compare, prints the first and last program side by
side (aligned by judge, or by ring); otherwise (or with --text too) prints the text program.
Exhibitor conflicts are scored when synthetic entries exist (data/synthetic/..., --seed).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from optdog.io.csv_dataset import CsvDataset
from optdog.params import ShowParameters
from optdog.render.compare import render_compare
from optdog.render.html import render_html
from optdog.render.text import render_text
from optdog.solve.greedy import greedy_program
from optdog.sources import published_day, result_on


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m optdog.render", description=__doc__.split("\n")[0])
    ap.add_argument("show_dir", type=Path, help="a parsed program directory (data/parsed/<source>/<show>)")
    ap.add_argument("--greedy", action="store_true", help="also render the greedy schedule for the same show")
    ap.add_argument("--greedy-only", action="store_true", help="render only the greedy schedule")
    ap.add_argument("--cp", action="store_true", help="also render the CP-SAT placement (same as --solve placement)")
    ap.add_argument(
        "--solve",
        nargs="?",
        const="packing",
        choices=["placement", "formation", "ordering", "packing"],
        help="also render a CP-SAT schedule: step 1 placement, 3a formation, 3b ordering, or 3c packing (default)",
    )
    ap.add_argument(
        "--saved",
        nargs="?",
        const="packing",
        choices=["placement", "formation", "ordering", "packing"],
        help="also render a saved schedule from data/solved instead of solving",
    )
    ap.add_argument(
        "--compare",
        nargs="?",
        const="judge",
        choices=["judge", "ring"],
        help="print the first and last program side by side, aligned by judge (default) or ring",
    )
    ap.add_argument("--width", type=int, default=76, help="column width for --compare")
    ap.add_argument("--out", type=Path, help="write the text output to this file instead of stdout")
    ap.add_argument("--time-limit", type=float, default=60.0, help="CP-SAT seconds per phase")
    ap.add_argument("--html", type=Path, help="write an HTML chart to this file")
    ap.add_argument("--text", action="store_true", help="print the text program (default without --html)")
    ap.add_argument("--seed", type=int, default=0, help="synthetic-exhibitor seed for conflict scoring")
    ap.add_argument("--solver-seed", type=int, default=0, help="CP-SAT random seed (default 0)")
    ap.add_argument(
        "--deterministic",
        action="store_true",
        help="repeatable runs: interleaved search, with each limit in CP-SAT work units instead of seconds",
    )
    a = ap.parse_args(argv)

    data = CsvDataset(a.show_dir.resolve().parents[2])
    key = data.key_of(a.show_dir.resolve())
    human, instance = published_day(data, data, key, a.seed)
    params = ShowParameters()
    programs = []
    if not a.greedy_only:
        programs.append(("Published program", human))
    if a.greedy or a.greedy_only:
        programs.append(("Greedy baseline", greedy_program(instance, params)))
    if a.saved:
        saved = data.result(key, a.saved)
        if saved is None:
            ap.error(f"{key} has no saved {a.saved}: run python -m optdog.analysis.solve_all")
        res = result_on(saved, instance)
        status = res.status.lower()
        programs.append((f"CP-SAT {a.saved} ({status})", res.program))
    step = "placement" if a.cp and not a.solve else a.solve
    if step:
        from optdog.solve.cpsat import (
            NoSchedule,
            PlacementOptions,
            PlacementResult,
            solve_formation,
            solve_ordering,
            solve_packing,
            solve_placement,
        )

        steps: dict[str, tuple[Callable[..., PlacementResult], str]] = {
            "placement": (solve_placement, "CP-SAT placement"),
            "formation": (solve_formation, "CP-SAT 3a"),
            "ordering": (solve_ordering, "CP-SAT 3b"),
            "packing": (solve_packing, "CP-SAT 3c"),
        }
        solve, name = steps[step]
        print(f"solving ({name}, up to {a.time_limit:.0f} s per phase)...", file=sys.stderr)
        try:
            search = PlacementOptions(time_limit=a.time_limit, seed=a.solver_seed, deterministic=a.deterministic)
            res = solve(instance, params, options=search)
            programs.append((f"{name} ({res.status.lower()})", res.program))
        except NoSchedule as err:
            print(f"CP-SAT: {err}", file=sys.stderr)

    if a.html:
        a.html.write_text(render_html(programs, params, title=f"{human.show.name} — {human.show.date}"))
        print(f"wrote {a.html}", file=sys.stderr)
    text = []
    if a.compare:
        if len(programs) < 2:
            ap.error("--compare needs two programs: add --solve, --cp or --greedy")
        text.append(
            render_compare(
                programs[0],
                programs[-1],
                params,
                by=a.compare,
                width=a.width,
                title=f"{human.show.name} — {human.show.date}",
            )
        )
    elif a.text or not a.html:
        for label, prog in programs:
            text.append(render_text(prog, params, title=f"{label}: {human.show.name} — {human.show.date}"))
    if text:
        if a.out:
            a.out.write_text("\n".join(text))
            print(f"wrote {a.out}", file=sys.stderr)
        else:
            print("\n".join(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
