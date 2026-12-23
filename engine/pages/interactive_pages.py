"""
Interactive SPA Playwright Page Objects.
Handles websites requiring JS event interception, modal clicks, custom dropdowns,
multi-level accordions, API response interception, or dynamic tab hydration.
"""

import os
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

        # Always prefer the month-filtered payloads returned by Axis itself first (prevents 2018 docs topping count mode!)
        filtered = [p[2] for p in captured_payloads if p[0]]
        for pdata in filtered:
            consume_doc_list(pdata)

        # If more docs are needed (e.g. from_date spans multiple months or count mode), consume dated items newest-first
        if not extracted or (not from_date and len(extracted) < 30):
            from ..date_utils import parse_flexible_date
            extra_items = []
            for _, _, pdata in captured_payloads:
                for item in pdata.get("documentList") or []:
                    name = (item.get("documentName") or item.get("title") or "").strip()
                    url = (item.get("docuementURL") or item.get("documentURL") or item.get("url") or "").strip()
                    if not url or url in seen or ".pdf" not in url.lower():
                        continue
                    if any(np in name.lower() for np in self.NOISE_PATTERNS):
                        continue
                    dt_str = extract_date_string(name) or extract_date_string(url)
                    dt_obj = parse_flexible_date(dt_str) if dt_str else None
                    if from_date and (not dt_obj or dt_obj < from_date):
                        continue
                    extra_items.append((dt_obj, dt_str, name, url))
            # Sort extra items strictly newest-first (dated first, descending)
            extra_items.sort(key=lambda x: (0 if x[0] else 1, -(x[0].toordinal()) if x[0] else 0))
            for _, dt_str, name, url in extra_items:
                if url in seen:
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


