"""
Stopping Policy Engine — Prevents accidental historical archive dumps on the
first run while guaranteeing the LATEST addendums are always downloaded first.

Supported stopping modes:
  - count (default)         : Downloads up to max_per_amc newest PDFs (default 30) with NO date cutoff.
                            Safest when AMCs do not reliably disclose publication dates.
  - last_30_days            : Downloads addendums from the last 30 calendar days.
  - current_fy              : Downloads addendums from April 1 of the active Indian FY.
  - from_date               : Downloads addendums on/after an explicit --from-date.
  - all                     : No date cutoff and no count cap (full historical archive, opt-in).

Additional composable safeguards:
  - days         : Rolling N-day window (e.g. --days 7, --days 90).
  - max_per_amc  : Hard cap on NEW PDFs downloaded per AMC (evaluated newest-first; default 30 in count mode).
  - strict_date  : Skip undated documents whenever a date cutoff is active.
  - stop_after_existing: Optional early stop after K consecutive already-tracked docs.
"""

import re
import datetime
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .date_utils import parse_flexible_date, get_current_fy_start_date, get_indian_financial_year
from .models import AddendumDocument


DEFAULT_MAX_PER_AMC = 30
VALID_STOP_MODES = ("count", "last_30_days", "current_fy", "from_date", "all")

# Action constants returned by StoppingPolicy.evaluate()
ACTION_ALLOW = "ALLOW"
ACTION_SKIP_OLDER = "SKIP_OLDER"
ACTION_SKIP_UNDATED = "SKIP_UNDATED"
ACTION_STOP_MAX_PER_AMC = "STOP_MAX_PER_AMC"
ACTION_STOP_EXISTING_STREAK = "STOP_EXISTING_STREAK"


