from datetime import UTC, datetime

import pytest

from deadwax.core import (
    QUERY_SOURCE,
    AdapterError,
    AlbumQuery,
    ArtistCandidate,
    ArtistIdentity,
    ArtistQuery,
    ArtistType,
    Artwork,
    ArtworkKind,
    CandidateLabel,
    Credit,
    Dossier,
    Entity,
    EntityKind,
    EntityType,
    ErrorKind,
    IdKind,
    LabelCandidate,
    LabelIdentity,
    LabelQuery,
    Link,
    LinkTarget,
    Metric,
    MetricKind,
    Partial,
    Provenance,
    Rating,
    RecordCandidate,
    RecordIdentity,
    Relation,
    RelationKind,
    RelationLimit,
    Request,
    ReviewLink,
    Scope,
    SimilarityObservation,
    Tag,
    TagKind,
    Text,
    TextKind,
    TrackQuery,
    UnresolvedQuery,
    VersionInfo,
    VersionKind,
    merge,
    text_query,
    trim,
)

NOW = datetime(2026, 11, 12, tzinfo=UTC)
TRACK = text_query("Everything but the Girl - Missing", EntityKind.TRACK)


def provenance(source: str) -> list[Provenance]:
    return [Provenance(source=source, url=f"https://{source}.example/missing")]


def candidate(title: str = "Missing", **fields: object) -> RecordCandidate:
    values: dict[str, object] = {"artist": "Everything but the Girl", "title": title}
    return RecordCandidate.model_validate(values | fields)


def partial(source: str, record: RecordCandidate | None, **facts: object) -> Partial:
    return Partial.model_validate({"source": source, "candidate": record} | facts)


def tag(name: str, source: str, weight: float | None = None) -> Tag:
    return Tag(name=name, scope=Scope.RECORDING, weight=weight, sources=provenance(source))


def test_matching_partials_merge_with_provenance() -> None:
    partials = [
        partial(
            "musicbrainz",
            candidate(date="1994", isrcs=["GBAHT9400001"], ids={IdKind.MUSICBRAINZ_RECORDING: "a"}),
            tags=[tag("Pop", "musicbrainz", 0.5)],
        ),
        partial(
            "discogs",
            candidate(date="1994-05-30", isrcs=["gb-aht-94-00001"]),
            tags=[tag("pop", "discogs"), tag("House", "discogs")],
        ),
    ]

    dossier = merge(TRACK, partials, generated_at=NOW)

    assert dossier.found
    assert isinstance(dossier.identity, RecordIdentity)
    assert dossier.identity.artist is not None
    assert dossier.identity.artist.value == "Everything but the Girl"
    assert [s.source for s in dossier.identity.artist.sources] == ["musicbrainz", "discogs"]
    assert dossier.identity.date is not None
    assert dossier.identity.date.value == "1994-05-30"
    assert [isrc.value for isrc in dossier.identity.isrcs] == ["GBAHT9400001"]
    assert dossier.identity.discrepancies == []
    pop = dossier.tags[0]
    assert (pop.name, pop.weight, [s.source for s in pop.sources]) == (
        "Pop",
        0.5,
        ["musicbrainz", "discogs"],
    )
    assert [t.name for t in dossier.tags] == ["Pop", "House"]
    assert dossier.generated_at == NOW


def test_other_version_is_kept_out_and_reported() -> None:
    remix = candidate("Missing (Todd Terry Remix)", date="1995", url="https://x.example/remix")
    partials = [
        partial("musicbrainz", candidate(date="1994")),
        partial("lastfm", remix, tags=[tag("house", "lastfm")]),
    ]

    dossier = merge(TRACK, partials, generated_at=NOW)

    assert dossier.tags == []
    assert isinstance(dossier.identity, RecordIdentity)
    assert dossier.identity.version.kind is VersionKind.ORIGINAL
    assert dossier.identity.date is not None
    assert dossier.identity.date.value == "1994"
    [relation] = dossier.relations
    assert relation.kind is RelationKind.OTHER_VERSION
    assert relation.target.name == "Missing (Todd Terry Remix)"
    assert relation.note == "remix: Todd Terry Remix"
    [discrepancy] = dossier.identity.discrepancies
    assert discrepancy.field == "version"
    assert [v.value for v in discrepancy.values] == ["original", "remix: Todd Terry Remix"]
    assert discrepancy.values[1].sources == [
        Provenance(source="lastfm", url="https://x.example/remix"),
    ]


def test_version_discrepancy_without_matching_title_cites_the_query() -> None:
    dossier = merge(TRACK, [partial("lastfm", candidate("Missing - Live"))], generated_at=NOW)

    assert not dossier.found
    [discrepancy] = dossier.identity.discrepancies
    assert discrepancy.values[0].sources == [Provenance(source=QUERY_SOURCE)]


def test_album_other_version_becomes_release_relation() -> None:
    query = text_query("Burial - Untrue", EntityKind.ALBUM)
    deluxe = RecordCandidate(
        artist="Burial",
        title="Untrue (Deluxe Edition)",
        kind=EntityKind.ALBUM,
    )

    dossier = merge(query, [partial("discogs", deluxe)], generated_at=NOW)

    [relation] = dossier.relations
    assert (relation.scope, relation.target.type) == (Scope.RELEASE, EntityType.RELEASE)


