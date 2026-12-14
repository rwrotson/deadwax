import json
import logging
from collections.abc import Collection
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path

import pytest
from typer.testing import CliRunner

from deadwax import (
    AlbumQuery,
    ArtistQuery,
    Capability,
    ConfigurationError,
    Dossier,
    EntityKind,
    Escalation,
    IdKind,
    LabelQuery,
    LookupConfig,
    Query,
    RecordIdentity,
    Request,
    TrackQuery,
)
from deadwax.cli import app as app_module
from deadwax.cli.app import EXIT_NOTHING_MATCHED, EXIT_USAGE, app, select_runs
from deadwax.logs import RunOutcome, RunRecord, read_events, read_runs

runner = CliRunner()


@dataclass
class FakeLookup:
    """Stands in for deadwax.lookup and records how the command called it."""

    dossier: Dossier
    error: Exception | None = None
    calls: list[tuple[Query, LookupConfig, Collection[str] | None, Collection[str]]] = field(
        default_factory=list,
    )
    requests: list[Request] = field(default_factory=list)

    async def __call__(
        self,
        request: Request,
        config: LookupConfig,
        *,
        include: Collection[str] | None = None,
        exclude: Collection[str] = (),
    ) -> Dossier:
        self.requests.append(request)
        self.calls.append((request.query, config, include, exclude))
        if self.error is not None:
            raise self.error
        return self.dossier


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, dossier: Dossier) -> FakeLookup:
    fake = FakeLookup(dossier)
    monkeypatch.setattr(app_module, "lookup", fake)
    return fake


def test_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == f"deadwax {version('deadwax')}"


def test_no_arguments_show_help() -> None:
    result = runner.invoke(app, [])

    assert "Usage" in result.output
    assert "sources" in result.output


def test_query_without_subcommand_runs_a_lookup(fake: FakeLookup) -> None:
    result = runner.invoke(app, ["--track", "Everything but the Girl - Missing"])

    assert result.exit_code == 0, result.output
    [(query, config, include, exclude)] = fake.calls
    assert isinstance(query, TrackQuery)
    assert (query.kind, query.artist, query.title) == (
        EntityKind.TRACK,
        "Everything but the Girl",
        "Missing",
    )
    assert config.cache.enabled
    assert (include, exclude) == (None, ())
    assert result.stdout.startswith("Everything but the Girl — Missing")


def test_options_reach_the_lookup(fake: FakeLookup, tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "lookup",
            "https://open.spotify.com/album/1",
            "--album",
            "--sources",
            "musicbrainz, itunes,",
            "--exclude",
            "deezer",
            "--no-cache",
            "--timeout",
            "5",
        ],
    )

    assert result.exit_code == 0, result.output
    [(query, config, include, exclude)] = fake.calls
    assert query.kind is EntityKind.ALBUM
    assert (config.cache.enabled, config.adapter_timeout) == (False, 5)
    assert (include, exclude) == (["musicbrainz", "itunes"], ["deezer"])


def test_facets_option_reaches_the_request(fake: FakeLookup) -> None:
    result = runner.invoke(
        app,
        ["--track", "Radiohead - Reckoner", "--facets", "tags, previews"],
    )

    assert result.exit_code == 0, result.output
    [request] = fake.requests
    assert request.facets == frozenset({Capability.TAGS, Capability.PREVIEWS})


def test_without_facets_option_every_facet_is_requested(fake: FakeLookup) -> None:
    result = runner.invoke(app, ["--track", "Radiohead - Reckoner"])

    assert result.exit_code == 0, result.output
    assert fake.requests[0].facets is None


def test_artwork_min_size_option_reaches_the_request(fake: FakeLookup) -> None:
    result = runner.invoke(
        app,
        ["--album", "Radiohead - OK Computer", "--facets", "artwork", "--artwork-min-size", "600"],
    )

    assert result.exit_code == 0, result.output
    [request] = fake.requests
    assert request.artwork_min_size == 600


