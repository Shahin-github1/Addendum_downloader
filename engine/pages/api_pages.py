"""
API-backed, Hybrid, and SSR HTTP Playwright Page Objects.

These Page Objects leverage official structured JSON/AJAX endpoints or clean
server-rendered HTML discovered from the AMCs' own web applications, keeping
full Playwright BrowserContext fallback and strict PDF/date accuracy.
"""

import re
import datetime
import urllib.parse
from typing import List, Optional, Set
import requests
import urllib3
from lxml import html as lxml_html

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from .base_page import BaseAMCPage
from ..browser_manager import DEFAULT_USER_AGENT
from ..models import AddendumDocument
from ..date_utils import extract_date_string


class SBIMutualFundPage(BaseAMCPage):
    """SBI Mutual Fund — Direct CMS AJAX endpoint using MM/DD/YYYY date format."""

    API_URL = "https://www.sbimf.com/ajaxcall/CMS/GetNoticeandAddendumsData"
    REFERER = "https://www.sbimf.com/notice-and-addendums"
    BASE_ORIGIN = "https://www.sbimf.com"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        today = datetime.date.today()
        start_dt = from_date or datetime.date(today.year - 1, 1, 1)
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        for addendum_type in ("Scheme Information", "General Info"):
            if not self.filter_rule.is_section_enabled(addendum_type):
                continue
            payload = {
                "AddendumType": addendum_type,
                "FromDate": start_dt.strftime("%m/%d/%Y"),
                "ToDate": today.strftime("%m/%d/%Y"),
            }
            try:
                resp = requests.post(
                    self.API_URL,
                    json=payload,
                    headers={
                        "User-Agent": DEFAULT_USER_AGENT,
                        "Content-Type": "application/json; charset=UTF-8",
                        "X-Requested-With": "XMLHttpRequest",
                        "Referer": self.REFERER,
                    },
                    verify=False,
                    timeout=20,
                )
                self.last_http_status = resp.status_code
                if resp.status_code == 200 and resp.text and "href" in resp.text.lower():
                    doc = lxml_html.fromstring(resp.text)
                    for row in doc.xpath("//tr"):
                        links = row.xpath(".//a[@href]")
                        if not links:
                            continue
                        a = links[0]
                        href = (a.get("href") or "").strip()
                        if not href or ".pdf" not in href.lower():
                            continue
                        full_url = urllib.parse.urljoin(self.BASE_ORIGIN, href)
                        if full_url in seen:
                            continue
                        cells = [" ".join(c.xpath(".//text()")).strip() for c in row.xpath("./td")]
                        row_text = " | ".join(cells)
                        title = cells[0] if cells and len(cells[0]) > 4 else (" ".join(a.xpath(".//text()")).strip() or "Notice cum Addendum")
                        title = re.sub(r"\s+", " ", title).strip()
                        if any(np in title.lower() for np in self.NOISE_PATTERNS):
                            continue
                        doc_date = extract_date_string(row_text) or extract_date_string(href)
                        extracted.append(
                            AddendumDocument(
                                amc_id=self.amc_id,
                                amc_name=self.amc_name,
                                doc_title=title,
                                doc_date=doc_date,
                                pdf_url=full_url,
                                source_page_url=self.REFERER,
                                discovery_method="api",
                                source_section=addendum_type,
                            )
                        )
                        seen.add(full_url)
            except Exception:
                continue

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class SundaramMutualFundPage(BaseAMCPage):
    """Sundaram Mutual Fund — Official static JSON feeds by calendar year."""

    BASE_ORIGIN = "https://www.sundarammutual.com"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        today = datetime.date.today()
        start_year = from_date.year if from_date else today.year - 1
        years = list(range(today.year, max(start_year - 1, today.year - 3), -1))

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()

        for yr in years:
            for cat in ("Addenda", "NoticeAd"):
                if not self.filter_rule.is_section_enabled(cat):
                    continue
                feed_url = f"{self.BASE_ORIGIN}/Upload/JSON/Addenda/{yr}_{cat}.json"
                try:
                    resp = self.context.request.get(feed_url, timeout=15000)
                    if resp.status != 200:
                        continue
                    self.last_http_status = resp.status
                    for item in resp.json().get("FAY", []):
                        fp = (item.get("FP") or "").strip()
                        dn = (item.get("DN") or "").strip()
                        if not fp:
                            continue
                        full_url = urllib.parse.urljoin(self.BASE_ORIGIN, fp)
                        if full_url in seen:
                            continue
                        if any(np in dn.lower() for np in self.NOISE_PATTERNS):
                            continue
                        extracted.append(
                            AddendumDocument(
                                amc_id=self.amc_id,
                                amc_name=self.amc_name,
                                doc_title=dn or "Notice cum Addendum",
                                doc_date=extract_date_string(f"{dn} {fp}"),
                                pdf_url=full_url,
                                source_page_url=self.target_url,
                                discovery_method="api",
                                source_section=cat,
                            )
                        )
                        seen.add(full_url)
                except Exception:
                    continue

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class TrustMutualFundPage(BaseAMCPage):
    """Trust Mutual Fund — Direct JSON API backed by downloadablesweb.xml."""

    API_URL = "https://www.trustmf.com/api/api/Trust/GetData"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        payload = {
            "systemQueryFileName": "downloadablesweb.xml",
            "tagName": "GetDownloadableByType",
            "searchField": "",
            "searchValue": "",
            "sortField": "uploaddate",
            "sortDirection": "DESC",
            "replaceField": "_slug_",
            "replaceValue": "addendum",
        }
        extracted: List[AddendumDocument] = []
        try:
            resp = self.context.request.post(
                self.API_URL,
                data=payload,
                headers={"Content-Type": "application/json; charset=UTF-8"},
                timeout=15000,
            )
            self.last_http_status = resp.status
            if resp.status == 200:
                for it in resp.json().get("resultSetArray", []):
                    title = (it.get("title") or "").strip()
                    fileurl = (it.get("fileurl") or "").strip()
                    uploaddate = (it.get("uploaddate") or "").strip()
                    if not fileurl or ".pdf" not in fileurl.lower():
                        continue
                    clean_title = re.sub(r"[\r\n\t]+", " ", title).strip()
                    clean_title = clean_title.encode("ascii", errors="ignore").decode("ascii").strip()
                    extracted.append(
                        AddendumDocument(
                            amc_id=self.amc_id,
                            amc_name=self.amc_name,
                            doc_title=clean_title or "Notice cum Addendum",
                            doc_date=extract_date_string(uploaddate) or extract_date_string(clean_title),
                            pdf_url=fileurl,
                            source_page_url=self.target_url,
                            discovery_method="api",
                            source_section="addendum",
                        )
                    )
        except Exception:
            pass

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class UnionMutualFundPage(BaseAMCPage):
    """Union Mutual Fund — Direct OData REST API ordered newest-first by PublicationDate."""

    BASE_ORIGIN = "https://www.unionmf.com"
    API_QUERIES = (
        "https://www.unionmf.com/api/downloads/documents"
        "?$filter=contains(tolower(Title),'addend')%20or%20contains(tolower(Title),'corrigend')%20or%20contains(tolower(Title),'amendment%20to%20sai')"
        "&$orderby=PublicationDate%20desc&$top=150",
        "https://www.unionmf.com/api/downloads/documents"
        "?$filter=contains(tolower(Title),'notice')"
        "&$orderby=PublicationDate%20desc&$top=100",
    )

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        for q_url in self.API_QUERIES:
            try:
                resp = requests.get(
                    q_url,
                    headers={
                        "User-Agent": DEFAULT_USER_AGENT,
                        "Referer": "https://www.unionmf.com/about-us/downloads",
                    },
                    verify=False,
                    timeout=20,
                )
                self.last_http_status = resp.status_code
                if resp.status_code != 200:
                    continue
                for doc in resp.json().get("value", []):
                    t = (doc.get("Title") or "").strip()
                    u = (doc.get("Url") or "").strip()
                    pub = (doc.get("PublicationDate") or doc.get("Yearfilter") or "").strip()
                    if not u or not t:
                        continue
                    full_url = urllib.parse.urljoin(self.BASE_ORIGIN, u)
                    if full_url in seen:
                        continue
                    if any(np in t.lower() for np in self.NOISE_PATTERNS):
                        continue
                    clean_title = re.sub(r"[\r\n\t]+", " ", t).strip()
                    clean_title = clean_title.encode("ascii", errors="ignore").decode("ascii").strip()
                    dt_str = extract_date_string(clean_title) or extract_date_string(pub) or extract_date_string(u)
                    extracted.append(
                        AddendumDocument(
                            amc_id=self.amc_id,
                            amc_name=self.amc_name,
                            doc_title=clean_title or "Notice cum Addendum",
                            doc_date=dt_str,
                            pdf_url=full_url,
                            source_page_url=self.target_url,
                            discovery_method="api",
                            source_section="addendums_and_notices",
                        )
                    )
                    seen.add(full_url)
            except Exception:
                continue

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class ChoiceMutualFundPage(BaseAMCPage):
    """Choice Mutual Fund — Official structured JSON tree (/api/document-master-list)."""

    API_URL = "https://choicemf.com/api/document-master-list"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        try:
            resp = requests.get(
                self.API_URL,
                headers={"User-Agent": DEFAULT_USER_AGENT},
                verify=False,
                timeout=20,
            )
            self.last_http_status = resp.status_code
            if resp.status_code == 200:
                body = resp.json().get("body", [])

                def walk(nodes):
                    for node in nodes:
                        slug = (node.get("slug") or "").lower()
                        name = (node.get("name") or "").lower()
                        if "notice" in slug or "addend" in slug or "notices & addendums" in name:
                            for fy in node.get("financial_years", []):
                                for f in fy.get("files", []):
                                    url = (f.get("open_file_url") or "").strip()
                                    if not url or url in seen:
                                        continue
                                    doc_name = (f.get("doc_name") or "").strip()
                                    if any(np in doc_name.lower() for np in self.NOISE_PATTERNS):
                                        continue
                                    dt = extract_date_string(f.get("created_at") or "") or extract_date_string(doc_name)
                                    title = re.sub(r"\.pdf$", "", doc_name, flags=re.I).strip()
                                    extracted.append(
                                        AddendumDocument(
                                            amc_id=self.amc_id,
                                            amc_name=self.amc_name,
                                            doc_title=title or "Notice cum Addendum",
                                            doc_date=dt,
                                            pdf_url=url,
                                            source_page_url=self.target_url,
                                            discovery_method="api",
                                            suggested_filename=doc_name,
                                            source_section="Notices & Addendums",
                                        )
                                    )
                                    seen.add(url)
                        walk(node.get("children", []))

                walk(body)
        except Exception:
            pass

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class PGIMIndiaPage(BaseAMCPage):
    """PGIM India Mutual Fund — Direct JSON API (SECTION_1486869961 Addenda & Notices)."""

    API_URL = "https://www.pgimindia.com/api/v1/brochure/published/disclosure"
    PAYLOAD = {"headerId": 1, "sectionId": "SECTION_1486869961", "source": "W", "branchCode": None}

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        try:
            resp = self.context.request.post(
                self.API_URL,
                data=self.PAYLOAD,
                headers={
                    "Content-Type": "application/json",
                    "Referer": self.target_url,
                },
                timeout=20000,
            )
            self.last_http_status = resp.status
            if resp.status == 200:
                for group in resp.json().get("data", []):
                    for item in group.get("content", []):
                        pdf_url = (item.get("pdfPath") or "").strip()
                        title = (item.get("title") or "").strip()
                        dt_raw = (item.get("dateMonthYear") or "").strip()
                        if not pdf_url or pdf_url in seen:
                            continue
                        if any(np in title.lower() for np in self.NOISE_PATTERNS):
                            continue
                        extracted.append(
                            AddendumDocument(
                                amc_id=self.amc_id,
                                amc_name=self.amc_name,
                                doc_title=title or "Notice cum Addendum",
                                doc_date=extract_date_string(dt_raw) or extract_date_string(pdf_url),
                                pdf_url=pdf_url,
                                source_page_url=self.target_url,
                                discovery_method="api",
                                source_section="Addenda & Notices",
                            )
                        )
                        seen.add(pdf_url)
        except Exception:
            pass

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class AlphaGrepPage(BaseAMCPage):
    """AlphaGrep Mutual Fund — Strapi CMS API (addendum_notices tab)."""

    API_URL = (
        "https://cmsweb.alphagrepmf.ai/api/disclosure-tabs"
        "?filters%5Bslug%5D%5B$eq%5D=addendum_notices&populate[download_files][populate]=*"
    )
    CMS_ORIGIN = "https://cmsweb.alphagrepmf.ai"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        try:
            resp = requests.get(
                self.API_URL,
                headers={"User-Agent": DEFAULT_USER_AGENT},
                verify=False,
                timeout=15,
            )
            self.last_http_status = resp.status_code
            if resp.status_code == 200:
                for tab in resp.json().get("data", []):
                    attrs = tab.get("attributes", tab)
                    for df in attrs.get("download_files", []):
                        df_attrs = df.get("attributes", df)
                        if df_attrs.get("isActive") is False:
                            continue
                        title = (df_attrs.get("title") or "").strip()
                        pub_date = (df_attrs.get("publishedAt") or df_attrs.get("createdAt") or "").strip()
                        files = df_attrs.get("file") or []
                        if isinstance(files, dict):
                            files = files.get("data") or []
                        for fobj in files:
                            fa = fobj.get("attributes", fobj)
                            furl = (fa.get("url") or "").strip()
                            if not furl:
                                continue
                            full_url = urllib.parse.urljoin(self.CMS_ORIGIN, furl)
                            if full_url in seen:
                                continue
                            extracted.append(
                                AddendumDocument(
                                    amc_id=self.amc_id,
                                    amc_name=self.amc_name,
                                    doc_title=title or fa.get("name") or "Notice cum Addendum",
                                    doc_date=extract_date_string(title) or extract_date_string(pub_date),
                                    pdf_url=full_url,
                                    source_page_url=self.target_url,
                                    discovery_method="api",
                                    suggested_filename=(fa.get("name") or "").strip(),
                                    source_section="addendum_notices",
                                )
                            )
                            seen.add(full_url)
        except Exception:
            pass

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class WhiteOakPage(BaseAMCPage):
    """WhiteOak Capital Mutual Fund — Strapi CMS API with pagination (notice_and_addendums)."""

    BASE_API = (
        "https://cms.whiteoakamc.com/api/regulatory-disclosures"
        "?filters[disclosure_category][slug][$eq]=notice_and_addendums"
        "&populate[disclosure_media_file][fields][0]=url"
        "&populate[disclosure_media_file][fields][1]=name"
        "&sort=applicable_date:desc&pagination[pageSize]=100&pagination[page]={page}"
    )

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        page_num = 1
        max_pages = 10

        try:
            while page_num <= max_pages:
                resp = requests.get(
                    self.BASE_API.format(page=page_num),
                    headers={"User-Agent": DEFAULT_USER_AGENT},
                    verify=False,
                    timeout=20,
                )
                self.last_http_status = resp.status_code
                if resp.status_code != 200:
                    break
                payload = resp.json()
                items = payload.get("data", [])
                if not items:
                    break

                for item in items:
                    attrs = item.get("attributes", {})
                    title = (attrs.get("title") or "").strip()
                    app_date = (attrs.get("applicable_date") or attrs.get("publishedAt") or "").strip()
                    media = (attrs.get("disclosure_media_file") or {}).get("data") or {}
                    if isinstance(media, list):
                        media = media[0] if media else {}
                    m_attrs = media.get("attributes", {})
                    pdf_url = (m_attrs.get("url") or "").strip()
                    if not pdf_url or pdf_url in seen:
                        continue
                    if any(np in title.lower() for np in self.NOISE_PATTERNS):
                        continue
                    extracted.append(
                        AddendumDocument(
                            amc_id=self.amc_id,
                            amc_name=self.amc_name,
                            doc_title=title or "Notice cum Addendum",
                            doc_date=extract_date_string(app_date) or extract_date_string(title),
                            pdf_url=pdf_url,
                            source_page_url=self.target_url,
                            discovery_method="api",
                            suggested_filename=(m_attrs.get("name") or "").strip(),
                            source_section="notice_and_addendums",
                        )
                    )
                    seen.add(pdf_url)

                pg_meta = (payload.get("meta") or {}).get("pagination") or {}
                total_pages = int(pg_meta.get("pageCount", 1))
                if page_num >= total_pages:
                    break
                # Early stop pagination if sorted feed has moved past from_date
                if from_date and items:
                    from ..date_utils import parse_flexible_date
                    last_dt = parse_flexible_date((items[-1].get("attributes") or {}).get("applicable_date") or "")
                    if last_dt and last_dt < from_date:
                        break
                page_num += 1
        except Exception:
            pass

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class _SSRHttpBasePage(BaseAMCPage):
    """
    Clean server-rendered HTML extraction via standard requests.Session
    (used for sites whose full document tables are served directly in SSR HTML).
    """

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        try:
            resp = requests.get(
                self.target_url,
                headers={"User-Agent": DEFAULT_USER_AGENT},
                verify=False,
                timeout=20,
            )
            self.last_http_status = resp.status_code
            if resp.status_code == 200 and resp.text:
                doc = lxml_html.fromstring(resp.text)
                raw_links = []
                for a in doc.xpath("//a[@href]"):
                    href = (a.get("href") or "").strip()
                    if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                        continue
                    text = " ".join(a.xpath(".//text()")).strip()
                    title = (a.get("title") or "").strip()
                    aria = (a.get("aria-label") or "").strip()
                    dl = (a.get("download") or "").strip()
                    parent_el = a.getparent()
                    parent_text = ""
                    if parent_el is not None and len(parent_el.xpath('.//a[contains(translate(@href,"PDF","pdf"),".pdf")]')) <= 2:
                        parent_text = " ".join(parent_el.xpath(".//text()")).strip()[:300]
                    anc = a.xpath("ancestor::tr | ancestor::li | ancestor::article")
                    row_text = ""
                    if anc:
                        closest = anc[-1]
                        if len(closest.xpath('.//a[contains(translate(@href,"PDF","pdf"),".pdf")]')) <= 2:
                            row_text = " ".join(closest.xpath(".//text()")).strip()[:400]
                    raw_links.append({
                        "href": href,
                        "text": text,
                        "title": title,
                        "aria": aria,
                        "dl": dl,
                        "rowText": row_text,
                        "parentText": parent_text,
                    })
                docs = self.filter_link_records(raw_links, base_url=resp.url or self.target_url)
                for d in docs:
                    d.discovery_method = "http_ssr"
                if docs:
                    return docs
        except Exception:
            pass
        return super()._extract_impl(from_date=from_date)