def test_unrelated_candidate_becomes_no_match_error() -> None:
    other = RecordCandidate(artist="Somebody Else", title="Missing", url="https://x.example/o")

    dossier = merge(
        TRACK,
        [partial("discogs", other, tags=[tag("x", "discogs")])],
        generated_at=NOW,
    )

    assert dossier.tags == []
    [error] = dossier.errors
    assert (error.source, error.kind, error.url) == (
        "discogs",
        ErrorKind.NO_MATCH,
        "https://x.example/o",
    )


def test_disagreements_are_recorded_not_smoothed() -> None:
    partials = [
        partial("musicbrainz", candidate(date="1994", ids={IdKind.DISCOGS_RELEASE: "1"})),
        partial("discogs", candidate(date="1995-01", ids={IdKind.DISCOGS_RELEASE: "2"})),
        partial("bandcamp", candidate(date="1994-06", artist="Everything But The Girl")),
    ]

    dossier = merge(TRACK, partials, generated_at=NOW)

    fields = {d.field: [v.value for v in d.values] for d in dossier.identity.discrepancies}
    assert fields == {"date": ["1994-06", "1995-01"], "ids.discogs_release": ["1", "2"]}
    assert isinstance(dossier.identity, RecordIdentity)
    assert dossier.identity.date is not None
    assert dossier.identity.date.value == "1994-06"
    assert [i.value for i in dossier.identity.external_ids] == ["1", "2"]


def test_artist_spelling_conflict_is_a_discrepancy() -> None:
    query = text_query("Kino - Gruppa krovi", EntityKind.TRACK)
    partials = [
        partial("a", RecordCandidate(artist="Kino", title="Gruppa krovi")),
        partial("b", RecordCandidate(artist="Kino", title="Gruppa krovi")),
        partial("c", RecordCandidate(artist="Kinoo", title="Gruppa krovi")),
    ]

    dossier = merge(query, partials, generated_at=NOW)

    assert isinstance(dossier.identity, RecordIdentity)
    assert dossier.identity.artist is not None
    assert dossier.identity.artist.value == "Kino"
    [discrepancy] = dossier.identity.discrepancies
    assert discrepancy.field == "artist"


def test_url_query_uses_first_candidate_as_reference() -> None:
    query = TrackQuery(
        url="https://everythingbutthegirl.bandcamp.com/track/missing",
    )
    partials = [
        partial("bandcamp", candidate(kind=EntityKind.TRACK)),
        partial("musicbrainz", candidate("Missing (Live)")),
        partial("discogs", candidate()),
    ]

    dossier = merge(query, partials, generated_at=NOW)

    assert dossier.identity.kind is EntityKind.TRACK
    assert dossier.identity.title is not None
    assert [s.source for s in dossier.identity.title.sources] == ["bandcamp", "discogs"]
    assert [r.kind for r in dossier.relations] == [RelationKind.OTHER_VERSION]


def test_url_query_without_candidates_keeps_facts() -> None:
    query = UnresolvedQuery(url="https://example.com/x")

    dossier = merge(query, [partial("odesli", None, links=[])], generated_at=NOW)

    assert not dossier.found
    assert dossier.identity.kind is None


def test_explicit_version_is_used_for_identity() -> None:
    query = text_query("Radiohead - Paranoid Android", EntityKind.TRACK)
    live = VersionInfo(kind=VersionKind.LIVE, detail="Glastonbury 1997")
    partials = [
        partial("a", RecordCandidate(artist="Radiohead", title="Paranoid Android")),
        partial("b", RecordCandidate(artist="Radiohead", title="Paranoid Android", version=live)),
    ]

    dossier = merge(query, partials, generated_at=NOW)

    assert isinstance(dossier.identity, RecordIdentity)
    assert dossier.identity.version.kind is VersionKind.ORIGINAL
    assert dossier.relations[0].note == "live: Glastonbury 1997"


def test_labels_codes_and_kind_are_combined() -> None:
    query = UnresolvedQuery(url="https://example.com/untrue")
    partials = [
        partial(
            "discogs",
            RecordCandidate(
                artist="Burial",
                title="Untrue",
                kind=EntityKind.ALBUM,
                labels=[CandidateLabel(name="Hyperdub", catalog_number="HDBCD002")],
                upcs=["5055300315829"],
                copyrights=["℗ 2007 Hyperdub"],
            ),
        ),
        partial(
            "musicbrainz",
            RecordCandidate(
                artist="Burial",
                title="Untrue",
                labels=[
                    CandidateLabel(name="hyperdub", catalog_number="hdbcd 002"),
                    CandidateLabel(name="Hyperdub", catalog_number="HDBLP002"),
                ],
                upcs=["05055300315829"],
                copyrights=["(P) 2007 Hyperdub", "© 2007 Hyperdub"],
            ),
        ),
    ]

    dossier = merge(query, partials, generated_at=NOW)

    assert dossier.identity.kind is EntityKind.ALBUM
    assert [(label.catalog_number, len(label.sources)) for label in dossier.identity.labels] == [
        ("HDBCD002", 2),
        ("HDBLP002", 1),
    ]
    [upc] = dossier.identity.upcs
    assert (upc.value, len(upc.sources)) == ("5055300315829", 2)
    assert [(line.value, len(line.sources)) for line in dossier.identity.copyrights] == [
        ("℗ 2007 Hyperdub", 2),
        ("© 2007 Hyperdub", 1),
    ]


