"""Playwright Page Object Model (POM) package for Indian AMC websites."""

from .base_page import BaseAMCPage
from .registry import PageRegistry, PAGE_OBJECT_MAP

__all__ = ["BaseAMCPage", "PageRegistry", "PAGE_OBJECT_MAP"]
