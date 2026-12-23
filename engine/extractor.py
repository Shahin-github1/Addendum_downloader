"""
AMCExtractor — High-level facade over the Playwright Page Object Model (POM).

Delegates all extraction work to PageRegistry + specialized AMC Page Objects
managed under a shared Playwright BrowserManager lifecycle.
"""

import datetime
from typing import List, Dict, Any, Optional

from .browser_manager import BrowserManager
from .filter_config import FilterConfigManager
from .models import AMCConfig, ExtractionResult, AddendumDocument
from .pages import PageRegistry


class AMCExtractor:
    """Unified extractor backed by Playwright + Page Object Model."""

    def __init__(
        self,
        headless: bool = True,
        default_timeout_ms: int = 30000,
        slow_mo_ms: int = 0,
        filter_config_path: Optional[str] = None,
    ):
        self.browser_manager = BrowserManager(
            headless=headless,
            default_timeout_ms=default_timeout_ms,
            slow_mo_ms=slow_mo_ms,
        )
        self.filter_manager = FilterConfigManager(config_path=filter_config_path)

    @property
    def context(self):
        return self.browser_manager.context

    def close(self) -> None:
        self.browser_manager.close()

    def extract_result(
        self,
        amc: Dict[str, Any],
        from_date: Optional[datetime.date] = None,
        screenshot_dir: Optional[str] = None,
    ) -> ExtractionResult:
        """Executes the AMC's Page Object and returns a rich ExtractionResult."""
        config = amc if isinstance(amc, AMCConfig) else AMCConfig.from_dict(amc)
        rule = self.filter_manager.get_rule(config.id)
        page_obj = PageRegistry.create(
            context=self.browser_manager.context,
            config=config,
            filter_rule=rule,
            screenshot_dir=screenshot_dir,
        )
        return page_obj.extract(from_date=from_date)

    def extract_addendums(
        self,
        amc: Dict[str, Any],
        from_date: Optional[datetime.date] = None,
    ) -> List[Dict[str, Any]]:
        """Backward-compatible wrapper returning a list of document dicts."""
        result = self.extract_result(amc, from_date=from_date)
        return [d.to_dict() for d in result.documents]

    def __enter__(self) -> "AMCExtractor":
        self.browser_manager.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