def test_artwork_min_size_without_the_artwork_facet_is_a_usage_error(fake: FakeLookup) -> None:
    result = runner.invoke(
        app,
        ["--album", "Radiohead - OK Computer", "--facets", "tags", "--artwork-min-size", "600"],
    )

    assert result.exit_code == EXIT_USAGE
    assert "--artwork-min-size needs the artwork facet" in result.stderr
    assert not fake.calls


def test_unknown_facet_is_a_usage_error(fake: FakeLookup) -> None:
    result = runner.invoke(app, ["--track", "Radiohead - Reckoner", "--facets", "tags,lyrics"])

    assert result.exit_code == EXIT_USAGE
    assert "unknown facets: lyrics" in result.stderr
    assert not fake.calls


def test_isrc_option_reaches_the_query(fake: FakeLookup) -> None:
    result = runner.invoke(
        app,
        ["--track", "Radiohead - Paranoid Android", "--isrc", "gb-aye-97-01376"],
    )

    assert result.exit_code == 0, result.output
    assert fake.requests[0].query.ids == {IdKind.ISRC: "GBAYE9701376"}


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--track", "--isrc", "GBAYE97"], "not an ISRC"),
        (["--album", "--isrc", "GBAYE9701376"], "an ISRC identifies a track"),
    ],
)
def test_bad_isrc_is_a_usage_error(
    fake: FakeLookup,
    arguments: list[str],
    message: str,
) -> None:
    result = runner.invoke(app, ["Radiohead - Paranoid Android", *arguments])

    assert result.exit_code == EXIT_USAGE
    assert message in result.stderr
    assert not fake.calls


def test_all_sources_option_reaches_lookup(fake: FakeLookup) -> None:
    result = runner.invoke(
        app,
        ["--track", "Die Fische - Fire of Love", "--sources", "all", "--no-cache"],
    )

    assert result.exit_code == 0, result.output
    [(_, config, include, exclude)] = fake.calls
    assert not config.cache.enabled
    assert (include, exclude) == (["all"], ())


