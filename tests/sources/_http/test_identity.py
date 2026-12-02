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


def window(seen: identity.PageIdentity) -> tuple[int, ...]:
    return (
        seen.outer_width,
        seen.outer_height,
        seen.inner_width,
        seen.inner_height,
        seen.screen_width,
        seen.screen_height,
    )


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
    assert window(seen) == (1440, 900, 1440, 813, 2056, 1329)
    assert seen.device_pixel_ratio == 2.0


@pytest.mark.parametrize("value", [None, 7, "", "not json", "{}", '{"userAgent": "Mozilla/5.0"}'])
def test_what_another_page_gives_is_no_identity(value: object) -> None:
    assert identity.decode(value) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"outerWidth": 0},
        {"innerHeight": -1},
        {"devicePixelRatio": 0},
        {"userAgent": ""},
        {"brands": "Chromium"},
        {"formFactors": ["Desktop"]},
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
    seen = decoded(page_report(brands=[], fullVersionList=[]))
    branded = seen.model_copy(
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
    windowed = decoded(page_report(windowed=True))
    strip = {"user_agent": "", "brands": (), "full_versions": ()}
    assert masked.model_copy(update=strip) == windowed.model_copy(update=strip)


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


def test_the_metrics_parameters_copy_the_window_and_the_screen(
    page_report: Callable[..., str],
) -> None:
    seen = decoded(page_report(windowed=True))

    assert identity.metrics(seen) == {
        "width": 1440,
        "height": 813,
        "device_scale_factor": 2.0,
        "mobile": False,
        "screen_width": 2056,
        "screen_height": 1329,
    }
    assert identity.device_metrics(seen) == {
        "width": 1440,
        "height": 813,
        "deviceScaleFactor": 2.0,
        "mobile": False,
        "screenWidth": 2056,
        "screenHeight": 1329,
    }


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, ("1440x900", "2056x1329")),
        ({"screenWidth": 800, "screenHeight": 600}, ("1440x900", "1440x900")),
    ],
)
def test_a_headless_launch_takes_the_window_and_a_screen_that_fits_it(
    page_report: Callable[..., str],
    changes: dict[str, object],
    expected: tuple[str, str],
) -> None:
    assert identity.window(decoded(page_report(windowed=True, **changes))) == expected
