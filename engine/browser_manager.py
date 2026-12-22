"""
Playwright Browser Manager.
Provides a managed Chromium browser lifecycle with automatic fallback to
installed Microsoft Edge / Google Chrome channels, reusable contexts, and
optional headed mode for interactive user inspection.
"""

from typing import Optional
from playwright.sync_api import sync_playwright, Playwright, Browser, BrowserContext, Page


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class BrowserManager:
    """Manages a single Playwright instance, Browser, and BrowserContext pool."""

    def __init__(
        self,
        headless: bool = True,
        default_timeout_ms: int = 30000,
        viewport_width: int = 1920,
        viewport_height: int = 1080,
        slow_mo_ms: int = 0,
    ):
        self.headless = headless
        self.default_timeout_ms = default_timeout_ms
        self.viewport = {"width": viewport_width, "height": viewport_height}
        self.slow_mo_ms = slow_mo_ms

        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self.channel_used: str = ""

    def start(self) -> BrowserContext:
        """Starts Playwright and returns a ready BrowserContext."""
        if self._context is not None:
            return self._context

        if self._playwright is None:
            self._playwright = sync_playwright().start()

        if self._browser is None:
            launch_args = [
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ]
            # Try Playwright bundled Chromium first, then system Chrome / Edge
            attempts = [
                ("chromium", {}),
                ("chrome", {"channel": "chrome"}),
                ("msedge", {"channel": "msedge"}),
            ]
            last_err = None
            for label, extra in attempts:
                try:
                    self._browser = self._playwright.chromium.launch(
                        headless=self.headless,
                        slow_mo=self.slow_mo_ms,
                        args=launch_args,
                        **extra,
                    )
                    self.channel_used = label
                    break
                except Exception as exc:
                    last_err = exc
            if self._browser is None:
                raise RuntimeError(f"Could not launch any Chromium browser: {last_err}")

        self._context = self._browser.new_context(
            viewport=self.viewport,
            user_agent=DEFAULT_USER_AGENT,
            ignore_https_errors=True,
            accept_downloads=True,
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            extra_http_headers={
                "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
            },
        )
        self._context.set_default_timeout(self.default_timeout_ms)
        self._context.set_default_navigation_timeout(self.default_timeout_ms)
        return self._context

    @property
    def context(self) -> BrowserContext:
        return self.start()

    def new_page(self) -> Page:
        """Opens a fresh Page tab inside the shared BrowserContext."""
        return self.context.new_page()

    def reset_context(self) -> BrowserContext:
        """Closes and recreates the BrowserContext to clear stale state/modals."""
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        return self.start()

    def close(self) -> None:
        """Cleanly tears down context, browser, and Playwright driver."""
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    def __enter__(self) -> "BrowserManager":
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
