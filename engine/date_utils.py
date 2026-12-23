import os
import sys
import datetime
import re
from typing import Any, Optional

def get_app_root() -> str:
    """Returns the base application directory for both source and PyInstaller frozen EXE."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def get_ordinal_suffix(day: int) -> str:
    if 11 <= (day % 100) <= 13:
        return f"{day}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"

def get_day_folder_name(target_date: datetime.date = None) -> str:
    """Returns folder name in the format: '10th September 2026'."""
    if target_date is None:
        target_date = datetime.date.today()
    day_with_suffix = get_ordinal_suffix(target_date.day)
    month_name = target_date.strftime("%B")
    return f"{day_with_suffix} {month_name} {target_date.year}"

def get_indian_financial_year(target_date: datetime.date = None) -> dict:
    """
    Computes Indian Financial Year (April 1 to March 31).
    Returns dict with different common representations.
    """
    if target_date is None:
        target_date = datetime.date.today()
    
    if target_date.month >= 4:
        start_year = target_date.year
        end_year = target_date.year + 1
    else:
        start_year = target_date.year - 1
        end_year = target_date.year
    
    short_end = str(end_year)[-2:]
    return {
        "start_year": str(start_year),
        "end_year": str(end_year),
        "start_date": datetime.date(start_year, 4, 1),
        "end_date": datetime.date(end_year, 3, 31),
        "short": f"{start_year}-{short_end}",         # e.g., "2026-27"
        "short_slash": f"{start_year}/{short_end}",   # e.g., "2026/27"
        "long": f"{start_year}-{end_year}",           # e.g., "2026-2027"
        "long_slash": f"{start_year}/{end_year}",     # e.g., "2026/2027"
        "fy_label": f"FY {start_year}-{short_end}"    # e.g., "FY 2026-27"
    }


def get_current_fy_start_date(target_date: datetime.date = None) -> datetime.date:
    """Returns April 1 of the active Indian Financial Year."""
    return get_indian_financial_year(target_date)["start_date"]

def clean_filename(filename: str) -> str:
    """Sanitizes strings for Windows filesystem safety."""
    cleaned = re.sub(r'[\\/*?:"<>|]', '_', filename)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned[:180]  # Avoid MAX_PATH issues

def parse_flexible_date(date_str: str) -> Optional[datetime.date]:
    """
    Parses diverse Indian AMC date formats into a datetime.date object.
    Supports DD-MM-YYYY, YYYY-MM-DD, DD-Mon-YYYY, DD Month YYYY, ordinal dates
    ('15th July 2026'), compact filename dates ('15072026', '150726'), etc.
    Returns None if unparseable.
    """
    if not date_str:
        return None
    s = str(date_str).strip()
    if s.lower() in {"unknown", "n/a", "na", "-", "none", "null"}:
        return None

    # Replace underscores with spaces so regex word boundaries match dates like "BI_4th Dec 2026"
    s_clean = s.replace("_", " ")
    # Strip ordinal suffixes (1st, 2nd, 3rd, 4th ... 31st)
    s_clean = re.sub(r'(\d{1,2})(?:st|nd|rd|th)\b', r'\1', s_clean, flags=re.I)
    # Strip trailing time component like "T00:00:00" or " 14:30:00"
    s_no_time = re.sub(r'[T\s]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?$', '', s_clean).strip()
    # Normalize slashes and dots to hyphens
    s_norm = re.sub(r'[./]', '-', s_no_time)
    s_norm = re.sub(r'\s*-\s*', '-', s_norm)
    s_norm = re.sub(r'\s+', ' ', s_norm).strip()

    candidate_patterns = [
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%B %d %Y",
        "%b-%d-%Y",
        "%B-%d-%Y",
        "%d-%m-%y",
        "%d-%b-%y",
        "%d-%B-%y",
        "%d %b %y",
        "%d %B %y",
    ]

    for pat in candidate_patterns:
        try:
            d = datetime.datetime.strptime(s_norm, pat).date()
            if 2000 <= d.year <= 2035:
                return d
        except Exception:
            pass

    # Try extracting embedded date substrings via regex
    regex_candidates = [
        r'\b(\d{4}-\d{1,2}-\d{1,2})\b',
        r'\b(\d{1,2}-(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*-\d{2,4})\b',
        r'\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\b',
        r'\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})\b',
        r'\b(\d{1,2}-\d{1,2}-\d{2,4})\b',
    ]
    for p in regex_candidates:
        m = re.search(p, s_norm, re.I)
        if m:
            matched_substr = re.sub(r'\bSept\b', 'Sep', m.group(1), flags=re.I)
            for pat in candidate_patterns:
                try:
                    d = datetime.datetime.strptime(matched_substr, pat).date()
                    if 2000 <= d.year <= 2035:
                        return d
                except Exception:
                    pass

    # Compact filename date: DDMMYYYY (e.g. 29062026) or YYYYMMDD (e.g. 20260629)
    for m in re.finditer(r'(?<!\d)(\d{8})(?!\d)', s_no_time):
        digits = m.group(1)
        for pat in ("%Y%m%d", "%d%m%Y"):
            try:
                d = datetime.datetime.strptime(digits, pat).date()
                if 2010 <= d.year <= 2035:
                    return d
            except Exception:
                pass

    # Compact filename date: DDMMYY (e.g. 310826) at start or separated by delimiter
    for m in re.finditer(r'(?:^|[-_\s/])(\d{6})(?:[-_\s/.]|$)', s_no_time):
        digits = m.group(1)
        try:
            d = datetime.datetime.strptime(digits, "%d%m%y").date()
            if 2015 <= d.year <= 2035:
                return d
        except Exception:
            pass

    return None


def extract_date_string(text: str) -> str:
    """
    Extracts and normalizes a publication date string from text into 'DD-Mon-YYYY'.
    Returns empty string '' when no valid date is found (never fabricates today's date
    and rejects implausible future dates > 7 days ahead).
    """
    parsed = parse_flexible_date(text)
    if parsed:
        max_pub_date = datetime.date.today() + datetime.timedelta(days=7)
        if parsed <= max_pub_date:
            return parsed.strftime("%d-%b-%Y")
    return ""


def is_date_on_or_after(date_val: Any, cutoff_date: datetime.date) -> bool:
    """
    Checks if a given date string or datetime.date is on or after cutoff_date.
    If date_val cannot be parsed, returns True by default so valid undated files are not lost.
    """
    if not cutoff_date:
        return True
    if isinstance(date_val, datetime.date):
        return date_val >= cutoff_date
    parsed = parse_flexible_date(str(date_val))
    if parsed is None:
        return True  # Lenient fallback if date not determinable
    return parsed >= cutoff_date


def format_url_placeholders(url: str, target_date: datetime.date = None) -> str:
    """Substitutes dynamic FY and date placeholders in catalog URLs."""
    if target_date is None:
        target_date = datetime.date.today()
    fy_info = get_indian_financial_year(target_date)
    return (
        url.replace("{current_fy}", fy_info["short"])
        .replace("{current_fy_long}", fy_info["long"])
        .replace("{current_year}", str(target_date.year))
        .replace("{fy_start_year}", fy_info["start_year"])
        .replace("{fy_end_year}", fy_info["end_year"])
    )