def label_refs(*sources: tuple[str, list[CandidateLabel]]) -> list[tuple[str, str | None, int]]:
    partials = [
        partial(
            source,
            RecordCandidate(
                artist="Burial",
                title="Untrue",
                kind=EntityKind.ALBUM,
                labels=labels,
            ),
        )
        for source, labels in sources
    ]
    dossier = merge(AlbumQuery(artist="Burial", title="Untrue"), partials, generated_at=NOW)
    assert isinstance(dossier.identity, RecordIdentity)
    return [
        (label.name, label.catalog_number, len(label.sources)) for label in dossier.identity.labels
    ]


def test_label_without_catalog_number_folds_into_the_one_with_it() -> None:
    labels = label_refs(
        ("deezer", [CandidateLabel(name="Proibito")]),
        ("discogs", [CandidateLabel(name="Proibito", catalog_number="PRB018")]),
        ("musicbrainz", [CandidateLabel(name="proibito", catalog_number="PRB018")]),
    )

    assert labels == [("Proibito", "PRB018", 3)]


def test_self_released_labels_merge_with_provenance_and_keep_real_label() -> None:
    wiki = Provenance(source="wikipedia", url="https://www.wikidata.org/wiki/Q46480951")
    shop = Provenance(source="shop", url="https://shop.example/untrue")
    real_label = Relation(
        kind=RelationKind.LABEL,
        target=Entity(type=EntityType.LABEL, name="Self-Released Records"),
        scope=Scope.RELEASE,
        sources=[shop],
    )
    partials = [
        partial(
            wiki.source,
            RecordCandidate(
                artist="Burial",
                title="Untrue",
                url=wiki.url,
                labels=[CandidateLabel(name="not on LABEL")],
            ),
        ),
        partial(
            shop.source,
            RecordCandidate(
                artist="Burial",
                title="Untrue",
                url=shop.url,
                labels=[
                    CandidateLabel(name="Self\N{EN DASH}Released", catalog_number="SR-01"),
                    CandidateLabel(name="Self-Released Records", catalog_number="SRS-02"),
                ],
            ),
            relations=[real_label],
        ),
    ]

    dossier = merge(AlbumQuery(artist="Burial", title="Untrue"), partials, generated_at=NOW)

    assert isinstance(dossier.identity, RecordIdentity)
    labels = {label.name: label for label in dossier.identity.labels}
    assert list(labels) == ["self-released", "Self-Released Records"]
    assert labels["self-released"].catalog_number == "SR-01"
    assert set(labels["self-released"].sources) == {wiki, shop}
    assert labels["Self-Released Records"].catalog_number == "SRS-02"
    assert labels["Self-Released Records"].sources == [shop]
    assert dossier.relations == [real_label]


def test_self_released_labels_keep_distinct_catalog_numbers() -> None:
    labels = label_refs(
        ("first", [CandidateLabel(name="Not On Label", catalog_number="SR-01")]),
        ("second", [CandidateLabel(name="Self-Published", catalog_number="SR-02")]),
    )

    assert labels == [("self-released", "SR-01", 1), ("self-released", "SR-02", 1)]


def test_label_without_catalog_number_stays_apart_when_the_name_has_two_numbers() -> None:
    labels = label_refs(
        ("deezer", [CandidateLabel(name="Hyperdub")]),
        (
            "discogs",
            [
                CandidateLabel(name="Hyperdub", catalog_number="HDBCD002"),
                CandidateLabel(name="Hyperdub", catalog_number="HDBLP002"),
            ],
        ),
    )

    assert labels == [
        ("Hyperdub", None, 1),
        ("Hyperdub", "HDBCD002", 1),
        ("Hyperdub", "HDBLP002", 1),
    ]


def test_labels_without_catalog_numbers_are_unchanged() -> None:
    labels = label_refs(
        ("deezer", [CandidateLabel(name="Proibito")]),
        ("itunes", [CandidateLabel(name="proibito"), CandidateLabel(name="Warp")]),
    )

    assert labels == [("Proibito", None, 2), ("Warp", None, 1)]


def test_folding_labels_keeps_first_seen_order() -> None:
    labels = label_refs(
        ("deezer", [CandidateLabel(name="Warp"), CandidateLabel(name="Proibito")]),
        (
            "discogs",
            [
                CandidateLabel(name="Proibito", catalog_number="PRB018"),
                CandidateLabel(name="Mute", catalog_number="M1"),
            ],
        ),
    )

    assert labels == [("Warp", None, 1), ("Proibito", "PRB018", 2), ("Mute", "M1", 1)]


