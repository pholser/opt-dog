"""Parser for Onofrio judging programs (onofrio.com): one file per cluster, several show days.

A file prints each show's program one after another: the all-breed shows, and the concurrent
specialties and group shows held alongside them. Each program opens with a full-width heading:

    COUNCIL BLUFFS KENNEL CLUB, INC.             <- the club
    Saturday, November 21, 2026                  <- the day
    JUDGING PROGRAM
    The number before each Breed (Variety) ...
    There are 672 dogs entered in this show with a total of 698 entries & 30 dogs entered in
    the 4-6 Month Beginner Puppy Competition.

Then the ring listings, in two columns (half-letter pages, read left then right):

    RING 1                                       <- a judge's stint in a ring
    MS BARBARA C SCHERER (93)                    <- judge; (N): their dogs in this competition, all day
    CONTINUING FROM RING 6
    8:30 am                                      <- block "not before" time
    4 Vizslas 1-2-1-0*                           <- event: entries, name, dogs-bitches-BOB dogs-BOB bitches
    11:50 am                                     <- '*': the judge is provisional for this breed
    LUNCH
    MR SHREVE GOES TO LUNCH                      <- a lunch with no time stated
    MR SHREVE MOVES TO RING 5 FOR BOXER SPECIALTY

Junior Showmanship classes ("5 Open Senior") are listed as events without a breakdown, and so are
obedience and rally classes (with armband lines) and the entries of other competitions, which a
heading under the judge names: ``4-6 MONTH BEGINNER PUPPY`` or ``OPEN SHOW``. The all-breed
show's program is the one with a ``REGULAR VARIETY GROUPS`` table (ring, time, each group's
judge in judging order, BIS); its NOHS and Bred-by-Exhibitor group tables are other competitions.
The breed index at the front abbreviates breed names and gives each day's ring and time.

As for every superintendent, every event of the all-breed show is read so the counts can be
checked, and only its regular breed judging becomes domain objects (U 2026-11-13). Concurrent
specialties and group shows are other shows: they are named in the report and not read.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

import pdfplumber

from optdog.breeds import BreedCatalog, default_catalog
from optdog.domain import EntryCounts, TimeOfDay
from optdog.ingest.common import (
    DAYS,
    GROUP_WORDS,
    GroupsTable,
    ParsedDay,
    ParseReport,
    RawBlock,
    RawEvent,
    assemble,
    clock,
    norm_name,
)
from optdog.ingest.pdftext import Column, extract_columns

I = re.I
RE_SECTION = re.compile(r"^The number before each Breed")
RE_DATE = re.compile(r"^(MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY),", I)
RE_RING = re.compile(r"^RING (\d+)$")
RE_JUDGE = re.compile(r"^(?!RING\b)([A-Z][A-Z .'()\-]*?[A-Z.)])(?:\s+\((\d+)\))?$")
RE_TIME = re.compile(r"^\d{1,2}:\d{2} [ap]m$", I)
RE_BREED = re.compile(r"^(\d+)\s+(\D.*?)\s+(\d+)-(\d+)-(\d+)-(\d+)(\*?)$")
RE_EVENT = re.compile(r"^(\d+)\s+(\D.*)$")
RE_JUNIOR_CLASS = re.compile(r"^(Novice|Open|Master) (Junior|Intermediate|Senior)$", I)
RE_SWEEPS = re.compile(r"Sweepstakes", I)
RE_COMPETITION = {"4-6 MONTH BEGINNER PUPPY": "4-6 Month Beginner Puppy", "OPEN SHOW": "Open Show"}
RE_LUNCH_UNTIMED = re.compile(r"^(MR|MRS|MS|MISS|DR)?\s*[A-Z .'\-]+ GOES TO LUNCH$")
RE_SKIP = re.compile(
    r"^(CONTINUING FROM RING|.* MOVES TO RING|.* RETURNS TO RING|([A-Z ]+ )?SPECIALTY$|"
    r"\d+ minute Lunch Break|4-6 MONTH PUPPY .*GROUP$|BEST 4-6 MONTH PUPPY|FSS GROUP$|MISCELLANEOUS GROUP$|"
    r"BEST IN OPEN SHOW$|\d+ inch:|[\d;\-]+$|Unless otherwise announced|& ORDER TO BE ANNOUNCED|"
    r"Immediately following|The number before|bers following|Breed \(Variety\) \(Dogs|There are |"
    r"Puppy Competition|AKC Weekend Club Hotline|Cancellations page|for event cancellation)",
)
RE_REGULAR_GROUPS = re.compile(r"^REGULAR VARIETY GROUPS$")
RE_OTHER_GROUPS = re.compile(r"^(NOHS GROUPS|BRED-BY-EXHIBITOR GROUPS)")
RE_GROUP_ROW = re.compile(r"^([A-Z-]+) GROUP - (.+)$")
RE_BIS_ROW = re.compile(r"^BEST IN SHOW - (.+)$")
RE_STATED = re.compile(r"There are (\d+) dogs entered in this show with a total of (\d+) entries", I)
RE_STATED_PUPPY = re.compile(r"(\d+) dogs entered in the 4-6 Month Beginner Puppy", I)
RE_STATED_RALLY = re.compile(r"(\d+) dogs and (\d+) entries in Rally", I)
RE_STATED_OPEN = re.compile(r"(\d+) dogs entered in the Open Show", I)
RE_HOURS = re.compile(
    r"^(?:([A-Z]+DAY)(?:\s*-\s*([A-Z]+DAY))?\s+)?SHOW HOURS\s*[-:]?\s*(\d{1,2}:\d{2}\s*[ap]m)\s*(?:to|-)\s*"
    r"(\d{1,2}:\d{2}\s*[ap]m)",
    I,
)
RE_DESIGNATED = re.compile(r"\b([A-Z]+DAY) DESIGNATED SPECIALTY - (.+?)(?: - \d+|$)", re.M)
RE_JUDGE_LIST = re.compile(r"^(.+?)\*?\.{5,}")


@dataclass
class Section:
    """One show's program within the file."""

    title: str
    date: str  # 'Saturday, November 21, 2026'
    statement: str
    page: int
    top: float
    columns: list[Column] = field(default_factory=list)

    def is_heading(self, line: str) -> bool:
        """A piece of this program's heading, cut by the gutter or repeated atop a page."""
        return line in f"{self.title} {self.date} JUDGING PROGRAM {self.statement}"

    @property
    def day(self) -> str:
        m = RE_DATE.match(self.date)
        assert m
        return m.group(1).upper()

    @property
    def all_breed(self) -> bool:
        return any(RE_REGULAR_GROUPS.match(ln.strip()) for c in self.columns for ln in c.lines)


