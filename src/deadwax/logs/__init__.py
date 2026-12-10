try:
    from .runs import (
        RunError,
        RunJournal,
        RunNotFoundError,
        RunOutcome,
        RunRecord,
        describe_query,
        find_run,
        prune_runs,
        read_events,
        read_runs,
        run_journal,
    )
    from .settings import LogSettings, RunLogSettings
    from .setup import add_trace_fields, setup_logging
except ModuleNotFoundError as error:
    if error.name != "structlog":
        raise
    raise ModuleNotFoundError(
        "deadwax.logs requires the 'logs' extra; run "
        "pip install 'deadwax[logs] @ git+https://github.com/rwrotson/deadwax'",
        name=error.name,
    ) from error

__all__ = [
    "LogSettings",
    "RunError",
    "RunJournal",
    "RunLogSettings",
    "RunNotFoundError",
    "RunOutcome",
    "RunRecord",
    "add_trace_fields",
    "describe_query",
    "find_run",
    "prune_runs",
    "read_events",
    "read_runs",
    "run_journal",
    "setup_logging",
]