def test_facts_are_deduplicated_and_ordered_by_scope() -> None:
    query = text_query("Burial - Untrue", EntityKind.ALBUM)
    record = RecordCandidate(artist="Burial", title="Untrue")
    target = Entity(type=EntityType.ARTIST, name="Kode9")
    facts_a = {
        "credits": [
            Credit(role="Producer", name="Burial", scope=Scope.RECORDING, sources=provenance("a")),
            Credit(
                role="Mastered By",
                name="Stuart Hawkes",
                scope=Scope.RELEASE,
                sources=provenance("a"),
            ),
        ],
        "texts": [
            Text(kind=TextKind.USER, body="Great.", scope=Scope.RELEASE, sources=provenance("a")),
            Text(kind=TextKind.REVIEW, body="Rain.", scope=Scope.RELEASE, sources=provenance("a")),
            Text(kind=TextKind.WIKI, body="Bio.", scope=Scope.ARTIST, sources=provenance("a")),
        ],
        "relations": [
            Relation(
                kind=RelationKind.SIMILAR,
                target=target,
                scope=Scope.ARTIST,
                sources=provenance("a"),
            ),
            Relation(
                kind=RelationKind.LABEL,
                target=target,
                scope=Scope.RELEASE,
                sources=provenance("a"),
            ),
        ],
        "links": [
            Link(
                service="spotify",
                url="https://open.spotify.com/track/1",
                target=LinkTarget.TRACK,
                sources=provenance("a"),
            ),
            Link(
                service="spotify",
                url="https://open.spotify.com/album/1/",
                target=LinkTarget.ALBUM,
                sources=provenance("a"),
            ),
        ],
        "tags": [
            Tag(name="dubstep", kind=TagKind.GENRE, scope=Scope.ARTIST, sources=provenance("a")),
            Tag(name="2-step", kind=TagKind.STYLE, scope=Scope.RELEASE, sources=provenance("a")),
        ],
    }
    facts_b = {
        "credits": [
            Credit(role="producer", name="burial", scope=Scope.RECORDING, sources=provenance("b")),
        ],
        "links": [
            Link(
                service="spotify",
                url="https://www.open.spotify.com/album/1",
                target=LinkTarget.ALBUM,
                sources=provenance("b"),
            ),
        ],
        "tags": [Tag(name="2 Step", scope=Scope.RELEASE, weight=0.2, sources=provenance("b"))],
    }

    dossier = merge(
        query,
        [partial("a", record, **facts_a), partial("b", record, **facts_b)],
        generated_at=NOW,
    )

    assert [c.role for c in dossier.credits] == ["Mastered By", "Producer"]
    assert len(dossier.credits[1].sources) == 2
    assert [t.kind for t in dossier.texts] == [TextKind.REVIEW, TextKind.USER, TextKind.WIKI]
    assert [r.kind for r in dossier.relations] == [RelationKind.LABEL, RelationKind.SIMILAR]
    assert [link.target for link in dossier.links] == [LinkTarget.ALBUM, LinkTarget.TRACK]
    assert len(dossier.links[0].sources) == 2
    assert [(t.name, t.weight) for t in dossier.tags] == [("2-step", 0.2), ("dubstep", None)]


def test_adapter_errors_are_passed_through() -> None:
    failure = AdapterError(source="discogs", kind=ErrorKind.TIMEOUT, reason="no answer in 10 s")
    blocked = AdapterError(source="bandcamp", kind=ErrorKind.BLOCKED, reason="challenge page")

    dossier = merge(
        TRACK,
        [partial("bandcamp", None, errors=[blocked])],
        [failure],
        generated_at=NOW,
    )

    assert dossier.errors == [failure, blocked]


@pytest.mark.parametrize("kind", [EntityKind.TRACK, EntityKind.ALBUM])
def test_empty_merge(kind: EntityKind) -> None:
    query = text_query("A - B", kind)

    dossier = merge(query, [], generated_at=NOW)

    assert not dossier.found
    assert dossier.identity.kind is kind


def test_scores_without_body_are_kept_apart_by_publication_and_rating() -> None:
    def score(publication: str, value: float, source: str = "wikipedia") -> Text:
        return Text(
            kind=TextKind.REVIEW,
            body="",
            publication=publication,
            rating=Rating(value=value, scale=5),
            scope=Scope.RECORDING,
            sources=provenance(source),
        )

    texts = [score("AllMusic", 4.5), score("Q", 5), score("AllMusic", 4)]
    other = [score("allmusic", 4.5, "lastfm")]

    dossier = merge(
        TRACK,
        [
            partial("wikipedia", candidate(), texts=texts),
            partial("lastfm", candidate(), texts=other),
        ],
        generated_at=NOW,
    )

    assert [(t.publication, t.rating.value if t.rating else None) for t in dossier.texts] == [
        ("AllMusic", 4.5),
        ("Q", 5),
        ("AllMusic", 4),
    ]
    assert [p.source for p in dossier.texts[0].sources] == ["wikipedia", "lastfm"]


def cover(artist: str | None, source: str, **target: object) -> Relation:
    return Relation(
        kind=RelationKind.COVERED_BY,
        target=Entity.model_validate(
            {"type": "recording", "name": "Missing", "artist": artist} | target,
        ),
        scope=Scope.WORK,
        sources=provenance(source),
    )


def test_relations_of_one_target_merge_and_fill_the_target() -> None:
    partials = [
        partial(
            "musicbrainz",
            candidate(),
            relations=[cover("Todd Terry", "musicbrainz", ids={IdKind.MUSICBRAINZ_RECORDING: "r"})],
        ),
        partial(
            "secondhandsongs",
            None,
            relations=[
                cover("todd terry", "secondhandsongs", date="1995", url="https://shs.example/1"),
                cover("Someone Else", "secondhandsongs"),
            ],
        ),
    ]

    relations = merge(TRACK, partials, generated_at=NOW).relations

    assert len(relations) == 2
    merged = relations[0]
    assert [p.source for p in merged.sources] == ["musicbrainz", "secondhandsongs"]
    assert merged.target.artist == "Todd Terry"
    assert (merged.target.date, merged.target.url) == ("1995", "https://shs.example/1")
    assert merged.target.ids == {IdKind.MUSICBRAINZ_RECORDING: "r"}


