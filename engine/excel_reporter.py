import os
from typing import List, Dict, Any, Optional
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from .date_utils import get_app_root


class ExcelReporter:
    """
    Generates the daily formatted Excel Summary Report inside:
      downloads/{day_folder_name}/Addendum_Summary_{day_folder_name}.xlsx

    Worksheets:
      1. Addendums        : Every addendum/notice downloaded today (with clickable source URL)
      2. AMC Audit & Tabs : Per-AMC status, exact tab/section scraped, category counts, screenshot link
      3. Errors & Issues  : Every error, failed PDF download, WAF/CAPTCHA block, or 0-result AMC
    """

    def __init__(self, base_download_dir: str = None):
        if base_download_dir is None:
            base_dir = get_app_root()
            base_download_dir = os.path.join(base_dir, "downloads")
        self.base_download_dir = base_download_dir

    def _styles(self):
        return (
            PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid"),
            Font(name="Calibri", size=11, bold=True, color="FFFFFF"),
            Alignment(horizontal="center", vertical="center", wrap_text=True),
            Border(
                left=Side(style="thin", color="D9D9D9"),
                right=Side(style="thin", color="D9D9D9"),
                top=Side(style="thin", color="D9D9D9"),
                bottom=Side(style="thin", color="D9D9D9"),
            ),
            PatternFill(start_color="F2F5F9", end_color="F2F5F9", fill_type="solid"),
            Font(name="Calibri", size=10, color="0563C1", underline="single"),
            Font(name="Calibri", size=10),
        )

    def _style_header(self, ws, headers: List[str], header_fill, header_font, header_align):
        ws.append(headers)
        ws.row_dimensions[1].height = 28
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = header_align

    def _autofit(self, ws, cap_cols=None):
        cap_cols = cap_cols or {}
        for col in ws.columns:
            max_len = 0
            col_idx = col[0].column
            col_letter = get_column_letter(col_idx)
            cap = cap_cols.get(col_idx, 60)
            for cell in col:
                val = str(cell.value or "")
                max_len = max(max_len, min(len(val), cap))
            ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

    def generate_report(
        self,
        day_folder_name: str,
        records: List[Dict[str, Any]],
        audit_rows: Optional[List[Dict[str, Any]]] = None,
        issues: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        target_dir = os.path.join(self.base_download_dir, day_folder_name)
        os.makedirs(target_dir, exist_ok=True)
        safe_name = day_folder_name.replace(" ", "_")
        excel_path = os.path.join(target_dir, f"Addendum_Summary_{safe_name}.xlsx")

        header_fill, header_font, header_align, thin_border, alt_fill, link_font, default_font = self._styles()
        wb = Workbook()

        # ------------------------------------------------------------------
        # Sheet 1: Addendums
        # ------------------------------------------------------------------
        ws = wb.active
        ws.title = "Addendums"
        headers = [
            "Sl No.",
            "AMC Name",
            "Document Title",
            "Publication Date",
            "Original Download Link",
            "Downloaded File Name",
            "File Size (KB)",
            "Download Timestamp",
            "Status",
        ]
        self._style_header(ws, headers, header_fill, header_font, header_align)

        for i, row in enumerate(records, start=1):
            row_idx = i + 1
            ws.row_dimensions[row_idx].height = 20
            url = row.get("pdf_url", "")
            size_kb = row.get("file_size_kb", 0.0)
            ws.append([
                i,
                row.get("amc_name", ""),
                row.get("doc_title", "N/A"),
                row.get("doc_date", ""),
                url,
                row.get("local_filename", ""),
                size_kb if size_kb else "-",
                row.get("download_date", ""),
                row.get("status", "Downloaded"),
            ])
            is_alt = (i % 2 == 0)
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.border = thin_border
                cell.font = default_font
                if is_alt:
                    cell.fill = alt_fill
                if col_idx == 5 and url and str(url).startswith("http"):
                    cell.font = link_font
                    cell.hyperlink = url
                cell.alignment = Alignment(
                    horizontal="center" if col_idx in (1, 4, 7, 8, 9) else "left",
                    vertical="center",
                )
        self._autofit(ws, cap_cols={5: 42})

        # ------------------------------------------------------------------
        # Sheet 2: AMC Audit & Tabs (with clickable Screenshots!)
        # ------------------------------------------------------------------
        if audit_rows:
            ws2 = wb.create_sheet(title="AMC Audit & Tabs")
            headers2 = [
                "Sl No.",
                "AMC Name",
                "Status",
                "Method",
                "Page URL",
                "Tab / Section Scraped",
                "Raw Order",
                "Total Found",
                "Add",
                "NCA",
                "Notice",
                "Corr",
                "Other",
                "New Saved",
                "Up To Date",
                "Screenshot",
                "Notes",
            ]
            self._style_header(ws2, headers2, header_fill, header_font, header_align)
            for i, ar in enumerate(audit_rows, start=1):
                row_idx = i + 1
                ws2.row_dimensions[row_idx].height = 20
                shot_path = ar.get("screenshot_path") or ""
                shot_label = os.path.basename(shot_path) if shot_path else ""
                url = ar.get("url") or ""
                ws2.append([
                    i,
                    ar.get("name", ""),
                    ar.get("status", ""),
                    ar.get("method", ""),
                    url,
                    ar.get("active_tab_or_section", ""),
                    ar.get("raw_order", ""),
                    ar.get("total_found", 0),
                    ar.get("add_count", 0),
                    ar.get("nca_count", 0),
                    ar.get("notice_count", 0),
                    ar.get("corr_count", 0),
                    ar.get("other_count", 0),
                    ar.get("new_saved", 0),
                    ar.get("up_to_date", 0),
                    shot_label,
                    ar.get("notes", ""),
                ])
                is_alt = (i % 2 == 0)
                for col_idx in range(1, len(headers2) + 1):
                    cell = ws2.cell(row=row_idx, column=col_idx)
                    cell.border = thin_border
                    cell.font = default_font
                    if is_alt:
                        cell.fill = alt_fill
                    if col_idx == 5 and url.startswith("http"):
                        cell.font = link_font
                        cell.hyperlink = url
                    if col_idx == 16 and shot_path and os.path.exists(shot_path):
                        rel = os.path.relpath(shot_path, target_dir).replace("\\", "/")
                        cell.font = link_font
                        cell.hyperlink = rel
                    cell.alignment = Alignment(
                        horizontal="center" if col_idx in (1, 3, 7, 8, 9, 10, 11, 12, 13, 14, 15) else "left",
                        vertical="center",
                    )
            self._autofit(ws2, cap_cols={5: 38, 17: 45})

        # ------------------------------------------------------------------
        # Sheet 3: Errors & Issues
        # ------------------------------------------------------------------
        ws3 = wb.create_sheet(title="Errors & Issues")
        headers3 = [
            "Sl No.",
            "Timestamp",
            "AMC Name",
            "Issue Type",
            "Stage",
            "Document Title",
            "URL",
            "Exact Error / Reason",
        ]
        err_fill = PatternFill(start_color="9C0006", end_color="9C0006", fill_type="solid")
        self._style_header(ws3, headers3, err_fill, header_font, header_align)
        issues_list = issues or []
        if issues_list:
            for i, iss in enumerate(issues_list, start=1):
                row_idx = i + 1
                ws3.row_dimensions[row_idx].height = 20
                u = iss.get("url") or ""
                ws3.append([
                    i,
                    iss.get("timestamp", ""),
                    iss.get("amc_name", ""),
                    iss.get("issue_type", ""),
                    iss.get("stage", ""),
                    iss.get("doc_title", ""),
                    u,
                    iss.get("message", ""),
                ])
                is_alt = (i % 2 == 0)
                for col_idx in range(1, len(headers3) + 1):
                    cell = ws3.cell(row=row_idx, column=col_idx)
                    cell.border = thin_border
                    cell.font = default_font
                    if is_alt:
                        cell.fill = alt_fill
                    if col_idx == 7 and u.startswith("http"):
                        cell.font = link_font
                        cell.hyperlink = u
        else:
            ws3.append([1, "", "ALL AMCs", "NONE", "-", "-", "-", "No errors or issues recorded in this run."])
        self._autofit(ws3, cap_cols={7: 42, 8: 65})

        wb.save(excel_path)
        return excel_path