@dataclass
class StoppingPolicy:
    """Immutable configuration of stopping rules for a download run."""
    mode: str = "count"
    cutoff_date: Optional[datetime.date] = None
    max_per_amc: Optional[int] = DEFAULT_MAX_PER_AMC
    strict_date: bool = False
    stop_after_existing: int = 0
    days: Optional[int] = None

    @classmethod
    def build(
        cls,
        stop_mode: str = "count",
        from_date_str: Optional[str] = None,
        days: Optional[int] = None,
        max_per_amc: Optional[int] = None,
        strict_date: bool = False,
        stop_after_existing: int = 0,
        today: Optional[datetime.date] = None,
    ) -> "StoppingPolicy":
        """Resolves CLI flags into a single validated StoppingPolicy."""
        ref_today = today or datetime.date.today()

        # Validate numeric caps
        if max_per_amc is not None and max_per_amc <= 0:
            max_per_amc = None
        if stop_after_existing is not None and stop_after_existing < 0:
            stop_after_existing = 0

        # Explicit --from-date takes precedence over default mode
        if from_date_str:
            parsed = parse_flexible_date(from_date_str)
            if parsed is None:
                raise ValueError(
                    f"Could not parse --from-date '{from_date_str}'. "
                    "Use YYYY-MM-DD (e.g. 2026-12-01) or DD-MM-YYYY (e.g. 01-12-2026)."
                )
            return cls(
                mode="from_date",
                cutoff_date=parsed,
                max_per_amc=max_per_amc,
                strict_date=strict_date,
                stop_after_existing=stop_after_existing,
            )

        # Explicit --days rolling window overrides default mode
        if days is not None:
            if days <= 0:
                raise ValueError("--days must be a positive integer.")
            cutoff = ref_today - datetime.timedelta(days=days)
            return cls(
                mode=f"last_{days}_days",
                cutoff_date=cutoff,
                max_per_amc=max_per_amc,
                strict_date=strict_date,
                stop_after_existing=stop_after_existing,
                days=days,
            )

        normalized_mode = (stop_mode or "count").strip().lower()
        if normalized_mode == "count":
            return cls(
                mode="count",
                cutoff_date=None,
                max_per_amc=max_per_amc if max_per_amc is not None else DEFAULT_MAX_PER_AMC,
                strict_date=False,
                stop_after_existing=stop_after_existing,
            )
        if normalized_mode == "last_30_days":
            return cls(
                mode="last_30_days",
                cutoff_date=ref_today - datetime.timedelta(days=30),
                max_per_amc=max_per_amc,
                strict_date=strict_date,
                stop_after_existing=stop_after_existing,
                days=30,
            )
        if normalized_mode == "current_fy":
            return cls(
                mode="current_fy",
                cutoff_date=get_current_fy_start_date(ref_today),
                max_per_amc=max_per_amc,
                strict_date=strict_date,
                stop_after_existing=stop_after_existing,
            )
        if normalized_mode == "all":
            return cls(
                mode="all",
                cutoff_date=None,
                max_per_amc=max_per_amc,
                strict_date=False,
                stop_after_existing=stop_after_existing,
            )
        if normalized_mode == "from_date":
            raise ValueError("--stop-mode from_date requires --from-date YYYY-MM-DD.")

        raise ValueError(
            f"Unknown --stop-mode '{stop_mode}'. Choose from: {', '.join(VALID_STOP_MODES)}."
        )

    def describe(self) -> List[str]:
        """Returns concise human-readable lines describing every active stopping rule."""
        lines = []
        if self.cutoff_date is None:
            if self.mode == "count":
                lines.append("Date Cutoff       : NONE (count-based stopping; works even when sites omit dates)")
            else:
                lines.append("Date Cutoff       : NONE (Full Historical Archive)")
        elif self.mode == "current_fy":
            fy = get_indian_financial_year(self.cutoff_date)
            lines.append(
                f"Date Cutoff       : {fy['fy_label']} (on/after {self.cutoff_date.strftime('%d-%b-%Y')})"
            )
        else:
            lines.append(
                f"Date Cutoff       : {self.mode} (on/after {self.cutoff_date.strftime('%d-%b-%Y')})"
            )

        if self.max_per_amc:
            lines.append(f"Max PDFs / AMC    : {self.max_per_amc} newest PDF(s) per AMC")
        else:
            lines.append("Max PDFs / AMC    : Unlimited within date window")

        if self.cutoff_date is not None:
            lines.append(
                f"Undated Handling  : {'STRICT (skip undated)' if self.strict_date else 'LENIENT (allow undated)'}"
            )
        if self.stop_after_existing > 0:
            lines.append(f"Existing Streak   : Stop after {self.stop_after_existing} consecutive tracked docs")
        lines.append("Download Order    : Latest -> Oldest (date-sorted when reliable, else website order)")
        return lines

    def check_date(self, doc_date_str: str) -> str:
        """
        Checks a document's date against cutoff_date.
        Returns ACTION_ALLOW, ACTION_SKIP_OLDER, or ACTION_SKIP_UNDATED.
        """
        if self.cutoff_date is None:
            return ACTION_ALLOW
        parsed = parse_flexible_date(doc_date_str)
        if parsed is None:
            return ACTION_SKIP_UNDATED if self.strict_date else ACTION_ALLOW
        if parsed < self.cutoff_date:
            return ACTION_SKIP_OLDER
        return ACTION_ALLOW

    def should_stop_for_cap(self, new_saved_for_amc: int) -> bool:
        return bool(self.max_per_amc and new_saved_for_amc >= self.max_per_amc)

    def should_stop_for_existing_streak(self, consecutive_existing: int) -> bool:
        return bool(self.stop_after_existing > 0 and consecutive_existing >= self.stop_after_existing)


_YEAR_RE = re.compile(r"\b(20[1-3]\d)\b")
_SEQ_NUM_RE = re.compile(
    r"(?:addend(?:um)?|notice|corrigendum|ref\.?|sr\.?|sl\.?)\s*(?:no\.?|#|:|-)?\s*(\d{1,4})\b",
    re.I,
)
_LEADING_NUM_RE = re.compile(r"^\s*(\d{1,4})\s*[.\-):/]")


