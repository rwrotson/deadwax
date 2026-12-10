import httpx
import pytest

from deadwax.core import (
    AlbumQuery,
    ArtworkKind,
    EntityKind,
    Hints,
    LookupContext,
    RecordKey,
    Scope,
)
from deadwax.sources import LookupConfig
from deadwax.sources._http import HttpResources
from deadwax.sources.adapters.itunes import ItunesAdapter
from deadwax.sources.adapters.itunes.models import Item
from deadwax.sources.adapters.itunes.parse import clean_url, partial, pick


def item(**fields: object) -> Item:
    return Item.model_validate({"wrapperType": "track", "artistName": "Radiohead"} | fields)


def test_clean_url() -> None:
    url = "https://music.apple.com/us/album/x/1?i=2&uo=4"

    assert clean_url(url) == "https://music.apple.com/us/album/x/1?i=2"
    assert clean_url(url, album=True) == "https://music.apple.com/us/album/x/1"


def test_pick_takes_the_earliest_matching_release() -> None:
    items = [
        item(trackName="Paranoid Android", releaseDate="2017-06-23T07:00:00Z", trackId=2),
        item(trackName="Paranoid Android", releaseDate="1997-05-21T07:00:00Z", trackId=1),
        item(trackName="Paranoid Android (Live)", releaseDate="1990-01-01T07:00:00Z", trackId=3),
        item(wrapperType="artist"),
    ]

    chosen = pick(RecordKey("Radiohead", "Paranoid Android", EntityKind.TRACK), items)

    assert chosen is not None
    assert chosen.track_id == 1


@pytest.mark.parametrize(
    ("fields", "kind"),
    [
        ({"trackName": "Paranoid Android"}, EntityKind.TRACK),
        ({"wrapperType": "collection", "collectionName": "OK Computer"}, EntityKind.ALBUM),
        ({"wrapperType": "artist"}, None),
    ],
)
def test_item_kinds(fields: dict[str, object], kind: EntityKind | None) -> None:
    assert item(**fields).kind is kind


def test_partial_without_urls_or_genre() -> None:
    found = partial(item(wrapperType="collection", collectionName="OK Computer"))

    assert found.candidate is not None
    assert found.candidate.kind is EntityKind.ALBUM
    assert found.candidate.ids == {}
    assert found.links == []
    assert found.tags == []


ARTWORK = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/x/cover.jpg/100x100bb.jpg"
BASE = ARTWORK.removesuffix("/100x100bb.jpg")


@pytest.mark.parametrize(("minimum", "size"), [(None, 3000), (800, 800)])
def test_partial_rewrites_the_artwork_size(minimum: int | None, size: int) -> None:
    found = partial(item(trackName="Reckoner", artworkUrl100=ARTWORK), minimum)

    [cover] = found.artwork
    assert cover.kind is ArtworkKind.FRONT
    assert cover.url == f"{BASE}/{size}x{size}bb.jpg"
    assert cover.thumbnail_url == f"{BASE}/600x600bb.jpg"
    assert cover.scope is Scope.RELEASE


def test_partial_skips_artwork_of_an_unknown_shape() -> None:
    found = partial(item(trackName="Reckoner", artworkUrl100="https://img/cover.jpg"))

    assert found.artwork == []


REISSUE = {
    "wrapperType": "collection",
    "collectionName": "OK Computer",
    "artistName": "Radiohead",
    "releaseDate": "2017-06-23T07:00:00Z",
    "collectionId": 2,
}
ORIGINAL = REISSUE | {"releaseDate": "1997-05-21T07:00:00Z", "collectionId": 1}


@pytest.mark.parametrize(("year", "chosen"), [(None, "1"), (2017, "2"), (1980, "1")])
@pytest.mark.asyncio
async def test_album_search_prefers_the_hinted_year(year: int | None, chosen: str) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [REISSUE, ORIGINAL]})

    resources = HttpResources(transport=httpx.MockTransport(handler))
    adapter = ItunesAdapter(LookupConfig(), resources)
    query = AlbumQuery(artist="Radiohead", title="OK Computer", year=year)

    found = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    assert found.candidate is not None
    assert list(found.candidate.ids.values()) == [chosen]


def test_hints_do_not_drop_the_only_match() -> None:
    reference = RecordKey("Radiohead", "OK Computer", EntityKind.ALBUM, hints=Hints(year=1980))

    assert pick(reference, [Item.model_validate(REISSUE)]) is not None


def test_track_pick_ranks_by_album_and_length() -> None:
    items = [
        item(trackName="Reckoner", collectionName="Hits", trackTimeMillis=100000, trackId=1),
        item(trackName="Reckoner", collectionName="In Rainbows", trackId=2),
        item(trackName="Reckoner", trackTimeMillis=290000, trackId=3),
    ]

    def picked(hints: Hints) -> int | None:
        found = pick(RecordKey("Radiohead", "Reckoner", EntityKind.TRACK, hints=hints), items)
        return None if found is None else found.track_id

    assert picked(Hints()) == 1
    assert picked(Hints(albums=("In Rainbows",))) == 2
    assert picked(Hints(duration=290)) == 3
