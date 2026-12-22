"""
Interactive SPA Playwright Page Objects.
Handles websites requiring JS event interception, modal clicks, custom dropdowns,
multi-level accordions, API response interception, or dynamic tab hydration.
"""

import re
import json
import datetime
import urllib.parse
from typing import List, Optional, Set, Dict, Any

from .base_page import BaseAMCPage
from ..models import AddendumDocument
from ..date_utils import extract_date_string, get_indian_financial_year


class WealthCompanyPage(BaseAMCPage):
    """The Wealth Company AMC — Intercepts React MUI button window.open / anchor click URLs."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        page.add_init_script(
            """
            window.__captured_urls = [];
            const _origOpen = window.open;
            window.open = function(url) {
                if (url) window.__captured_urls.push(String(url));
                return null;
            };
            const _origClick = HTMLAnchorElement.prototype.click;
            HTMLAnchorElement.prototype.click = function() {
                if (this.href) window.__captured_urls.push(String(this.href));
                return undefined;
            };
            """
        )
        self.navigate(self.target_url, settle_ms=3000)
        self.dismiss_common_modals()
        self.scroll_to_load(steps=3)

        dom_docs = self.extract_links_from_dom(from_page_url=page.url)
        if dom_docs:
            return dom_docs

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        try:
            btns = page.locator("button").filter(has_text=re.compile(r"addend|notice", re.I))
            count = btns.count()
            for i in range(count):
                btn = btns.nth(i)
                try:
                    raw_txt = (btn.inner_text(timeout=1000) or "").strip()
                    clean_title = re.sub(r"\bDownload\b", "", raw_txt, flags=re.I).strip()
                    if not clean_title or len(clean_title) < 5:
                        continue
                    page.evaluate("window.__captured_urls = [];")
                    btn.click(timeout=2000)
                    page.wait_for_timeout(180)
                    for u in page.evaluate("window.__captured_urls || []"):
                        full_url = urllib.parse.urljoin(page.url, u)
                        if ".pdf" in full_url.lower() and full_url not in seen:
                            extracted.append(
                                AddendumDocument(
                                    amc_id=self.amc_id,
                                    amc_name=self.amc_name,
                                    doc_title=clean_title,
                                    doc_date=extract_date_string(f"{clean_title} {full_url}"),
                                    pdf_url=full_url,
                                    source_page_url=page.url,
                                    discovery_method="click_intercept",
                                )
                            )
                            seen.add(full_url)
                except Exception:
                    continue
        except Exception:
            pass
        return extracted


class ThreeSixtyOnePage(BaseAMCPage):
    """360 ONE Asset Management — Disclaimer modal + Disclosures tab + Subcategory filter."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        self.navigate(self.target_url, settle_ms=3000)

        # Standard regulatory disclaimer modal
        for sel in ("button:has-text('Agree')", "button:has-text('I Agree')", "a:has-text('Agree')"):
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=1500):
                    loc.click(timeout=2000)
                    page.wait_for_timeout(1200)
                    break
            except Exception:
                continue

        # Select Disclosures tab
        try:
            page.locator("#tab-trigger-disclosures").click(timeout=3000)
            page.wait_for_timeout(1500)
        except Exception:
            pass

        # Select subcategory "Notice Addendum to SID SAI and KIM"
        try:
            page.locator("button:has-text('Select Subcategory')").first.click(timeout=2500)
            page.wait_for_timeout(800)
            page.get_by_text("Notice Addendum to SID SAI and KIM").first.click(timeout=2500)
            page.wait_for_timeout(2000)
        except Exception:
            pass

        # Also check if a date/month/year selector enables "View Results"
        try:
            vr = page.locator("#tab-panel-disclosures button:has-text('View Results')").first
            if vr.is_visible(timeout=1000) and vr.is_enabled(timeout=1000):
                vr.click(timeout=2500)
                page.wait_for_timeout(2500)
        except Exception:
            pass

        self.scroll_to_load(steps=3)
        docs = self.extract_links_from_dom(from_page_url=page.url)
        if docs:
            return docs

        # Fallback: parse Next.js RSC/NEXT_DATA embedded addendum PDF URLs from page scripts
        try:
            s3_urls = page.evaluate(
                """() => {
                    const out = [];
                    const html = document.documentElement.innerHTML;
                    const re = /https?:\\/\\/[^"'\\s<>]+\\.pdf/gi;
                    let m;
                    while ((m = re.exec(html)) !== null) {
                        if (/addend|notice/i.test(m[0])) out.push(m[0]);
                    }
                    return [...new Set(out)];
                }"""
            ) or []
            extracted = []
            for u in s3_urls:
                low_u = u.lower()
                if any(np in low_u for np in self.NOISE_PATTERNS):
                    continue
                if "portfolio" in low_u and any(k in low_u for k in ("fortnightly", "monthly", "half_yearly", "half-yearly")):
                    continue
                title = urllib.parse.unquote(u.split("/")[-1]).replace(".pdf", "").replace("_", " ").strip()
                if any(np in title.lower() for np in self.NOISE_PATTERNS):
                    continue
                if "portfolio" in title.lower() and any(k in title.lower() for k in ("fortnightly", "monthly", "half yearly", "half-yearly")):
                    continue
                extracted.append(
                    AddendumDocument(
                        amc_id=self.amc_id,
                        amc_name=self.amc_name,
                        doc_title=title[:180] or "Notice cum Addendum",
                        doc_date=extract_date_string(u),
                        pdf_url=u,
                        source_page_url=page.url,
                        discovery_method="rsc_extract",
                    )
                )
            return extracted
        except Exception:
            return []


