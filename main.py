import os
import sys
import json
import argparse
import datetime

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
from engine.stopping_policy import (
    StoppingPolicy,
    VALID_STOP_MODES,
    ACTION_SKIP_OLDER,
    ACTION_SKIP_UNDATED,
    detect_order_direction,
    sort_documents_newest_first,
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
):
    today = datetime.date.today()
    today_str = today.strftime("%Y-%m-%d")
    day_folder = get_day_folder_name(today)

    policy = StoppingPolicy.build(
        stop_mode=stop_mode,
        from_date_str=from_date_str,
        days=days,
        max_per_amc=max_per_amc,
        strict_date=strict_date,
        stop_after_existing=stop_after_existing,
        today=today,
    )

    print("=" * 75)
    print("   Automated Indian AMC Addendum Downloader (Playwright + POM)")
    print("=" * 75)
    print(f"[*] Execution Date    : {today.strftime('%d-%B-%Y')}")
    print(f"[*] Target Day Folder : downloads/{day_folder}/")
    print(f"[*] Master Tracker    : data/addendum_master_tracker.xlsx")
    print(f"[*] Browser Mode      : {'HEADLESS' if headless else 'HEADED (Visible)'}")
    print(f"[*] Run Mode          : {'DRY RUN (Preview Only)' if dry_run else 'LIVE DOWNLOAD'}")
    for line in policy.describe():
        print(f"[*] {line}")

    catalog = load_catalog()
    if amc_filter:
        catalog = [
            a for a in catalog
            if amc_filter.lower() in a["id"].lower() or amc_filter.lower() in a["name"].lower()
        ]
        if not catalog:
            print(f"[!] No AMC found matching filter: '{amc_filter}'")
            return

    if limit:
        catalog = catalog[:limit]

    print(f"[*] Loaded {len(catalog)} AMC(s) to process.\n")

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
    blocked_amcs = []
    review_amcs = []

    try:
        for idx, amc in enumerate(catalog, start=1):
            amc_id = amc["id"]
            amc_name = amc["name"]

            print(f"[{idx:02d}/{len(catalog)}] {amc_name} ...", end=" ", flush=True)

            result = extractor.extract_result(amc, from_date=policy.cutoff_date)

            if result.status == "BLOCKED_WAF_OR_CAPTCHA":
                print(f"[BLOCKED: {result.message}]")
                stats["amcs_blocked"] += 1
                blocked_amcs.append((amc_name, result.message))
                continue

            if result.status == "ERROR":
                print(f"[ERROR: {result.error}]")
                stats["amcs_error"] += 1
                continue

            if not result.documents:
                print(f"[0 addendums found - {result.message or result.status}]")
                stats["amcs_zero"] += 1
                review_amcs.append((amc_name, result.message))
                continue

            # Always process from LATEST -> OLDEST (auto-flips oldest-first websites!)
            raw_order = detect_order_direction(result.documents)
            ordered_docs = sort_documents_newest_first(result.documents)

            stats["amcs_ok"] += 1
            new_for_amc = 0
            skipped_for_amc = 0
            older_for_amc = 0
            undated_for_amc = 0
            consecutive_existing = 0
            stop_reason = ""

            tracker.begin_batch()
            try:
                for doc in ordered_docs:
                    # 1. Hard per-AMC cap (after newest-first sort)
                    if policy.should_stop_for_cap(new_for_amc):
                        stop_reason = f"cap={policy.max_per_amc} reached"
                        stats["stopped_by_cap"] += 1
                        break

                    pdf_url = doc.pdf_url
                    title = doc.doc_title
                    date = doc.doc_date

                    # 2. Date-window / strict-date stopping check
                    date_action = policy.check_date(date)
                    if date_action == ACTION_SKIP_OLDER:
                        stats["filtered_by_date"] += 1
                        older_for_amc += 1
                        continue
                    if date_action == ACTION_SKIP_UNDATED:
                        stats["filtered_undated"] += 1
                        undated_for_amc += 1
                        continue

                    # 3. Original filename extraction & deduplication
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
                        new_for_amc += 1
                        stats["new_downloads"] += 1
                        continue

                    # 4. Download PDF preserving exact original server filename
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
                        print(f"\n      + [SAVED] {res['file_name']} ({res['file_size_kb']} KB)")
                    else:
                        print(f"\n      x [FAILED] {title[:50]}: {res['error']}")
                        stats["download_errors"] += 1
            finally:
                tracker.flush()

            extras = []
            if raw_order in ("ascending", "ascending_groups"):
                extras.append(f"auto-reordered {raw_order} site")
            if older_for_amc:
                extras.append(f"{older_for_amc} older skipped")
            if undated_for_amc:
                extras.append(f"{undated_for_amc} undated skipped")
            if stop_reason:
                extras.append(stop_reason)
            extra_txt = f", {', '.join(extras)}" if extras else ""

            if new_for_amc > 0:
                print(f"Done [{result.method}] -> {new_for_amc} new, {skipped_for_amc} already up to date{extra_txt}.")
            else:
                print(f"Up to date [{result.method}] -> {skipped_for_amc} existing verified{extra_txt}.")

    finally:
        extractor.close()

    # Generate Daily Excel Summary Report
    print("\n" + "=" * 75)
    print("Generating Daily Excel Summary Report...")
    all_today_records = tracker.get_downloads_for_date(today_str)
    if all_today_records:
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
        excel_path = reporter.generate_report(day_folder, report_records)
        print(f"[OK] Daily Excel Report Created: {excel_path}")
    else:
        print("[*] No new downloads today; all addendums are up to date.")

    # Record run in Master Excel Tracker
    tracker.record_run(
        run_date=today_str,
        total_amcs=stats["total_amcs"],
        new_downloads=stats["new_downloads"],
        skipped=stats["already_downloaded"],
        errors=stats["amcs_error"] + stats["download_errors"],
        summary_json=json.dumps(stats),
    )

    print("-" * 75)
    print("EXECUTION SUMMARY:")
    print(f"  • AMCs Processed       : {stats['total_amcs']}")
    print(f"  • AMCs Extracted (OK)  : {stats['amcs_ok']}")
    print(f"  • AMCs Blocked (WAF)   : {stats['amcs_blocked']}")
    print(f"  • AMCs Zero Found      : {stats['amcs_zero']}")
    print(f"  • AMCs Error           : {stats['amcs_error']}")
    print(f"  • Stopping Mode        : {policy.mode}")
    print(f"  • New Addendums Saved  : {stats['new_downloads']}")
    print(f"  • Already Up To Date   : {stats['already_downloaded']}")
    if stats["filtered_by_date"] > 0:
        print(f"  • Filtered by Cutoff   : {stats['filtered_by_date']} (older than cutoff)")
    if stats["filtered_undated"] > 0:
        print(f"  • Filtered (Undated)   : {stats['filtered_undated']} (strict-date mode)")
    if stats["stopped_by_cap"] > 0:
        print(f"  • AMCs Capped Early    : {stats['stopped_by_cap']} (max-per-amc={policy.max_per_amc})")
    if stats["download_errors"] > 0:
        print(f"  • Download Failures    : {stats['download_errors']}")
    if blocked_amcs:
        print("\n  Blocked by WAF/CAPTCHA (requires manual browser access):")
        for nm, reason in blocked_amcs:
            print(f"    - {nm}: {reason}")
    if review_amcs:
        print("\n  Returned 0 addendums:")
        for nm, msg in review_amcs:
            print(f"    - {nm}: {msg}")
    print(f"\n  • Master Excel Tracker : data/addendum_master_tracker.xlsx")
    print(f"  • Day Folder Location  : downloads/{day_folder}/")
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
        )