@dataclass
class Scan:
    blocks: list[RawBlock] = field(default_factory=list)
    breaks: list[tuple[int, str, TimeOfDay]] = field(default_factory=list)
    stated: list[tuple[str, str, int]] = field(default_factory=list)  # judge, competition, (N)
    competition_of: dict[int, str] = field(default_factory=dict)  # id(block) -> competition
    groups: GroupsTable | None = None
    untimed_lunches: list[str] = field(default_factory=list)
    starred: int = 0


class OnofrioParser:
    def __init__(self, catalog: BreedCatalog | None = None):
        self.catalog = catalog or default_catalog()

    def parse(self, pdf_path: str | Path, show_name: str | None = None) -> list[ParsedDay]:
        pdf_path = Path(pdf_path)
        sections, cover, judge_list = _sections(pdf_path)
        closing = _closing_times(cover)
        days: dict[str, list[Section]] = defaultdict(list)
        for s in sections:
            days[s.day].append(s)
        index = _parse_index(pdf_path)

        def display(raw: str) -> str:
            return judge_list.get(norm_name(raw)) or raw.strip().title()

        out = []
        for day, secs in days.items():
            main = [s for s in secs if s.all_breed]
            if not main:
                continue
            if len(main) > 1:
                raise ValueError(f"{pdf_path}: {len(main)} all-breed shows on {day}")
            sec = main[0]
            report = ParseReport(source=str(pdf_path), day=day)
            for other in secs:
                if other is not sec:
                    report.not_kept.append(
                        f"the program of {other.title}: another show (a concurrent specialty or "
                        f"group show){_where(other, judge_list)}"
                    )
            scan = self._scan(sec, report)

            pd = assemble(
                pdf_path,
                show_name or sec.title.title(),
                day,
                scan.blocks,
                scan.breaks,
                scan.groups,
                closing.get(day),
                self.catalog,
                report,
                display_name=display,
            )
            self._check(pd, sec, scan, cover, closing.get(day), display, report)
            if day in index:
                _cross_check_index(report, scan, index[day])
            else:
                report.notes.append("no breed index for this day; not cross-checked")
            out.append(pd)
        return out

    # ---------------------------------------------------------------- ring listings

    def _scan(self, sec: Section, report: ParseReport) -> Scan:
        sc = Scan()
        ring: int | None = None
        judge: str | None = None
        competition = "main"
        cur: RawBlock | None = None
        cur_time: TimeOfDay | None = None
        expect_judge = False
        groups_mode: str | None = None  # "regular" or "other" while reading a groups table
        for col in sec.columns:
            for raw in col.lines:
                line = raw.strip()
                if not line or re.fullmatch(r"\d+", line) or sec.is_heading(line):
                    continue
                if m := RE_RING.match(line):
                    ring, judge, cur, cur_time, competition = int(m.group(1)), None, None, None, "main"
                    expect_judge, groups_mode = True, None
                    continue
                if RE_REGULAR_GROUPS.match(line):
                    assert ring is not None
                    sc.groups = GroupsTable((ring,), None)
                    groups_mode, expect_judge = "regular", False
                    continue
                if RE_OTHER_GROUPS.match(line):
                    groups_mode, expect_judge = "other", False
                    continue
                if groups_mode:
                    if groups_mode == "regular" and sc.groups is not None:
                        if RE_TIME.match(line) and sc.groups.start is None:
                            sc.groups.start = clock(line)
                        elif bm := RE_BIS_ROW.match(line):
                            sc.groups.bis = bm.group(1).strip().rstrip("*")
                        elif gm := RE_GROUP_ROW.match(line):
                            g = GROUP_WORDS.get(gm.group(1).lower())
                            if g is not None:
                                sc.groups.order.append((g, gm.group(2).strip().rstrip("*")))
                    continue
                if expect_judge:
                    expect_judge = False
                    if m := RE_JUDGE.match(line):
                        judge = m.group(1).strip()
                        if m.group(2):
                            sc.stated.append((judge, "pending", int(m.group(2))))
                        continue
                if line in RE_COMPETITION:
                    competition = RE_COMPETITION[line]
                    continue
                if sc.stated and sc.stated[-1][1] == "pending":
                    sc.stated[-1] = (sc.stated[-1][0], competition, sc.stated[-1][2])
                if RE_LUNCH_UNTIMED.match(line):
                    if judge is not None and competition == "main":
                        sc.untimed_lunches.append(judge)
                    cur = None
                    continue
                if RE_SKIP.match(line):
                    continue
                if line == "AFTER NOON":
                    # obedience and rally classes judged after the lunch break: the index lists them
                    # at the time of the block they follow
                    continue
                if RE_TIME.match(line):
                    cur_time, cur = clock(line), None
                    continue
                if line == "LUNCH":
                    if ring is not None and judge is not None and cur_time is not None and competition == "main":
                        sc.breaks.append((ring, judge, cur_time))
                    cur = None
                    continue
                m = RE_BREED.match(line) or RE_EVENT.match(line)
                if m is None:
                    report.unparsed.append(f"p{col.page}{col.side}: {line}")
                    continue
                if ring is None or judge is None or cur_time is None:
                    report.unparsed.append(f"(no ring/judge/time) p{col.page}{col.side}: {line}")
                    continue
                if cur is None:
                    cur = RawBlock(ring, judge, cur_time, all_breed=competition == "main")
                    sc.blocks.append(cur)
                    sc.competition_of[id(cur)] = competition
                name = m.group(2).strip()
                if m.re is RE_BREED:
                    # the breakdown is the regular classes and BOB; the rest of the entries are
                    # non-regular classes (veterans), which it does not print
                    counts = EntryCounts(*(int(m.group(k)) for k in (3, 4, 5, 6)))
                    counts = replace(counts, nonregular=max(0, int(m.group(1)) - counts.total))
                    sc.starred += bool(m.group(7)) and competition == "main"
                    cur.events.append(RawEvent(name, competition == "main", int(m.group(1)), counts))
                else:
                    name = name.rstrip("*").strip()  # a junior class's judge can be provisional too
                    if (
                        competition == "main"
                        and not RE_SWEEPS.search(name)
                        and not RE_JUNIOR_CLASS.match(name)
                        and self.catalog.get(name) is not None
                    ):
                        report.unparsed.append(f"(a breed without its breakdown) p{col.page}{col.side}: {line}")
                    cur.events.append(RawEvent(name, False, int(m.group(1))))
        # a judge's count printed with no event after it
        sc.stated = [(j, "main" if c == "pending" else c, n) for j, c, n in sc.stated]
        return sc

    # ---------------------------------------------------------------- checks

    def _check(
        self, pd: ParsedDay, sec: Section, sc: Scan, cover: list[str], closing, display, report: ParseReport
    ) -> None:
        by_comp: dict[str, list[RawEvent]] = defaultdict(list)
        for rb in sc.blocks:
            by_comp[sc.competition_of[id(rb)]].extend(rb.events)
        main = by_comp.get("main", [])
        juniors = [e for e in main if RE_JUNIOR_CLASS.match(e.name)]
        sweeps = [e for e in main if RE_SWEEPS.search(e.name)]
        trial = [e for e in main if not e.breed and e not in juniors and e not in sweeps]
        rally = [e for e in trial if e.name.lower().startswith("rally")]
        for comp, evs in by_comp.items():
            if comp != "main":
                report.not_kept.append(
                    f"{len(evs)} events of the {comp} competition ({sum(e.entries for e in evs)} dogs)"
                )
        if juniors:
            report.not_kept.append(
                f"{len(juniors)} Junior Showmanship classes ({sum(e.entries for e in juniors)} juniors)"
            )
        if sweeps:
            report.not_kept.append(f"{len(sweeps)} sweepstakes of a designated specialty")
        if trial:
            report.not_kept.append(f"{len(trial)} obedience and rally classes")
        for dm in RE_DESIGNATED.finditer(" ".join(cover)):
            if dm.group(1).upper() == sec.day:
                report.notes.append(
                    f"designated specialty: {dm.group(2).strip()}; its breed judging is the all-breed "
                    "show's and is kept"
                )
        if sc.starred:
            report.notes.append(
                f"{sc.starred} breeds marked '*': the judge is provisional for them (the program's footnote)"
            )
        if sc.untimed_lunches:
            names = ", ".join(sorted({display(j) for j in sc.untimed_lunches}))
            report.notes.append(f"lunch stated without a time for {names}: imputed as for an unstated lunch")
        # a judge's (N) covers all their dogs in that competition, juniors, obedience and sweepstakes included
        stated: dict[tuple[str, str], int] = defaultdict(int)
        for j, comp, n in sc.stated:
            stated[(norm_name(j), comp)] += n
        for (key, comp), n in stated.items():
            parsed = sum(
                e.entries
                for rb in sc.blocks
                if norm_name(rb.judge) == key and sc.competition_of[id(rb)] == comp
                for e in rb.events
            )
            what = "" if comp == "main" else f" ({comp})"
            name = next((display(rb.judge) for rb in sc.blocks if norm_name(rb.judge) == key), key)
            report.checks.append((f"{name} total dogs{what}", n, parsed))
        # the show's entries are everything in its listings but rally, which is stated apart: breeds,
        # juniors, obedience and a designated specialty's sweepstakes. Its dogs include dogs entered
        # only in obedience, so they cannot be counted from the listings.
        breed = [e for e in main if e.breed]
        if m := RE_STATED.search(sec.statement):
            report.checks.append(
                ("entries (all but rally)", int(m.group(2)), sum(e.entries for e in main if e not in rally))
            )
            report.notes.append(
                f"program states {m.group(1)} dogs; breed entries parsed: {sum(e.entries for e in breed)}"
            )
        if m := RE_STATED_RALLY.search(sec.statement):
            report.checks.append(("rally entries", int(m.group(2)), sum(e.entries for e in rally)))
        if m := RE_STATED_OPEN.search(sec.statement):
            report.checks.append(
                ("Open Show dogs", int(m.group(1)), sum(e.entries for e in by_comp.get("Open Show", [])))
            )
        if m := RE_STATED_PUPPY.search(sec.statement):
            puppy = by_comp.get("4-6 Month Beginner Puppy", [])
            report.checks.append(("4-6 Month Beginner Puppy dogs", int(m.group(1)), sum(e.entries for e in puppy)))
        report.checks.append(("breeds or varieties kept", len(breed), len(pd.program.show.events)))
        if closing is not None:
            report.notes.append(f"show hours end at {closing}: the closing time")
        else:
            report.notes.append("no show hours for this day on the cover: no closing time")
        report.notes.append("the program states no breed-judging start; the first block's time is used")


