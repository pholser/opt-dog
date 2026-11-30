"""Read/write a scheduling problem: what a superintendent knows before any program exists.

    show.csv     key,value: name, date, start (HH:MM), lunch_window (HH:MM-HH:MM, optional),
                 closing_time (HH:MM, optional: judging must be over by then), bis_judge
    rings.csv    number, size (S/M/L/XL, blank means XL), group (1 for a group ring)
    judges.csv   name, permit, minutes_per_dog (blank: the AKC pace)
    events.csv   one row per breed event, in running-order preference: judge, event, breed, and
                 pin_ring and pin_start for a fixed commitment (H11). Pinned rows with the same
                 judge, ring and start form one block, in file order
    groups.csv   group, judge
    entries.csv  one row per dog: dog, sex, status, exhibitor, judge, event. Every event needs at
                 least one; its entry total and breakdown are counted from them. See
                 io/entries_csv.py
    exhibitors.csv  optional: needed only when some entry names an exhibitor. Without exhibitors,
                 or with none signed up for conflict resolution, conflicts play no part

Only regular breed events of the all-breed show are held (U 2026-11-13).

CSV is only a serialization of the domain model: reading gives a ``Show`` with no schedule.
"""

from __future__ import annotations

import csv
from pathlib import Path

from optdog.breeds import BreedCatalog, default_catalog
from optdog.domain import (
    Block,
    Duration,
    Group,
    Judge,
    JudgingEvent,
    Ring,
    RingSize,
    ScheduledBlock,
    Show,
    TimeOfDay,
)
from optdog.io.entries_csv import entries_of, read_entry_table, write_entries
from optdog.io.program_csv import parse_window

EVENT_FIELDS = ("judge", "event", "breed", "pin_ring", "pin_start")


def _hhmm(t: TimeOfDay | None) -> str:
    return "" if t is None else t.hhmm()


class ProblemFormatError(ValueError):
    """The problem's files do not fit together, e.g. an event names a judge not in judges.csv."""


def write_problem(show: Show, out_dir: str | Path) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def table(name: str, header, rows) -> None:
        with open(out / name, "w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(header)
            w.writerows(rows)

    window = "-".join(_hhmm(t) for t in show.lunch_window) if show.lunch_window else ""
    meta = [("name", show.name), ("date", show.date), ("start", _hhmm(show.start)), ("lunch_window", window)]
    if show.closing_time is not None:
        meta.append(("closing_time", _hhmm(show.closing_time)))
    table("show.csv", ("key", "value"), meta + [("bis_judge", show.bis_judge.name if show.bis_judge else "")])
    group_rings = set(show.group_rings)
    table(
        "rings.csv", ("number", "size", "group"), [(r.number, r.size.name, int(r in group_rings)) for r in show.rings]
    )

    people = {j.name: j for j in show.judges}
    for j in [*show.group_judges.values(), show.bis_judge]:
        if j is not None:
            people.setdefault(j.name, j)
    for e in show.events:
        people.setdefault(e.judge.name, e.judge)
    table(
        "judges.csv",
        ("name", "permit", "minutes_per_dog"),
        [
            (j.name, int(j.permit), "" if j.own_time_per_dog is None else j.own_time_per_dog.minutes)
            for j in people.values()
        ],
    )

    pins = {id(e): sb for sb in show.pinned for e in sb.block.events}

    def row(e: JudgingEvent):
        sb = pins.get(id(e))
        return (
            e.judge.name,
            e.name,
            e.breed.name if e.breed else "",
            sb.ring.number if sb else "",
            _hhmm(sb.start) if sb else "",
        )

    table("events.csv", EVENT_FIELDS, [row(e) for e in show.events])
    table("groups.csv", ("group", "judge"), [(g.value, j.name) for g, j in show.group_judges.items()])
    write_entries(entries_of(show), out)


def read_problem(in_dir: str | Path, catalog: BreedCatalog | None = None) -> Show:
    d = Path(in_dir)
    catalog = catalog or default_catalog()

    def rows(name: str) -> list[dict[str, str]]:
        with open(d / name, newline="") as f:
            return list(csv.DictReader(f))

    meta = {r["key"]: r["value"] for r in rows("show.csv")}
    judges = {
        r["name"]: Judge(
            r["name"],
            bool(int(r["permit"] or 0)),
            Duration(float(r["minutes_per_dog"])) if r["minutes_per_dog"] else None,
        )
        for r in rows("judges.csv")
    }

    def judge(name: str, where: str) -> Judge:
        if name not in judges:
            raise ProblemFormatError(f"{where}: judge {name!r} is not in judges.csv")
        return judges[name]

    rings: list[Ring] = []
    group_rings: list[Ring] = []
    for r in rows("rings.csv"):
        ring = Ring(int(r["number"]), RingSize[r["size"]] if r["size"] else RingSize.XL)
        rings.append(ring)
        if (r.get("group") or "0").strip() == "1":
            group_rings.append(ring)
    by_number = {r.number: r for r in rings}

    try:
        entry_table = read_entry_table(d)
    except ValueError as err:
        raise ProblemFormatError(str(err)) from err
    events: list[JudgingEvent] = []
    pinned: dict[tuple[str, int, TimeOfDay], list[JudgingEvent]] = {}
    for i, r in enumerate(rows("events.csv"), start=2):
        where = f"events.csv, line {i}"
        breed = None
        if r["breed"]:
            breed = catalog.get(r["breed"])
            if breed is None:
                raise ProblemFormatError(f"{where}: breed {r['breed']!r} is not in the AKC catalog")
        try:
            total, counts = entry_table.counts(r["judge"], r["event"], where)
        except ValueError as err:
            raise ProblemFormatError(str(err)) from err
        e = JudgingEvent(r["event"], judge(r["judge"], where), total, breed, counts)
        events.append(e)
        if r.get("pin_ring") or r.get("pin_start"):
            if not (r.get("pin_ring") and r.get("pin_start")):
                raise ProblemFormatError(f"{where}: a pinned event needs both pin_ring and pin_start")
            pinned.setdefault((r["judge"], int(r["pin_ring"]), TimeOfDay.parse(r["pin_start"])), []).append(e)

    blocks = [
        ScheduledBlock(Block(judges[j], tuple(evs)), by_number.get(n, Ring(n)), start)
        for (j, n, start), evs in pinned.items()
    ]
    values = {g.value: g for g in Group}
    group_judges = {}
    for r in rows("groups.csv"):
        if r["group"] not in values:
            raise ProblemFormatError(f"groups.csv: unknown group {r['group']!r}")
        group_judges[values[r["group"]]] = judge(r["judge"], f"groups.csv, {r['group']}")
    bis = judge(meta["bis_judge"], "show.csv, bis_judge") if meta.get("bis_judge") else None
    lunch = parse_window(meta.get("lunch_window", ""))
    if not meta.get("start"):
        raise ProblemFormatError("show.csv: no start (when breed judging may begin, HH:MM)")
    start = TimeOfDay.parse(meta["start"])
    closing = TimeOfDay.parse(meta["closing_time"]) if meta.get("closing_time") else None
    try:
        entries = entry_table.attach(events)
    except ValueError as err:
        raise ProblemFormatError(str(err)) from err
    on_panel = {e.judge.name for e in events}
    return Show(
        name=meta["name"],
        date=meta["date"],
        judges=[j for n, j in judges.items() if n in on_panel],
        events=events,
        rings=rings,
        group_judges=group_judges,
        bis_judge=bis,
        group_rings=tuple(group_rings),
        start=start,
        pinned=blocks,
        lunch_window=lunch,
        closing_time=closing,
        entries=entries,
    )