class UTIMutualFundPage(BaseAMCPage):
    """UTI Mutual Fund — Official JSON API (/api/get-financial-addendums?financial_year=YYYY-YYYY)."""

    API_TEMPLATE = "https://www.utimf.com/api/get-financial-addendums?financial_year={fy_long}"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        from ..date_utils import get_indian_financial_year

        today = datetime.date.today()
        cur_fy = get_indian_financial_year(today)
        start_yr = int(cur_fy["start_year"])
        min_start_yr = from_date.year - 1 if from_date else start_yr - 1
        fy_list = [f"{y}-{y + 1}" for y in range(start_yr, max(min_start_yr, start_yr - 3) - 1, -1)]

        extracted: List[AddendumDocument] = []
        seen: Set[str] = set()
        for fy_long in fy_list:
            url = self.API_TEMPLATE.format(fy_long=fy_long)
            try:
                resp = requests.get(
                    url,
                    headers={"User-Agent": DEFAULT_USER_AGENT},
                    verify=False,
                    timeout=20,
                )
                self.last_http_status = resp.status_code
                if resp.status_code != 200:
                    continue
                rows = resp.json().get("rows") or []
                for row in rows:
                    pdf_url = (row.get("url") or row.get("doc") or "").strip()
                    name = (row.get("name") or "").strip()
                    if not pdf_url or pdf_url in seen or ".pdf" not in pdf_url.lower():
                        continue
                    if any(np in name.lower() for np in self.NOISE_PATTERNS):
                        continue
                    # CloudFront path contains /YYYY-MM/ which gives accurate publication month if title lacks exact day
                    dt = extract_date_string(name) or extract_date_string(pdf_url)
                    if not dt:
                        m_ym = re.search(r"/(\d{4})-(\d{2})/", pdf_url)
                        if m_ym:
                            dt = f"01-{datetime.date(int(m_ym.group(1)), int(m_ym.group(2)), 1).strftime('%b-%Y')}"
                    extracted.append(
                        AddendumDocument(
                            amc_id=self.amc_id,
                            amc_name=self.amc_name,
                            doc_title=name or "Notice cum Addendum",
                            doc_date=dt,
                            pdf_url=pdf_url,
                            source_page_url=self.target_url,
                            discovery_method="api",
                        )
                    )
                    seen.add(pdf_url)
            except Exception:
                continue

        if extracted:
            return extracted
        return super()._extract_impl(from_date=from_date)


