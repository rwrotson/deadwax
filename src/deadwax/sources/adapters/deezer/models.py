from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    """Base for Deezer API answers; unknown fields are ignored."""

    model_config = ConfigDict(frozen=True, extra="ignore")


class Covers(ApiModel):
    """Cover renditions of an album: 250, 500, and 1000 pixels square."""

    cover_medium: str | None = None
    cover_big: str | None = None
    cover_xl: str | None = None


class Named(Covers):
    """Artist, genre, or album reference; an album reference may carry its covers."""

    id: int | None = None
    name: str | None = None
    title: str | None = None
    link: str | None = None


class Genres(ApiModel):
    """Genre list of an album."""

    data: list[Named] = []


class Track(ApiModel):
    """Track from an API answer or a page's embedded state."""

    id: int
    title: str
    isrc: str | None = None
    link: str | None = None
    preview: str | None = None
    release_date: str | None = None
    duration: float | None = None
    artist: Named
    album: Named | None = None


class Album(Covers):
    """Album from an API answer or a page's embedded state."""

    id: int
    title: str
    upc: str | None = None
    link: str | None = None
    label: str | None = None
    release_date: str | None = None
    record_type: str | None = None
    artist: Named
    genres: Genres = Genres()


class TrackSearch(ApiModel):
    """Answer of a track search."""

    data: list[Track] = []
    total: int = 0


class AlbumSearch(ApiModel):
    """Answer of an album search."""

    data: list[Album] = []
    total: int = 0


class ApiError(ApiModel):
    """Error an API answer reports instead of data."""

    type: str
    message: str
    code: int


class ErrorBody(ApiModel):
    """API answer, which reports an error instead of data when `error` is set."""

    error: ApiError | None = None
