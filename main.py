import os
import sys
import json
import argparse
import datetime
from collections import Counter

# Ensure Windows terminal can print safely
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

from engine.date_utils import get_day_folder_name, get_app_root
from engine.excel_tracker import ExcelTracker
from engine.downloader import PDFDownloader
from engine.excel_reporter import ExcelReporter
from engine.extractor import AMCExtractor
from engine.filter_config import classify_document_category
from engine.run_logger import RunLogger
from engine.stopping_policy import (
    StoppingPolicy,
    VALID_STOP_MODES,
    ACTION_SKIP_OLDER,
    ACTION_SKIP_UNDATED,
    order_documents_balanced_by_section,
)


def load_catalog(catalog_path: str = None) -> list:
    if catalog_path and os.path.exists(catalog_path):
        with open(catalog_path, "r", encoding="utf-8") as f:
            return json.load(f)

    app_root = get_app_root()
    p1 = os.path.join(app_root, "config", "amc_catalog.json")
    if os.path.exists(p1):
        with open(p1, "r", encoding="utf-8") as f:
            return json.load(f)

    p2 = os.path.join(app_root, "_internal", "config", "amc_catalog.json")
    if os.path.exists(p2):
        with open(p2, "r", encoding="utf-8") as f:
            return json.load(f)

    if hasattr(sys, '_MEIPASS'):
        p3 = os.path.join(sys._MEIPASS, "config", "amc_catalog.json")
        if os.path.exists(p3):
            with open(p3, "r", encoding="utf-8") as f:
                return json.load(f)

    raise FileNotFoundError("Could not locate config/amc_catalog.json in any expected location.")


def import_folder_into_tracker(folder_path: str):
    """Recursively scans an existing folder of PDFs and registers them into Excel Master Tracker."""
    if not os.path.exists(folder_path):
        print(f"[!] Folder not found: {folder_path}")
        return

    print("=" * 75)
    print("   Importing Existing PDFs into Excel Master Tracker")
    print(f"   Target Directory: {folder_path}")
    print("=" * 75)

    tracker = ExcelTracker()
    tracker.begin_batch()
    count = 0
    skipped = 0

    for root, _, files in os.walk(folder_path):
        for f in files:
            if f.lower().endswith(".pdf"):
                full_p = os.path.join(root, f)
                parent_dir = os.path.basename(root)
                amc_name = parent_dir if parent_dir not in ["downloads", ".", ""] else "Existing Addendum"
                success = tracker.import_local_file(
                    file_path=full_p,
                    amc_name=amc_name,
                    doc_title=os.path.splitext(f)[0],
                )
                if success:
                    count += 1
                    print(f"  + [REGISTERED] {f} ({amc_name})")
                else:
                    skipped += 1

    tracker.flush()
    print("-" * 75)
    print(f"[OK] Import Complete: {count} new files registered into Excel Master Tracker.")
    print(f"     ({skipped} files were already indexed or invalid)")
    print(f"Master Tracker Location: {tracker.tracker_path}")
    print("=" * 75)


