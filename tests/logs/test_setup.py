import json
import logging
import logging.handlers
from pathlib import Path
from typing import Literal

import hpack
import httpx
import pytest

from deadwax.core import TraceEvent, trace, trace_scope
from deadwax.logs import LogSettings, setup_logging
from deadwax.logs.setup import _AppConsoleHandler, _AppFileHandler

_EXPECTED_HANDLER_COUNT = 2


def _app_handlers(logger: logging.Logger) -> list[logging.Handler]:
    return [h for h in logger.handlers if isinstance(h, (_AppFileHandler, _AppConsoleHandler))]


def test_setup_logging_without_dir_logs_only_to_console(
    clean_root_logger: logging.Logger,
) -> None:
    setup_logging(LogSettings())
    assert [type(h) for h in _app_handlers(clean_root_logger)] == [_AppConsoleHandler]


def test_setup_logging_ignores_environment_when_called_without_arguments(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    clean_root_logger: logging.Logger,
) -> None:
    monkeypatch.setenv("DEADWAX_LOG__DIR", str(tmp_path))
    monkeypatch.setenv("DEADWAX_LOG__LEVEL", "ERROR")

    setup_logging()

    assert clean_root_logger.level == logging.INFO
    assert not (tmp_path / "deadwax.log").exists()


def test_setup_logging_creates_log_dir(tmp_path: Path, clean_root_logger: logging.Logger) -> None:
    _ = clean_root_logger
    log_dir = tmp_path / "logs"

    setup_logging(LogSettings(dir=log_dir))

    assert log_dir.exists()


def test_setup_logging_does_not_add_duplicate_handlers(
    tmp_path: Path,
    clean_root_logger: logging.Logger,
) -> None:
    config = LogSettings(dir=tmp_path / "logs")
    setup_logging(config)
    count_after_first = len(_app_handlers(clean_root_logger))

    setup_logging(config)

    assert len(_app_handlers(clean_root_logger)) == count_after_first


def test_setup_logging_preserves_unrelated_handlers(
    tmp_path: Path,
    clean_root_logger: logging.Logger,
) -> None:
    foreign_console = logging.StreamHandler()
    foreign_file = logging.handlers.RotatingFileHandler(tmp_path / "foreign.log")
    clean_root_logger.addHandler(foreign_console)
    clean_root_logger.addHandler(foreign_file)

    config = LogSettings(dir=tmp_path / "app")
    setup_logging(config)
    setup_logging(config)

    assert foreign_console in clean_root_logger.handlers
    assert foreign_file in clean_root_logger.handlers
    assert sum(isinstance(h, _AppFileHandler) for h in clean_root_logger.handlers) == 1
    assert sum(isinstance(h, _AppConsoleHandler) for h in clean_root_logger.handlers) == 1


def test_setup_logging_replaces_own_handlers_on_reconfiguration(
    tmp_path: Path,
    clean_root_logger: logging.Logger,
) -> None:
    setup_logging(LogSettings(dir=tmp_path / "first"))
    previous_file = next(
        handler for handler in clean_root_logger.handlers if isinstance(handler, _AppFileHandler)
    )

    setup_logging(
        LogSettings(
            dir=tmp_path / "second",
            file_name="changed.log",
            file_level="DEBUG",
            console_level="WARNING",
            format="json",
        ),
    )

    assert len(_app_handlers(clean_root_logger)) == _EXPECTED_HANDLER_COUNT
    assert previous_file not in clean_root_logger.handlers
    assert previous_file.stream is None
    current_file = next(
        handler for handler in clean_root_logger.handlers if isinstance(handler, _AppFileHandler)
    )
    current_console = next(
        handler for handler in clean_root_logger.handlers if isinstance(handler, _AppConsoleHandler)
    )
    assert Path(current_file.baseFilename) == tmp_path / "second" / "changed.log"
    assert current_file.level == logging.DEBUG
    assert current_console.level == logging.WARNING

    clean_root_logger.warning("reconfigured")
    event = json.loads((tmp_path / "second" / "changed.log").read_text())
    assert event["event"] == "reconfigured"


