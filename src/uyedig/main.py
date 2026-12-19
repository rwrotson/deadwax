import sys


def main() -> None:
    """Run the command-line interface."""
    try:
        # The console script exists in base installs, so import the optional CLI here.
        from uyedig.cli.app import app  # noqa: PLC0415
    except ModuleNotFoundError as error:
        if error.name not in {"typer", "pydantic_settings", "structlog", "rich", "platformdirs"}:
            raise
        sys.stderr.write(
            "CLI dependencies are missing. Run "
            "pip install 'uyedig[cli] @ git+https://github.com/uye-ltd/uyedig'.\n"
        )
        raise SystemExit(1) from error
    app()