# --------------------------------------------------------------------------- the file's layout


def _sections(pdf_path: Path) -> tuple[list[Section], list[str], dict[str, str]]:
    """The file's show programs, each with its columns; the cover pages' lines; the judges list
    (``norm_name`` -> the name as the list prints it)."""
    sections: list[Section] = []
    cuts: dict[int, list[float]] = defaultdict(list)
    cover: list[str] = []
    judge_list: dict[str, str] = {}
    with pdfplumber.open(pdf_path) as pdf:
        for n, page in enumerate(pdf.pages, 1):
            lines = page.extract_text_lines()
            texts = [ln["text"].strip() for ln in lines]
            if not sections:
                cover += texts
            for t in texts:
                if m := RE_JUDGE_LIST.match(t):
                    judge_list[norm_name(m.group(1))] = m.group(1).strip()
            for k, t in enumerate(texts):
                if not (RE_SECTION.match(t) and k >= 3 and texts[k - 1] == "JUDGING PROGRAM"):
                    continue
                if not RE_DATE.match(texts[k - 2]):
                    continue
                top = lines[k - 3]["top"] - 1
                end = next((i for i in range(k, min(k + 8, len(texts))) if texts[i].startswith("RING ")), k + 8)
                statement = " ".join(texts[k:end])
                sections.append(Section(texts[k - 3], texts[k - 2], statement, n, top))
                cuts[n].append(top)
    columns = extract_columns(pdf_path, cuts=lambda page: cuts.get(page.page_number, []))
    # a band below a cut belongs to the section that heading starts; band 0 to the one before
    starts = {(s.page, i + 1): s for page in cuts for i, s in enumerate(x for x in sections if x.page == page)}
    current: Section | None = None
    for col in columns:
        if col.band:
            current = starts[(col.page, col.band)]
        if current is not None:
            current.columns.append(col)
    return sections, cover, judge_list