def _extract_year_hint(doc: AddendumDocument) -> Optional[int]:
    """Extracts a 4-digit publication year hint (2010–2035) from title/URL/date."""
    parsed = parse_flexible_date(doc.doc_date)
    if parsed:
        return parsed.year
    for text in (doc.doc_title or "", doc.pdf_url or ""):
        years = [int(y) for y in _YEAR_RE.findall(text) if 2010 <= int(y) <= 2035]
        if years:
            return max(years)
    return None


def _extract_seq_hint(doc: AddendumDocument) -> Optional[int]:
    """Extracts an addendum/notice sequence number hint (e.g. 'Addendum No. 65' -> 65)."""
    title = (doc.doc_title or "").strip()
    m = _SEQ_NUM_RE.search(title)
    if m:
        num = int(m.group(1))
        if 1 <= num <= 999:
            return num
    m2 = _LEADING_NUM_RE.match(title)
    if m2:
        num = int(m2.group(1))
        if 1 <= num <= 999:
            return num
    return None


def _is_list_ascending(values: List[int]) -> bool:
    """
    Returns True if a numeric sequence (ordinals, years, or addendum numbers)
    is clearly ordered oldest-first (ascending) rather than newest-first.
    """
    if len(values) < 3:
        return False
    asc_steps = sum(1 for a, b in zip(values, values[1:]) if b > a)
    desc_steps = sum(1 for a, b in zip(values, values[1:]) if b < a)
    if asc_steps == 0 and desc_steps == 0:
        return False
    # Check both overall trend (last > first) and pairwise monotonicity
    return (values[-1] > values[0]) and (asc_steps > desc_steps)


def _has_ascending_year_groups(docs: List[AddendumDocument]) -> bool:
    """
    Detects websites like Zerodha that group documents by year/FY in ASCENDING
    group order (2023-24 at top -> 2026-27 at bottom) even though items within
    each year are descending (No. 7 -> No. 1, No. 21 -> No. 1).
    """
    years = [_extract_year_hint(d) for d in docs]
    valid = [y for y in years if y is not None]
    if len(valid) < 4 or len(set(valid)) < 2:
        return False
    # Compare average/median of first chunk vs last chunk (handles partial undated tail)
    k = max(2, min(5, len(valid) // 3))
    head_avg = sum(valid[:k]) / k
    tail_avg = sum(valid[-k:]) / k
    return tail_avg > head_avg + 0.5


def detect_order_direction(docs: List[AddendumDocument]) -> str:
    """
    Detects whether an AMC's raw document list is:
      - 'descending'       (newest-first, normal)
      - 'ascending'        (oldest-first, inverted — latest sits at the bottom!)
      - 'ascending_groups' (grouped by year oldest-year-first, descending within each year)
      - 'unknown'
    """
    if len(docs) < 2:
        return "unknown"

    # Check ascending year groups first (catches Zerodha-style 2023-24 -> 2026-27 layouts)
    if _has_ascending_year_groups(docs):
        # Verify whether full dates are strictly monotonic ascending or grouped
        ordinals = [parse_flexible_date(d.doc_date).toordinal() for d in docs if parse_flexible_date(d.doc_date)]
        if len(ordinals) >= 3 and _is_list_ascending(ordinals):
            return "ascending"
        return "ascending_groups"

    ordinals = [parse_flexible_date(d.doc_date).toordinal() for d in docs if parse_flexible_date(d.doc_date)]
    if len(ordinals) >= 3:
        if _is_list_ascending(ordinals):
            return "ascending"
        desc_steps = sum(1 for a, b in zip(ordinals, ordinals[1:]) if b < a)
        asc_steps = sum(1 for a, b in zip(ordinals, ordinals[1:]) if b > a)
        if (ordinals[0] > ordinals[-1]) and (desc_steps > asc_steps):
            return "descending"

    years = [y for y in (_extract_year_hint(d) for d in docs) if y is not None]
    if len(years) >= 3:
        if _is_list_ascending(years):
            return "ascending"
        desc_steps = sum(1 for a, b in zip(years, years[1:]) if b < a)
        asc_steps = sum(1 for a, b in zip(years, years[1:]) if b > a)
        if (years[0] > years[-1]) and (desc_steps > asc_steps):
            return "descending"

    seqs = [s for s in (_extract_seq_hint(d) for d in docs) if s is not None]
    if len(seqs) >= 3:
        if _is_list_ascending(seqs):
            return "ascending"
        desc_steps = sum(1 for a, b in zip(seqs, seqs[1:]) if b < a)
        asc_steps = sum(1 for a, b in zip(seqs, seqs[1:]) if b > a)
        if (seqs[0] > seqs[-1]) and (desc_steps > asc_steps):
            return "descending"

    return "unknown"


def sort_documents_newest_first(
    docs: List[AddendumDocument],
    min_dated_ratio: float = 0.5,
) -> List[AddendumDocument]:
    """
    Orders extracted documents strictly from LATEST to OLDEST so stopping rules
    never skip newer addendums — even on websites that list oldest-first OR
    group by year in ascending order (e.g., Zerodha 2023-24 -> 2026-27)!
    """
    if not docs:
        return []

    direction = detect_order_direction(docs)

    # Grouped-by-year ascending (e.g. Zerodha): sort newest year first, keep within-year order!
    if direction == "ascending_groups":
        annotated_yr = []
        for idx, doc in enumerate(docs):
            yr = _extract_year_hint(doc)
            if yr is not None:
                annotated_yr.append((0, -yr, idx, doc))
            else:
                annotated_yr.append((1, 0, idx, doc))
        annotated_yr.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in annotated_yr]

    baseline = list(reversed(docs)) if direction == "ascending" else list(docs)

    parsed_dates = [parse_flexible_date(d.doc_date) for d in baseline]
    dated_count = sum(1 for dt in parsed_dates if dt is not None)
    if (dated_count / len(baseline)) < min_dated_ratio:
        return baseline

    annotated: List[Tuple[int, int, int, AddendumDocument]] = []
    for base_idx, (doc, parsed) in enumerate(zip(baseline, parsed_dates)):
        if parsed is not None:
            annotated.append((0, -parsed.toordinal(), base_idx, doc))
        else:
            annotated.append((1, 0, base_idx, doc))
    annotated.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in annotated]