class AxisMutualFundPage(BaseAMCPage):
    """Axis Mutual Fund — Clicks '6. Addendums & Notices' and collects /cms/get-scheme-documents JSON."""

    API_URL = "https://www.axismf.com/cms/get-scheme-documents"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        captured_payloads: List[tuple] = []  # (is_filtered, post_year_month, data_obj)

        def on_response(resp):
            if "get-scheme-documents" in resp.url and resp.status == 200:
                try:
                    data = resp.json()
                    req_body = {}
                    try:
                        raw_pd = resp.request.post_data or ""
                        if raw_pd:
                            req_body = json.loads(raw_pd)
                    except Exception:
                        pass
                    is_filtered = bool(req_body.get("year") and req_body.get("month"))
                    if isinstance(data, dict) and data.get("data"):
                        captured_payloads.append((is_filtered, (req_body.get("year"), req_body.get("month")), data["data"]))
                except Exception:
                    pass

        page.on("response", on_response)
        self.navigate(self.target_url, settle_ms=3000)
        self.dismiss_common_modals()

        # Click "Addendums & Notices" accordion header (triggers initial + current month API calls)
        try:
            page.get_by_text("Addendums & Notices").first.click(timeout=4000)
            page.wait_for_timeout(3500)
        except Exception:
            pass

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        def consume_doc_list(data_obj: Dict[str, Any]):
            for item in data_obj.get("documentList") or []:
                url = (item.get("docuementURL") or item.get("documentURL") or item.get("url") or "").strip()
                name = (item.get("documentName") or item.get("title") or "").strip()
                if not url or url in seen or ".pdf" not in url.lower():
                    continue
                if any(np in name.lower() for np in self.NOISE_PATTERNS):
                    continue
                extracted.append(
                    AddendumDocument(
                        amc_id=self.amc_id,
                        amc_name=self.amc_name,
                        doc_title=name or "Notice cum Addendum",
                        doc_date=extract_date_string(name) or extract_date_string(url),
                        pdf_url=url,
                        source_page_url=self.target_url,
                        discovery_method="api",
                        source_section="6. Addendums & Notices",
                    )
                )
                seen.add(url)

        # When from_date is active, strictly prefer the month-filtered payloads returned by Axis itself
        if from_date:
            filtered = [p[2] for p in captured_payloads if p[0]]
            for pdata in filtered:
                consume_doc_list(pdata)
            # If Axis did not emit a month-filtered call, fall back to filtering the unfiltered payload strictly by parsed date
            if not extracted:
                for _, _, pdata in captured_payloads:
                    for item in pdata.get("documentList") or []:
                        name = (item.get("documentName") or item.get("title") or "").strip()
                        url = (item.get("docuementURL") or item.get("documentURL") or item.get("url") or "").strip()
                        dt_str = extract_date_string(name) or extract_date_string(url)
                        from ..date_utils import parse_flexible_date
                        dt_obj = parse_flexible_date(dt_str) if dt_str else None
                        if dt_obj and dt_obj >= from_date and url and url not in seen and ".pdf" in url.lower():
                            if any(np in name.lower() for np in self.NOISE_PATTERNS):
                                continue
                            extracted.append(
                                AddendumDocument(
                                    amc_id=self.amc_id,
                                    amc_name=self.amc_name,
                                    doc_title=name or "Notice cum Addendum",
                                    doc_date=dt_str,
                                    pdf_url=url,
                                    source_page_url=self.target_url,
                                    discovery_method="api",
                                    source_section="6. Addendums & Notices",
                                )
                            )
                            seen.add(url)
            if extracted:
                return extracted
        else:
            for _, _, pdata in captured_payloads:
                consume_doc_list(pdata)

        # Fetch filtered month-by-month payloads using the authenticated browser context
        today = datetime.date.today()
        start_dt = from_date or datetime.date(today.year, max(1, today.month - 2), 1)
        month_names = [
            "", "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ]
        cur_y, cur_m = today.year, today.month
        checked = 0
        while (cur_y, cur_m) >= (start_dt.year, start_dt.month) and checked < 14:
            checked += 1
            m_name = month_names[cur_m]
            try:
                res = page.evaluate(
                    """async ([url, payload]) => {
                        const r = await fetch(url, {
                            method: 'POST',
                            headers: {'Content-Type': 'application/json'},
                            body: JSON.stringify(payload),
                        });
                        if (!r.ok) return null;
                        return await r.json();
                    }""",
                    [self.API_URL, {"year": str(cur_y), "month": m_name, "sdType": "yearMonthDocs", "sdID": "sdAddNotice"}],
                )
                if res and isinstance(res.get("data"), dict):
                    consume_doc_list(res["data"])
            except Exception:
                pass
            cur_m -= 1
            if cur_m == 0:
                cur_m = 12
                cur_y -= 1

        if extracted:
            return extracted
        return self.extract_links_from_dom(from_page_url=page.url)


class ICICIPrudentialPage(BaseAMCPage):
    """ICICI Prudential MF — Intercepts apimf.icicipruamc.com/announcements JSON & maps /blob URLs."""

    BLOB_ORIGIN = "https://www.icicipruamc.com/blob"
    API_TEMPLATE = "https://apimf.icicipruamc.com/announcements?&page={page}&size=25&userType=Investor"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        captured_json: List[Dict[str, Any]] = []

        def on_response(resp):
            if "apimf.icicipruamc.com/announcements" in resp.url and resp.status == 200:
                try:
                    captured_json.append(resp.json())
                except Exception:
                    pass

        page.on("response", on_response)
        self.navigate(self.target_url, settle_ms=4000)

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        def consume(payload: Dict[str, Any]):
            items = ((payload.get("success") or {}).get("data")) or []
            for it in items:
                raw_url = (it.get("url") or "").strip()
                if not raw_url or ".pdf" not in raw_url.lower():
                    continue
                if raw_url.startswith("http"):
                    full_url = raw_url
                else:
                    full_url = f"{self.BLOB_ORIGIN}{raw_url if raw_url.startswith('/') else '/' + raw_url}"
                if full_url in seen:
                    continue
                title_obj = it.get("title") or {}
                title = (title_obj.get("text") if isinstance(title_obj, dict) else str(title_obj)) or it.get("internalName") or ""
                title = title.strip()
                low_t = title.lower()
                # Skip portfolio disclosures / non-addendum noise
                if any(np in low_t for np in self.NOISE_PATTERNS) or "monthly portfolio" in low_t or "fortnightly portfolio" in low_t:
                    continue
                if not any(k in low_t for k in ("addend", "notice", "corrigendum", "amendment", "idcw")):
                    continue
                dt = extract_date_string(it.get("fileDate") or "") or extract_date_string(title)
                extracted.append(
                    AddendumDocument(
                        amc_id=self.amc_id,
                        amc_name=self.amc_name,
                        doc_title=title or "Notice cum Addendum",
                        doc_date=dt,
                        pdf_url=full_url,
                        source_page_url=self.target_url,
                        discovery_method="network",
                        source_section="Notices and Addendums",
                    )
                )
                seen.add(full_url)

        for payload in captured_json:
            consume(payload)

        # Fetch pages 1..4 inside browser context (latest ~100 notices/addenda)
        max_pages = 4 if not from_date else 8
        for pg_no in range(1, max_pages + 1):
            try:
                data = page.evaluate(
                    """async (url) => {
                        const r = await fetch(url);
                        if (!r.ok) return null;
                        return await r.json();
                    }""",
                    self.API_TEMPLATE.format(page=pg_no),
                )
                if data:
                    consume(data)
            except Exception:
                break

        return extracted


class ITIMutualFundPage(BaseAMCPage):
    """ITI Mutual Fund — Clicks #tab-7 and intercepts window.open PDF URLs from each row button."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        page.add_init_script(
            """
            window.__iti_opened = [];
            window.open = function(url) {
                if (url) window.__iti_opened.push(String(url));
                return null;
            };
            """
        )
        self.navigate(self.target_url, settle_ms=3500)
        self.dismiss_common_modals()

        try:
            page.locator("#tab-7").click(timeout=4000)
            page.wait_for_timeout(3000)
        except Exception:
            pass

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        rows = page.locator("li.file-item")
        count = rows.count()
        for i in range(count):
            row = rows.nth(i)
            try:
                title = (row.locator(".text-answer-section").inner_text(timeout=1000) or "").strip()
                if any(np in title.lower() for np in self.NOISE_PATTERNS):
                    continue
                btn = row.locator("img.view-img, [role='button']").first
                page.evaluate("window.__iti_opened = [];")
                btn.click(timeout=2000)
                page.wait_for_timeout(350)
                urls = page.evaluate("window.__iti_opened || []")
                for u in urls:
                    full_url = urllib.parse.urljoin(page.url, u)
                    if ".pdf" in full_url.lower() and full_url not in seen:
                        extracted.append(
                            AddendumDocument(
                                amc_id=self.amc_id,
                                amc_name=self.amc_name,
                                doc_title=title or "Notice cum Addendum",
                                doc_date=extract_date_string(title) or extract_date_string(full_url),
                                pdf_url=full_url,
                                source_page_url=page.url,
                                discovery_method="click_intercept",
                                source_section="Notices and addendum",
                            )
                        )
                        seen.add(full_url)
            except Exception:
                continue

        return extracted


class BandhanMutualFundPage(BaseAMCPage):
    """Bandhan Mutual Fund — Extracts from /downloads/addendum and /downloads/notices (toggleable via config/amc_filters.json)."""

    SECTIONS = [
        ("addendum", "https://bandhanmutual.com/downloads/addendum"),
        ("notices", "https://bandhanmutual.com/downloads/notices"),
    ]

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        captured_files: List[str] = []

        def on_response(resp):
            if "download-doc" in resp.url and "filepath=" in resp.url:
                parsed = urllib.parse.urlsplit(resp.url)
                qs = urllib.parse.parse_qs(parsed.query)
                if "filepath" in qs and qs["filepath"][0]:
                    captured_files.append(qs["filepath"][0])

        page.on("response", on_response)
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        for section_name, section_url in self.SECTIONS:
            if not self.filter_rule.is_section_enabled(section_name):
                continue
            self.navigate(section_url, settle_ms=4000)
            self.dismiss_common_modals()

            rows = page.locator("div.flex.items-center.px-2.py-3.border-b")
            count = rows.count()
            for i in range(count):
                row = rows.nth(i)
                try:
                    title = (row.inner_text(timeout=1000) or "").replace("\n", " ").strip()
                    if any(np in title.lower() for np in self.NOISE_PATTERNS):
                        continue
                    captured_files.clear()
                    trigger = row.locator("div.hover\\:cursor-pointer, button, svg").first
                    trigger.click(timeout=2500)
                    page.wait_for_timeout(900)
                    for fp in list(captured_files):
                        if ".pdf" in fp.lower() and fp not in seen:
                            extracted.append(
                                AddendumDocument(
                                    amc_id=self.amc_id,
                                    amc_name=self.amc_name,
                                    doc_title=title[:180] or "Notice cum Addendum",
                                    doc_date=extract_date_string(title) or extract_date_string(fp),
                                    pdf_url=fp,
                                    source_page_url=section_url,
                                    discovery_method="click_intercept",
                                    source_section=section_name,
                                )
                            )
                            seen.add(fp)
                except Exception:
                    continue

        return extracted


class TaurusMutualFundPage(BaseAMCPage):
    """Taurus Mutual Fund — Drupal view with All-years filter."""

    ALL_YEARS_URL = "https://taurusmutualfund.com/addendum-notices?field_addendum_notices_year_target_id=All"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        self.target_url = self.ALL_YEARS_URL
        return super()._extract_impl(from_date=from_date)
