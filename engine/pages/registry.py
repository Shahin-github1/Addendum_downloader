"""
Page Object Registry.
Maps each AMC identifier to its specialized Playwright Page Object class.
Any AMC without a specialized class cleanly uses BaseAMCPage.
"""

from typing import Dict, Type, Optional
from playwright.sync_api import BrowserContext

from ..models import AMCConfig
from ..filter_config import AMCFilterRule
from .base_page import BaseAMCPage
from .api_pages import (
    SBIMutualFundPage,
    SundaramMutualFundPage,
    TrustMutualFundPage,
    UnionMutualFundPage,
    ChoiceMutualFundPage,
    PGIMIndiaPage,
    AlphaGrepPage,
    WhiteOakPage,
    UTIMutualFundPage,
    EdelweissPage,
    HDFCPage,
)
from .interactive_pages import (
    WealthCompanyPage,
    ThreeSixtyOnePage,
    AxisMutualFundPage,
    ICICIPrudentialPage,
    ITIMutualFundPage,
    BandhanMutualFundPage,
    TaurusMutualFundPage,
)


PAGE_OBJECT_MAP: Dict[str, Type[BaseAMCPage]] = {
    # API-backed / SSR Hybrid Page Objects
    "sbi": SBIMutualFundPage,
    "sundaram": SundaramMutualFundPage,
    "trust": TrustMutualFundPage,
    "union": UnionMutualFundPage,
    "choice": ChoiceMutualFundPage,
    "pgim_india": PGIMIndiaPage,
    "alphagrep": AlphaGrepPage,
    "whiteoak": WhiteOakPage,
    "edelweiss": EdelweissPage,
    "hdfc": HDFCPage,
    # Interactive SPA Page Objects
    "wealth_company": WealthCompanyPage,
    "360_one": ThreeSixtyOnePage,
    "axis": AxisMutualFundPage,
    "icici_pru": ICICIPrudentialPage,
    "iti": ITIMutualFundPage,
    "bandhan": BandhanMutualFundPage,
    "uti": UTIMutualFundPage,
    "taurus": TaurusMutualFundPage,
}


class PageRegistry:
    """Factory resolving the right Page Object instance for an AMC config."""

    @staticmethod
    def get_page_class(amc_id: str) -> Type[BaseAMCPage]:
        return PAGE_OBJECT_MAP.get(amc_id, BaseAMCPage)

    @classmethod
    def create(
        cls,
        context: BrowserContext,
        config: AMCConfig,
        filter_rule: Optional[AMCFilterRule] = None,
    ) -> BaseAMCPage:
        page_cls = cls.get_page_class(config.id)
        return page_cls(context=context, config=config, filter_rule=filter_rule)
