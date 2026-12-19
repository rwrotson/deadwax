from uyedig.sources._adapter import HttpAdapter
from uyedig.sources._http import HttpResources
from uyedig.sources.adapters.albumoftheyear import AlbumOfTheYearAdapter
from uyedig.sources.adapters.allmusic import AllMusicAdapter
from uyedig.sources.adapters.bandcamp import BandcampAdapter
from uyedig.sources.adapters.beatport import BeatportAdapter
from uyedig.sources.adapters.bleep import BleepAdapter
from uyedig.sources.adapters.boomkat import BoomkatAdapter
from uyedig.sources.adapters.deezer import DeezerAdapter
from uyedig.sources.adapters.discogs import DiscogsAdapter
from uyedig.sources.adapters.forcedexposure import ForcedExposureAdapter
from uyedig.sources.adapters.genius import GeniusAdapter
from uyedig.sources.adapters.hardwax import HardWaxAdapter
from uyedig.sources.adapters.itunes import ItunesAdapter
from uyedig.sources.adapters.juno import JunoAdapter
from uyedig.sources.adapters.kexp import KexpAdapter
from uyedig.sources.adapters.lastfm import LastfmAdapter
from uyedig.sources.adapters.listenbrainz import ListenBrainzAdapter
from uyedig.sources.adapters.musicbrainz import MusicBrainzAdapter
from uyedig.sources.adapters.norman import NormanAdapter
from uyedig.sources.adapters.nts import NtsAdapter
from uyedig.sources.adapters.odesli import OdesliAdapter
from uyedig.sources.adapters.phonica import PhonicaAdapter
from uyedig.sources.adapters.pitchfork import PitchforkAdapter
from uyedig.sources.adapters.quietus import QuietusAdapter
from uyedig.sources.adapters.ra import ResidentAdvisorAdapter
from uyedig.sources.adapters.rateyourmusic import RateYourMusicAdapter
from uyedig.sources.adapters.secondhandsongs import SecondHandSongsAdapter
from uyedig.sources.adapters.soundcloud import SoundCloudAdapter
from uyedig.sources.adapters.soundohm import SoundohmAdapter
from uyedig.sources.adapters.spotify import SpotifyAdapter
from uyedig.sources.adapters.tracklists import TracklistsAdapter
from uyedig.sources.adapters.wfmu import WfmuAdapter
from uyedig.sources.adapters.whosampled import WhoSampledAdapter
from uyedig.sources.adapters.wikipedia import WikipediaAdapter
from uyedig.sources.adapters.youtube import YouTubeAdapter
from uyedig.sources.config import LookupConfig

# Order matters: the first ready adapter that resolves a URL query reads it first. Spotify
# reads its own URLs when it has credentials; without them MusicBrainz maps them.
ADAPTERS: tuple[type[HttpAdapter], ...] = (
    SpotifyAdapter,
    MusicBrainzAdapter,
    OdesliAdapter,
    ItunesAdapter,
    DeezerAdapter,
    DiscogsAdapter,
    BandcampAdapter,
    LastfmAdapter,
    WikipediaAdapter,
    ListenBrainzAdapter,
    SecondHandSongsAdapter,
    KexpAdapter,
    YouTubeAdapter,
    SoundCloudAdapter,
    BeatportAdapter,
    HardWaxAdapter,
    SoundohmAdapter,
    JunoAdapter,
    ForcedExposureAdapter,
    BleepAdapter,
    PhonicaAdapter,
    BoomkatAdapter,
    NormanAdapter,
    GeniusAdapter,
    AllMusicAdapter,
    AlbumOfTheYearAdapter,
    PitchforkAdapter,
    QuietusAdapter,
    ResidentAdvisorAdapter,
    NtsAdapter,
    WfmuAdapter,
    RateYourMusicAdapter,
    WhoSampledAdapter,
    TracklistsAdapter,
)


def build_adapters(config: LookupConfig, resources: HttpResources) -> list[HttpAdapter]:
    """Create every adapter with its settings and the shared HTTP resources."""
    return [adapter(config, resources) for adapter in ADAPTERS]
