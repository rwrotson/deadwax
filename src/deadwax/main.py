import sys


def main() -> None:
    """Run the command-line interface."""
    try:
        # The console script exists in base installs, so import the optional CLI here.
        from deadwax.cli.app import app  # noqa: PLC0415
    except ModuleNotFoundError as error:
        if error.name not in {"typer", "pydantic_settings", "structlog", "rich", "platformdirs"}:
            raise
        sys.stderr.write(
            "CLI dependencies are missing. Run "
            "pip install 'deadwax[cli] @ git+https://github.com/rwrotson/deadwax'.\n"
        )
        raise SystemExit(1) from error
    app()