@pytest.mark.parametrize("reverse", [False, True])
def test_similarity_observations_survive_merge_and_trim(reverse: bool) -> None:
    lastfm = SimilarityObservation(
        provenance=Provenance(source="lastfm", url="https://www.last.fm/music/Band"),
        score=0.0,
        rank=3,
    )
    listenbrainz = SimilarityObservation(
        provenance=Provenance(source="listenbrainz", url="https://listenbrainz.org/track/seed/"),
        score=0.12345678912345,
        rank=7,
    )

    def lead(name: str, observation: SimilarityObservation, note: str | None = None) -> Relation:
        return Relation(
            kind=RelationKind.SIMILAR,
            target=Entity(type=EntityType.RECORDING, name=name, artist="Band"),
            scope=Scope.RECORDING,
            note=note,
            sources=[observation.provenance],
            similarity_observations=[observation],
        )

    feeds = [
        ("lastfm", lastfm, "match 0.00"),
        ("listenbrainz", listenbrainz, None),
    ]
    if reverse:
        feeds.reverse()

    partials = [
        partial(
            source,
            None,
            relations=[
                lead("Shared", observation, note),
                lead("Shared", observation, note),
                lead(source, observation),
            ],
        )
        for source, observation, note in feeds
    ]
    dossier = merge(TRACK, partials, generated_at=NOW)

    assert [relation.target.name for relation in dossier.relations] == [
        "Shared",
        feeds[0][0],
        feeds[1][0],
    ]
    request = Request(
        query=TRACK,
        relations=(RelationLimit(kind=RelationKind.SIMILAR, per_source=1),),
    )
    trimmed = trim(dossier, request)
    assert [relation.target.name for relation in trimmed.relations] == ["Shared", feeds[1][0]]
    merged = trimmed.relations[0]
    assert merged.note == feeds[0][2]
    assert merged.similarity_observations == [observation for _, observation, _ in feeds]
    assert Dossier.model_validate_json(trimmed.model_dump_json()) == trimmed


def test_broadcasts_on_other_dates_stay_apart() -> None:
    def broadcast(date: str, source: str) -> Relation:
        return Relation(
            kind=RelationKind.BROADCAST,
            target=Entity(type=EntityType.BROADCAST, name="KEXP: Variety Mix", date=date),
            scope=Scope.RECORDING,
            sources=provenance(source),
        )

    relations = merge(
        TRACK,
        [
            partial("kexp", None, relations=[broadcast("2026-09-15", "kexp")]),
            partial("other", None, relations=[broadcast("2026-09-15", "other")]),
            partial("kexp2", None, relations=[broadcast("2025-01-02", "kexp2")]),
        ],
        generated_at=NOW,
    ).relations

    assert [(r.target.date, len(r.sources)) for r in relations] == [
        ("2026-09-15", 2),
        ("2025-01-02", 1),
    ]


def test_metrics_stay_per_source() -> None:
    def metric(source: str, value: float, scope: Scope = Scope.RECORDING) -> Metric:
        return Metric(kind=MetricKind.LISTENS, value=value, scope=scope, sources=provenance(source))

    metrics = merge(
        TRACK,
        [
            partial("listenbrainz", candidate(), metrics=[metric("listenbrainz", 10)]),
            partial(
                "lastfm",
                candidate(),
                metrics=[metric("lastfm", 99, Scope.ARTIST), metric("lastfm", 20)],
            ),
            partial("other", candidate(title="Missing (Live)"), metrics=[metric("other", 5)]),
        ],
        generated_at=NOW,
    ).metrics

    assert [(m.sources[0].source, m.value, m.scope) for m in metrics] == [
        ("listenbrainz", 10, Scope.RECORDING),
        ("lastfm", 20, Scope.RECORDING),
        ("lastfm", 99, Scope.ARTIST),
    ]


def test_bpm_and_key_agree_or_disagree_across_sources() -> None:
    partials = [
        partial("beatport", candidate(bpm=124, key="A Minor")),
        partial("discogs", candidate(bpm=124.2, key="8A")),
        partial("other", candidate(bpm=125, key="Am")),
    ]

    identity = merge(TRACK, partials, generated_at=NOW).identity

    assert isinstance(identity, RecordIdentity)
    assert identity.bpm is not None
    assert (identity.bpm.value, len(identity.bpm.sources)) == (124.0, 2)
    assert identity.key is not None
    assert (identity.key.value, len(identity.key.sources)) == ("A Minor", 3)
    [bpm_conflict] = [d for d in identity.discrepancies if d.field == "bpm"]
    assert [(v.value, [p.source for p in v.sources]) for v in bpm_conflict.values] == [
        ("124", ["beatport", "discogs"]),
        ("125", ["other"]),
    ]


def test_unknown_key_notation_is_kept_as_text() -> None:
    partials = [partial("a", candidate(key="Dorian")), partial("b", candidate(key="E Minor"))]

    identity = merge(TRACK, partials, generated_at=NOW).identity

    assert isinstance(identity, RecordIdentity)
    assert identity.key is not None
    assert [d.field for d in identity.discrepancies] == ["key"]
    assert identity.bpm is None


