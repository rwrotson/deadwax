# API Reference

The pages below are generated from public objects in `src/uyedig/`. Names exported from `uyedig` are the supported public API; `uyedig.logs` is supported for applications that install the `logs` extra.

| Module | Purpose |
|--------|---------|
| `uyedig.core.errors` | Define the library error hierarchy |
| `uyedig.core.events` | Emit structured trace events with fields bound by scope |
| `uyedig.core.query` | Parse 'Artist - Title' text into a query and match URLs against service rules |
| `uyedig.core.models` | Define the dossier, its facts, provenance, and adapter results |
| `uyedig.core.normalize` | Build comparison keys for names, titles, and codes |
| `uyedig.core.versions` | Detect remix, live, demo, remaster, and other versions in titles |
| `uyedig.core.matching` | Compare record candidates, versions, and numbered album titles |
| `uyedig.core.merge` | Combine adapter results into a dossier with discrepancies |
| `uyedig.core.adapter` | Define the adapter protocol, source status, and lookup context |
| `uyedig.core.request` | Define a request: the record and the facts wanted about it |
| `uyedig.core.select` | Trim a dossier to the facts a request asked for |
| `uyedig.core.deadline` | Give each adapter call a time budget it can read and pause |
| `uyedig.core.orchestrator` | Run adapters pass by pass, emit and replay checkpoints, and merge their results |
| `uyedig.sources.config` | Define the lookup configuration: HTTP, cache, and each source's settings with its defaults |
| `uyedig.sources.client` | Keep HTTP resources across lookups and run each requested lookup |
| `uyedig.sources.lookup` | Describe the sources and look a query up with a client for one call |
| `uyedig.sources.registry` | List the adapters in resolver order and build them |
| `uyedig.sources.services` | Service catalogue of hosts and URL rules; parse record page URLs into queries |
| `uyedig.sources.adapters.musicbrainz.adapter` | Find recordings and release groups in MusicBrainz |
| `uyedig.sources.adapters.musicbrainz.parse` | Turn MusicBrainz responses into identity and facts |
| `uyedig.sources.adapters.musicbrainz.models` | Model MusicBrainz web service responses |
| `uyedig.sources.adapters.itunes.adapter` | Find Apple Music links and previews with the iTunes Search API |
| `uyedig.sources.adapters.itunes.parse` | Turn iTunes Search responses into identity and facts |
| `uyedig.sources.adapters.itunes.models` | Model iTunes Search responses |
| `uyedig.sources.adapters.deezer.adapter` | Find Deezer links, ISRCs and barcodes with the Deezer API |
| `uyedig.sources.adapters.deezer.parse` | Turn Deezer responses into identity and facts |
| `uyedig.sources.adapters.deezer.models` | Model Deezer responses |
| `uyedig.sources.adapters.odesli.adapter` | Read links on all platforms from the song.link page of a streaming link |
| `uyedig.sources.adapters.odesli.parse` | Turn song.link responses into identity and facts |
| `uyedig.sources.adapters.odesli.models` | Model song.link responses |
| `uyedig.sources.adapters.discogs.adapter` | Read masters, releases, versions, artists, and labels through the Discogs API |
| `uyedig.sources.adapters.discogs.parse` | Turn Discogs responses into identity and facts |
| `uyedig.sources.adapters.discogs.models` | Model Discogs API responses |
| `uyedig.sources.adapters.bandcamp.adapter` | Find and read Bandcamp album and track pages |
| `uyedig.sources.adapters.bandcamp.parse` | Read Bandcamp page data, JSON-LD, search results, and label pages |
| `uyedig.sources.adapters.bandcamp.models` | Model Bandcamp page data and API responses |
| `uyedig.sources.adapters.lastfm.adapter` | Read tracks, albums, tags, and similar items from Last.fm (API key) |
| `uyedig.sources.adapters.lastfm.parse` | Turn Last.fm responses into tags, texts, and relations |
| `uyedig.sources.adapters.lastfm.models` | Model Last.fm API responses |
| `uyedig.sources.adapters.wikipedia.adapter` | Read the Wikidata item and its Wikipedia articles |
| `uyedig.sources.adapters.wikipedia.parse` | Turn Wikidata statements, article sections, and ratings templates into facts |
| `uyedig.sources.adapters.wikipedia.models` | Model Wikidata and MediaWiki API responses |
| `uyedig.sources.adapters.listenbrainz.adapter` | Read listen counts, similar recordings and artists, and CritiqueBrainz reviews by MBID |
| `uyedig.sources.adapters.listenbrainz.parse` | Turn ListenBrainz and CritiqueBrainz responses into metrics, relations, and texts |
| `uyedig.sources.adapters.listenbrainz.models` | Model ListenBrainz and CritiqueBrainz API responses |
| `uyedig.sources.adapters.secondhandsongs.adapter` | Read originals, covers, adaptations, and writers of a song from SecondHandSongs |
| `uyedig.sources.adapters.secondhandsongs.parse` | Turn SecondHandSongs responses into identity, credits, and relations |
| `uyedig.sources.adapters.secondhandsongs.models` | Model SecondHandSongs API responses |
| `uyedig.sources.adapters.kexp.adapter` | Read plays of a record on KEXP with programs, hosts, and comments |
| `uyedig.sources.adapters.kexp.parse` | Turn KEXP plays into broadcast relations and host texts |
| `uyedig.sources.adapters.kexp.models` | Model KEXP API responses |
| `uyedig.sources.adapters.nts.adapter` | Read NTS episodes and their tracklists |
| `uyedig.sources.adapters.nts.parse` | Turn NTS responses into identity and facts |
| `uyedig.sources.adapters.nts.models` | Model NTS API responses |
| `uyedig.sources.adapters.wfmu.adapter` | Read WFMU playlists and DJ comments |
| `uyedig.sources.adapters.wfmu.parse` | Turn WFMU responses into identity and facts |
| `uyedig.sources.adapters.spotify.adapter` | Read tracks and albums from the Spotify Web API (client credentials) |
| `uyedig.sources.adapters.spotify.parse` | Turn Spotify responses into identity, metrics, and links |
| `uyedig.sources.adapters.spotify.models` | Model Spotify Web API responses |
| `uyedig.sources.adapters.youtube.adapter` | Find links to uploads of a record on YouTube (API key) |
| `uyedig.sources.adapters.youtube.parse` | Turn YouTube Data API responses into identity and facts |
| `uyedig.sources.adapters.youtube.models` | Model YouTube Data API responses |
| `uyedig.sources.adapters.genius.adapter` | Read Genius song descriptions, annotations, credits, relations, and lyrics |
| `uyedig.sources.adapters.genius.parse` | Turn Genius responses into identity and facts |
| `uyedig.sources.adapters.genius.models` | Model Genius API responses |
| `uyedig.sources.adapters.allmusic.adapter` | Read AllMusic reviews, tags, credits, and similar albums |
| `uyedig.sources.adapters.allmusic.parse` | Turn AllMusic responses into identity and facts |
| `uyedig.sources.adapters.albumoftheyear.adapter` | Read Album of the Year scores, genres, and review links |
| `uyedig.sources.adapters.albumoftheyear.parse` | Turn Album of the Year responses into identity and facts |
| `uyedig.sources.adapters.rateyourmusic.adapter` | Read Rate Your Music genres, ratings, charts, and reviews |
| `uyedig.sources.adapters.rateyourmusic.parse` | Turn Rate Your Music responses into identity and facts |
| `uyedig.sources.adapters.whosampled.adapter` | Read recording samples, covers, and remixes |
| `uyedig.sources.adapters.whosampled.parse` | Turn WhoSampled responses into identity and facts |
| `uyedig.sources.adapters.tracklists.adapter` | Read DJ sets containing a track |
| `uyedig.sources.adapters.tracklists.parse` | Turn 1001Tracklists responses into identity and facts |
| `uyedig.sources.adapters.pitchfork.adapter` | Read linked or searched Pitchfork reviews |
| `uyedig.sources.adapters.pitchfork.parse` | Turn Pitchfork responses into identity and facts |
| `uyedig.sources.adapters.quietus.adapter` | Read linked or searched The Quietus reviews |
| `uyedig.sources.adapters.quietus.parse` | Turn The Quietus responses into identity and facts |
| `uyedig.sources.adapters.ra.adapter` | Read linked Resident Advisor reviews and biographies |
| `uyedig.sources.adapters.ra.parse` | Turn Resident Advisor responses into identity and facts |
| `uyedig.sources.adapters.ra.models` | Model Resident Advisor GraphQL responses |
| `uyedig.sources.adapters.soundcloud.adapter` | Read uploads and their reposters from SoundCloud (client ID) |
| `uyedig.sources.adapters.soundcloud.parse` | Turn SoundCloud uploads into identity, tags, texts, metrics, relations, and links |
| `uyedig.sources.adapters.soundcloud.models` | Model SoundCloud API responses |
| `uyedig.sources.adapters.beatport.adapter` | Search Beatport and read track and release pages |
| `uyedig.sources.adapters.beatport.parse` | Turn Beatport page state into identity with tempo and key, tags, credits, and links |
| `uyedig.sources.adapters.beatport.models` | Model the tracks and releases of Beatport's page state |
| `uyedig.sources.adapters.hardwax.adapter` | Search Hard Wax's feed and read its product pages |
| `uyedig.sources.adapters.hardwax.parse` | Turn Hard Wax feeds and pages into identity, shop texts, genres, and links |
| `uyedig.sources.adapters.hardwax.models` | Model Hard Wax's JSON search feed |
| `uyedig.sources.adapters.soundohm.adapter` | Search Soundohm and read its product pages |
| `uyedig.sources.adapters.soundohm.parse` | Turn Soundohm pages into identity, shop texts, genres, and links |
| `uyedig.sources.adapters.juno.adapter` | Search Juno and read its product pages |
| `uyedig.sources.adapters.juno.parse` | Turn Juno pages into identity, shop texts, tags, relations, and links |
| `uyedig.sources.adapters.bleep.adapter` | Search Bleep and read release pages |
| `uyedig.sources.adapters.bleep.parse` | Extract Bleep descriptions and release details |
| `uyedig.sources.adapters.forcedexposure.adapter` | Search Forced Exposure and read product pages |
| `uyedig.sources.adapters.forcedexposure.parse` | Extract Forced Exposure label copy and release details |
| `uyedig.sources.adapters.phonica.adapter` | Search Phonica and read product pages |
| `uyedig.sources.adapters.phonica.parse` | Extract Phonica release facts and search results |
| `uyedig.sources.adapters.phonica.models` | Model Phonica search responses |
| `uyedig.sources.adapters.boomkat.adapter` | Search Boomkat and read release pages |
| `uyedig.sources.adapters.boomkat.parse` | Extract Boomkat descriptions and genres |
| `uyedig.sources.adapters.norman.adapter` | Read Norman Records product URLs |
| `uyedig.sources.adapters.norman.parse` | Extract Norman Records release identity and genres |
| `uyedig.logs.settings` | Define logging settings |
| `uyedig.logs.setup` | Configure console and file logging for applications |
| `uyedig.logs.runs` | Journal each lookup run to its own event file and an index of runs |
| `uyedig.cli.settings` | Load command settings from the environment |
| `uyedig.cli.text` | Format ratings, versions, relation details, and source access as plain text |
| `uyedig.cli.markdown` | Render a dossier as Markdown |
| `uyedig.cli.render` | Print dossiers and sources as rich text, JSON, or Markdown |
| `uyedig.cli.render_runs` | Print the run journal as a list and a timeline |
| `uyedig.cli.app` | Define the `uyedig` command |
| `uyedig.main` | Run the `uyedig` console script |