def _where(sec: Section, judge_list: dict[str, str]) -> str:
    """Where and when another show judges, as far as its listings say: its rings, its earliest
    time and those of its judges the judges list names (a specialty's layout may run across the
    gutter and cut a name), who may also judge the all-breed show that day."""
    rings: set[int] = set()
    judges: list[str] = []
    times: list[TimeOfDay] = []
    after_ring = False
    for col in sec.columns:
        for raw in col.lines:
            line = raw.strip()
            if m := re.match(r"^RING (\d+)\b", line):
                rings.add(int(m.group(1)))
                after_ring = True
                continue
            if after_ring and (m := RE_JUDGE.match(line)):
                name = judge_list.get(norm_name(m.group(1)))
                if name and name not in judges:
                    judges.append(name)
            if RE_TIME.match(line) and (t := clock(line)) is not None:
                times.append(t)
            after_ring = False
    if not rings:
        return ""
    when = f" from {min(times)}" if times else ""
    who = f", judged by {', '.join(judges)}" if judges else ""
    return f": ring {', '.join(map(str, sorted(rings)))}{when}{who}"


def _closing_times(cover: list[str]) -> dict[str, TimeOfDay]:
    """Each day's closing time, the end of its show hours on the cover: 'SHOW HOURS - 6:00 am to
    6:00 pm' for every day, or 'SATURDAY - MONDAY SHOW HOURS: 6:00 am - 8:00 pm' for some."""
    out: dict[str, TimeOfDay] = {}
    for line in cover:
        m = RE_HOURS.match(line)
        if not m or (end := clock(m.group(4))) is None:
            continue
        first, last = (m.group(1) or "").upper(), (m.group(2) or m.group(1) or "").upper()
        if first in DAYS and last in DAYS:  # 'SATURDAY - MONDAY' runs across the weekend
            a, n = DAYS.index(first), (DAYS.index(last) - DAYS.index(first)) % 7 + 1
            days = tuple(DAYS[(a + i) % 7] for i in range(n))
        else:
            days = DAYS
        for d in days:
            out[d] = end
    return out


