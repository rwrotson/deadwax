import ipaddress
from collections.abc import Collection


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
