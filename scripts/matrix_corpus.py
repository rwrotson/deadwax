import re
import tomllib
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from deadwax import EntityKind, InvalidQueryError, SourceInfo, parse_query

DEFAULT_CORPUS = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "flaresolverr_scenarios.toml"
)

type Form = Literal["search", "url"]
type Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

_FORMS: tuple[Form, ...] = ("search", "url")
_NAME_KINDS = {EntityKind.ARTIST, EntityKind.LABEL}
_PATH = re.compile(r"[a-z][a-z_]*(?:\.(?:[a-z][a-z_]*|\*))+")


def report_url(url: str) -> str:
    """Keep only the HTTP origin and path for matching and display."""
    try:
        parts = urlsplit(url)
        hostname, port = parts.hostname, parts.port
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"} or not hostname:
        return ""
    netloc = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None and (parts.scheme, port) not in {("http", 80), ("https", 443)}:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path or "/", "", ""))


def matches_prefix(url: str, prefix: str) -> bool:
    """Match an origin and path prefix and any declared public query pairs."""
    clean_prefix = report_url(prefix)
    if not clean_prefix or not report_url(url).startswith(clean_prefix):
        return False
    expected_query = urlsplit(prefix).query
    return not expected_query or set(parse_qsl(expected_query)) <= set(
        parse_qsl(urlsplit(url).query)
    )


def _url_prefix(value: str, *, allow_query: bool = False) -> str:
    if not allow_query and "?" in value:
        raise ValueError("use an origin and path for request selectors")
    safe = report_url(value)
    base = value.partition("?")[0] if allow_query else value
    if not safe or base.rstrip("/") != safe.rstrip("/") or "#" in value:
        raise ValueError("use an HTTP(S) URL prefix without credentials or fragments")
    return value


class _CorpusModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpectedIdentity(_CorpusModel):
    """Name or artist and title expected in the dossier, plus optional external IDs."""

    artist: Text | None = None
    title: Text | None = None
    name: Text | None = None
    ids: dict[Text, Text] = {}


class ExpectedFact(_CorpusModel):
    """A dossier value and the URL prefix of its provenance."""

    path: Text
    value: Text | bool | int | float
    url_prefix: Text
    match: Literal["exact", "contains"] = "exact"

    @field_validator("url_prefix")
    @classmethod
    def _validate_url_prefix(cls, value: str) -> str:
        return _url_prefix(value, allow_query=True)

    @model_validator(mode="after")
    def _validate_fact(self) -> ExpectedFact:
        if not _PATH.fullmatch(self.path) or self.path.endswith(".*"):
            raise ValueError("fact path must address a field, with * for list items")
        if self.match == "contains" and not isinstance(self.value, str):
            raise ValueError("contains requires a string value")
        return self


class RequestCheck(_CorpusModel):
    """An expected API or HTML request associated with the scenario."""

    method: Annotated[str, StringConstraints(pattern=r"^[A-Z]+$")]
    url_prefix: Text
    role: Literal["api", "html"]
    final_url_prefix: Text | None = None
    occurrence: Annotated[int, Field(ge=1)] | None = None
    used_by_fact: bool = False

    @field_validator("url_prefix", "final_url_prefix")
    @classmethod
    def _validate_url_prefix(cls, value: str | None) -> str | None:
        return _url_prefix(value) if value is not None else None


class Case(_CorpusModel):
    """One reproducible lookup and the fact and requests it should produce."""

    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$")]
    source: Text
    kind: EntityKind
    form: Form
    query: Text
    identity: ExpectedIdentity
    fact: ExpectedFact
    include: tuple[Text, ...] = ()
    request: tuple[RequestCheck, ...] = Field(min_length=1)
    live_skip: Text | None = None

    @model_validator(mode="after")
    def _validate_case(self) -> Case:
        if self.kind in _NAME_KINDS:
            if not self.identity.name or self.identity.artist or self.identity.title:
                raise ValueError("artist and label cases require an expected name")
        elif not self.identity.artist or not self.identity.title or self.identity.name:
            raise ValueError("track and album cases require an expected artist and title")
        if (self.form == "url") != bool(report_url(self.query)):
            raise ValueError("query must match its search or URL form")
        try:
            parse_query(self.query, self.kind)
        except InvalidQueryError as error:
            raise ValueError(str(error)) from error
        if self.source in self.include or len(set(self.include)) != len(self.include):
            raise ValueError("include must list distinct seed sources")
        return self


class Skip(_CorpusModel):
    """Reason the adapter cannot perform a particular operation."""

    source: Text
    kind: EntityKind
    form: Form
    reason: Text


class Corpus(_CorpusModel):
    """Scenario cases and explicit reasons for unsupported operations."""

    case: tuple[Case, ...]
    skip: tuple[Skip, ...] = ()


def load_corpus(path: Path = DEFAULT_CORPUS) -> Corpus:
    """Load a TOML scenario corpus and validate its schema."""
    with path.open("rb") as file:
        return Corpus.model_validate(tomllib.load(file))


def validate_coverage(corpus: Corpus, registry: Sequence[SourceInfo]) -> None:
    """Require a case or reason for each source, supported kind and query form."""
    expected = {
        (source.source, kind, form)
        for source in registry
        for kind in source.kinds
        for form in _FORMS
    }
    cases = {(row.source, row.kind, row.form) for row in corpus.case}
    skips = Counter((row.source, row.kind, row.form) for row in corpus.skip)
    declared = cases | skips.keys()
    sources = {source.source for source in registry}
    seed_sources = {seed for row in corpus.case for seed in row.include}
    ids = Counter(row.id for row in corpus.case)
    problems = [
        _describe_operations("missing", expected - declared),
        _describe_operations("unknown operation", declared - expected),
        _describe_operations("both case and skip", cases & skips.keys()),
        _describe_operations("duplicate skip", {key for key, count in skips.items() if count > 1}),
        _describe("duplicate ID", {key for key, count in ids.items() if count > 1}),
        _describe("unknown seed source", seed_sources - sources),
    ]
    if messages := [problem for problem in problems if problem]:
        raise ValueError("\n".join(messages))


def _describe_operations(label: str, operations: set[tuple[str, EntityKind, Form]]) -> str:
    return _describe(label, {f"{source}/{kind}/{form}" for source, kind, form in operations})


def _describe(label: str, values: set[str]) -> str:
    return f"{label}: {', '.join(sorted(values))}" if values else ""