def test_extended_mix_is_not_merged_into_the_original_mix() -> None:
    query = text_query("Artist - Track (Original Mix)", EntityKind.TRACK)
    original = RecordCandidate(artist="Artist", title="Track", bpm=124)
    extended = RecordCandidate(
        artist="Artist",
        title="Track (Extended Mix)",
        bpm=124,
        url="https://www.beatport.com/track/track/2",
    )
    partials = [
        partial("musicbrainz", original),
        partial("beatport", extended, tags=[tag("Deep House", "beatport")]),
    ]

    dossier = merge(query, partials, generated_at=NOW)

    assert isinstance(dossier.identity, RecordIdentity)
    assert dossier.identity.title is not None
    assert [source.source for source in dossier.identity.title.sources] == ["musicbrainz"]
    assert dossier.tags == []
    [relation] = dossier.relations
    assert (relation.kind, relation.note) == (RelationKind.OTHER_VERSION, "extended: Extended Mix")
    [conflict] = dossier.identity.discrepancies
    assert conflict.field == "version"


PRESS = (
    "This is the second full-length release on Hyperdub from the UK's mysterious and "
    "much-acclaimed Burial. Of all the artists past and present who claim to let their "
    "music do their talking for them, Burial is one of the elite band of whom this truly "
    "is the case."
)


def copy(kind: TextKind, body: str, source: str, **fields: object) -> Text:
    values: dict[str, object] = {
        "kind": kind,
        "body": body,
        "scope": Scope.RELEASE,
        "sources": provenance(source),
    }
    return Text.model_validate(values | fields)


def merged_texts(*texts: Text) -> list[Text]:
    partials = [partial(t.sources[0].source, candidate(), texts=[t]) for t in texts]
    return merge(TRACK, partials, generated_at=NOW).texts


def test_one_press_text_from_two_shops_appears_once_with_both_sources() -> None:
    texts = merged_texts(
        copy(TextKind.SHOP, PRESS, "soundohm", publication="Soundohm"),
        copy(TextKind.SHOP, PRESS.replace("'", "\u2019"), "juno", publication="Juno"),
    )

    assert len(texts) == 1
    assert texts[0].publication == "Soundohm"
    assert [p.source for p in texts[0].sources] == ["soundohm", "juno"]


def test_a_shortened_copy_merges_into_the_full_text() -> None:
    texts = merged_texts(
        copy(TextKind.SHOP, PRESS[:180] + "…", "soundohm"),
        copy(TextKind.SHOP, PRESS, "juno", author="Staff"),
    )

    assert [(t.body, t.author) for t in texts] == [(PRESS, "Staff")]
    assert [p.source for p in texts[0].sources] == ["soundohm", "juno"]


def test_a_copy_with_an_extra_line_merges() -> None:
    texts = merged_texts(
        copy(TextKind.SHOP, PRESS + "\nTracklist: Archangel, Near Dark.", "hardwax"),
        copy(TextKind.SHOP, "Burial returns. " + PRESS, "phonica"),
    )

    assert len(texts) == 1
    assert texts[0].body.endswith("Near Dark.")
    assert [p.source for p in texts[0].sources] == ["hardwax", "phonica"]


def test_a_shop_copy_of_a_label_text_is_a_label_text() -> None:
    texts = merged_texts(
        copy(TextKind.SHOP, PRESS, "soundohm", publication="Soundohm"),
        copy(TextKind.LABEL, PRESS, "bandcamp", author="Hyperdub"),
    )

    assert [(t.kind, t.author, t.publication) for t in texts] == [
        (TextKind.LABEL, "Hyperdub", "Soundohm"),
    ]


def test_short_or_unrelated_texts_stay_apart() -> None:
    texts = merged_texts(
        copy(TextKind.SHOP, "Timeless definition of leftfield UKG, a modern classic", "hardwax"),
        copy(TextKind.SHOP, "Timeless definition of leftfield UKG", "phonica"),
        copy(TextKind.REVIEW, PRESS, "wikipedia"),
        copy(TextKind.SHOP, PRESS, "soundohm"),
        copy(TextKind.SHOP, "", "juno", publication="Juno"),
    )

    assert [(t.kind, len(t.sources)) for t in texts] == [
        (TextKind.REVIEW, 1),
        (TextKind.SHOP, 1),
        (TextKind.SHOP, 1),
        (TextKind.SHOP, 1),
        (TextKind.SHOP, 1),
    ]


def test_review_score_merges_and_rejected_links_do_not_leak() -> None:
    query = AlbumQuery(artist="Radiohead", title="OK Computer")
    candidate = RecordCandidate(kind=EntityKind.ALBUM, artist="Radiohead", title="OK Computer")
    source = Provenance(source="allmusic", url="https://www.allmusic.com/album/ok-computer")
    wiki = Provenance(source="wikipedia", url="https://en.wikipedia.org/wiki/OK_Computer")
    review = Text(
        kind=TextKind.REVIEW,
        body="A textured guitar record.",
        publication="AllMusic",
        rating=Rating(value=4.5, scale=5),
        scope=Scope.RELEASE_GROUP,
        sources=[source],
    )
    score = review.model_copy(update={"body": "", "sources": [wiki]})
    other = RecordCandidate(kind=EntityKind.ALBUM, artist="Radiohead", title="OK Computer (Live)")
    dossier = merge(
        query,
        [
            Partial(source="wikipedia", candidate=candidate, texts=[score]),
            Partial(source="allmusic", candidate=candidate, texts=[review]),
            Partial(
                source="albumoftheyear",
                candidate=other,
                review_links=[ReviewLink(url="https://pitchfork.com/other", sources=[source])],
            ),
        ],
        generated_at=datetime(2026, 11, 14, tzinfo=UTC),
    )
    assert len(dossier.texts) == 1
    assert {item.source for item in dossier.texts[0].sources} == {"wikipedia", "allmusic"}
    assert dossier.review_links == []