@dataclass(frozen=True)
class IndexEntry:
    name: str  # abbreviated: 'GERM SHT PNT'
    ring: int
    time: TimeOfDay


def _parse_index(pdf_path: Path) -> dict[str, list[IndexEntry]]:
    """The breed index ('JUDGING PROGRAM BY ALPHABETICAL ORDER'): per day, each breed's ring and
    time. Rows are two breeds wide and a breed not judged on a day leaves that day's cells blank,
    so each ring/time pair is assigned to the day whose heading is nearest above it."""
    abbrev = {d[:3]: d for d in DAYS}
    out: dict[str, list[IndexEntry]] = defaultdict(list)
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            if "JUDGING PROGRAM BY ALPHABETICAL ORDER" not in text:
                continue
            words = page.extract_words()
            heads = [(w["x0"] + w["x1"]) / 2 for w in words if w["text"] in abbrev]
            head_day = [abbrev[w["text"]] for w in words if w["text"] in abbrev]
            head_top = min((w["top"] for w in words if w["text"] in abbrev), default=None)
            if head_top is None:
                continue
            rows: dict[int, list[dict]] = defaultdict(list)
            for w in words:
                if w["top"] > head_top + 15:
                    rows[round(w["top"])].append(w)
            for _, ws in sorted(rows.items()):
                ws.sort(key=lambda w: w["x0"])
                name: list[str] = []
                i = 0
                while i < len(ws):
                    t = ws[i]["text"]
                    if (
                        t.isdigit()
                        and i + 2 < len(ws)
                        and re.fullmatch(r"\d{1,2}:\d{2}", ws[i + 1]["text"])
                        and ws[i + 2]["text"].lower() in ("am", "pm")
                    ):
                        x = (ws[i]["x0"] + ws[i + 2]["x1"]) / 2
                        day = head_day[min(range(len(heads)), key=lambda k: abs(heads[k] - x))]
                        when = clock(f"{ws[i + 1]['text']} {ws[i + 2]['text']}")
                        if when is not None:
                            out[day].append(IndexEntry(" ".join(name), int(t), when))
                        i += 3
                        continue
                    if i and ws[i - 1]["text"].lower() in ("am", "pm"):
                        name = []
                    name.append(t)
                    i += 1
    return out


def _cross_check_index(report: ParseReport, sc: Scan, index: list[IndexEntry]) -> None:
    """The index abbreviates breed names, so it is compared with the listings by ring and time:
    as many index rows at each ring and time as events of the all-breed show listed there (breeds,
    junior classes, obedience and rally classes, a designated specialty's sweepstakes)."""
    listed = Counter((rb.ring, rb.start) for rb in sc.blocks if sc.competition_of[id(rb)] == "main" for e in rb.events)
    indexed = Counter((e.ring, e.time) for e in index)
    for key in sorted(set(listed) | set(indexed)):
        if listed[key] != indexed[key]:
            names = ", ".join(e.name for e in index if (e.ring, e.time) == key)
            report.index_mismatches.append(
                f"ring {key[0]} at {key[1]}: index {indexed[key]} ({names}), listings {listed[key]}"
            )
    matched = sum(min(listed[k], indexed[k]) for k in indexed)
    report.checks.append(("breed index rows matching listings (by ring and time)", len(index), matched))
