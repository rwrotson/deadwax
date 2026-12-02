import logging
import os
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

# The file a headed or hidden session keeps in its profile for the headless sessions to come.
IDENTITY_FILE = "deadwax-identity.json"

# A page of the browser itself, where its own identity is read: a secure context, so that
# `navigator.userAgentData` exists.
OWN_PAGE = "chrome://version/"

# What marks a headless Chrome: the product of its User-Agent and, on some builds, its brand.
HEADLESS_AGENT = "HeadlessChrome"
HEADLESS_BRAND = "HeadlessChromium"
WINDOWED_AGENT = "Chrome"
CHROMIUM_BRAND = "Chromium"

# Read on any page: the User-Agent it reports.
USER_AGENT = "navigator.userAgent"

# Read on a secure page; on another one `navigator.userAgentData` is absent and it answers null.
READ = """navigator.userAgentData
  ? navigator.userAgentData
      .getHighEntropyValues([
        "architecture",
        "bitness",
        "fullVersionList",
        "model",
        "platformVersion",
        "wow64",
      ])
      .then((hints) =>
        JSON.stringify({
          userAgent: navigator.userAgent,
          brands: navigator.userAgentData.brands,
          fullVersionList: hints.fullVersionList,
          platform: navigator.userAgentData.platform,
          platformVersion: hints.platformVersion,
          architecture: hints.architecture,
          model: hints.model,
          mobile: navigator.userAgentData.mobile,
          bitness: hints.bitness,
          wow64: hints.wow64,
          outerWidth: window.outerWidth,
          outerHeight: window.outerHeight,
          innerWidth: window.innerWidth,
          innerHeight: window.innerHeight,
          screenWidth: screen.width,
          screenHeight: screen.height,
          devicePixelRatio: window.devicePixelRatio,
        }),
      )
  : null"""

logger = logging.getLogger(__name__)


class Brand(BaseModel):
    """One brand and version of the Client Hints."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    brand: str
    version: str


class PageIdentity(BaseModel):
    """What a secure page reports of its browser and of the window it is in."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    user_agent: str = Field(min_length=1, alias="userAgent")
    brands: tuple[Brand, ...]
    full_versions: tuple[Brand, ...] = Field(alias="fullVersionList")
    platform: str
    platform_version: str = Field(alias="platformVersion")
    architecture: str
    model: str
    mobile: bool
    bitness: str
    wow64: bool
    outer_width: int = Field(alias="outerWidth", ge=1)
    outer_height: int = Field(alias="outerHeight", ge=1)
    inner_width: int = Field(alias="innerWidth", ge=1)
    inner_height: int = Field(alias="innerHeight", ge=1)
    screen_width: int = Field(alias="screenWidth", ge=1)
    screen_height: int = Field(alias="screenHeight", ge=1)
    device_pixel_ratio: float = Field(alias="devicePixelRatio", gt=0)


@dataclass(frozen=True, slots=True)
class Mask:
    """The identity a headless browser gives its pages."""

    identity: PageIdentity
    # Whether the window and the screen of a windowed session are copied as well.
    window: bool


def decode(value: object) -> PageIdentity | None:
    """Return the identity a page gave for `READ`, or None when it gave none."""
    if not isinstance(value, str):
        return None
    try:
        return PageIdentity.model_validate_json(value)
    except ValidationError as error:
        logger.debug("a page reported an unreadable identity: %s", error)
        return None


def load(profile: Path) -> PageIdentity | None:
    """Return the identity kept in a profile, or None when it has none that can be read."""
    try:
        return PageIdentity.model_validate_json((profile / IDENTITY_FILE).read_bytes())
    except (OSError, ValidationError) as error:
        logger.debug("%s holds no readable identity: %s", profile, error)
        return None


def store(profile: Path, seen: PageIdentity) -> bool:
    """Keep what a windowed page reported, replacing an older identity; False when it cannot."""
    temporary = profile / f"{IDENTITY_FILE}.{os.getpid()}.tmp"
    try:
        profile.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(seen.model_dump_json(by_alias=True).encode())
        temporary.replace(profile / IDENTITY_FILE)
    except OSError as error:
        logger.debug("%s keeps no identity: %s", profile, error)
        return False
    return True


def discard(profile: Path) -> None:
    """Remove the identity of another browser, so that the next launch goes without it."""
    try:
        (profile / IDENTITY_FILE).unlink(missing_ok=True)
    except OSError as error:
        logger.debug("%s keeps a stale identity: %s", profile, error)


def windowed(user_agent: str) -> str:
    """Return the User-Agent of a windowed browser where a headless one reports `user_agent`."""
    return user_agent.replace(HEADLESS_AGENT, WINDOWED_AGENT)


def belongs_to(seen: PageIdentity, user_agent: str) -> bool:
    """Whether a kept identity is that of the browser that reports `user_agent` headless."""
    return seen.user_agent == windowed(user_agent)


def unheadless(seen: PageIdentity) -> PageIdentity:
    """Return the identity of a headless page as the window of the same browser reports it."""

    def renamed(brands: tuple[Brand, ...]) -> tuple[Brand, ...]:
        return tuple(
            Brand(
                brand=CHROMIUM_BRAND if item.brand == HEADLESS_BRAND else item.brand,
                version=item.version,
            )
            for item in brands
        )

    return seen.model_copy(
        update={
            "user_agent": windowed(seen.user_agent),
            "brands": renamed(seen.brands),
            "full_versions": renamed(seen.full_versions),
        },
    )


def override(seen: PageIdentity) -> dict[str, object]:
    """Return the parameters of `Emulation.setUserAgentOverride` that give a page this identity."""
    return {
        "userAgent": seen.user_agent,
        "userAgentMetadata": {
            "brands": [brand.model_dump() for brand in seen.brands],
            "fullVersionList": [brand.model_dump() for brand in seen.full_versions],
            "platform": seen.platform,
            "platformVersion": seen.platform_version,
            "architecture": seen.architecture,
            "model": seen.model,
            "mobile": seen.mobile,
            "bitness": seen.bitness,
            "wow64": seen.wow64,
        },
    }


# The parameters of the device metrics that CDP names differently from Nodriver's wrapper.
_CAMEL = {
    "device_scale_factor": "deviceScaleFactor",
    "screen_width": "screenWidth",
    "screen_height": "screenHeight",
}


def metrics(seen: PageIdentity) -> dict[str, object]:
    """Return the parameters that copy the window of an identity to a page.

    They are named as Nodriver's `emulation.set_device_metrics_override` takes them;
    `device_metrics` gives them the names of the CDP protocol.
    """
    return {
        "width": seen.inner_width,
        "height": seen.inner_height,
        "device_scale_factor": seen.device_pixel_ratio,
        "mobile": seen.mobile,
        "screen_width": seen.screen_width,
        "screen_height": seen.screen_height,
    }


def device_metrics(seen: PageIdentity) -> dict[str, object]:
    """Return the parameters of `Emulation.setDeviceMetricsOverride` that copy its window."""
    return {_CAMEL.get(key, key): value for key, value in metrics(seen).items()}


def window(seen: PageIdentity) -> tuple[str, str]:
    """Return the window size and the screen size of a headless launch, as WIDTHxHEIGHT."""
    width = max(seen.screen_width, seen.outer_width)
    height = max(seen.screen_height, seen.outer_height)
    return f"{seen.outer_width}x{seen.outer_height}", f"{width}x{height}"