def test_browser_flags_override_environment_for_one_lookup(
    fake: FakeLookup,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DEADWAX_HTTP__BROWSER_HEADLESS", "false")
    monkeypatch.setenv("DEADWAX_HTTP__ESCALATION", '["browser"]')
    monkeypatch.setenv("DEADWAX_HTTP__PATCHRIGHT_PROFILE_DIR", str(tmp_path / "profile"))
    monkeypatch.setenv("DEADWAX_SOURCES__DISCOGS__TOKEN", "example-token")
    monkeypatch.setenv("DEADWAX_SOURCES__BLEEP__RATE", "0.25")

    flagged = runner.invoke(
        app,
        ["--track", "a - b", "--headless", "--html-transport", "browser,nodriver"],
    )
    plain = runner.invoke(app, ["--track", "a - b"])

    assert flagged.exit_code == plain.exit_code == 0
    flagged_config = fake.calls[0][1]
    plain_config = fake.calls[1][1]
    assert flagged_config.http.browser_headless
    assert flagged_config.client_settings("phonica").http.browser_headless
    assert flagged_config.client_settings("boomkat").http.browser_headless
    assert flagged_config.client_settings("norman").http.browser_headless
    assert flagged_config.http.patchright_profile_dir == tmp_path / "profile"
    assert flagged_config.sources.discogs.token is not None
    assert flagged_config.sources.discogs.token.get_secret_value() == "example-token"
    assert flagged_config.sources.bleep.rate == 0.25
    assert flagged_config.client_settings("beatport").html_transports == (
        Escalation.BROWSER,
        Escalation.NODRIVER,
    )
    assert flagged_config.client_settings("bleep").html_transports == (
        Escalation.BROWSER,
        Escalation.NODRIVER,
    )
    assert not plain_config.http.browser_headless
    assert not plain_config.client_settings("boomkat").http.browser_headless
    assert not plain_config.client_settings("norman").http.browser_headless
    assert plain_config.client_settings("norman").http.browser_hidden
    assert plain_config.client_settings("beatport").html_transports == (
        Escalation.BROWSER,
        Escalation.HTTPX,
    )


def test_headed_overrides_headless_environment(
    fake: FakeLookup,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEADWAX_HTTP__BROWSER_HEADLESS", "true")

    result = runner.invoke(app, ["--track", "a - b", "--headed"])

    assert result.exit_code == 0
    assert not fake.calls[0][1].http.browser_headless
    assert not fake.calls[0][1].client_settings("phonica").http.browser_headless


def test_hidden_overrides_every_source_mode_for_one_lookup(
    fake: FakeLookup,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEADWAX_SOURCES__PHONICA__BROWSER_HIDDEN", "false")

    hidden = runner.invoke(app, ["--track", "a - b", "--hidden"])
    headed = runner.invoke(app, ["--track", "a - b", "--headed"])

    assert hidden.exit_code == headed.exit_code == 0
    hidden_config, headed_config = fake.calls[0][1], fake.calls[1][1]
    for source in ("phonica", "boomkat", "norman", "whosampled", "tracklists", "albumoftheyear"):
        settings = hidden_config.client_settings(source).http
        assert (settings.browser_headless, settings.browser_hidden) == (False, True)
        settings = headed_config.client_settings(source).http
        assert (settings.browser_headless, settings.browser_hidden) == (False, False)


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--headless", "--headed"], "cannot be used together"),
        (["--hidden", "--headed"], "cannot be used together"),
        (["--headless", "--hidden"], "cannot be used together"),
        (["--html-transport", ""], "needs comma-separated"),
        (["--html-transport", "browser,patchright"], "must be distinct"),
        (["--html-transport", "browser,unknown"], "Invalid configuration"),
    ],
)
def test_invalid_browser_flags_are_usage_errors(
    fake: FakeLookup,
    options: list[str],
    message: str,
) -> None:
    result = runner.invoke(app, ["--track", "a - b", *options])

    assert result.exit_code == EXIT_USAGE
    assert message in result.output
    assert not fake.calls


@pytest.mark.parametrize("output", ["json", "markdown"])
def test_formats(fake: FakeLookup, dossier: Dossier, output: str) -> None:
    result = runner.invoke(app, ["--track", "a - b", "--format", output])

    assert result.exit_code == 0
    if output == "json":
        assert Dossier.model_validate_json(result.stdout) == dossier
    else:
        assert result.stdout.startswith("# Everything but the Girl — Missing")


def test_nothing_matched_exits_3(fake: FakeLookup, dossier: Dossier) -> None:
    fake.dossier = dossier.model_copy(update={"identity": RecordIdentity()})

    result = runner.invoke(app, ["--track", "a - b"])

    assert result.exit_code == EXIT_NOTHING_MATCHED
    assert "Nothing matched the query" in result.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--album", "--track", "a - b"], "mutually exclusive"),
        (["--artist", "--label", "Warp"], "mutually exclusive"),
        (["--artist", "Aphex Twin", "--isrc", "GBAYE9701376"], "not an artist"),
        (["a - b"], "track, album, artist, or label"),
        (["--track", "no separator"], "Artist - Title"),
        (["--album", "https://open.spotify.com/track/1"], "points to a track"),
        (["--track", "a - b", "--config", "missing.toml"], "configuration file not found"),
    ],
)
def test_usage_errors_exit_2(fake: FakeLookup, args: list[str], message: str) -> None:
    result = runner.invoke(app, args)

    assert result.exit_code == EXIT_USAGE
    assert message in result.stderr
    assert fake.calls == [] or "--config" not in args


def test_unknown_source_is_a_usage_error(fake: FakeLookup) -> None:
    fake.error = ConfigurationError("unknown sources: spotify")

    result = runner.invoke(app, ["--track", "a - b", "--sources", "spotify"])

    assert result.exit_code == EXIT_USAGE
    assert "unknown sources: spotify" in result.stderr


def test_unexpected_errors_exit_1(fake: FakeLookup) -> None:
    fake.error = RuntimeError("boom")

    result = runner.invoke(app, ["--track", "a - b"])

    assert result.exit_code == 1


