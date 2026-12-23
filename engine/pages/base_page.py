"""
BaseAMCPage — Foundation of the Playwright Page Object Model (POM).

Every Indian AMC website is represented either directly by BaseAMCPage or by a
specialized subclass inside engine/pages/ that defines site-specific locators,
tabs, dropdowns, modals, or JSON API endpoints.
"""

import re
import time
import datetime
import urllib.parse
from typing import List, Dict, Any, Optional, Tuple, Set
from playwright.sync_api import Page, BrowserContext, Response, TimeoutError as PlaywrightTimeoutError

from ..models import AMCConfig, AddendumDocument, ExtractionResult
from ..filter_config import AMCFilterRule, classify_document_category
from ..date_utils import (
    format_url_placeholders,
    extract_date_string,
    parse_flexible_date,
)


class BaseAMCPage:
    """Base Page Object providing Playwright navigation, interaction, and extraction."""

    # Noise patterns that are NOT scheme addenda / notices-cum-addenda
    NOISE_PATTERNS: Tuple[str, ...] = (
        "monthly portfolio", "fortnightly portfolio", "half yearly portfolio",
        "notice fortnightly portfolio", "notice monthly portfolio", "notice - fortnightly",
        "notice - monthly portfolio", "fortnightly debt", "monthly debt",
        "portfolio disclosure", "portfolio statement", "annual report",
        "half yearly financial", "unaudited financial", "stewardship",
        "voting policy", "proxy voting", "valuation policy", "whistle blower",
        "grievance redressal", "investor protection policy", "code of conduct",
        "factsheet", "fact sheet", "common application", "kyc form",
        "mandate form", "scheme dashboard", "fund spectrum", "definition of sid",
        "demat to re-mat", "tax reckoner", "privacy policy", "terms of use",
        "terms and conditions", "investor charter", "remuneration disclosure",
        "cyber security", "nomination form", "fatca", "crs form",
        "unclaimed dividend", "unclaimed redemption", "total expense ratio",
        "ter disclosure", "commission disclosure", "aum disclosure",
        "media release", "press release", "brochure", "presentation",
        "product leaflet", "one pager", "kim cum application",
    )

    # Known non-addendum static base document markers
    BASE_DOC_NOISE: Tuple[str, ...] = (
        "_sid.pdf", "_kim.pdf", "_sai.pdf", "sid final", "caf form",
        "/sid/", "/kim/", "/sai/", "/factsheet", "/portfolio",
    )

    # Explicit addendum indicators
    ADDENDUM_URL_MARKERS: Tuple[str, ...] = (
        "/addend", "addenda", "/notice-cum-addend", "notice_cum_addend",
        "notice-addend", "notice_addend",
    )

    ADDENDUM_TEXT_MARKERS: Tuple[str, ...] = (
        "addend", "corrigendum", "amendment", "notice-cum-addend",
        "notice cum addend", "notice-and-addend", "notice & addend",
        "notice and addend",
    )

    # Regulatory notice qualifiers (when text says "notice" without "addendum")
    NOTICE_QUALIFIERS: Tuple[str, ...] = (
        "change in", "merger", "benchmark", "riskometer", "risk-o-meter",
        "exit load", "fund manager", "fund management", "expense ratio",
        "base ter", "ter", "ber", "preponement", "postponement", "dividend",
        "idcw", "record date", "opat", "official point", "isc", "branch",
        "key personnel", "kmp", "director", "trustee", "custodian",
        "registrar", "fundamental attribute", "winding up", "suspension",
        "closure", "modification", "introduction of", "revision", "reopening",
        "acceptance of", "restriction", "sid", "kim", "sai", "scheme",
    )

    # Signatures indicating a genuine anti-bot / WAF / CAPTCHA gate (never bypassed)
    BLOCK_SIGNATURES: Tuple[Tuple[str, str], ...] = (
        ("validate.perfdrive.com", "Radware/Perfdrive bot-manager CAPTCHA"),
        ("radware bot manager", "Radware bot-manager challenge"),
        ("shieldsquare", "ShieldSquare bot challenge"),
        ("hcaptcha.com", "hCaptcha challenge"),
        ("www.google.com/recaptcha", "reCAPTCHA challenge"),
        ("cf-turnstile", "Cloudflare Turnstile challenge"),
        ("attention required! | cloudflare", "Cloudflare WAF block"),
        ("access denied", "WAF Access Denied"),
        ("request blocked", "WAF Request Blocked"),
        ("errors.edgesuite.net", "Akamai Edge WAF block"),
        ("the request could not be satisfied", "AWS CloudFront block"),
    )

    # Generic informational/regulatory disclaimer accept buttons (NOT CAPTCHAs)
    DISCLAIMER_SELECTORS: Tuple[str, ...] = (
        "button:has-text('I Agree')",
        "button:has-text('I Accept')",
        "button:has-text('Agree & Continue')",
        "button:has-text('Accept All')",
        "button:has-text('Accept Cookies')",
        "button:has-text('Acknowledge')",
        "button:has-text('Proceed')",
        "a:has-text('I Agree')",
        "a:has-text('Accept All')",
    )

    def __init__(
        self,
        context: BrowserContext,
        config: AMCConfig,
        filter_rule: Optional[AMCFilterRule] = None,
        screenshot_dir: Optional[str] = None,
    ):
        self.context = context
        self.config = config
        self.filter_rule = filter_rule or AMCFilterRule()
        self.screenshot_dir = screenshot_dir
        self.amc_id = config.id
        self.amc_name = config.name
        self.target_url = format_url_placeholders(config.url)
        self.page: Optional[Page] = None
        self.last_http_status: Optional[int] = None
        self.final_url: str = self.target_url
        self._captured_json_urls: List[str] = []
        self.filtered_by_config_count: int = 0
        self.last_screenshot_path: str = ""

    # ------------------------------------------------------------------
    # Public Entry Point
    # ------------------------------------------------------------------
    def extract(self, from_date: Optional[datetime.date] = None) -> ExtractionResult:
        """
        Orchestrates extraction for this AMC with timing, structured errors,
        and URL deduplication. Subclasses typically override _extract_impl().
        """
        t0 = time.time()
        try:
            docs = self._extract_impl(from_date=from_date)
            docs = self._deduplicate_docs(docs)
            # Apply per-AMC configurable tab/section/category/keyword filter rules
            kept_docs: List[AddendumDocument] = []
            filtered_out = 0
            for d in docs:
                if not d.doc_category:
                    d.doc_category = classify_document_category(d.doc_title, d.pdf_url)
                keep, _ = self.filter_rule.evaluate_document(d)
                if keep:
                    kept_docs.append(d)
                else:
                    filtered_out += 1
            self.filtered_by_config_count = filtered_out
            docs = kept_docs

            # Determine active tab / section label for audit visibility
            sections = sorted({d.source_section for d in docs if d.source_section})
            active_section = ", ".join(sections) if sections else self._infer_section_label()

            # Capture visual verification screenshot of the page/tab we extracted from
            screenshot_path = self.capture_screenshot()

            elapsed = time.time() - t0

            if docs:
                return ExtractionResult(
                    amc_id=self.amc_id,
                    amc_name=self.amc_name,
                    url=self.final_url or self.target_url,
                    status="OK",
                    documents=docs,
                    method=self.__class__.__name__,
                    http_status=self.last_http_status,
                    elapsed_sec=elapsed,
                    screenshot_path=screenshot_path,
                    active_tab_or_section=active_section,
                )

            # Check if blocked when zero documents were found
            if self.page is not None:
                blocked, reason = self.detect_block()
                if blocked:
                    return ExtractionResult(
                        amc_id=self.amc_id,
                        amc_name=self.amc_name,
                        url=self.final_url or self.target_url,
                        status="BLOCKED_WAF_OR_CAPTCHA",
                        documents=[],
                        method=self.__class__.__name__,
                        http_status=self.last_http_status,
                        message=reason,
                        elapsed_sec=elapsed,
                        screenshot_path=screenshot_path,
                        active_tab_or_section=active_section,
                    )

            return ExtractionResult(
                amc_id=self.amc_id,
                amc_name=self.amc_name,
                url=self.final_url or self.target_url,
                status="ZERO_NEEDS_REVIEW",
                documents=[],
                method=self.__class__.__name__,
                http_status=self.last_http_status,
                message="Page loaded cleanly but 0 matching addendums found.",
                elapsed_sec=elapsed,
                screenshot_path=screenshot_path,
                active_tab_or_section=active_section,
            )
        except Exception as exc:
            screenshot_path = self.capture_screenshot()
            elapsed = time.time() - t0
            return ExtractionResult(
                amc_id=self.amc_id,
                amc_name=self.amc_name,
                url=self.final_url or self.target_url,
                status="ERROR",
                documents=[],
                method=self.__class__.__name__,
                http_status=self.last_http_status,
                message=str(exc),
                error=str(exc),
                elapsed_sec=elapsed,
                screenshot_path=screenshot_path,
                active_tab_or_section=self._infer_section_label(),
            )
        finally:
            self.close_page()

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        """Default POM extraction flow: open URL -> dismiss disclaimers -> scroll -> extract DOM links."""
        page = self.open_page()
        self.navigate(self.target_url)

        blocked, _ = self.detect_block()
        if blocked:
            return []

        self.dismiss_common_modals()
        self.wait_for_hydration()
        self.scroll_to_load(steps=3)

        # If page looks like an accordion/tabbed page with few links, expand safely
        docs = self.extract_links_from_dom(from_page_url=page.url)
        if not docs:
            self.expand_addendum_sections()
            docs = self.extract_links_from_dom(from_page_url=page.url)
        return docs

    def _infer_section_label(self) -> str:
        """Human-readable label for the page/tab scraped when no explicit section was set."""
        parsed = urllib.parse.urlsplit(self.final_url or self.target_url)
        tail = parsed.path.rstrip("/").split("/")[-1] or "/"
        if parsed.fragment:
            tail = f"{tail}#{parsed.fragment}"
        return tail[:80]

    def capture_screenshot(self) -> str:
        """
        Captures a verification PNG screenshot of the exact page/tab used for extraction.
        For API-only / SSR-HTTP AMCs where Playwright did not visit the UI yet, briefly
        opens target_url in Playwright to take a screenshot of the source page.
        """
        if not self.screenshot_dir:
            return ""
        try:
            import os
            os.makedirs(self.screenshot_dir, exist_ok=True)
            fname = f"{self.config.priority:02d}_{self.amc_id}.png"
            out_path = os.path.join(self.screenshot_dir, fname)

            need_nav = (
                self.page is None
                or self.page.is_closed()
                or not (self.page.url or "").startswith("http")
            )
            page = self.open_page()
            if need_nav:
                try:
                    page.goto(self.target_url, wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(2000)
                except Exception:
                    pass

            page.screenshot(path=out_path, full_page=False, timeout=12000)
            self.last_screenshot_path = out_path
            return out_path
        except Exception:
            return ""

    # ------------------------------------------------------------------
    # Page Lifecycle & Navigation
    # ------------------------------------------------------------------
    def open_page(self) -> Page:
        if self.page is None or self.page.is_closed():
            self.page = self.context.new_page()
            self.page.set_default_timeout(self.config.page_timeout_ms)
            self.page.set_default_navigation_timeout(self.config.page_timeout_ms)
        return self.page

    def close_page(self) -> None:
        if self.page is not None:
            try:
                if not self.page.is_closed():
                    self.page.close()
            except Exception:
                pass
            self.page = None

    def navigate(
        self,
        url: str,
        wait_until: str = "domcontentloaded",
        settle_ms: int = 2500,
    ) -> Optional[Response]:
        page = self.open_page()
        resp = None
        try:
            resp = page.goto(url, wait_until=wait_until, timeout=self.config.page_timeout_ms)
        except PlaywrightTimeoutError:
            # Partial load is often sufficient for heavy SPA sites
            pass

        if resp is not None:
            self.last_http_status = resp.status
        self.final_url = page.url or url

        # Best-effort wait for network idle (short timeout so analytics pixels don't stall)
        try:
            page.wait_for_load_state("networkidle", timeout=6000)
        except PlaywrightTimeoutError:
            pass

        if settle_ms > 0:
            page.wait_for_timeout(settle_ms)
        return resp

    def wait_for_hydration(self, extra_ms: int = 1200) -> None:
        if self.page is None:
            return
        try:
            self.page.wait_for_selector("a[href]", timeout=5000)
        except PlaywrightTimeoutError:
            pass
        if extra_ms > 0:
            self.page.wait_for_timeout(extra_ms)

    def scroll_to_load(self, steps: int = 3, pause_ms: int = 400) -> None:
        if self.page is None:
            return
        for i in range(1, steps + 1):
            try:
                self.page.evaluate(
                    f"window.scrollTo(0, document.body.scrollHeight * {i / steps:.2f});"
                )
                self.page.wait_for_timeout(pause_ms)
            except Exception:
                break
        try:
            self.page.evaluate("window.scrollTo(0, 0);")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # WAF / CAPTCHA Detection (Read-Only, Never Bypasses)
    # ------------------------------------------------------------------
    def detect_block(self) -> Tuple[bool, str]:
        if self.page is None or self.page.is_closed():
            return False, ""
        try:
            current_url = (self.page.url or "").lower()
            title = (self.page.title() or "").lower()
            content_sample = (self.page.content() or "")[:12000].lower()
        except Exception:
            return False, ""

        for sig, label in self.BLOCK_SIGNATURES:
            if sig in current_url or sig in title:
                return True, f"{label} (url/title)"
            # For body text checks, avoid false positives on huge normal pages
            if len(content_sample) < 8000 and sig in content_sample:
                return True, f"{label} (HTTP {self.last_http_status})"

        if self.last_http_status in (403, 429):
            # Confirm page doesn't actually contain addendum links despite status code
            try:
                link_count = self.page.locator("a[href*='.pdf' i]").count()
                if link_count == 0:
                    return True, f"HTTP {self.last_http_status} returned by server/WAF"
            except Exception:
                return True, f"HTTP {self.last_http_status} returned by server/WAF"

        return False, ""

    # ------------------------------------------------------------------
    # Modal & Accordion Helpers (Normal UI Interactions)
    # ------------------------------------------------------------------
    def dismiss_common_modals(self) -> None:
        """Dismisses standard cookie/disclaimer dialogs without touching any bot gates."""
        if self.page is None:
            return
        for selector in self.DISCLAIMER_SELECTORS:
            try:
                loc = self.page.locator(selector).first
                if loc.is_visible(timeout=400):
                    loc.click(timeout=1500)
                    self.page.wait_for_timeout(500)
            except Exception:
                continue

    def expand_addendum_sections(self) -> None:
        """Clicks visible accordion/tab headers containing 'addendum' or 'notice'."""
        if self.page is None:
            return
        try:
            candidates = self.page.locator(
                "button, [role='tab'], [role='button'], .accordion-button, h2, h3, h4, summary"
            ).filter(has_text=re.compile(r"addend|notice", re.I))
            count = min(candidates.count(), 15)
            for idx in range(count):
                el = candidates.nth(idx)
                try:
                    if not el.is_visible(timeout=300):
                        continue
                    expanded = el.get_attribute("aria-expanded")
                    if expanded == "true":
                        continue
                    txt = (el.inner_text(timeout=500) or "").strip()
                    if 3 <= len(txt) <= 80:
                        el.click(timeout=1500)
                        self.page.wait_for_timeout(400)
                except Exception:
                    continue
        except Exception:
            pass

    # ------------------------------------------------------------------
    # DOM Extraction & Filtering
    # ------------------------------------------------------------------
    def extract_raw_links(self) -> List[Dict[str, str]]:
        """Runs fast in-browser JS to collect every anchor with row/card context."""
        if self.page is None:
            return []
        try:
            return self.page.evaluate(
                """() => {
                    const results = [];
                    const anchors = Array.from(document.querySelectorAll('a[href]'));
                    for (const a of anchors) {
                        const href = (a.getAttribute('href') || '').trim();
                        if (!href || href.startsWith('#') || href.toLowerCase().startsWith('javascript:')) continue;
                        const text = (a.innerText || a.textContent || '').replace(/\\s+/g, ' ').trim();
                        const title = (a.getAttribute('title') || '').trim();
                        const aria = (a.getAttribute('aria-label') || '').trim();
                        const dl = (a.getAttribute('download') || '').trim();
                        const row = a.closest('tr, li, [role="row"], article, .card, .accordion-item, .download-item, .document-item, .list-item');
                        let rowText = '';
                        if (row) {
                            const rowPdfCount = row.querySelectorAll('a[href*=".pdf" i]').length;
                            if (rowPdfCount <= 2) {
                                rowText = (row.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 400);
                            }
                        }
                        const parent = a.parentElement;
                        let parentText = '';
                        if (parent) {
                            const parentPdfCount = parent.querySelectorAll('a[href*=".pdf" i]').length;
                            if (parentPdfCount <= 2) {
                                parentText = (parent.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300);
                            }
                        }
                        results.push({ href, text, title, aria, dl, rowText, parentText });
                    }
                    return results;
                }"""
            ) or []
        except Exception:
            return []

    def extract_links_from_dom(
        self,
        from_page_url: Optional[str] = None,
        strict_addendum_filter: bool = True,
    ) -> List[AddendumDocument]:
        base_url = from_page_url or (self.page.url if self.page else self.target_url)
        raw_links = self.extract_raw_links()
        return self.filter_link_records(
            raw_links,
            base_url=base_url,
            strict_addendum_filter=strict_addendum_filter,
        )

    def filter_link_records(
        self,
        raw_links: List[Dict[str, str]],
        base_url: str,
        strict_addendum_filter: bool = True,
    ) -> List[AddendumDocument]:
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        for item in raw_links:
            href = (item.get("href") or "").strip()
            if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                continue

            full_url = urllib.parse.urljoin(base_url, href)
            if full_url in seen:
                continue

            link_text = (item.get("text") or "").strip()
            title_attr = (item.get("title") or "").strip()
            aria_label = (item.get("aria") or "").strip()
            dl_attr = (item.get("dl") or "").strip()
            row_text = (item.get("rowText") or "").strip()
            parent_text = (item.get("parentText") or "").strip()

            if not self._is_document_url(href, dl_attr):
                continue

            unquoted_href = urllib.parse.unquote(href)
            normalized_href = re.sub(r"[-_+%20]+", " ", unquoted_href).lower()
            link_context = f"{normalized_href} {link_text} {title_attr} {aria_label} {dl_attr}".lower()

            if strict_addendum_filter:
                if not self.is_valid_addendum_context(href, normalized_href, link_context, row_text):
                    continue
            else:
                if any(np in link_context for np in self.NOISE_PATTERNS):
                    continue

            doc_title = self.determine_title(link_text, title_attr or aria_label, row_text, href)
            # Extract date from MOST SPECIFIC source first so shared containers never bleed dates across items
            doc_date = (
                extract_date_string(link_text)
                or extract_date_string(unquoted_href)
                or extract_date_string(title_attr)
                or extract_date_string(parent_text)
                or extract_date_string(row_text)
            )

            extracted.append(
                AddendumDocument(
                    amc_id=self.amc_id,
                    amc_name=self.amc_name,
                    doc_title=doc_title,
                    doc_date=doc_date,
                    pdf_url=full_url,
                    source_page_url=base_url,
                    discovery_method="dom",
                    suggested_filename=dl_attr,
                    doc_category=classify_document_category(doc_title, unquoted_href),
                )
            )
            seen.add(full_url)

        return extracted

    def _is_document_url(self, href: str, dl_attr: str = "") -> bool:
        low = href.lower()
        clean_path = low.split("?")[0].split("#")[0]

        if dl_attr and dl_attr.lower().endswith(".pdf"):
            return True

        # Reject plain HTML/page navigation routes unless explicit file parameter exists
        if clean_path.endswith("/") or any(
            clean_path.endswith(ext) for ext in (".html", ".htm", ".aspx", ".php", ".jsp")
        ):
            if not any(k in low for k in (".pdf", "file=", "filename=", "attachment=", "download=")):
                return False

        return (
            ".pdf" in low
            or ".ashx" in low
            or "/regulatory-document/addendum-and-news/" in low
            or "/docs/default-source/" in low
            or any(k in low for k in ("file=", "filename=", "attachment=", "getdoc", "downloaddoc"))
        )

    def is_valid_addendum_context(
        self,
        raw_href: str,
        normalized_href: str,
        link_context: str,
        row_text: str = "",
    ) -> bool:
        low_href = raw_href.lower()

        # 1. Hard noise exclusion scoped to the document's own context
        if any(np in link_context for np in self.NOISE_PATTERNS):
            return False
        if "portfolio" in link_context and any(k in link_context for k in ("fortnightly", "monthly", "half yearly", "half-yearly")):
            return False

        # 2. Exclude base SID/KIM/SAI unless explicitly an addendum/corrigendum
        if any(k in normalized_href for k in self.BASE_DOC_NOISE) and not any(
            a in link_context for a in ("addend", "corrigendum", "amendment")
        ):
            return False

        # 3. Positive addendum / notice-cum-addendum match
        if any(k in low_href for k in self.ADDENDUM_URL_MARKERS):
            return True
        if any(k in link_context for k in self.ADDENDUM_TEXT_MARKERS):
            return True
        if "notice" in link_context and any(q in link_context for q in self.NOTICE_QUALIFIERS):
            return True

        # Check row context when link text is generic (e.g. "Download", "View PDF")
        generic_check = re.sub(r"[^a-z]", "", link_context.split()[-1] if link_context.split() else "")
        row_low = row_text.lower()
        if row_low and not any(np in row_low for np in self.NOISE_PATTERNS):
            if any(k in row_low for k in self.ADDENDUM_TEXT_MARKERS):
                return True
            if "notice" in row_low and any(q in row_low for q in self.NOTICE_QUALIFIERS):
                return True

        return False

    def determine_title(self, link_text: str, title_attr: str, row_text: str, href: str) -> str:
        generic_words = {
            "download", "click here", "view", "view pdf", "read", "read more",
            "pdf", "link", "more", "open", "download pdf", "here",
        }
        cleaned_link = re.sub(r"\s+", " ", (link_text or "")).strip()
        if (
            cleaned_link
            and cleaned_link.lower() not in generic_words
            and 5 <= len(cleaned_link) <= 180
        ):
            return cleaned_link

        cleaned_title = re.sub(r"\s+", " ", (title_attr or "")).strip()
        if cleaned_title and cleaned_title.lower() not in generic_words and 5 <= len(cleaned_title) <= 180:
            return cleaned_title

        if row_text:
            clean_row = re.sub(r"\s+", " ", row_text).strip()
            # Remove trailing "Download" / "View" tokens
            clean_row = re.sub(r"\b(download|view pdf|click here|read more)\b", "", clean_row, flags=re.I).strip()
            if 6 <= len(clean_row) <= 180:
                return clean_row[:180]

        fname = urllib.parse.unquote(href.split("?")[0].split("/")[-1])
        fname_clean = re.sub(r"\.pdf$", "", fname, flags=re.I).strip()
        return fname_clean or "Notice cum Addendum"

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------
    @staticmethod
    def _deduplicate_docs(docs: List[AddendumDocument]) -> List[AddendumDocument]:
        seen: Set[str] = set()
        out: List[AddendumDocument] = []
        for d in docs:
            key = (d.pdf_url or "").strip()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(d)
        return out