class EdelweissPage(_SSRHttpBasePage):
    """Edelweiss Mutual Fund — SSR HTML document table (140+ PDF links)."""


class HDFCPage(_SSRHttpBasePage):
    """HDFC Mutual Fund — SSR HTML statutory disclosures table."""

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        try:
            resp = requests.get(
                self.target_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                verify=False,
                timeout=20,
            )
            self.last_http_status = resp.status_code
            if resp.status_code == 200 and resp.text:
                doc = lxml_html.fromstring(resp.text)
                raw_links = []
                for a in doc.xpath("//a[@href]"):
                    href = (a.get("href") or "").strip()
                    if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                        continue
                    text = " ".join(a.xpath(".//text()")).strip()
                    parent_el = a.getparent()
                    parent_text = ""
                    if parent_el is not None and len(parent_el.xpath('.//a[contains(translate(@href,"PDF","pdf"),".pdf")]')) <= 2:
                        parent_text = " ".join(parent_el.xpath(".//text()")).strip()[:300]
                    anc = a.xpath("ancestor::tr | ancestor::li | ancestor::article")
                    row_text = ""
                    if anc:
                        closest = anc[-1]
                        if len(closest.xpath('.//a[contains(translate(@href,"PDF","pdf"),".pdf")]')) <= 2:
                            row_text = " ".join(closest.xpath(".//text()")).strip()[:400]
                    raw_links.append({
                        "href": href,
                        "text": text,
                        "title": (a.get("title") or "").strip(),
                        "aria": (a.get("aria-label") or "").strip(),
                        "dl": (a.get("download") or "").strip(),
                        "rowText": row_text,
                        "parentText": parent_text,
                    })
                docs = self.filter_link_records(raw_links, base_url=resp.url or self.target_url)
                for d in docs:
                    d.discovery_method = "http_ssr"
                if docs:
                    return docs
        except Exception:
            pass
        return super()._extract_impl(from_date=from_date)


