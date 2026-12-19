import importlib.metadata

import pytest

from uyedig.sources._http import CHROME, api_headers, browser_headers, profiles


def test_api_headers_identify_uyedig_honestly() -> None:
    headers = api_headers("https://example.org/contact")

    assert headers["user-agent"] == (
        f"uyedig/{importlib.metadata.version('uyedig')} (+https://example.org/contact)"
    )
    assert headers["accept"] == "application/json"


def test_unbuilt_tree_reports_version_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(profiles, "version", missing)

    assert profiles.package_version() == "0"


def test_browser_headers_match_their_browser() -> None:
    headers = browser_headers(CHROME)

    assert headers["user-agent"] == CHROME.user_agent
    assert CHROME.name.capitalize() in CHROME.user_agent
    assert "uyedig" not in CHROME.user_agent
    assert "sec-ch-ua" in headers
    assert all(name == name.lower() for name in headers)
