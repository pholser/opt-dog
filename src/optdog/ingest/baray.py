"""Parser for Baray judging programs: one file per cluster, one or more show days.

Layout (letter or legal pages, three columns). Each day's program opens with a full-width heading
and statement:

    PROGRAM OF JUDGING – SATURDAY, MAY 3, 2025
    There are 872 dogs entered in this show with a total entry of 972
    ENTRIES: 745 Conformation, 15 Jr. Showmanship, 16 Sweepstakes, 10 Veteran Sweepstakes,
    35 Beginner Puppy, 72 Obedience, 79 Rally

then the groups table and the ring listings, read column by column:

    REGULAR GROUPS will begin no earlier than 1:45PM in Rings 1 & 2. Group Order will be
    announced at 1:15PM.
    Toy ....................Mr. Thomas Nesbitt       <- each group's judge, not in judging order
    Best In Show ...........David B Swartwood
    RING 1 – MR. TIMOTHY CATTERSON=50 OF 138          <- a stint: its dogs, of the judge's day
    8:00 AM                                           <- block "not before" time
    10 Setters (English) ..........4-3-3/0            <- dogs-bitches[-non-regular]-BOB dogs/bitches
    61 Spaniels (Welsh Springer) ..........           <- the breakdown can wrap to the next line
    12-11-2vd-3vb-14/18
    15 Jr Showmanship ..........2ni-1oj-5oi-6os-1m    <- other competitions have other breakdowns
    LUNCH – Moves to Ring 7                           <- a lunch with no time stated
    RING 3 – DACHSHUND                                <- a ring given to a concurrent specialty
    CONCURRENT SPECIALTY / SEE SEPARATE SCHEDULE

The index of breeds (full names, entries, ring, time) follows each day's listings, and sometimes
shares a page with them: a heading may span only the middle and right columns, beside the left
column's listings. NOHS, Bred-by-Exhibitor and Veteran group tables are other competitions.

As for every superintendent, every event of the all-breed show is read so the counts can be
checked, and only its regular breed judging becomes domain objects (U 2026-11-13).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

import pdfplumber

from optdog.breeds import BreedCatalog, default_catalog, name_key
from optdog.domain import EntryCounts, Group, JudgingProgram, TimeOfDay
from optdog.ingest.common import (
    GROUP_WORDS,
    GroupsTable,
    IndexRow,
    ParsedDay,
    ParseReport,
    RawBlock,
    RawEvent,
    assemble,
    clock,
    cross_check_index,
    norm_name,
)
from optdog.params import ShowParameters

RE_STATEMENT = re.compile(r"There are (\d+) dogs entered in this show with a total entry of (\d+)", re.I)
RE_DAY = re.compile(r"\b(MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)\b", re.I)
RE_ENTRY_KIND = re.compile(
    r"(\d+) (Conformation|Jr\. ?Showmanship|Veteran Sweepstakes|Sweepstakes|Beginner Puppy|Obedience|Rally)", re.I
)
RE_STINT = re.compile(r"^RING (\d+) [–-] (.+?)=(\d+)(?: OF (\d+))?$")
RE_OTHER_RING = re.compile(r"^RING (\d+) [–-] (.+)$")
RE_TIME = re.compile(r"^(\d{1,2}:\d{2} ?[AP]M)(?:\s*[–-]\s*.+)?$")
RE_EVENT = re.compile(r"^(\d+) (\S.*?)\s*\.{2,}\s*(.*)$")
# dogs-bitches, non-regular classes ("2vd", "1hcd"), BOB dogs/bitches, more non-regular classes ("1br")
RE_COUNTS = re.compile(r"^(\d+)-(\d+)((?:-\d+[a-z]+)*)-(\d+)/(\d+)((?:-\d+[a-z]+)*)$")
RE_BREED_NO_LEADER = re.compile(r"^(\d+) (\D.*?)[\s.]+(\d+-\d+(?:-\d+[a-z]+)*-\d+/\d+(?:-\d+[a-z]+)*)$")
# another competition printed without dot leaders: "22 Beginner Puppy 8Sp, 2Hn, ..."
RE_OTHER_NO_LEADER = re.compile(r"^(\d+) (Beginner Puppy|Jr\.? Showmanship) (.*)$", re.I)
RE_INDEX_ROW = re.compile(r"^(\d+) ([A-Z][A-Z0-9 ().,'’&/-]*?) (\d+) (\d{1,2}:\d{2}[AP]M)$")
RE_CONTINUATION = re.compile(r"^[\d\[P][\w\s,\-\[\]()/+.]*$")  # a wrapped breakdown or armband list
RE_REGULAR_GROUPS = re.compile(r"BEST IN SHOW AND VARIETY GROUPS$")
RE_OTHER_GROUPS = re.compile(r"\b(NOHS|BBE|VETERAN)\b.*GROUPS?\b|^NOHS BEST IN SHOW", re.I)
RE_GROUP_ROW = re.compile(r"^(Sporting|Hound|Working|Terrier|Toy|Non-Sporting|Herding|Best In Show)\s*\.{2,}\s*(.+)$")
RE_GROUPS_WHEN = re.compile(r"no earlier\s+than\s+(\d{1,2}:\d{2}\s*[AP]M)\s+in\s+Rings?\s+([\d\s&,and]+?)\.", re.I)
RE_JUNIORS = re.compile(r"^Jr\.? Showmanship$", re.I)
RE_SWEEPS = re.compile(r"Sweepstakes", re.I)
RE_PUPPY = re.compile(r"^Beginner Puppy$", re.I)
RE_RALLY = re.compile(r"^Rally\b", re.I)
RE_HOURS = re.compile(r"SHOW HOURS[^0-9]{0,20}(\d{1,2}:\d{2}\s*[AP]M)\s*(?:to|-|–)\s*(\d{1,2}:\d{2}\s*[AP]M)", re.I)
RE_JUDGE_LIST = re.compile(r"^(.+?)\*?\s*\[\d+\]")
RE_SKIP = re.compile(
    r"^(Moves to Ring|Returns to Ring|CONCURRENT SPECIALTY|SEE SEPARATE SCHEDULE|AFTERNOON$|"
    r"\d+ • .+ • \d{4}$|www\.|# \w+ BREEDS? R TIME$|INDEX OF BREEDS|This index has been prepared|"
    r"and Best of Breed \(Variety\)|For your convenience|Breed\(s\) is \(are\)|The entry figures are not|"
    r"all dogs entered will be present|and the main schedule|.* CONCURRENT SPECIALTY( #?\d+)?$|"
    r"to be judged and \(2\)|be taken as a representation|Show day\. If there is a discrepancy|MEMORIAL DAY$)",
    re.I,
)


# --------------------------------------------------------------------------- reading the pages


@dataclass(frozen=True)
class Line:
    page: int
    side: str  # L, M or R: a column; W: spans the middle and right columns; F: the full width
    text: str


def _gutters(page, words: list[dict]) -> tuple[float, float]:
    """The two gutters: in each candidate band, the x crossed by the fewest words."""
    width = page.width
    out = []
    for lo, hi in ((0.25, 0.42), (0.58, 0.75)):
        mid = width * (lo + hi) / 2
        out.append(
            float(
                min(
                    range(int(width * lo), int(width * hi)),
                    key=lambda x: (sum(1 for w in words if w["x0"] < x < w["x1"]), abs(x - mid)),
                )
            )
        )
    return out[0], out[1]


def _crosses(chars: list[dict], g: float) -> bool:
    """A line's text runs across the gutter at ``g``: a character straddles it, or the characters
    either side of it are closer than the space between columns."""
    if any(c["x0"] < g < c["x1"] for c in chars):
        return True
    left = [c for c in chars if c["x1"] <= g]
    right = [c for c in chars if c["x0"] >= g]
    return bool(left and right and right[0]["x0"] - left[-1]["x1"] < 3.5)


def _runs(lines: list[dict], test) -> list[tuple[float, float, list[dict]]]:
    """Consecutive lines passing ``test``, as (top, bottom, lines)."""
    out: list[tuple[float, float, list[dict]]] = []
    prev = False
    for ln in lines:
        ok = test(ln)
        if ok and prev:
            out[-1] = (out[-1][0], ln["bottom"], [*out[-1][2], ln])
        elif ok:
            out.append((ln["top"], ln["bottom"], [ln]))
        prev = ok
    return out


def _text(page, x0: float, x1: float, y0: float, y1: float) -> list[str]:
    if y1 - y0 <= 1:
        return []
    return (page.within_bbox((x0, y0, x1, min(y1, page.height))).extract_text() or "").splitlines()


def read_lines(pdf_path: str | Path) -> Iterator[Line]:
    """Every line of the file in reading order. Full-width lines cut a page across; between them
    the left column is read, then the middle and right columns, which lines spanning only those
    two cut again."""
    with pdfplumber.open(pdf_path) as pdf:
        for n, page in enumerate(pdf.pages, 1):
            words = page.extract_words()
            lines = page.extract_text_lines(return_chars=True)
            for ln in lines:
                ln["chars"].sort(key=lambda c: c["x0"])
            # headings and paragraphs that span columns cross the gutters too; find the gutters again
            # from the column text alone
            g1, g2 = _gutters(page, words)
            spanning = [
                ln
                for ln in lines
                if _crosses(ln["chars"], g1) or _crosses([c for c in ln["chars"] if c["x0"] >= g1], g2)
            ]
            in_columns = [
                w
                for w in words
                if not any(ln["top"] - 1 <= w["top"] and w["bottom"] <= ln["bottom"] + 1 for ln in spanning)
            ]
            g1, g2 = _gutters(page, in_columns)

            def full(ln, g1=g1):
                return _crosses(ln["chars"], g1)

            def spans_right(ln, g1=g1, g2=g2):
                return not full(ln) and _crosses([c for c in ln["chars"] if c["x0"] >= g1], g2)

            y = 0.0
            for top, bottom, full_lines in [*_runs(lines, full), (page.height + 1, page.height + 1, [])]:
                for t in _text(page, 0, g1, y, top):
                    yield Line(n, "L", t)
                sub_y = y
                band = [ln for ln in lines if ln["top"] >= y and ln["bottom"] <= top]
                for stop, sub_bottom, wide in [*_runs(band, spans_right), (top, top, [])]:
                    for t in _text(page, g1, g2, sub_y, stop):
                        yield Line(n, "M", t)
                    for t in _text(page, g2, page.width, sub_y, stop):
                        yield Line(n, "R", t)
                    for ln in wide:
                        for t in _text(page, g1, page.width, ln["top"] - 0.5, ln["bottom"] + 0.5):
                            yield Line(n, "W", t)
                    sub_y = max(sub_y, sub_bottom)
                for ln in full_lines:
                    yield Line(n, "F", ln["text"])
                y = max(y, bottom)


# --------------------------------------------------------------------------- one day


@dataclass
class Stint:
    ring: int
    judge: str
    stated: int  # the stint's dogs
    of: int | None  # the judge's dogs for the day, when they judge more than one stint
    blocks: list[RawBlock] = field(default_factory=list)


@dataclass
class Scan:
    stints: list[Stint] = field(default_factory=list)
    other_rings: list[str] = field(default_factory=list)
    groups: GroupsTable | None = None
    groups_text: str = ""
    index: list[IndexRow] = field(default_factory=list)
    lunches: int = 0
    braces: dict[int, int] = field(default_factory=dict)  # id(event) -> brace entries, two dogs each

    @property
    def blocks(self) -> list[RawBlock]:
        return [b for s in self.stints for b in s.blocks]


class BarayParser:
    def __init__(self, catalog: BreedCatalog | None = None):
        self.catalog = catalog or default_catalog()
        self._judge_list: dict[str, str] = {}

    def parse(self, pdf_path: str | Path, show_name: str | None = None) -> list[ParsedDay]:
        pdf_path = Path(pdf_path)
        lines = list(read_lines(pdf_path))
        anchors = [i for i, ln in enumerate(lines) if RE_STATEMENT.search(ln.text)]
        judge_list = self._judge_list = {
            norm_name(m.group(1)): m.group(1).strip()
            for ln in lines[: anchors[0] if anchors else len(lines)]
            if (m := RE_JUDGE_LIST.match(ln.text.strip()))
        }
        cover = " ".join(ln.text for ln in lines[: anchors[0] if anchors else len(lines)])
        hours = RE_HOURS.search(cover)
        closing = clock(hours.group(2)) if hours else None
        out = []
        for k, a in enumerate(anchors):
            head = next((i for i in range(a - 1, max(-1, a - 6), -1) if RE_DAY.search(lines[i].text)), a)
            day_m = RE_DAY.search(lines[head].text)
            day = day_m.group(1).upper() if day_m else "UNKNOWN"
            nxt = anchors[k + 1] if k + 1 < len(anchors) else len(lines)
            nxt_head = (
                next((i for i in range(nxt - 1, max(-1, nxt - 6), -1) if RE_DAY.search(lines[i].text)), nxt)
                if nxt < len(lines)
                else nxt
            )
            body = lines[a:nxt_head]
            statement = " ".join(ln.text for ln in body[:6])
            report = ParseReport(source=str(pdf_path), day=day)
            sc = self._scan(body, report)

            def display(raw: str) -> str:
                return judge_list.get(norm_name(raw)) or raw.strip().title()

            pd = assemble(
                pdf_path,
                show_name or "Unknown show",
                day,
                sc.blocks,
                [],
                sc.groups,
                closing,
                self.catalog,
                report,
                display_name=display,
            )
            self._check(pd, sc, statement, closing, display, report)
            if pd.program.groups is not None:
                pd.program.groups = replace(pd.program.groups, order=readiness_order(pd.program))
                report.notes.append(
                    "the program does not publish the group order ('announced' on the day): groups are timed in "
                    "the order their breeds and judges are done, which gives the published program its earliest finish"
                )
            if sc.index:
                braces = sc.braces

                def dogs(e: RawEvent, braces: dict[int, int] = braces) -> int:
                    # the index gives "an approximation of the number of dogs": a brace is two
                    return e.entries + braces.get(id(e), 0)

                cross_check_index(report, sc.blocks, sc.index, key=self._breed_key, count=dogs)
            else:
                report.notes.append("no breed index found; not cross-checked")
            out.append(pd)
        return out

    def _breed_key(self, name: str) -> str:
        """The catalog's name for a breed printed in either spelling, so "Manchester Terriers (Std)"
        in the listings meets "MANCHESTER TERRIERS (STANDARD)" in the index."""
        breed = self.catalog.get(name)
        return name_key(breed.name if breed else name)

    # ---------------------------------------------------------------- ring listings

    def _scan(self, body: list[Line], report: ParseReport) -> Scan:
        sc = Scan()
        stint: Stint | None = None
        other = False  # the current ring belongs to a concurrent specialty or another event
        cur: RawBlock | None = None
        cur_time: TimeOfDay | None = None
        pending: RawEvent | None = None  # an event whose breakdown is on the next line
        groups_mode: str | None = None
        for ln in body:
            text = ln.text.strip()
            if not text or ln.side == "F" or re.fullmatch(r"\d+", text):
                continue
            if pending is not None:
                if m := RE_COUNTS.match(text):
                    pending.counts, pending.breed = _counts(m), not other
                    sc.braces[id(pending)] = _braces(m)
                    pending = None
                    continue
                pending = None
            if m := RE_INDEX_ROW.match(text):
                h = clock(m.group(4))
                if h is not None:
                    sc.index.append(IndexRow(m.group(2).strip(), int(m.group(1)), h, int(m.group(3))))
                continue
            if RE_REGULAR_GROUPS.search(text):
                groups_mode, sc.groups = "regular", GroupsTable((), None)
                continue
            if RE_OTHER_GROUPS.search(text):
                groups_mode = "other"
                continue
            if m := RE_STINT.match(text):
                groups_mode, other, cur, cur_time = None, False, None, None
                stint = Stint(
                    int(m.group(1)), m.group(2).strip(), int(m.group(3)), int(m.group(4)) if m.group(4) else None
                )
                sc.stints.append(stint)
                continue
            if m := RE_OTHER_RING.match(text):
                groups_mode, other, cur, cur_time, stint = None, True, None, None, None
                sc.other_rings.append(f"ring {m.group(1)}: {m.group(2).strip()}")
                continue
            if groups_mode == "regular" and sc.groups is not None:
                if m := RE_GROUP_ROW.match(text):
                    name = m.group(2).strip().rstrip("*")
                    if m.group(1) == "Best In Show":
                        sc.groups.bis = name
                    elif (g := GROUP_WORDS.get(m.group(1).lower())) is not None:
                        sc.groups.order.append((g, name))
                else:
                    sc.groups_text += " " + text
                    if (w := RE_GROUPS_WHEN.search(sc.groups_text)) and sc.groups.start is None:
                        sc.groups.start = clock(w.group(1))
                        sc.groups.rings = tuple(int(x) for x in re.findall(r"\d+", w.group(2)))
                continue
            if groups_mode == "other":
                continue
            if RE_SKIP.match(text):
                continue
            if text.upper().startswith("LUNCH"):
                if stint is not None and not other:
                    sc.lunches += 1
                cur = None
                continue
            if m := RE_TIME.match(text):
                cur_time, cur = clock(m.group(1).replace(" ", "")), None
                continue
            m = RE_EVENT.match(text) or RE_BREED_NO_LEADER.match(text) or RE_OTHER_NO_LEADER.match(text)
            if m is None:
                if RE_CONTINUATION.match(text):
                    continue  # the rest of a non-breed breakdown or an armband list
                report.unparsed.append(f"p{ln.page}{ln.side}: {text}")
                continue
            if other:
                continue  # a concurrent specialty's ring: listed in its own schedule
            if stint is None or cur_time is None:
                report.unparsed.append(f"(no ring/judge/time) p{ln.page}{ln.side}: {text}")
                continue
            if cur is None:
                cur = RawBlock(stint.ring, stint.judge, cur_time, all_breed=True)
                stint.blocks.append(cur)
            name, rest = m.group(2).strip(), m.group(3).strip()
            ev = RawEvent(name, False, int(m.group(1)))
            if cm := RE_COUNTS.match(rest):
                ev.counts, ev.breed = _counts(cm), True
                sc.braces[id(ev)] = _braces(cm)
            elif not rest and not RE_SWEEPS.search(name):
                pending = ev  # the breakdown is on the next line
            cur.events.append(ev)
        # one name per judge: stints can print a judge with or without a middle initial or title; the
        # spelling the judges list knows wins, else the longest
        spellings: dict[str, list[str]] = {}
        for st in sc.stints:
            spellings.setdefault(judge_key(st.judge), []).append(st.judge)
        best = {
            k: max(names, key=lambda n: (norm_name(n) in self._judge_list, len(n))) for k, names in spellings.items()
        }
        for st in sc.stints:
            st.judge = best[judge_key(st.judge)]
        for st in sc.stints:
            for b in st.blocks:
                b.judge = st.judge
        return sc

    # ---------------------------------------------------------------- checks

    def _check(self, pd: ParsedDay, sc: Scan, statement: str, closing, display, report: ParseReport) -> None:
        events = [e for b in sc.blocks for e in b.events]
        breed = [e for e in events if e.breed]
        juniors = [e for e in events if RE_JUNIORS.match(e.name)]
        puppy = [e for e in events if RE_PUPPY.match(e.name)]
        vet_sweeps = [e for e in events if re.search(r"Veteran Sweepstakes", e.name, re.I)]
        sweeps = [e for e in events if RE_SWEEPS.search(e.name) and e not in vet_sweeps]
        rally = [e for e in events if RE_RALLY.match(e.name)]
        known = {id(e) for e in breed + juniors + puppy + sweeps + vet_sweeps + rally}
        obedience = [e for e in events if id(e) not in known]
        # each stint's dogs; each judge's day
        # a stint's count is dogs: a dog in two sweepstakes counts once, so sweepstakes-only stints
        # cannot be checked from their entries
        sweeps_only = {id(st) for st in sc.stints if all(RE_SWEEPS.search(e.name) for b in st.blocks for e in b.events)}
        for st in sc.stints:
            if id(st) in sweeps_only:
                report.notes.append(
                    f"{display(st.judge)} ring {st.ring}: sweepstakes only, {st.stated} dogs (not checked)"
                )
                continue
            got = sum(e.entries for b in st.blocks for e in b.events)
            report.checks.append((f"{display(st.judge)} ring {st.ring} dogs", st.stated, got))
        days: dict[str, tuple[int, int]] = {}
        for st in sc.stints:
            if id(st) in sweeps_only:
                continue
            key = judge_key(st.judge)
            stated = st.of if st.of is not None else st.stated
            got = sum(e.entries for s in sc.stints if judge_key(s.judge) == key for b in s.blocks for e in b.events)
            if key in days and days[key][0] != stated:
                report.notes.append(f"{display(st.judge)}: day totals differ between stints ({days[key][0]}, {stated})")
            days.setdefault(key, (stated, got))
        for key, (stated, got) in days.items():
            name = next(display(s.judge) for s in sc.stints if judge_key(s.judge) == key)
            report.checks.append((f"{name} total dogs", stated, got))
        # the statement: total entry and each kind of entry
        if m := RE_STATEMENT.search(statement):
            report.notes.append(f"program states {m.group(1)} dogs and a total entry of {m.group(2)}")
            report.checks.append(("total entry", int(m.group(2)), sum(e.entries for e in events)))
        kinds = {k.lower().replace(" ", ""): int(n) for n, k in RE_ENTRY_KIND.findall(statement)}
        parsed = {
            "conformation": breed,
            "jr.showmanship": juniors,
            "sweepstakes": sweeps,
            "veteransweepstakes": vet_sweeps,
            "beginnerpuppy": puppy,
            "obedience": obedience,
            "rally": rally,
        }
        for k, stated in kinds.items():
            if k in parsed:
                report.checks.append((f"{k} entries", stated, sum(e.entries for e in parsed[k])))
        report.checks.append(("breeds or varieties kept", len(breed), len(pd.program.show.events)))
        for what, evs in (
            ("Junior Showmanship", juniors),
            ("Beginner Puppy", puppy),
            ("sweepstakes", sweeps + vet_sweeps),
            ("obedience", obedience),
            ("rally", rally),
        ):
            if evs:
                report.not_kept.append(f"{sum(e.entries for e in evs)} {what} entries ({len(evs)} events)")
        for r in sc.other_rings:
            report.not_kept.append(f"{r}: a concurrent specialty or other event, in its own schedule")
        if sc.lunches:
            report.notes.append(f"{sc.lunches} lunches stated without a time: imputed as for an unstated lunch")
        if closing is not None:
            report.notes.append(f"show hours end at {closing}: the closing time")
        else:
            report.notes.append("no show hours on the cover: no closing time")
        report.notes.append("the program states no breed-judging start; the first block's time is used")


def _braces(m: re.Match) -> int:
    """Brace entries ("1br"): one entry, two dogs."""
    return sum(int(x) for x in re.findall(r"-(\d+)br\b", m.group(3) + m.group(6)))


def judge_key(name: str) -> str:
    """A judge's first and last name, without title, middle initials or suffix."""
    words = [w for w in norm_name(name).split() if w not in ("jr", "sr", "ii", "iii", "md", "dvm", "phd")]
    return f"{words[0]} {words[-1]}" if len(words) > 1 else " ".join(words)


def _counts(m: re.Match) -> EntryCounts:
    nonregular = sum(int(x) for x in re.findall(r"-(\d+)[a-z]+", m.group(3) + m.group(6)))
    return EntryCounts(int(m.group(1)), int(m.group(2)), int(m.group(4)), int(m.group(5)), nonregular)


def readiness_order(program: JudgingProgram, params: ShowParameters | None = None) -> tuple[Group, ...]:
    """The groups in the order they become ready: when their breeds are done and their judge is
    free. Run back to back in one ring from a fixed start, this order finishes earliest (ordering
    by release time is optimal for one machine's makespan)."""
    plan = program.groups
    assert plan is not None
    p = params or ShowParameters()
    probe = replace(plan, start=TimeOfDay.MIDNIGHT)
    saved, program.groups = program.groups, probe
    try:
        timeline = program.group_timeline(judge_travel=p.judge_travel)
    finally:
        program.groups = saved
    assert timeline is not None
    listed = list(plan.order)
    ready = {s.group: s.ready for s in timeline.groups}
    return tuple(sorted(listed, key=lambda g: (ready[g], listed.index(g))))