def test_same_link_keeps_a_preview_that_a_later_source_gives() -> None:
    url = "https://artist.bandcamp.com/track/missing"
    preview = "https://t4.bcbits.com/stream/x/mp3-128/1"
    partials = [
        partial(
            "musicbrainz",
            candidate(),
            links=[
                Link(
                    service="bandcamp",
                    url=url,
                    target=LinkTarget.TRACK,
                    sources=provenance("musicbrainz"),
                ),
            ],
        ),
        partial(
            "bandcamp",
            candidate(),
            links=[
                Link(
                    service="bandcamp",
                    url=url + "/",
                    target=LinkTarget.TRACK,
                    preview_url=preview,
                    sources=provenance("bandcamp"),
                ),
            ],
        ),
    ]

    [link] = merge(TRACK, partials, generated_at=NOW).links

    assert link.preview_url == preview
    assert [source.source for source in link.sources] == ["musicbrainz", "bandcamp"]


def artist_partial(source: str, **fields: object) -> Partial:
    values: dict[str, object] = {"name": "Aphex Twin"}
    return Partial(source=source, candidate=ArtistCandidate.model_validate(values | fields))


def test_artist_identity_agrees_on_fields_and_records_disputes() -> None:
    query = ArtistQuery(name="Aphex Twin")
    partials = [
        artist_partial(
            "musicbrainz",
            type=ArtistType.PERSON,
            country="GB",
            begin="1971-08-18",
            disambiguation="Richard D. James",
            ids={IdKind.MUSICBRAINZ_ARTIST: "f22942a1"},
        ),
        artist_partial("discogs", country="gb", begin="1971", ids={IdKind.DISCOGS_ARTIST: "45"}),
        artist_partial("lastfm", type=ArtistType.GROUP, country="IE"),
    ]

    dossier = merge(query, partials, generated_at=NOW)

    identity = dossier.identity
    assert isinstance(identity, ArtistIdentity)
    assert dossier.found
    assert identity.name is not None
    assert {p.source for p in identity.name.sources} == {"musicbrainz", "discogs", "lastfm"}
    assert identity.begin is not None
    assert identity.begin.value == "1971-08-18"
    assert identity.country is not None
    assert identity.country.value == "GB"
    assert identity.type is not None
    assert identity.type.value is ArtistType.PERSON
    assert identity.disambiguation is not None
    assert identity.end is None
    assert {i.kind for i in identity.external_ids} == {
        IdKind.MUSICBRAINZ_ARTIST,
        IdKind.DISCOGS_ARTIST,
    }
    assert [d.field for d in identity.discrepancies] == ["country", "type"]


def test_namesake_with_another_id_is_no_match() -> None:
    query = UnresolvedQuery(url="https://musicbrainz.org/artist/f22942a1")
    partials = [
        artist_partial("musicbrainz", ids={IdKind.MUSICBRAINZ_ARTIST: "f22942a1"}),
        artist_partial("listenbrainz", ids={IdKind.MUSICBRAINZ_ARTIST: "other"}),
        artist_partial("lastfm", name="Aphex Twin"),
    ]

    dossier = merge(query, partials, generated_at=NOW)

    assert isinstance(dossier.identity, ArtistIdentity)
    assert dossier.identity.name is not None
    assert {p.source for p in dossier.identity.name.sources} == {"musicbrainz", "lastfm"}
    [error] = dossier.errors
    assert (error.source, error.kind) == ("listenbrainz", ErrorKind.NO_MATCH)
    assert "'Aphex Twin'" in error.reason


def test_name_query_uses_ids_from_the_first_matching_candidate() -> None:
    query = LabelQuery(name="Warp")
    for_source = [
        ("other", "Unrelated", "9"),
        ("musicbrainz", "Warp", "23528"),
        ("discogs", "Warp Records", "23528"),
        ("namesake", "Warp", "1038614"),
    ]
    partials = [
        Partial(
            source=source,
            candidate=LabelCandidate(name=name, ids={IdKind.DISCOGS_LABEL: discogs_id}),
        )
        for source, name, discogs_id in for_source
    ]

    dossier = merge(query, partials, generated_at=NOW)

    assert [(error.source, error.kind) for error in dossier.errors] == [
        ("other", ErrorKind.NO_MATCH),
        ("namesake", ErrorKind.NO_MATCH),
    ]
    assert [external.value for external in dossier.identity.external_ids] == ["23528"]


def test_candidates_of_another_family_do_not_match() -> None:
    record = partial("musicbrainz", candidate("Selected Ambient Works 85-92"))
    label = Partial(source="discogs", candidate=LabelCandidate(name="Warp"))

    by_name = merge(LabelQuery(name="Warp"), [record, label], generated_at=NOW)
    by_url = merge(UnresolvedQuery(url="https://example.org/x"), [label, record], generated_at=NOW)

    assert [(e.source, e.kind) for e in by_name.errors] == [("musicbrainz", ErrorKind.NO_MATCH)]
    assert isinstance(by_name.identity, LabelIdentity)
    assert by_name.identity.name is not None
    assert by_name.identity.name.value == "Warp"
    assert [(e.source, e.kind) for e in by_url.errors] == [("musicbrainz", ErrorKind.NO_MATCH)]
    assert isinstance(by_url.identity, LabelIdentity)


