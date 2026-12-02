import json
from collections.abc import Callable

import pytest

# What Chrome for Testing 156 reports on this Mac: headless, in a window, and to a plain client.
HEADLESS_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "HeadlessChrome/156.0.0.0 Safari/537.36"
)

WINDOWED_PAGE = {
    "userAgent": HEADLESS_AGENT.replace("HeadlessChrome", "Chrome"),
    "brands": [{"brand": "Not:A-Brand", "version": "8"}, {"brand": "Chromium", "version": "156"}],
    "fullVersionList": [
        {"brand": "Not:A-Brand", "version": "8.0.0.0"},
        {"brand": "Chromium", "version": "156.0.8078.4"},
    ],
    "platform": "macOS",
    "platformVersion": "26.5.1",
    "architecture": "arm",
    "model": "",
    "mobile": False,
    "bitness": "64",
    "wow64": False,
    "outerWidth": 1440,
    "outerHeight": 900,
    "innerWidth": 1440,
    "innerHeight": 813,
    "screenWidth": 2056,
    "screenHeight": 1329,
    "devicePixelRatio": 2,
}


@pytest.fixture
def page_report() -> Callable[..., str]:
    """Return the JSON a page gives `identity.READ`: of a headless browser, or of a window."""

    def report(*, windowed: bool = False, **changes: object) -> str:
        page = WINDOWED_PAGE if windowed else {**WINDOWED_PAGE, "userAgent": HEADLESS_AGENT}
        return json.dumps({**page, **changes})

    return report