def test_config_file_and_environment_reach_the_sources(
    fake: FakeLookup,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / "deadwax.toml"
    config.write_text("adapter_timeout = 12\n[sources.lastfm]\napi_key = 'from-file'\n")
    monkeypatch.setenv("DEADWAX_SOURCES__ITUNES__ENABLED", "false")

    result = runner.invoke(app, ["--track", "a - b", "--config", str(config)])

    assert result.exit_code == 0, result.output
    [(_, lookup_config, _, _)] = fake.calls
    assert lookup_config.adapter_timeout == 12
    assert lookup_config.sources.lastfm.api_key is not None
    assert not lookup_config.sources.itunes.enabled


def test_sources_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEADWAX_SOURCES__ITUNES__ENABLED", "false")
    monkeypatch.setenv("COLUMNS", "200")

    table = runner.invoke(app, ["sources"])
    as_json = runner.invoke(app, ["sources", "--format", "json"])

    assert table.exit_code == as_json.exit_code == 0
    statuses = {row["source"]: row["status"]["state"] for row in json.loads(as_json.stdout)}
    assert statuses == {
        "phonica": "ready",
        "boomkat": "ready",
        "norman": "ready",
        "spotify": "missing_credential",
        "musicbrainz": "ready",
        "odesli": "ready",
        "itunes": "disabled",
        "deezer": "ready",
        "discogs": "ready",
        "bandcamp": "ready",
        "lastfm": "missing_credential",
        "wikipedia": "ready",
        "listenbrainz": "ready",
        "secondhandsongs": "ready",
        "kexp": "ready",
        "youtube": "missing_credential",
        "soundcloud": "missing_credential",
        "beatport": "ready",
        "hardwax": "ready",
        "soundohm": "ready",
        "juno": "ready",
        "forcedexposure": "ready",
        "bleep": "ready",
        "genius": "missing_credential",
        "allmusic": "ready",
        "albumoftheyear": "ready",
        "pitchfork": "ready",
        "quietus": "ready",
        "ra": "ready",
        "nts": "ready",
        "wfmu": "ready",
        "rateyourmusic": "ready",
        "whosampled": "ready",
        "tracklists": "ready",
    }
    assert "DEADWAX_SOURCES__DISCOGS__TOKEN" in table.stdout
    assert "DEADWAX_SOURCES__LASTFM__API_KEY" in table.stdout
    assert {(row["group"], row["default"]) for row in json.loads(as_json.stdout)} == {
        ("core", True),
        ("core", False),
        ("catalogues", True),
        ("catalogues", False),
        ("press", True),
        ("press", False),
        ("radio", True),
        ("radio", False),
        ("streaming", True),
        ("streaming", False),
        ("shops", True),
        ("shops", False),
        ("samples", False),
    }


def test_sources_command_marks_the_default_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEADWAX_DEFAULT_SOURCES", "musicbrainz,deezer")

    result = runner.invoke(app, ["sources", "--format", "json"])

    assert result.exit_code == 0
    defaults = [row["source"] for row in json.loads(result.stdout) if row["default"]]
    assert defaults == ["musicbrainz", "deezer"]


def test_sources_command_displays_unavailable_html_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEADWAX_HTTP__ESCALATION", "[]")
    monkeypatch.setenv("COLUMNS", "200")

    table = runner.invoke(app, ["sources"])
    as_json = runner.invoke(app, ["sources", "--format", "json"])

    assert table.exit_code == as_json.exit_code == 0
    assert "HTML (no permitted transports)" in table.stdout
    assert "disabled: no permitted HTML transports" in table.stdout
    sources = {row["source"]: row for row in json.loads(as_json.stdout)}
    assert sources["norman"]["access"]["html_transports"] == []
    assert sources["norman"]["status"] == {
        "source": "norman",
        "state": "disabled",
        "detail": "no permitted HTML transports",
    }


def test_unknown_default_source_is_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEADWAX_DEFAULT_SOURCES", "core,nonsense")

    result = runner.invoke(app, ["sources"])

    assert result.exit_code == EXIT_USAGE
    assert "unknown sources: nonsense" in result.stderr
    assert "groups: core, shops" in result.stderr


def test_settings_configure_logging(
    monkeypatch: pytest.MonkeyPatch,
    clean_root_logger: logging.Logger,
) -> None:
    monkeypatch.setenv("DEADWAX_LOG__LEVEL", "ERROR")

    runner.invoke(app, ["sources"])

    assert clean_root_logger.level == logging.ERROR
    assert logging.getLogger("httpx").level == logging.WARNING
    assert not any(
        isinstance(handler, logging.StreamHandler)
        and type(handler).__name__ == "_AppConsoleHandler"
        for handler in clean_root_logger.handlers
    )


def test_verbose_enables_debug_logging(
    monkeypatch: pytest.MonkeyPatch,
    clean_root_logger: logging.Logger,
) -> None:
    monkeypatch.setenv("DEADWAX_LOG__LEVEL", "ERROR")
    logging.getLogger("httpx").setLevel(logging.NOTSET)

    runner.invoke(app, ["sources", "--debug"])

    assert clean_root_logger.level == logging.DEBUG
    assert logging.getLogger("httpx").level == logging.WARNING


def test_browser_prompts_reach_stderr_without_verbose(
    monkeypatch: pytest.MonkeyPatch,
    dossier: Dossier,
    clean_root_logger: logging.Logger,
) -> None:
    browser_logger = logging.getLogger("deadwax.sources._http.browser")

    async def prompting(
        query: Query,
        config: LookupConfig,
        *,
        include: Collection[str] | None = None,
        exclude: Collection[str] = (),
    ) -> Dossier:
        browser_logger.warning("solve the challenge in the browser window: %s", "https://x")
        browser_logger.info("not shown")
        return dossier

    monkeypatch.setattr(app_module, "lookup", prompting)

    try:
        quiet = runner.invoke(app, ["--track", "Radiohead - Reckoner"])
        runner.invoke(app, ["--track", "Radiohead - Reckoner", "--verbose"])
        notices = [
            handler
            for handler in logging.getLogger("deadwax.sources._http").handlers
            if type(handler).__name__ == "_BrowserNotice"
        ]
    finally:
        app_module._show_browser_notices(show=False)

    assert "solve the challenge in the browser window: https://x\n" in quiet.stderr
    assert "not shown" not in quiet.stderr
    assert notices == []


def test_invalid_configuration_is_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEADWAX_LOG__LEVEL", "LOUD")

    result = runner.invoke(app, ["sources"])

    assert result.exit_code == EXIT_USAGE
    assert result.stderr.startswith("Invalid configuration:")


def journal(tmp_path: Path) -> Path:
    return tmp_path / "user-logs"


def only_run(tmp_path: Path) -> RunRecord:
    [record] = read_runs(journal(tmp_path))
    return record


def test_a_lookup_is_journaled(
    fake: FakeLookup,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEADWAX_SOURCES__LASTFM__API_KEY", "secret-key")

    result = runner.invoke(app, ["--track", "Everything but the Girl - Missing"])

    assert result.exit_code == 0, result.output
    record = only_run(tmp_path)
    assert record.argv == ["--track", "Everything but the Girl - Missing"]
    assert (record.command, record.outcome, record.exit_code) == ("lookup", RunOutcome.OK, 0)
    assert record.query == "Everything but the Girl - Missing"
    assert record.sources == {"deezer": "blocked"}
    events = {event["event"]: event for event in read_events(journal(tmp_path) / record.file)}
    assert events["query.parsed"]["query"]["artist"] == "Everything but the Girl"  # type: ignore[index]
    settings = json.dumps(events["run.settings"])
    assert "secret-key" not in settings
    assert "**********" in settings
    assert "dossier" in events["run.end"]


@pytest.mark.parametrize(
    ("args", "outcome", "exit_code"),
    [
        (["--track", "a - b"], RunOutcome.NOTHING_MATCHED, EXIT_NOTHING_MATCHED),
        (["--album", "--track", "a - b"], RunOutcome.USAGE_ERROR, EXIT_USAGE),
        (["--track", "no separator"], RunOutcome.USAGE_ERROR, EXIT_USAGE),
    ],
)
def test_exit_codes_give_the_outcome(
    fake: FakeLookup,
    tmp_path: Path,
    args: list[str],
    outcome: RunOutcome,
    exit_code: int,
) -> None:
    fake.dossier = fake.dossier.model_copy(update={"identity": RecordIdentity()})

    result = runner.invoke(app, args)

    assert result.exit_code == exit_code
    assert (only_run(tmp_path).outcome, only_run(tmp_path).exit_code) == (outcome, exit_code)


def test_a_crash_is_journaled(fake: FakeLookup, tmp_path: Path) -> None:
    fake.error = RuntimeError("boom")

    runner.invoke(app, ["--track", "a - b"])

    record = only_run(tmp_path)
    assert record.outcome is RunOutcome.CRASH
    events = read_events(journal(tmp_path) / record.file)
    assert "boom" in str(next(e for e in events if e["event"] == "run.crash")["exception"])


def test_the_journal_can_be_disabled(
    fake: FakeLookup,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEADWAX_RUNS__ENABLED", "false")

    runner.invoke(app, ["--track", "a - b"])

    assert not journal(tmp_path).exists()


def test_the_journal_directory_can_be_set(
    fake: FakeLookup,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEADWAX_RUNS__DIR", str(tmp_path / "elsewhere"))

    runner.invoke(app, ["--track", "a - b"])

    assert len(read_runs(tmp_path / "elsewhere")) == 1
    assert not journal(tmp_path).exists()


def test_the_sources_command_is_journaled(tmp_path: Path) -> None:
    runner.invoke(app, ["sources"])

    assert only_run(tmp_path).command == "sources"


def test_runs_lists_and_shows_runs(
    fake: FakeLookup,
    dossier: Dossier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COLUMNS", "300")
    runner.invoke(app, ["--track", "Everything but the Girl - Missing"])
    fake.dossier = dossier.model_copy(update={"identity": RecordIdentity()})
    runner.invoke(app, ["--track", "Nobody - Nothing"])

    listed = runner.invoke(app, ["runs"])
    failed = runner.invoke(app, ["runs", "--failed", "--format", "json"])
    shown = runner.invoke(app, ["runs", json.loads(failed.stdout)[0]["run_id"][-6:]])

    assert listed.exit_code == 0, listed.output
    assert "nothing_matched" in listed.stdout
    assert "deezer:blocked" in listed.stdout
    assert [run["outcome"] for run in json.loads(failed.stdout)] == ["nothing_matched"]
    assert shown.exit_code == 0, shown.output
    assert "query: Nobody - Nothing (track)" in shown.stdout
    assert "nothing_matched" in shown.stdout


@pytest.mark.parametrize("run_id", ["missing", "2"])
def test_runs_rejects_unknown_or_ambiguous_ids(fake: FakeLookup, run_id: str) -> None:
    runner.invoke(app, ["--track", "a - b"])
    runner.invoke(app, ["--track", "a - b"])

    result = runner.invoke(app, ["runs", run_id])

    assert result.exit_code == EXIT_USAGE
    assert "run" in result.stderr


def test_runs_without_a_journal(tmp_path: Path) -> None:
    result = runner.invoke(app, ["runs"])

    assert result.exit_code == 0
    assert "No runs journaled" in result.stdout


def record(**fields: object) -> RunRecord:
    values: dict[str, object] = {
        "run_id": "20261113T100000Z-aaa111",
        "started_at": "2026-11-13T10:00:00Z",
        "duration_ms": 1000,
        "command": "lookup",
        "version": "1",
        "outcome": "ok",
        "file": "runs/x.jsonl",
    }
    return RunRecord.model_validate(values | fields)


def test_select_runs_applies_every_filter() -> None:
    ok = record(query="A - B", sources={"itunes": "ok"}, found=True)
    blocked = record(query="C - D", sources={"deezer": "blocked"}, found=True)
    rejected = record(query="E - F", sources={"discogs": "no_match"}, found=True)
    unmatched = record(query="G - H", outcome="nothing_matched", found=False)
    records = [ok, blocked, rejected, unmatched]

    assert select_runs(records) == [unmatched, rejected, blocked, ok]
    assert select_runs(records, failed=True) == [unmatched]
    assert select_runs(records, no_match=True) == [unmatched, rejected]
    assert select_runs(records, source="deezer") == [blocked]
    assert select_runs(records, source="itunes") == []
    assert select_runs(records, kind="blocked") == [blocked]
    assert select_runs(records, text="e - f") == [rejected]


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        ("--artist", ArtistQuery(name="Aphex Twin")),
        ("--label", LabelQuery(name="Aphex Twin")),
    ],
)
def test_artist_and_label_flags_name_the_query_kind(
    fake: FakeLookup,
    flag: str,
    expected: Query,
) -> None:
    result = runner.invoke(app, [flag, "Aphex Twin"])

    assert result.exit_code == 0, result.output
    [(query, *_)] = fake.calls
    assert query == expected


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (
            ["--album", "a - b", "--year", "1994", "--label-name", " Warp ", "--catno", "W 1",
             "--barcode", "0123", "--release-type", "EP", "--country", "UK", "--medium", "Vinyl"],
            {"year": 1994, "label": "Warp", "catalog_number": "W 1", "barcode": "0123",
             "release_type": "ep", "country": "UK", "format": "Vinyl"},
        ),
        (
            ["--track", "a - b", "--on-album", "Record", "--year", "1994", "--label-name", "Warp",
             "--duration", "3:58"],
            {"album": "Record", "year": 1994, "label": "Warp", "duration": 238.0},
        ),
        (["--artist", "a", "--release", "Record"], {"release": "Record"}),
        (
            ["https://www.deezer.com/album/1", "--year", "1994"],
            {"year": 1994, "url": "https://www.deezer.com/album/1"},
        ),
        (
            ["--album", "https://burial.bandcamp.com/x", "--year", "1994"],
            {"year": 1994, "kind": "album"},
        ),
    ],
)  # fmt: skip
def test_hint_options_reach_the_query(
    fake: FakeLookup,
    arguments: list[str],
    expected: dict[str, object],
) -> None:
    result = runner.invoke(app, arguments)

    assert result.exit_code == 0, result.output
    sent = fake.requests[0].query.model_dump(mode="json")
    assert sent | expected == sent


def test_blank_hint_options_are_absent(fake: FakeLookup) -> None:
    blank = [option for name in app_module._HINT_OPTIONS.values() for option in (name, " ")]

    result = runner.invoke(app, ["--track", "a - b", *blank])

    assert result.exit_code == 0, result.output
    assert fake.requests[0].query == TrackQuery(artist="a", title="b")


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("238", 238), ("238.5", 238.5), ("3:58", 238), ("0:58.5", 58.5), ("75:00", 4500),
     ("1:02:03", 3723)],
)  # fmt: skip
def test_duration_forms(fake: FakeLookup, text: str, seconds: float) -> None:
    result = runner.invoke(app, ["--track", "a - b", "--duration", text])

    assert result.exit_code == 0, result.output
    query = fake.requests[0].query
    assert isinstance(query, TrackQuery)
    assert query.duration == seconds


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--artist", "a", "--year", "1994"],
         "--year fits a query of kind track or album, not artist"),
        (["--track", "a - b", "--barcode", "1"], "--barcode fits a query of kind album, not track"),
        (["--album", "a - b", "--on-album", "c"], "--on-album fits a query of kind track"),
        (["--label", "a", "--release", "c"], "--release fits a query of kind artist, not label"),
        (["https://burial.bandcamp.com/x", "--medium", "CD"],
         "--medium needs the kind of the record stated: album"),
        (["--album", "a - b", "--year", "94"], "--year should be greater than or equal to 1000"),
        (["--album", "a - b", "--year", "soon"], "--year should be a valid integer"),
        (["--album", "a - b", "--release-type", "tape"],
         "--release-type should be 'album', 'ep', 'single' or 'compilation'"),
        (["--track", "a - b", "--duration", "0"], "--duration should be greater than 0"),
        *((["--track", "a - b", "--duration", text], "--duration should be seconds, M:SS")
          for text in ("3:5", "3:75", "1:75:00", ":30", "long", "-5")),
    ],
)  # fmt: skip
def test_wrong_hint_options_are_usage_errors(
    fake: FakeLookup,
    arguments: list[str],
    message: str,
) -> None:
    result = runner.invoke(app, arguments)

    assert result.exit_code == EXIT_USAGE
    assert f"Error: {message}" in result.stderr
    assert "pydantic" not in result.stderr
    assert not fake.calls