class BajajFinservPage(BaseAMCPage):
    """Bajaj Finserv MF — Selects Year & recent Months inside .bd-tab-panel.active ('Notice & Addendums')."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        self.navigate(self.target_url, settle_ms=4000)
        self.dismiss_common_modals()

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        fy = get_indian_financial_year()
        target_years = [fy["short"], f"{int(fy['start_year']) - 1}-{str(fy['start_year'])[-2:]}"]

        panel = page.locator(".bd-tab-panel.active")
        try:
            year_sel = panel.locator("select.bd-filter-year, select").first
            avail_years = year_sel.evaluate(
                "el => Array.from(el.options).map(o => o.value).filter(v => v && v.includes('-'))"
            )
            years_to_check = [y for y in target_years if y in avail_years] or avail_years[:2]

            for yr in years_to_check:
                year_sel.select_option(value=yr)
                page.wait_for_timeout(1500)
                month_sel = panel.locator("select.bd-filter-month, select").nth(1)
                months = month_sel.evaluate(
                    "el => Array.from(el.options).map(o => o.value).filter(v => v && v.length > 2)"
                )
                # Traverse newest months first (December -> April)
                for m_val in reversed(months):
                    month_sel.select_option(value=m_val)
                    page.wait_for_timeout(1000)
                    links = page.evaluate(
                        """() => {
                            const p = document.querySelector('.bd-tab-panel.active');
                            if (!p) return [];
                            return Array.from(p.querySelectorAll('a[href*=".pdf" i]')).map(a => {
                                const row = a.closest('tr, li, .bd-doc-item, .bd-document-item, .bd-item, div');
                                const rowText = row && row.querySelectorAll('a[href*=".pdf" i]').length <= 2
                                    ? (row.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300)
                                    : '';
                                return {
                                    href: a.getAttribute('href') || '',
                                    text: (a.innerText || '').replace(/\\s+/g, ' ').trim(),
                                    title: (a.getAttribute('title') || '').trim(),
                                    rowText,
                                    parentText: '',
                                    dl: (a.getAttribute('download') || '').trim(),
                                    aria: (a.getAttribute('aria-label') || '').trim(),
                                };
                            });
                        }"""
                    ) or []
                    docs = self.filter_link_records(links, base_url=page.url, strict_addendum_filter=False)
                    for d in docs:
                        if d.pdf_url in seen:
                            continue
                        if not d.doc_date:
                            d.doc_date = extract_date_string(f"01 {m_val} {yr.split('-')[0]}")
                        d.source_section = "Notice & Addendums"
                        d.discovery_method = "dropdown_ajax"
                        extracted.append(d)
                        seen.add(d.pdf_url)
                    if len(extracted) >= 35:
                        return extracted
        except Exception:
            pass
        return extracted


class AngelOnePage(BaseAMCPage):
    """Angel One MF — Scopes strictly to 'Notices & Addendums' tab (#tabpanel-tab5), skipping AGM Disclosures."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        self.navigate(self.target_url, settle_ms=4000)
        self.dismiss_common_modals()

        try:
            page.locator("li:has-text('Notices & Addendums'), button:has-text('Notices & Addendums')").first.click(timeout=3000)
            page.wait_for_timeout(2000)
        except Exception:
            pass

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        # Scope strictly inside #tabpanel-tab5 ('Notices & Addendums'), ignoring duplicate IDs in other tabs!
        section_selectors = [
            ("Addendums", "#tabpanel-tab5 #accordion-collapse-2"),
            ("Notices", "#tabpanel-tab5 #accordion-collapse"),
        ]
        for sec_name, sel in section_selectors:
            if not self.filter_rule.is_section_enabled(sec_name):
                continue
            raw_links = page.evaluate(
                """(sel) => {
                    const box = document.querySelector(sel);
                    if (!box) return [];
                    return Array.from(box.querySelectorAll('a[href*=".pdf" i]')).map(a => {
                        const row = a.closest('tr, li, .border-b, .flex, div');
                        const rowText = row && row.querySelectorAll('a[href*=".pdf" i]').length <= 2
                            ? (row.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300)
                            : '';
                        return {
                            href: a.getAttribute('href') || '',
                            text: (a.innerText || '').replace(/\\s+/g, ' ').trim(),
                            title: (a.getAttribute('title') || '').trim(),
                            aria: (a.getAttribute('aria-label') || '').trim(),
                            dl: (a.getAttribute('download') || '').trim(),
                            rowText,
                            parentText: '',
                        };
                    });
                }""",
                sel,
            ) or []
            docs = self.filter_link_records(raw_links, base_url=page.url, strict_addendum_filter=True)
            for d in docs:
                if d.pdf_url in seen:
                    continue
                d.source_section = sec_name
                extracted.append(d)
                seen.add(d.pdf_url)

        return extracted


class FranklinTempletonPage(BaseAMCPage):
    """Franklin Templeton MF — Fixes relative download/en-in/... URLs against site origin (prevents /downloads/download/ SPA HTML)."""

    ORIGIN = "https://www.franklintempletonindia.com"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        self.navigate(self.target_url, settle_ms=4500)
        self.dismiss_common_modals()
        try:
            tab = page.get_by_text("Addenda", exact=True).first
            if tab.is_visible(timeout=2000):
                tab.click(timeout=2500)
                page.wait_for_timeout(2000)
        except Exception:
            pass
        self.scroll_to_load(steps=3)

        # Normalize relative download/en-in/... against ORIGIN root, NOT /downloads/fund-documents
        docs = self.extract_links_from_dom(from_page_url=self.ORIGIN + "/")
        for d in docs:
            d.pdf_url = d.pdf_url.replace("/downloads/download/en-in/", "/download/en-in/")
            d.source_section = "Addenda / Notices"
        return docs


class JMFinancialPage(BaseAMCPage):
    """JM Financial MF — Fixes doubled /downloads/CMS/downloads/ path resolution."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        docs = super()._extract_impl(from_date=from_date)
        for d in docs:
            d.pdf_url = d.pdf_url.replace("/downloads/CMS/downloads/", "/CMS/downloads/")
            d.source_section = "Notice and Addendums"
        return docs


class MiraeAssetPage(BaseAMCPage):
    """Mirae Asset MF — Rewrites occasional staging azurewebsites.net host to official www.miraeassetmf.co.in."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        docs = super()._extract_impl(from_date=from_date)
        for d in docs:
            if "miraeassetlivepr.azurewebsites.net" in d.pdf_url:
                d.pdf_url = d.pdf_url.replace(
                    "https://miraeassetlivepr.azurewebsites.net",
                    "https://www.miraeassetmf.co.in",
                )
            d.source_section = "Addendum"
        return docs


class ASKMutualFundPage(BaseAMCPage):
    """ASK Mutual Fund — Clicks 'Notices & Addendum' tab (#notices), reading Addendum & Notices sections newest-first."""

    ORIGIN = "https://www.askmutualfund.com/"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        self.navigate(self.target_url, settle_ms=3500)
        self.dismiss_common_modals()

        try:
            tab = page.locator("text='Notices & Addendum'").first
            tab.click(timeout=5000)
            page.wait_for_timeout(1500)
        except Exception:
            pass

        sections = page.evaluate(
            """() => {
                const pane = document.querySelector('#notices');
                if (!pane) return [];
                const results = [];
                let current = 'Addendum';
                Array.from(pane.children).forEach(el => {
                    const tag = el.tagName;
                    if (tag === 'H2' || tag === 'H3') {
                        const t = (el.innerText || '').trim();
                        if (t) current = t;
                    } else if (tag === 'UL') {
                        const items = Array.from(el.querySelectorAll('li')).map(li => {
                            const p = li.querySelector('.disclosures-list-content p, p');
                            const a = li.querySelector('a[href]');
                            return {
                                title: p ? (p.innerText || '').replace(/\\s+/g, ' ').trim() : '',
                                href: a ? (a.getAttribute('href') || '').trim() : '',
                            };
                        }).filter(x => x.href);
                        results.push({ section: current, items });
                    }
                });
                return results;
            }"""
        ) or []

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        for sec in sections:
            sec_name = (sec.get("section") or "Addendum").strip()
            if not self.filter_rule.is_section_enabled(sec_name):
                continue
            # Website lists Addendum 01 -> Addendum 06 (oldest-first), so reverse for newest-first
            items = list(reversed(sec.get("items") or []))
            for item in items:
                raw_href = (item.get("href") or "").strip()
                if not raw_href or ".pdf" not in raw_href.lower():
                    continue
                pdf_url = urllib.parse.urljoin(self.ORIGIN, raw_href)
                if pdf_url in seen:
                    continue
                title = (item.get("title") or "").strip() or os.path.basename(urllib.parse.unquote(pdf_url))
                doc_date = extract_date_string(title) or extract_date_string(urllib.parse.unquote(raw_href))
                extracted.append(
                    AddendumDocument(
                        amc_id=self.amc_id,
                        amc_name=self.amc_name,
                        doc_title=title,
                        pdf_url=pdf_url,
                        doc_date=doc_date,
                        source_section=sec_name,
                        source_page_url=page.url or self.target_url,
                        discovery_method="tab_dom",
                    )
                )
                seen.add(pdf_url)
        return extracted


class CarnelianMutualFundPage(BaseAMCPage):
    """Carnelian Mutual Fund — Scopes strictly to <h2>Addendum</h2> section, reversing oldest-first order."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        if not self.filter_rule.is_section_enabled("Addendum"):
            return []

        page = self.open_page()
        self.navigate(self.target_url, settle_ms=4000)
        self.dismiss_common_modals()

        # Scroll the Addendum section into view so the audit screenshot shows Addendums cleanly
        try:
            page.locator("h2:text-is('Addendum')").first.scroll_into_view_if_needed(timeout=4000)
            page.wait_for_timeout(800)
        except Exception:
            pass

        items = page.evaluate(
            """() => {
                const h2 = Array.from(document.querySelectorAll('h2')).find(
                    x => (x.innerText || '').trim().toLowerCase() === 'addendum'
                );
                if (!h2) return [];
                const sec = h2.closest('section') || h2.parentElement?.parentElement;
                if (!sec) return [];
                return Array.from(sec.querySelectorAll('a[href]')).map(a => {
                    const card = a.closest('li, tr, div[class*="border"], div[class*="rounded"], div[class*="flex"]') || a.parentElement;
                    const h3 = card ? card.querySelector('h3, h4') : null;
                    return {
                        title: h3 ? (h3.innerText || '').replace(/\\s+/g, ' ').trim() : '',
                        href: a.href || a.getAttribute('href') || '',
                    };
                }).filter(x => x.href);
            }"""
        ) or []

        # Website lists 01..09..Dec 09 2026 (oldest-first), so reverse for newest-first
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        for item in reversed(items):
            pdf_url = (item.get("href") or "").strip()
            if not pdf_url or ".pdf" not in pdf_url.lower() or pdf_url in seen:
                continue
            unq_url = urllib.parse.unquote(pdf_url)
            title = (item.get("title") or "").strip() or os.path.basename(unq_url.split("?")[0])
            doc_date = extract_date_string(title) or extract_date_string(unq_url)
            extracted.append(
                AddendumDocument(
                    amc_id=self.amc_id,
                    amc_name=self.amc_name,
                    doc_title=title,
                    pdf_url=pdf_url,
                    doc_date=doc_date,
                    source_section="Addendum",
                    source_page_url=page.url or self.target_url,
                    discovery_method="section_dom",
                )
            )
            seen.add(pdf_url)
        return extracted


class MonarchMutualFundPage(BaseAMCPage):
    """Monarch Mutual Fund — Dedicated /statutory/addendum and /statutory/notices pages."""

    SECTIONS = (
        ("Notices", "https://www.monarchamc.in/forms-downloads/statutory/notices"),
        ("Addendum", "https://www.monarchamc.in/forms-downloads/statutory/addendum"),
    )

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        page = self.open_page()
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        # Visit Notices first so Addendum remains active for the verification screenshot
        for sec_name, sec_url in self.SECTIONS:
            if not self.filter_rule.is_section_enabled(sec_name):
                continue
            self.navigate(sec_url, settle_ms=3000)
            self.dismiss_common_modals()
            items = page.evaluate(
                """() => {
                    return Array.from(document.querySelectorAll('a[href*=".pdf" i]'))
                        .filter(a => !a.closest('footer, header, nav'))
                        .map(a => {
                            const row = a.closest('li, tr, div[class*="rounded"], div[class*="border"], div[class*="card"]') || a.parentElement;
                            let title = '';
                            if (row && row.querySelectorAll('a[href*=".pdf" i]').length <= 1) {
                                title = (row.innerText || '').replace(/\\bDownload\\b/gi, '').replace(/\\s+/g, ' ').trim();
                            }
                            if (!title) {
                                title = (a.innerText || '').replace(/\\bDownload\\b/gi, '').replace(/\\s+/g, ' ').trim();
                            }
                            return { title: title.slice(0, 260), href: a.href || a.getAttribute('href') || '' };
                        }).filter(x => x.href);
                }"""
            ) or []
            for item in items:
                pdf_url = (item.get("href") or "").strip()
                if not pdf_url or ".pdf" not in pdf_url.lower() or pdf_url in seen:
                    continue
                if "investor_charter" in pdf_url.lower():
                    continue
                unq_url = urllib.parse.unquote(pdf_url)
                title = re.sub(r"\s+\bDownload\b$", "", (item.get("title") or "").strip(), flags=re.I)
                title = title or os.path.basename(unq_url.split("?")[0])
                doc_date = extract_date_string(title) or extract_date_string(unq_url)
                extracted.append(
                    AddendumDocument(
                        amc_id=self.amc_id,
                        amc_name=self.amc_name,
                        doc_title=title,
                        pdf_url=pdf_url,
                        doc_date=doc_date,
                        source_section=sec_name,
                        source_page_url=sec_url,
                        discovery_method="multi_page_dom",
                    )
                )
                seen.add(pdf_url)

        return extracted