class LakshyaMutualFundPage(BaseAMCPage):
    """Lakshya Mutual Fund — Official JSON API (/api/ext/disclosures/addendums-and-notices/list)."""

    LIST_API = "https://lakshyafunds.com/api/ext/disclosures/addendums-and-notices/list"
    DOWNLOAD_API = "https://lakshyafunds.com/api/ext/disclosures/addendums-and-notices/download"

    def _extract_impl(self, from_date: Optional[datetime.date] = None) -> List[AddendumDocument]:
        if not self.filter_rule.is_section_enabled("Addendums"):
            return []
        try:
            resp = requests.get(
                self.LIST_API,
                headers={"User-Agent": DEFAULT_USER_AGENT, "Referer": self.target_url},
                verify=False,
                timeout=20,
            )
            self.last_http_status = resp.status_code
            if resp.status_code == 200:
                payload = resp.json()
                items = payload.get("data") or []
                if isinstance(items, list) and items:
                    # API returns oldest-first; sort newest-first by uploaded_at ISO timestamp
                    items_sorted = sorted(
                        items,
                        key=lambda x: str(x.get("uploaded_at") or ""),
                        reverse=True,
                    )
                    extracted: List[AddendumDocument] = []
                    seen: Set[str] = set()
                    for item in items_sorted:
                        doc_id = (item.get("document_id") or "").strip()
                        if not doc_id:
                            continue
                        pdf_url = f"{self.DOWNLOAD_API}?document_id={urllib.parse.quote(doc_id)}"
                        if pdf_url in seen:
                            continue
                        orig_name = (item.get("original_file_name") or "").strip()
                        remarks = re.sub(r"\s+", " ", (item.get("remarks") or "").strip())
                        title = f"{orig_name} - {remarks}" if (orig_name and remarks) else (remarks or orig_name or "Addendum")
                        uploaded_at = str(item.get("uploaded_at") or "").strip()
                        doc_date = ""
                        if len(uploaded_at) >= 10:
                            try:
                                dt = datetime.date.fromisoformat(uploaded_at[:10])
                                doc_date = dt.strftime("%d-%b-%Y")
                            except Exception:
                                doc_date = extract_date_string(uploaded_at)
                        extracted.append(
                            AddendumDocument(
                                amc_id=self.amc_id,
                                amc_name=self.amc_name,
                                doc_title=title,
                                pdf_url=pdf_url,
                                doc_date=doc_date,
                                source_section="Addendums",
                                source_page_url=self.target_url,
                                discovery_method="api",
                                suggested_filename=orig_name,
                            )
                        )
                        seen.add(pdf_url)
                    if extracted:
                        return extracted
        except Exception:
            pass
        return super()._extract_impl(from_date=from_date)
