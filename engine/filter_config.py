"""
Per-AMC Configurable Tab / Section / Notice Filter Loader.

Reads config/amc_filters.json so operators can easily turn off specific tabs,
sections, or notice declarations per AMC (even when a tab is named something
other than "Notice", such as "General Info", "NoticeAd", "Other Disclosures",
or "IDCW Notice") without editing Python code.
"""

import os
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .date_utils import get_app_root
from .models import AddendumDocument


def classify_document_category(title: str, url: str = "") -> str:
    """Classifies a document into Addendum, Notice-cum-Addendum, Corrigendum, or Notice."""
    text = f"{title or ''} {url or ''}".lower()
    if "corrigend" in text:
        return "Corrigendum"
    has_addend = "addend" in text or "amendment" in text
    has_notice = "notice" in text
    if has_addend and has_notice:
        return "Notice-cum-Addendum"
    if has_addend:
        return "Addendum"
    if has_notice:
        return "Notice"
    return "Other"


@dataclass
class AMCFilterRule:
    """Effective filtering rule for a single AMC."""
    include_addendums: bool = True
    include_notices: bool = True
    include_corrigendums: bool = True
    enabled_sections: List[str] = field(default_factory=list)   # Empty = allow all except disabled
    disabled_sections: List[str] = field(default_factory=list)  # Exact/substring match (case-insensitive)
    exclude_title_keywords: List[str] = field(default_factory=list)
    exclude_url_keywords: List[str] = field(default_factory=list)
    note: str = ""

    def is_section_enabled(self, section_name: str) -> bool:
        """Returns False if the named tab/section/feed is turned off in config."""
        if not section_name:
            return True
        sec_low = section_name.strip().lower()
        for dis in self.disabled_sections:
            if dis and dis.strip().lower() in sec_low:
                return False
        if self.enabled_sections:
            return any(en.strip().lower() in sec_low for en in self.enabled_sections if en.strip())
        return True

    def evaluate_document(self, doc: AddendumDocument) -> Tuple[bool, str]:
        """
        Checks whether an extracted document passes this AMC's filter rule.
        Returns (keep: bool, reason: str).
        """
        # 1. Section / tab check
        if doc.source_section and not self.is_section_enabled(doc.source_section):
            return False, f"section disabled ({doc.source_section})"

        # 2. Custom title keyword exclusions
        title_low = (doc.doc_title or "").lower()
        for kw in self.exclude_title_keywords:
            if kw and kw.strip().lower() in title_low:
                return False, f"excluded title keyword ({kw})"

        # 3. Custom URL keyword exclusions
        url_low = (doc.pdf_url or "").lower()
        for kw in self.exclude_url_keywords:
            if kw and kw.strip().lower() in url_low:
                return False, f"excluded url keyword ({kw})"

        # 4. Category toggle (Notice-only vs Addendum vs Corrigendum)
        category = doc.doc_category or classify_document_category(doc.doc_title, doc.pdf_url)
        if not doc.doc_category:
            doc.doc_category = category

        if category == "Notice" and not self.include_notices:
            return False, "notices disabled"
        if category == "Addendum" and not self.include_addendums:
            return False, "addendums disabled"
        if category == "Corrigendum" and not self.include_corrigendums:
            return False, "corrigendums disabled"
        if category == "Notice-cum-Addendum" and not (self.include_addendums or self.include_notices):
            return False, "addendums and notices disabled"

        return True, ""


class FilterConfigManager:
    """Loads and resolves config/amc_filters.json."""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            config_path = os.path.join(get_app_root(), "config", "amc_filters.json")
        self.config_path = config_path
        self.defaults: Dict = {}
        self.amc_overrides: Dict[str, Dict] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.config_path):
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.defaults = data.get("defaults") or {}
            self.amc_overrides = data.get("amcs") or {}
        except Exception as exc:
            print(f"[!] Warning: Could not read filter config {self.config_path}: {exc}")

    def get_rule(self, amc_id: str) -> AMCFilterRule:
        merged = dict(self.defaults)
        override = self.amc_overrides.get(amc_id) or {}
        # Merge lists cleanly if both exist, except enabled/disabled which override per AMC
        for k, v in override.items():
            if k in ("exclude_title_keywords", "exclude_url_keywords"):
                base_list = list(merged.get(k) or [])
                base_list.extend(list(v or []))
                merged[k] = base_list
            else:
                merged[k] = v

        return AMCFilterRule(
            include_addendums=bool(merged.get("include_addendums", True)),
            include_notices=bool(merged.get("include_notices", True)),
            include_corrigendums=bool(merged.get("include_corrigendums", True)),
            enabled_sections=list(merged.get("enabled_sections") or []),
            disabled_sections=list(merged.get("disabled_sections") or []),
            exclude_title_keywords=list(merged.get("exclude_title_keywords") or []),
            exclude_url_keywords=list(merged.get("exclude_url_keywords") or []),
            note=str(merged.get("note") or ""),
        )
