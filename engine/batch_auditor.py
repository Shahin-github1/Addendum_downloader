"""
Playwright POM Batch Auditor.
Audits any range of AMCs (default 1-50) using the Page Object Model framework
and outputs structured status classification (OK, LEGITIMATE_ZERO,
BLOCKED_WAF_OR_CAPTCHA, ZERO_NEEDS_REVIEW, ERROR).
"""

import json
import os
import sys
import time
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine.extractor import AMCExtractor


def run_audit(start_idx: int = 1, end_idx: int = 50, headless: bool = True, amc_filter: str = None, ids: str = None):
    with open("config/amc_catalog.json", "r", encoding="utf-8") as f:
        catalog = json.load(f)

    if ids:
        id_set = {x.strip().lower() for x in ids.split(",") if x.strip()}
        selected = [
            (idx, a) for idx, a in enumerate(catalog, start=1)
            if a["id"].lower() in id_set
        ]
    elif amc_filter:
        selected = [
            (idx, a) for idx, a in enumerate(catalog, start=1)
            if amc_filter.lower() in a["id"].lower() or amc_filter.lower() in a["name"].lower()
        ]
    else:
        selected = [
            (idx, a) for idx, a in enumerate(catalog, start=1)
            if start_idx <= idx <= end_idx
        ]

    results = []
    print("=" * 90)
    print(f" PLAYWRIGHT + POM AUDIT ({len(selected)} AMCs | headless={headless})")
    print("=" * 90)

    extractor = AMCExtractor(headless=headless, default_timeout_ms=25000)
    try:
        for idx, amc in selected:
            name = amc["name"]
            print(f"[{idx:02d}/50] {name[:32]:<32} ...", end=" ", flush=True)
            res = extractor.extract_result(amc)
            summary = res.to_summary_dict()
            summary["idx"] = idx
            results.append(summary)

            if res.status == "OK":
                print(
                    f"[OK: {res.count:4d}] ({res.elapsed_sec:4.1f}s) [{res.method}] "
                    f"-> '{res.documents[0].doc_title[:36]}'"
                )
            elif res.status == "BLOCKED_WAF_OR_CAPTCHA":
                print(f"[BLOCKED] ({res.elapsed_sec:4.1f}s) -> {res.message}")
            elif res.status == "LEGITIMATE_ZERO":
                print(f"[LEGIT_0] ({res.elapsed_sec:4.1f}s) -> {res.message}")
            elif res.status == "ZERO_NEEDS_REVIEW":
                print(f"[ZERO   ] ({res.elapsed_sec:4.1f}s) [HTTP {res.http_status}] -> {res.url}")
            else:
                print(f"[ERROR  ] ({res.elapsed_sec:4.1f}s) -> {res.error}")
    finally:
        extractor.close()

    os.makedirs("data", exist_ok=True)
    report_file = (
        f"data/pw_audit_{amc_filter}.json"
        if amc_filter
        else f"data/pw_audit_{start_idx}_{end_idx}.json"
    )
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    ok_c = sum(1 for r in results if r["status"] == "OK")
    blk_c = sum(1 for r in results if r["status"] == "BLOCKED_WAF_OR_CAPTCHA")
    leg_c = sum(1 for r in results if r["status"] == "LEGITIMATE_ZERO")
    zero_c = sum(1 for r in results if r["status"] == "ZERO_NEEDS_REVIEW")
    err_c = sum(1 for r in results if r["status"] == "ERROR")
    total_docs = sum(r["count"] for r in results)

    print("-" * 90)
    print(f"SUMMARY ({len(results)} AMCs) -> Report saved: {report_file}")
    print(f"  OK                    : {ok_c}")
    print(f"  BLOCKED_WAF_OR_CAPTCHA: {blk_c}")
    print(f"  LEGITIMATE_ZERO       : {leg_c}")
    print(f"  ZERO_NEEDS_REVIEW     : {zero_c}")
    print(f"  ERROR                 : {err_c}")
    print(f"  Total Docs Discovered : {total_docs}")
    print("=" * 90)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Playwright POM AMC Auditor")
    parser.add_argument("start", nargs="?", type=int, default=1)
    parser.add_argument("end", nargs="?", type=int, default=50)
    parser.add_argument("--amc", type=str, default=None)
    parser.add_argument("--ids", type=str, default=None, help="Comma-separated AMC IDs")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    run_audit(start_idx=args.start, end_idx=args.end, headless=not args.headed, amc_filter=args.amc, ids=args.ids)
