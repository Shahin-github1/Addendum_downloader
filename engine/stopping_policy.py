"""
Stopping Policy Engine — Prevents accidental historical archive dumps on the
first run while guaranteeing the LATEST addendums are always downloaded first.

Supported stopping modes:
  - last_30_days (default): Downloads addendums from the last 30 calendar days.
  - current_fy            : Downloads addendums from April 1 of the active Indian FY.
  - from_date             : Downloads addendums on/after an explicit --from-date.
  - all                   : No date cutoff (full historical archive, explicit opt-in).

Additional composable safeguards:
  - days         : Rolling N-day window (e.g. --days 7, --days 90).
  - max_per_amc  : Hard cap on NEW PDFs downloaded per AMC (evaluated newest-first).
  - strict_date  : Skip undated documents whenever a date cutoff is active.
  - stop_after_existing: Optional early stop after K consecutive already-tracked docs.
"""

import datetime
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .date_utils import parse_flexible_date, get_current_fy_start_date, get_indian_financial_year
from .models import AddendumDocument


VALID_STOP_MODES = ("last_30_days", "current_fy", "from_date", "all")

# Action constants returned by StoppingPolicy.evaluate()
ACTION_ALLOW = "ALLOW"
ACTION_SKIP_OLDER = "SKIP_OLDER"
ACTION_SKIP_UNDATED = "SKIP_UNDATED"
ACTION_STOP_MAX_PER_AMC = "STOP_MAX_PER_AMC"
ACTION_STOP_EXISTING_STREAK = "STOP_EXISTING_STREAK"


@dataclass
class StoppingPolicy:
    """Immutable configuration of stopping rules for a download run."""
    mode: str = "last_30_days"
    cutoff_date: Optional[datetime.date] = None
    max_per_amc: Optional[int] = None
    strict_date: bool = False
    stop_after_existing: int = 0
    days: Optional[int] = None

    @classmethod
    def build(
        cls,
        stop_mode: str = "last_30_days",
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

        normalized_mode = (stop_mode or "last_30_days").strip().lower()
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
        if self.mode == "all" or self.cutoff_date is None:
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
            lines.append(f"Max PDFs / AMC    : {self.max_per_amc} newest new PDF(s)")
        else:
            lines.append("Max PDFs / AMC    : Unlimited within date window")

        if self.cutoff_date is not None:
            lines.append(
                f"Undated Handling  : {'STRICT (skip undated)' if self.strict_date else 'LENIENT (allow undated)'}"
            )
        if self.stop_after_existing > 0:
            lines.append(f"Existing Streak   : Stop after {self.stop_after_existing} consecutive tracked docs")
        lines.append("Download Order    : Latest -> Oldest (newest publication date first)")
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


def sort_documents_newest_first(docs: List[AddendumDocument]) -> List[AddendumDocument]:
    """
    Sorts extracted documents strictly from LATEST to OLDEST so stopping rules
    never skip newer addendums.

    Sort priority:
      1. Documents with a valid parsed publication date come before undated ones.
      2. Among dated documents, newer dates come first (descending).
      3. Ties and undated documents preserve their original website order
         (most AMC portals already display newest entries at the top).
    """
    annotated: List[Tuple[int, int, int, AddendumDocument]] = []
    for original_idx, doc in enumerate(docs):
        parsed = parse_flexible_date(doc.doc_date)
        if parsed is not None:
            # Group 0 (dated), descending ordinal (-date.toordinal()), preserve original order
            annotated.append((0, -parsed.toordinal(), original_idx, doc))
        else:
            # Group 1 (undated), preserve original website order
            annotated.append((1, 0, original_idx, doc))
    annotated.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in annotated]