def test_setup_logging_failed_reconfiguration_keeps_previous_handlers(
    tmp_path: Path,
    clean_root_logger: logging.Logger,
) -> None:
    setup_logging(LogSettings(dir=tmp_path / "working", level="WARNING"))
    previous_handlers = _app_handlers(clean_root_logger)
    occupied = tmp_path / "occupied"
    occupied.write_text("not a directory")

    with pytest.raises(FileExistsError):
        setup_logging(LogSettings(dir=occupied, level="DEBUG"))

    assert _app_handlers(clean_root_logger) == previous_handlers
    assert clean_root_logger.level == logging.WARNING
    clean_root_logger.error("still active")
    event = json.loads((tmp_path / "working" / "deadwax.log").read_text())
    assert event["event"] == "still active"


def test_setup_logging_closes_prepared_handlers_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    clean_root_logger: logging.Logger,
) -> None:
    closed: list[logging.Handler] = []

    def record_close(handler: logging.Handler) -> None:
        closed.append(handler)

    monkeypatch.setattr(_AppConsoleHandler, "close", record_close)
    occupied = tmp_path / "occupied"
    occupied.write_text("not a directory")

    with pytest.raises(FileExistsError):
        setup_logging(LogSettings(dir=occupied))

    assert [type(handler) for handler in closed] == [_AppConsoleHandler]
    assert _app_handlers(clean_root_logger) == []


def test_setup_logging_sets_root_level(tmp_path: Path, clean_root_logger: logging.Logger) -> None:
    setup_logging(LogSettings(dir=tmp_path / "logs", level="WARNING"))
    assert clean_root_logger.level == logging.WARNING


def test_setup_logging_json_formatter(
    tmp_path: Path,
    clean_root_logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = LogSettings(dir=tmp_path / "logs", format="json")
    setup_logging(config)
    clean_root_logger.warning("json event")

    event = json.loads((tmp_path / "logs" / config.file_name).read_text())
    assert event["event"] == "json event"
    assert json.loads(capsys.readouterr().err)["event"] == "json event"


def test_setup_logging_writes_exceptions_as_json_text(
    tmp_path: Path,
    clean_root_logger: logging.Logger,
) -> None:
    setup_logging(LogSettings(dir=tmp_path))

    try:
        raise RuntimeError("boom")
    except RuntimeError:
        clean_root_logger.exception("failed")

    event = json.loads((tmp_path / "deadwax.log").read_text())
    assert "RuntimeError: boom" in event["exception"]


def test_setup_logging_renders_exceptions_on_console(
    clean_root_logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    setup_logging(LogSettings())
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        clean_root_logger.exception("failed")
    assert "boom" in capsys.readouterr().err


def test_library_records_reach_configured_handlers(
    clean_root_logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ = clean_root_logger
    setup_logging(LogSettings(format="json", level="DEBUG"))
    logging.getLogger("deadwax.core.example").debug("from library")

    event = json.loads(capsys.readouterr().err)
    assert event["event"] == "from library"
    assert event["logger"] == "deadwax.core.example"


def test_console_shows_trace_event_fields(
    clean_root_logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ = clean_root_logger
    setup_logging(LogSettings(level="DEBUG", format="json"))

    with trace_scope(source="itunes"):
        trace(logging.getLogger("deadwax.tests"), TraceEvent.SEARCH_PICK, score=1)

    event = json.loads(capsys.readouterr().err.splitlines()[-1])
    assert (event["event"], event["source"], event["score"]) == ("search.pick", "itunes", 1)


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
def test_setup_logging_keeps_secrets_of_wire_loggers_out_of_output(
    level: Literal["INFO", "DEBUG"],
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    clean_root_logger: logging.Logger,
) -> None:
    setup_logging(LogSettings(level=level, file_level=level, console_level=level, dir=tmp_path))
    secret = "hunter2-secret"

    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        client.get(f"https://example.test/path?api_key={secret}")
    hpack.Encoder().encode([("authorization", f"Bearer {secret}")])
    logging.getLogger("websockets.client").debug("> Authorization: %s", secret)
    for handler in clean_root_logger.handlers:
        handler.flush()

    assert secret not in capfd.readouterr().err
    assert secret not in (tmp_path / "deadwax.log").read_text()


def test_setup_logging_holds_wire_loggers_at_warning_on_every_call(
    clean_root_logger: logging.Logger,
) -> None:
    setup_logging(LogSettings(level="DEBUG"))
    setup_logging(LogSettings(level="DEBUG"))
    for name in ("httpx", "httpcore", "hpack", "websockets"):
        assert logging.getLogger(name).level == logging.WARNING