def order_documents_balanced_by_section(
    docs: List[AddendumDocument],
    min_dated_ratio: float = 0.5,
) -> Tuple[List[AddendumDocument], str]:
    """
    Orders documents Latest -> Oldest **fairly across every active tab/section**
    so a per-AMC cap (e.g. 30 PDFs) never starves the Notice tab (or any second tab).

    - Single section  : standard sort_documents_newest_first().
    - Multiple sections: sorts each section independently Latest -> Oldest, then
      interleaves round-robin ([tab1_#1, tab2_#1, tab1_#2, tab2_#2, ...]).
      * With cap=30 and 2 full tabs -> exact 15 newest from Tab 1 + 15 newest from Tab 2.
      * If Tab 1 only has 4 docs    -> all 4 from Tab 1 + 26 newest from Tab 2 (no wasted slots).

    Returns (ordered_docs, order_summary_str).
    """
    if not docs:
        return [], "unknown"

    groups: dict = {}
    for doc in docs:
        sec = (doc.source_section or "default").strip()
        groups.setdefault(sec, []).append(doc)

    if len(groups) <= 1:
        direction = detect_order_direction(docs)
        return sort_documents_newest_first(docs, min_dated_ratio=min_dated_ratio), direction

    ordered_groups: List[List[AddendumDocument]] = []
    directions = []
    for sec, sec_docs in groups.items():
        d_dir = detect_order_direction(sec_docs)
        directions.append(f"{sec}:{d_dir}")
        ordered_groups.append(sort_documents_newest_first(sec_docs, min_dated_ratio=min_dated_ratio))

    # Round-robin interleave across all sections
    interleaved: List[AddendumDocument] = []
    max_len = max(len(g) for g in ordered_groups)
    for idx in range(max_len):
        for g in ordered_groups:
            if idx < len(g):
                interleaved.append(g[idx])

    summary = f"balanced({len(ordered_groups)} tabs: " + ", ".join(directions) + ")"
    return interleaved, summary
