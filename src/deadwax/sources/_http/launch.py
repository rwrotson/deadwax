def window_args(size: str, *, headless: bool) -> list[str]:
    """Return the switches that give the window of WIDTHxHEIGHT a screen that fits it."""
    width, _, height = size.partition("x")
    args = [f"--window-size={width},{height}"]

    # A headless window is clamped to a virtual 800x600 screen, and Chromium 156 reads the
    # size only with a comma; a scale factor on the screen fails the launch on this Mac.
    if headless:
        args.append(f"--screen-info={{{width}x{height}}}")
    return args
