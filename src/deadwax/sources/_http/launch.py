import asyncio
import contextlib
import ipaddress
from collections.abc import Collection
from urllib.parse import urlsplit, urlunsplit

from deadwax.core import ConfigurationError
from deadwax.sources.config import DIRECT

# Chrome starts without a window, so it does not take the focus.
HIDDEN_SWITCH = "--no-startup-window"

# Seconds a browser that was asked to exit gets before it is killed.
EXIT_SECONDS = 5.0


async def stop_process(process: asyncio.subprocess.Process) -> None:
    """Wait for a browser that was asked to exit, and kill it when it does not."""
    try:
        await asyncio.wait_for(process.wait(), timeout=EXIT_SECONDS)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def bypassed(host: str, bypass: Collection[str]) -> bool:
    """Whether a host connects without the proxy, by the rules Chromium applies to the list.

    Loopback hosts always connect directly. A host matches itself, a leading `.` or `*.`
    matches only its subdomains, and `<local>` matches names without a dot; the last two
    rules were measured in Chromium 156.
    """
    host = host.lower().strip("[]")
    if host == "localhost" or host.endswith(".localhost") or _loopback(host):
        return True
    for pattern in bypass:
        if pattern == "<local>":
            if "." not in host and ":" not in host:
                return True
        elif pattern.startswith((".", "*.")):
            if host.endswith(f".{pattern.removeprefix('*').removeprefix('.')}"):
                return True
        elif host == pattern.strip("[]"):
            return True
    return False


def window_args(size: str, *, headless: bool) -> list[str]:
    """Return the switches that give the window of WIDTHxHEIGHT a screen that fits it."""
    width, _, height = size.partition("x")
    args = [f"--window-size={width},{height}"]

    # A headless window is clamped to a virtual 800x600 screen, and Chromium 156 reads the
    # size only with a comma; a scale factor on the screen fails the launch on this Mac.
    if headless:
        args.append(f"--screen-info={{{width}x{height}}}")
    return args


def proxy_args(proxy: str | None, bypass: Collection[str], transport: str) -> list[str]:
    """Return the Chromium switches of a proxy setting and the hosts that connect without it."""
    if proxy == DIRECT:
        return ["--no-proxy-server"]
    if proxy is None:
        return []
    parts = urlsplit(proxy)
    if parts.username is not None:
        raise ConfigurationError(f"{transport} does not support an authenticated HTTP proxy")
    server = urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))
    args = [f"--proxy-server={server}"]
    if bypass:
        args.append(f"--proxy-bypass-list={';'.join(bypass)}")
    return args