def test_label_identity_without_candidates_is_not_found() -> None:
    dossier = merge(LabelQuery(name="Warp"), [Partial(source="discogs")], generated_at=NOW)

    assert isinstance(dossier.identity, LabelIdentity)
    assert not dossier.found


def test_artist_facts_rank_the_artist_scope_and_pages_first() -> None:
    sources = provenance("lastfm")
    facts = {
        "tags": [
            Tag(name="idm", scope=Scope.RELEASE, sources=sources),
            Tag(name="electronic", scope=Scope.ARTIST, sources=sources),
        ],
        "links": [
            Link(
                service="spotify",
                url="https://s/album/1",
                target=LinkTarget.ALBUM,
                sources=sources,
            ),
            Link(
                service="spotify",
                url="https://s/artist/1",
                target=LinkTarget.ARTIST,
                sources=sources,
            ),
        ],
    }
    lastfm = artist_partial("lastfm").model_copy(update=facts)

    dossier = merge(ArtistQuery(name="Aphex Twin"), [lastfm], generated_at=NOW)

    assert [t.name for t in dossier.tags] == ["electronic", "idm"]
    assert [link.target for link in dossier.links] == [LinkTarget.ARTIST, LinkTarget.ALBUM]


def test_label_facts_rank_the_label_scope_first() -> None:
    sources = provenance("discogs")
    tags = [
        Tag(name="ambient", scope=Scope.ARTIST, sources=sources),
        Tag(name="electronic", scope=Scope.LABEL, sources=sources),
    ]
    label = Partial(source="discogs", candidate=LabelCandidate(name="Warp"), tags=tags)

    dossier = merge(LabelQuery(name="Warp"), [label], generated_at=NOW)

    assert [t.name for t in dossier.tags] == ["electronic", "ambient"]


def image(
    url: str,
    source: str,
    kind: ArtworkKind = ArtworkKind.FRONT,
    size: int | None = None,
    scope: Scope = Scope.RELEASE,
    **fields: object,
) -> Artwork:
    return Artwork.model_validate(
        {
            "kind": kind,
            "url": url,
            "width": size,
            "height": size,
            "scope": scope,
            "sources": provenance(source),
        }
        | fields,
    )


def test_artwork_from_every_source_is_kept_and_one_url_merges() -> None:
    partials = [
        partial("musicbrainz", candidate(), artwork=[image("https://img/a", "musicbrainz")]),
        partial(
            "deezer",
            candidate(),
            artwork=[
                image("https://IMG/a/", "deezer", size=1000, thumbnail_url="https://img/a-250"),
                image("https://img/b", "deezer", size=500),
            ],
        ),
    ]

    artwork = merge(TRACK, partials, generated_at=NOW).artwork

    assert [(i.url, i.width, i.thumbnail_url) for i in artwork] == [
        ("https://img/a", 1000, "https://img/a-250"),
        ("https://img/b", 500, None),
    ]
    assert [s.source for s in artwork[0].sources] == ["musicbrainz", "deezer"]


def test_merged_artwork_keeps_the_size_of_the_first_source_that_knows_it() -> None:
    partials = [
        partial("spotify", candidate(), artwork=[image("https://img/a", "spotify", size=640)]),
        partial("deezer", candidate(), artwork=[image("https://img/a", "deezer", size=1000)]),
    ]

    [merged] = merge(TRACK, partials, generated_at=NOW).artwork

    assert (merged.width, merged.height) == (640, 640)


def test_artwork_is_ordered_by_kind_scope_and_known_size() -> None:
    partials = [
        partial(
            "discogs",
            candidate(),
            artwork=[
                image("https://img/back", "discogs", ArtworkKind.BACK, 600),
                image("https://img/unknown", "discogs"),
                image("https://img/artist", "discogs", ArtworkKind.ARTIST, 600, Scope.ARTIST),
                image("https://img/small", "discogs", size=300),
                image("https://img/large", "discogs", size=1200),
                image("https://img/group", "discogs", size=250, scope=Scope.RELEASE_GROUP),
            ],
        ),
    ]

    artwork = merge(TRACK, partials, generated_at=NOW).artwork

    assert [i.url.removeprefix("https://img/") for i in artwork] == [
        "large",
        "small",
        "unknown",
        "group",
        "back",
        "artist",
    ]


def test_a_zero_rating_scale_does_not_break_the_merge() -> None:
    query = text_query("Radiohead - OK Computer", EntityKind.ALBUM)
    candidate = RecordCandidate(kind=EntityKind.ALBUM, artist="Radiohead", title="OK Computer")
    source = Provenance(source="allmusic", url="https://www.allmusic.com/album/ok-computer")
    review = Text(
        kind=TextKind.REVIEW,
        body="A textured guitar record.",
        publication="AllMusic",
        rating=Rating(value=3, scale=0),
        scope=Scope.RELEASE_GROUP,
        sources=[source],
    )
    score = review.model_copy(update={"body": ""})
    dossier = merge(
        query,
        [Partial(source="allmusic", candidate=candidate, texts=[review, score])],
        generated_at=datetime(2026, 11, 14, tzinfo=UTC),
    )
    assert len(dossier.texts) == 2