def run_daily_download(
    amc_filter: str = None,
    limit: int = None,
    stop_mode: str = "count",
    from_date_str: str = None,
    days: int = None,
    max_per_amc: int = None,
    strict_date: bool = False,
    stop_after_existing: int = 0,
    dry_run: bool = False,
    force: bool = False,
    headless: bool = True,
    screenshots: bool = True,
):
    today = datetime.date.today()
    today_str = today.strftime("%Y-%m-%d")
    day_folder = get_day_folder_name(today)
    day_folder_abs = os.path.join(get_app_root(), "downloads", day_folder)
    screenshot_dir = os.path.join(day_folder_abs, "screenshots") if screenshots else None

    policy = StoppingPolicy.build(
        stop_mode=stop_mode,
        from_date_str=from_date_str,
        days=days,
        max_per_amc=max_per_amc,
        strict_date=strict_date,
        stop_after_existing=stop_after_existing,
        today=today,
    )

    logger = RunLogger()

    print("=" * 75)
    print("   Automated Indian AMC Addendum Downloader (Playwright + POM)")
    print("=" * 75)
    print(f"[*] Execution Date    : {today.strftime('%d-%B-%Y')}")
    print(f"[*] Target Day Folder : downloads/{day_folder}/")
    if screenshots:
        print(f"[*] Screenshots Folder: downloads/{day_folder}/screenshots/")
    print(f"[*] Master Tracker    : data/addendum_master_tracker.xlsx")
    print(f"[*] Run Log File      : {os.path.relpath(logger.log_path, get_app_root())}")
    print(f"[*] Browser Mode      : {'HEADLESS' if headless else 'HEADED (Visible)'}")
    print(f"[*] Run Mode          : {'DRY RUN (Preview Only)' if dry_run else 'LIVE DOWNLOAD'}")
    for line in policy.describe():
        print(f"[*] {line}")
        logger.info(line)

    catalog = load_catalog()
    if amc_filter:
        catalog = [
            a for a in catalog
            if amc_filter.lower() in a["id"].lower() or amc_filter.lower() in a["name"].lower()
        ]
        if not catalog:
            print(f"[!] No AMC found matching filter: '{amc_filter}'")
            logger.warn(f"No AMC found matching filter: '{amc_filter}'")
            logger.close()
            return

    if limit:
        catalog = catalog[:limit]

    print(f"[*] Loaded {len(catalog)} AMC(s) to process.\n")
    logger.info(f"Loaded {len(catalog)} AMC(s) to process.")

    tracker = ExcelTracker()
    downloader = PDFDownloader()
    reporter = ExcelReporter()
    extractor = AMCExtractor(headless=headless)

    stats = {
        "total_amcs": len(catalog),
        "amcs_ok": 0,
        "amcs_blocked": 0,
        "amcs_zero": 0,
        "amcs_error": 0,
        "new_downloads": 0,
        "already_downloaded": 0,
        "filtered_by_date": 0,
        "filtered_undated": 0,
        "stopped_by_cap": 0,
        "download_errors": 0,
        "stop_policy": policy.mode,
    }
    audit_rows = []

    try:
        for idx, amc in enumerate(catalog, start=1):
            amc_id = amc["id"]
            amc_name = amc["name"]

            print(f"[{idx:02d}/{len(catalog)}] {amc_name} ...", end=" ", flush=True)
            logger.info(f"--- [{idx:02d}/{len(catalog)}] {amc_name} ({amc['url']}) ---")

            result = extractor.extract_result(
                amc,
                from_date=policy.cutoff_date,
                screenshot_dir=screenshot_dir,
            )

            if result.status == "BLOCKED_WAF_OR_CAPTCHA":
                print(f"[BLOCKED: {result.message}]")
                stats["amcs_blocked"] += 1
                logger.record_issue(
                    amc_id=amc_id,
                    amc_name=amc_name,
                    issue_type="BLOCKED_WAF_OR_CAPTCHA",
                    stage="extract",
                    message=result.message,
                    url=result.url,
                )
                audit_rows.append({
                    "name": amc_name,
                    "status": result.status,
                    "method": result.method,
                    "url": result.url,
                    "active_tab_or_section": result.active_tab_or_section,
                    "raw_order": "",
                    "total_found": 0,
                    "new_saved": 0,
                    "up_to_date": 0,
                    "screenshot_path": result.screenshot_path,
                    "notes": result.message,
                })
                continue

            if result.status == "ERROR":
                print(f"[ERROR: {result.error}]")
                stats["amcs_error"] += 1
                logger.record_issue(
                    amc_id=amc_id,
                    amc_name=amc_name,
                    issue_type="EXTRACT_ERROR",
                    stage="extract",
                    message=result.error or result.message,
                    url=result.url,
                )
                audit_rows.append({
                    "name": amc_name,
                    "status": result.status,
                    "method": result.method,
                    "url": result.url,
                    "active_tab_or_section": result.active_tab_or_section,
                    "raw_order": "",
                    "total_found": 0,
                    "new_saved": 0,
                    "up_to_date": 0,
                    "screenshot_path": result.screenshot_path,
                    "notes": result.error or result.message,
                })
                continue

            if not result.documents:
                msg = result.message or result.status
                print(f"[0 addendums found - {msg}]")
                stats["amcs_zero"] += 1
                logger.record_issue(
                    amc_id=amc_id,
                    amc_name=amc_name,
                    issue_type="ZERO_FOUND",
                    stage="extract",
                    message=msg,
                    url=result.url,
                )
                audit_rows.append({
                    "name": amc_name,
                    "status": result.status,
                    "method": result.method,
                    "url": result.url,
                    "active_tab_or_section": result.active_tab_or_section,
                    "raw_order": "",
                    "total_found": 0,
                    "new_saved": 0,
                    "up_to_date": 0,
                    "screenshot_path": result.screenshot_path,
                    "notes": msg,
                })
                continue

            # Always process Latest -> Oldest, balanced round-robin across multiple tabs/sections
            # so a cap (e.g. 30) splits fairly (15 Addendums + 15 Notices) instead of starving any tab!
            ordered_docs, raw_order = order_documents_balanced_by_section(result.documents)

            cats = Counter(
                d.doc_category or classify_document_category(d.doc_title, d.pdf_url)
                for d in ordered_docs
            )

            stats["amcs_ok"] += 1
            new_for_amc = 0
            skipped_for_amc = 0
            older_for_amc = 0
            undated_for_amc = 0
            failed_for_amc = 0
            consecutive_existing = 0
            consecutive_failures = 0
            stop_reason = ""

            tracker.begin_batch()
            try:
                for doc in ordered_docs:
                    if policy.should_stop_for_cap(new_for_amc):
                        stop_reason = f"cap={policy.max_per_amc} reached"
                        stats["stopped_by_cap"] += 1
                        break

                    pdf_url = doc.pdf_url
                    title = doc.doc_title
                    date = doc.doc_date

                    date_action = policy.check_date(date)
                    if date_action == ACTION_SKIP_OLDER:
                        stats["filtered_by_date"] += 1
                        older_for_amc += 1
                        continue
                    if date_action == ACTION_SKIP_UNDATED:
                        stats["filtered_undated"] += 1
                        undated_for_amc += 1
                        continue

                    expected_orig_name = doc.suggested_filename or downloader.extract_original_filename(
                        pdf_url, fallback_title=title
                    )
                    if tracker.is_downloaded(pdf_url, filename=expected_orig_name, amc_name=amc_name) and not force:
                        skipped_for_amc += 1
                        stats["already_downloaded"] += 1
                        consecutive_existing += 1
                        if policy.should_stop_for_existing_streak(consecutive_existing):
                            stop_reason = f"stopped after {consecutive_existing} existing"
                            break
                        continue

                    consecutive_existing = 0

                    if dry_run:
                        print(f"\n      + [NEW] {expected_orig_name} ({date or 'undated'})")
                        logger.info(f"DRY-RUN NEW: {amc_name} | {expected_orig_name} ({date or 'undated'})")
                        new_for_amc += 1
                        stats["new_downloads"] += 1
                        continue

                    res = downloader.download_file(
                        pdf_url=pdf_url,
                        amc_name=amc_name,
                        doc_title=doc.suggested_filename or title,
                        day_folder_name=day_folder,
                        referer=doc.source_page_url or result.url,
                        extra_headers=doc.extra_headers or None,
                        playwright_context=extractor.context,
                    )

                    if res["success"]:
                        tracker.record_download(
                            amc_id=amc_id,
                            amc_name=amc_name,
                            doc_title=title,
                            doc_date=date,
                            pdf_url=pdf_url,
                            file_hash=res["file_hash"],
                            local_filename=res["file_name"],
                            local_path=res["file_path"],
                            file_size_kb=res["file_size_kb"],
                            download_date=today_str,
                            status=f"Downloaded ({res.get('method', 'http')})",
                        )
                        new_for_amc += 1
                        stats["new_downloads"] += 1
                        consecutive_failures = 0
                        logger.info(f"SAVED: {amc_name} | {res['file_name']} ({res['file_size_kb']} KB)")
                        print(f"\n      + [SAVED] {res['file_name']} ({res['file_size_kb']} KB)")
                    else:
                        failed_for_amc += 1
                        consecutive_failures += 1
                        stats["download_errors"] += 1
                        logger.record_issue(
                            amc_id=amc_id,
                            amc_name=amc_name,
                            issue_type="DOWNLOAD_FAILED",
                            stage="download",
                            message=res["error"],
                            url=pdf_url,
                            doc_title=title,
                        )
                        print(f"\n      x [FAILED] {title[:50]}: {res['error']}")
                        if consecutive_failures >= 3:
                            stop_reason = f"circuit-breaker after {consecutive_failures} consecutive failures"
                            logger.warn(f"{amc_name}: {stop_reason}")
                            break
            finally:
                tracker.flush()

            extras = []
            if raw_order in ("ascending", "ascending_groups"):
                extras.append(f"auto-reordered {raw_order} site")
            elif raw_order.startswith("balanced("):
                extras.append(raw_order)
            if older_for_amc:
                extras.append(f"{older_for_amc} older skipped")
            if undated_for_amc:
                extras.append(f"{undated_for_amc} undated skipped")
            if failed_for_amc:
                extras.append(f"{failed_for_amc} failed")
            if stop_reason:
                extras.append(stop_reason)
            extra_txt = f", {', '.join(extras)}" if extras else ""

            audit_rows.append({
                "name": amc_name,
                "status": result.status,
                "method": result.method,
                "url": result.url,
                "active_tab_or_section": result.active_tab_or_section,
                "raw_order": raw_order,
                "total_found": result.count,
                "add_count": cats.get("Addendum", 0),
                "nca_count": cats.get("Notice-cum-Addendum", 0),
                "notice_count": cats.get("Notice", 0),
                "corr_count": cats.get("Corrigendum", 0),
                "other_count": cats.get("Other", 0),
                "new_saved": new_for_amc,
                "up_to_date": skipped_for_amc,
                "screenshot_path": result.screenshot_path,
                "notes": "; ".join(extras) if extras else "OK",
            })

            if new_for_amc > 0:
                print(f"Done [{result.method}] -> {new_for_amc} new, {skipped_for_amc} already up to date{extra_txt}.")
            else:
                print(f"Up to date [{result.method}] -> {skipped_for_amc} existing verified{extra_txt}.")

    finally:
        extractor.close()

    # Always generate the Daily Excel Report (even if 0 new downloads, so Audit & Errors sheets are always available!)
    print("\n" + "=" * 75)
    print("Generating Daily Excel Summary Report (Addendums + Audit/Tabs + Errors)...")
    all_today_records = tracker.get_downloads_for_date(today_str)
    report_records = [
        {
            "amc_name": r["amc_name"],
            "doc_title": r["doc_title"],
            "doc_date": r["doc_date"],
            "pdf_url": r["pdf_url"],
            "local_filename": r["local_filename"],
            "file_size_kb": r["file_size_kb"],
            "download_date": r["created_at"],
            "status": r.get("status", "Downloaded"),
        }
        for r in all_today_records
    ]
    excel_path = reporter.generate_report(
        day_folder,
        report_records,
        audit_rows=audit_rows,
        issues=logger.issues,
    )
    print(f"[OK] Daily Excel Report Created: {excel_path}")

    # Record run in Master Excel Tracker
    tracker.record_run(
        run_date=today_str,
        total_amcs=stats["total_amcs"],
        new_downloads=stats["new_downloads"],
        skipped=stats["already_downloaded"],
        errors=stats["amcs_error"] + stats["download_errors"],
        summary_json=json.dumps(stats),
    )

    logger.close()

    print("-" * 75)
    print("EXECUTION SUMMARY:")
    print(f"  • AMCs Processed       : {stats['total_amcs']}")
    print(f"  • AMCs Extracted (OK)  : {stats['amcs_ok']}")
    print(f"  • AMCs Blocked (WAF)   : {stats['amcs_blocked']}")
    print(f"  • AMCs Zero Found      : {stats['amcs_zero']}")
    print(f"  • AMCs Error           : {stats['amcs_error']}")
    print(f"  • Stopping Mode        : {policy.mode} (max/AMC={policy.max_per_amc})")
    print(f"  • New Addendums Saved  : {stats['new_downloads']}")
    print(f"  • Already Up To Date   : {stats['already_downloaded']}")
    if stats["filtered_by_date"] > 0:
        print(f"  • Filtered by Cutoff   : {stats['filtered_by_date']} (older than cutoff)")
    if stats["filtered_undated"] > 0:
        print(f"  • Filtered (Undated)   : {stats['filtered_undated']} (strict-date mode)")
    if stats["download_errors"] > 0:
        print(f"  • Download Failures    : {stats['download_errors']}")

    if logger.issues:
        print(f"\n  DETAILED ISSUES & ERRORS ({len(logger.issues)} total — also saved in Excel 'Errors & Issues' sheet):")
        for idx_i, iss in enumerate(logger.issues[:25], start=1):
            t_snip = f" [{iss['doc_title'][:35]}]" if iss.get("doc_title") else ""
            print(f"    {idx_i:2d}. {iss['amc_name']} | {iss['issue_type']} ({iss['stage']}){t_snip}: {iss['message'][:95]}")
        if len(logger.issues) > 25:
            print(f"    ... and {len(logger.issues) - 25} more (see full log/Excel).")

    print("\nWHERE TO VIEW RESULTS:")
    print(f"  • Downloaded PDFs      : {day_folder_abs}")
    if screenshots:
        print(f"  • Page/Tab Screenshots : {screenshot_dir}")
    print(f"  • Daily Excel Report   : {excel_path}")
    print(f"  • Master Excel Tracker : {tracker.tracker_path}")
    print(f"  • Detailed Run Log     : {logger.log_path}")
    print(f"  • Error Details (JSON) : {logger.errors_json_path}")
    print("=" * 75)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description="Automated Indian AMC Addendum Downloader (Playwright + POM)"
    )
    parser.add_argument("--amc", type=str, default=None, help="Filter by AMC ID or name")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of AMCs to check")
    parser.add_argument(
        "--stop-mode",
        type=str,
        default="count",
        choices=VALID_STOP_MODES,
        help="Stopping policy (default: count = 30 newest PDFs per AMC). Options: count, last_30_days, current_fy, from_date, all",
    )
    parser.add_argument("--days", type=int, default=None, help="Rolling N-day window (e.g. --days 7 or --days 90)")
    parser.add_argument("--from-date", type=str, default=None, help="Explicit cutoff date (YYYY-MM-DD or DD-MM-YYYY)")
    parser.add_argument("--max-per-amc", type=int, default=None, help="Max newest PDFs to download per AMC per run (default: 30 in count mode)")
    parser.add_argument(
        "--strict-date",
        action="store_true",
        help="Skip undated documents when a date cutoff is active",
    )
    parser.add_argument(
        "--stop-after-existing",
        type=int,
        default=0,
        help="Stop checking an AMC after K consecutive already-downloaded documents (0 = disabled)",
    )
    parser.add_argument(
        "--import-folder",
        type=str,
        default=None,
        help="Folder path of existing PDFs to register into Master Excel Tracker",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview new addendums without downloading")
    parser.add_argument("--force", action="store_true", help="Force re-download even if already in tracker")
    parser.add_argument("--headed", action="store_true", help="Run Playwright Chromium in visible (non-headless) mode")
    parser.add_argument("--no-screenshots", action="store_true", help="Skip capturing verification screenshots")
    args = parser.parse_args()

    if args.import_folder:
        import_folder_into_tracker(args.import_folder)
    else:
        run_daily_download(
            amc_filter=args.amc,
            limit=args.limit,
            stop_mode=args.stop_mode,
            from_date_str=args.from_date,
            days=args.days,
            max_per_amc=args.max_per_amc,
            strict_date=args.strict_date,
            stop_after_existing=args.stop_after_existing,
            dry_run=args.dry_run,
            force=args.force,
            headless=not args.headed,
            screenshots=not args.no_screenshots,
        )
