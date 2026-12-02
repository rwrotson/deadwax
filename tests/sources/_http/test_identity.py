import json
from collections.abc import Callable
from pathlib import Path

import pytest

from deadwax.sources._http import identity

BRANDS = [("Not:A-Brand", "8"), ("Chromium", "156")]
FULL_VERSIONS = [("Not:A-Brand", "8.0.0.0"), ("Chromium", "156.0.8078.4")]


def decoded(report: str) -> identity.PageIdentity:
    seen = identity.decode(report)
    assert seen is not None
    return seen


def brands(seen: identity.PageIdentity) -> list[tuple[str, str]]:
    return [(item.brand, item.version) for item in seen.brands]


def test_a_secure_page_gives_the_identity_of_its_browser(page_report: Callable[..., str]) -> None:
    own = json.loads(page_report())["userAgent"]

    seen = decoded(page_report())

    assert seen.user_agent == own
    assert seen.user_agent.endswith("HeadlessChrome/156.0.0.0 Safari/537.36")
    assert brands(seen) == BRANDS
    assert [(item.brand, item.version) for item in seen.full_versions] == FULL_VERSIONS
    assert (seen.platform, seen.platform_version, seen.architecture, seen.bitness) == (
        "macOS",
        "26.5.1",
        "arm",
        "64",
    )
    assert (seen.model, seen.mobile, seen.wow64) == ("", False, False)


@pytest.mark.parametrize("value", [None, 7, "", "not json", "{}", '{"userAgent": "Mozilla/5.0"}'])
def test_what_another_page_gives_is_no_identity(value: object) -> None:
    assert identity.decode(value) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"userAgent": ""},
        {"brands": "Chromium"},
        {"fullVersionList": "Chromium"},
        {"brands": [{"brand": "Chromium"}]},
        {"platform": None},
        {"formFactors": ["Desktop"]},
        {"outerWidth": 1440},
    ],
)
def test_a_report_that_is_not_an_identity_is_dropped(
    page_report: Callable[..., str],
    changes: dict[str, object],
) -> None:
    assert identity.decode(page_report(**changes)) is None


def test_an_identity_is_kept_in_its_profile_and_read_back(
    tmp_path: Path,
    page_report: Callable[..., str],
) -> None:
    profile = tmp_path / "profile"
    seen = decoded(page_report(windowed=True))
    assert identity.load(profile) is None

    assert identity.store(profile, seen) is True

    assert identity.load(profile) == seen
    kept = (profile / identity.IDENTITY_FILE).read_text()
    assert '"userAgent"' in kept
    assert '"fullVersionList"' in kept
    assert "user_agent" not in kept


def test_an_unreadable_file_is_no_identity(tmp_path: Path) -> None:
    path = tmp_path / identity.IDENTITY_FILE
    path.write_text("{not json")
    assert identity.load(tmp_path) is None

    path.write_text('{"userAgent": "Mozilla/5.0"}')
    assert identity.load(tmp_path) is None


def test_a_profile_that_cannot_hold_the_file_keeps_none(
    tmp_path: Path,
    page_report: Callable[..., str],
) -> None:
    profile = tmp_path / "profile"
    profile.write_text("a file, not a directory")
    seen = decoded(page_report(windowed=True))

    assert identity.store(profile, seen) is False

    assert profile.read_text() == "a file, not a directory"


def test_the_identity_of_another_browser_is_removed(tmp_path: Path) -> None:
    path = tmp_path / identity.IDENTITY_FILE
    identity.discard(tmp_path)
    path.write_text("{}")

    identity.discard(tmp_path)

    assert not path.exists()


@pytest.mark.parametrize(
    ("kept", "belongs"),
    [
        ({"windowed": True}, True),
        ({"windowed": True, "userAgent": "Mozilla/5.0 (Windows NT 10.0) Chrome/156.0.0.0"}, False),
        ({}, False),
    ],
)
def test_an_identity_belongs_to_the_browser_that_shares_its_user_agent(
    page_report: Callable[..., str],
    kept: dict[str, object],
    belongs: bool,
) -> None:
    seen = decoded(page_report(**kept))
    own = json.loads(page_report())["userAgent"]

    assert identity.belongs_to(seen, own) is belongs


def test_a_headless_page_takes_the_identity_of_a_window_in_the_same_browser(
    page_report: Callable[..., str],
) -> None:
    headless = decoded(page_report())
    branded = headless.model_copy(
        update={
            "brands": (identity.Brand(brand="HeadlessChromium", version="156"),),
            "full_versions": (identity.Brand(brand="HeadlessChromium", version="156.0.8078.4"),),
        }
    )

    masked = identity.unheadless(branded)

    assert masked.user_agent == json.loads(page_report(windowed=True))["userAgent"]
    assert brands(masked) == [("Chromium", "156")]
    assert [(item.brand, item.version) for item in masked.full_versions] == [
        ("Chromium", "156.0.8078.4")
    ]
    untouched = {"user_agent": "", "brands": (), "full_versions": ()}
    assert masked.model_copy(update=untouched) == headless.model_copy(update=untouched)


def test_the_override_parameters_carry_the_whole_identity(
    page_report: Callable[..., str],
) -> None:
    seen = decoded(page_report(windowed=True))

    assert identity.override(seen) == {
        "userAgent": seen.user_agent,
        "userAgentMetadata": {
            "brands": [dict(zip(("brand", "version"), item, strict=True)) for item in BRANDS],
            "fullVersionList": [
                dict(zip(("brand", "version"), item, strict=True)) for item in FULL_VERSIONS
            ],
            "platform": "macOS",
            "platformVersion": "26.5.1",
            "architecture": "arm",
            "model": "",
            "mobile": False,
            "bitness": "64",
            "wow64": False,
        },
    }