def test_every_hint_has_an_option() -> None:
    target = {"kind", "url", "ids", "artist", "title", "name"}
    queries = (TrackQuery, AlbumQuery, ArtistQuery, LabelQuery)

    hints = {name for query in queries for name in query.model_fields if name not in target}

    assert set(app_module._HINT_OPTIONS) == hints


def test_a_lookup_with_hints_is_journaled(fake: FakeLookup, tmp_path: Path) -> None:
    result = runner.invoke(app, ["--album", "Autechre - Amber", "--year", "1994", "--medium", "CD"])

    assert result.exit_code == 0, result.output
    record = only_run(tmp_path)
    assert (record.command, record.outcome) == ("lookup", RunOutcome.OK)
    events = {event["event"]: event for event in read_events(journal(tmp_path) / record.file)}
    query = events["query.parsed"]["query"]
    assert isinstance(query, dict)
    assert (query["year"], query["format"], query["label"]) == (1994, "CD", None)


@pytest.mark.parametrize("source", ["env", "toml"])
def test_invalid_proxy_error_does_not_print_the_password(
    source: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    proxy = "socks5://user:hunter2@h:1"
    args = ["sources"]
    if source == "env":
        monkeypatch.setenv("DEADWAX_HTTP__PROXY", proxy)
    else:
        config = tmp_path / "c.toml"
        config.write_text(f'[http]\nproxy = "{proxy}"\n')
        args = ["sources", "--config", str(config)]

    result = runner.invoke(app, args)

    assert result.exit_code == EXIT_USAGE
    assert result.stderr.startswith("Invalid configuration:")
    assert "hunter2" not in result.stderr


def test_the_timeout_option_wins_over_every_source_setting(
    fake: FakeLookup,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEADWAX_SOURCES__NTS__TIMEOUT", "60")

    saved = runner.invoke(app, ["lookup", "--track", "Radiohead - Reckoner"])
    flagged = runner.invoke(
        app, ["lookup", "--track", "Radiohead - Reckoner", "--timeout", "5", "--headed"]
    )

    assert (saved.exit_code, flagged.exit_code) == (0, 0), flagged.output
    before, after = (call[1] for call in fake.calls)
    sources = ("musicbrainz", "nts", "tracklists")
    assert [before.timeout_for(source) for source in sources] == [30, 60, 360]
    assert [after.timeout_for(source) for source in sources] == [5, 5, 5]


def test_html_transport_override_disables_automatic_browser_replacement(
    fake: FakeLookup, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEADWAX_HTTP__BROWSER_BACKEND", "flaresolverr")
    args = ["lookup", "--track", "Radiohead - Reckoner"]
    server = runner.invoke(app, args)
    mixed = runner.invoke(app, [*args, "--html-transport", "httpx,flaresolverr,browser"])
    assert (server.exit_code, mixed.exit_code) == (0, 0), mixed.output
    before, after = (call[1].client_settings("tracklists") for call in fake.calls)
    assert before.html_transports == ("flaresolverr",)
    assert after.html_transports == ("httpx", "flaresolverr", "browser")
