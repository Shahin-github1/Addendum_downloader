"""
Structured Run Logger & Error Collector.

Writes every run's detailed activity to:
  - logs/run_<YYYY-MM-DD_HH-MM-SS>.log   (human-readable full execution log)
  - logs/errors_<YYYY-MM-DD_HH-MM-SS>.json (structured error/issue details)

Ensures operators can always inspect the exact reason behind every failed
extraction, failed PDF download, WAF/CAPTCHA block, or 0-result AMC.
"""

import os
import json
import datetime
from typing import List, Dict, Any, Optional

from .date_utils import get_app_root


class RunLogger:
    """Thread-safe-enough single-process logger and issue recorder for each run."""

    def __init__(self, logs_dir: Optional[str] = None):
        if logs_dir is None:
            logs_dir = os.path.join(get_app_root(), "logs")
        self.logs_dir = logs_dir
        os.makedirs(self.logs_dir, exist_ok=True)

        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.log_path = os.path.join(self.logs_dir, f"run_{stamp}.log")
        self.errors_json_path = os.path.join(self.logs_dir, f"errors_{stamp}.json")
        self.issues: List[Dict[str, Any]] = []
        self._fh = open(self.log_path, "w", encoding="utf-8")
        self.info(f"Run started at {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    def _write(self, level: str, message: str) -> None:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] [{level}] {message}\n"
        try:
            self._fh.write(line)
            self._fh.flush()
        except Exception:
            pass

    def info(self, message: str) -> None:
        self._write("INFO", message)

    def warn(self, message: str) -> None:
        self._write("WARN", message)

    def error(self, message: str) -> None:
        self._write("ERROR", message)

    def record_issue(
        self,
        amc_id: str,
        amc_name: str,
        issue_type: str,
        stage: str,
        message: str,
        url: str = "",
        doc_title: str = "",
    ) -> None:
        """Records a structured error/warning/block for both log files and Excel Errors sheet."""
        entry = {
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "amc_id": amc_id,
            "amc_name": amc_name,
            "issue_type": issue_type,  # EXTRACT_ERROR, DOWNLOAD_FAILED, BLOCKED_WAF_OR_CAPTCHA, ZERO_FOUND
            "stage": stage,            # extract, download, screenshot
            "doc_title": (doc_title or "")[:180],
            "url": url or "",
            "message": str(message or "")[:500],
        }
        self.issues.append(entry)
        self._write(
            "ERROR" if issue_type in ("EXTRACT_ERROR", "DOWNLOAD_FAILED") else "WARN",
            f"{amc_name} | {issue_type} ({stage}) | {entry['doc_title']} | {entry['message']} | {entry['url']}",
        )

    def save_errors_json(self) -> str:
        with open(self.errors_json_path, "w", encoding="utf-8") as f:
            json.dump(self.issues, f, indent=2, ensure_ascii=False)
        return self.errors_json_path

    def close(self) -> None:
        self.save_errors_json()
        self.info(f"Run finished with {len(self.issues)} recorded issue(s).")
        try:
            self._fh.close()
        except Exception:
            pass
