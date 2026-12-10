from collections.abc import Callable, Iterable

from deadwax import (
    AdapterError,
    Artwork,
    Credit,
    Dossier,
    Identity,
    Link,
    Metric,
    Provenance,
    RecordIdentity,
    Relation,
    ReviewLink,
    Sourced,
    Tag,
    Text,
    VersionKind,
)
from deadwax.cli.text import (
    access_label,
    identity_title,
    image_size,
    name_fields,
    number,
    rating,
    relation_details,
    version_text,
)
from deadwax.logs import describe_query


def _sources(sources: Iterable[Provenance]) -> str:
    return ", ".join(
        f"[{source.source}]({source.url})" if source.url else source.source for source in sources
    )


def _sourced(label: str, value: Sourced[str] | None) -> list[str]:
    return [] if value is None else [f"- **{label}:** {value.value} ({_sources(value.sources)})"]


def _identity(identity: Identity) -> list[str]:
    lines = ["## Identity", ""]
    if identity.kind is not None:
        lines.append(f"- **Kind:** {identity.kind}")
    if isinstance(identity, RecordIdentity):
        lines += _record(identity)
    else:
        lines += [
            line
            for label, value in name_fields(identity)
            for line in _sourced(label.capitalize(), value)
        ]
    lines += [
        f"- **{item.kind}:** {item.value} ({_sources(item.sources)})"
        for item in identity.external_ids
    ]

    for discrepancy in identity.discrepancies:
        values = "; ".join(
            f"{value.value} ({_sources(value.sources)})" for value in discrepancy.values
        )
        lines.append(f"- **Sources disagree on {discrepancy.field}:** {values}")
    return lines


def _record(identity: RecordIdentity) -> list[str]:
    lines = _sourced("Artist", identity.artist) + _sourced("Title", identity.title)
    if identity.version.kind is not VersionKind.ORIGINAL or identity.version.detail:
        lines.append(f"- **Version:** {version_text(identity.version)}")
    lines += _sourced("Date", identity.date)
    if identity.bpm is not None:
        lines.append(f"- **BPM:** {identity.bpm.value:g} ({_sources(identity.bpm.sources)})")
    lines += _sourced("Key", identity.key)

    lines += [
        f"- **Label:** {label.name}"
        + (f", {label.catalog_number}" if label.catalog_number else "")
        + f" ({_sources(label.sources)})"
        for label in identity.labels
    ]
    lines += [f"- **ISRC:** {isrc.value} ({_sources(isrc.sources)})" for isrc in identity.isrcs]
    lines += [f"- **UPC:** {upc.value} ({_sources(upc.sources)})" for upc in identity.upcs]
    lines += [
        f"- **Copyright:** {line.value} ({_sources(line.sources)})" for line in identity.copyrights
    ]
    return lines


def _section[T](title: str, items: list[T], render: Callable[[T], list[str]]) -> list[str]:
    if not items:
        return []
    return ["", f"## {title}", "", *(line for item in items for line in render(item))]


def _tag(tag: Tag) -> list[str]:
    weight = f", {tag.weight:.2f}" if tag.weight is not None else ""
    context = f", episode: {tag.context_url}" if tag.context_url else ""
    return [f"- {tag.name} ({tag.kind}, {tag.scope}{weight}{context}) — {_sources(tag.sources)}"]


def _credit(credit: Credit) -> list[str]:
    detail = f" ({credit.detail})" if credit.detail else ""
    return [f"- {credit.role}: {credit.name}{detail} — {_sources(credit.sources)}"]


def _text(text: Text) -> list[str]:
    if not text.body.strip():
        return _score(text)
    byline = ", ".join(part for part in (text.publication, text.author, text.date) if part)
    score = rating(text.rating)
    score = f" — {score}" if score else ""
    heading = f"### {text.title or text.kind.capitalize()}"
    meta = f"*{text.kind}, {text.scope}{', ' + byline if byline else ''}{score}*"
    quoted = [f"> {line}" if line else ">" for line in text.body.splitlines()]
    return [heading, "", meta, "", *quoted, "", f"Source: {_sources(text.sources)}", ""]


def _score(text: Text) -> list[str]:
    """A score without a review body, as one list line."""
    name = text.publication or text.author or text.kind.capitalize()
    score = rating(text.rating)
    details = ", ".join(d for d in (text.title, str(text.scope), text.language) if d)
    line = f"- {name}{': ' + score if score else ''} ({details}) — {_sources(text.sources)}"
    return [line, ""]


def _relation(relation: Relation) -> list[str]:
    target = relation.target
    name = f"{target.artist} — {target.name}" if target.artist else target.name
    name = f"[{name}]({target.url})" if target.url else name
    details = relation_details(relation)
    note = f" ({', '.join(details)})" if details else ""
    return [f"- {relation.kind}: {name}{note} — {_sources(relation.sources)}"]


def _metric(metric: Metric) -> list[str]:
    value = number(metric.value)
    scale = f"/{number(metric.scale)}" if metric.scale is not None else ""
    return [f"- {metric.kind}: {value}{scale} ({metric.scope}) — {_sources(metric.sources)}"]


def _link(link: Link) -> list[str]:
    return [f"- {link.service} ({link.target}): {link.url} — {_sources(link.sources)}"]


def _image(image: Artwork) -> list[str]:
    details = ", ".join(d for d in (str(image.scope), image_size(image.width, image.height)) if d)
    return [f"- {image.kind} ({details}): {image.url} — {_sources(image.sources)}"]


def _review_link(link: ReviewLink) -> list[str]:
    return [f"- {link.publication or 'Review'}: {link.url} — {_sources(link.sources)}"]


def _errors(errors: list[AdapterError]) -> list[str]:
    if not errors:
        return []
    lines = [
        "",
        "## Errors",
        "",
        "| Source | Problem | Reason | Access |",
        "| --- | --- | --- | --- |",
    ]
    for error in errors:
        reason = error.reason.replace("|", "\\|")
        access = access_label(error.access) if error.access is not None else ""
        lines.append(f"| {error.source} | {error.kind} | {reason} | {access} |")
    return lines


def to_markdown(dossier: Dossier) -> str:
    """Render a dossier as Markdown with the source of every fact."""
    lines = [
        f"# {identity_title(dossier.identity) or describe_query(dossier.query, url_first=True)}",
        "",
        *_identity(dossier.identity),
        *_section("Tags", dossier.tags, _tag),
        *_section("Credits", dossier.credits, _credit),
        *_section("Texts", dossier.texts, _text),
        *_section("Relations", dossier.relations, _relation),
        *_section("Metrics", dossier.metrics, _metric),
        *_section("Links", dossier.links, _link),
        *_section("Artwork", dossier.artwork, _image),
        *_section("Review links", dossier.review_links, _review_link),
        *_errors(dossier.errors),
    ]
    return "\n".join(lines).rstrip() + "\n"
