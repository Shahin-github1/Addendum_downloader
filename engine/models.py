"""
Strongly-typed data models for the Playwright Page Object Model (POM)
AMC Addendum Downloader framework.
"""

from dataclasses import dataclass, field, asdict
from typing import List, Optional, Dict, Any


@dataclass
class AMCConfig:
    """Configuration entry loaded from config/amc_catalog.json."""
    id: str
    name: str
    url: str
    enabled: bool = True
    priority: int = 99
    notes: str = ""
    fallback_urls: List[str] = field(default_factory=list)
    page_timeout_ms: int = 30000

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AMCConfig":
        return cls(
            id=str(data.get("id", "amc")).strip(),
            name=str(data.get("name", "AMC")).strip(),
            url=str(data.get("url", "")).strip(),
            enabled=bool(data.get("enabled", True)),
            priority=int(data.get("priority", 99)),
            notes=str(data.get("notes", "")),
            fallback_urls=list(data.get("fallback_urls", [])),
            page_timeout_ms=int(data.get("page_timeout_ms", 30000)),
        )


@dataclass
class AddendumDocument:
    """A single verified addendum / notice-cum-addendum candidate extracted from an AMC."""
    amc_id: str
    amc_name: str
    doc_title: str
    doc_date: str
    pdf_url: str
    source_page_url: str = ""
    discovery_method: str = "dom"  # api, dom, network, click_intercept, download_event
    suggested_filename: str = ""
    extra_headers: Dict[str, str] = field(default_factory=dict)
    source_section: str = ""       # Exact tab/feed/section name (e.g. "Addenda", "NoticeAd", "General Info")
    doc_category: str = ""         # Classified type: "Notice-cum-Addendum", "Addendum", "Notice", "Corrigendum"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ExtractionResult:
    """Structured result returned by every Page Object's extract() method."""
    amc_id: str
    amc_name: str
    url: str
    status: str  # OK, LEGITIMATE_ZERO, BLOCKED_WAF_OR_CAPTCHA, ZERO_NEEDS_REVIEW, ERROR
    documents: List[AddendumDocument] = field(default_factory=list)
    method: str = ""
    message: str = ""
    elapsed_sec: float = 0.0
    http_status: Optional[int] = None
    error: Optional[str] = None
    screenshot_path: str = ""
    active_tab_or_section: str = ""

    @property
    def count(self) -> int:
        return len(self.documents)

    def to_summary_dict(self) -> Dict[str, Any]:
        return {
            "id": self.amc_id,
            "name": self.amc_name,
            "url": self.url,
            "status": self.status,
            "count": self.count,
            "method": self.method,
            "http_status": self.http_status,
            "message": self.message,
            "elapsed_sec": round(self.elapsed_sec, 2),
            "sample_title": self.documents[0].doc_title[:80] if self.documents else "",
            "sample_date": self.documents[0].doc_date if self.documents else "",
            "sample_url": self.documents[0].pdf_url if self.documents else "",
            "screenshot_path": self.screenshot_path,
            "active_tab_or_section": self.active_tab_or_section,
            "error": self.error,
        }


@dataclass
class DownloadResult:
    """Structured result of downloading and verifying a PDF file."""
    success: bool
    file_path: Optional[str] = None
    file_name: Optional[str] = None
    file_size_kb: float = 0.0
    file_hash: Optional[str] = None
    method: str = "requests"  # requests, playwright_request, playwright_download
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
