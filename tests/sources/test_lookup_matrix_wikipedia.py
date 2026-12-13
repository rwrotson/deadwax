from collections.abc import Callable

import httpx
import pytest
from scripts.lookup_matrix import MatrixMode, Outcome, run_lookup_matrix
from scripts.matrix_corpus import Corpus, load_corpus

from deadwax import LookupConfig


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case_id", "scenario"),
    [
        ("track-search", "reckoner"),
        ("track-url", "reckoner"),
        ("album-search", "huerco_s"),
        ("album-url", "huerco_s"),
        ("artist-search", "wikipedia_artist_search"),
        ("artist-url", "aphex_twin"),
        ("label-search", "warp"),
        ("label-url", "warp"),
    ],
)
async def test_wikimedia_matrix_fact_attribution_on_recorded_exchanges(
    case_id: str, scenario: str, replay: Callable[..., httpx.MockTransport], config: LookupConfig
) -> None:
    case = next(case for case in load_corpus().case if case.id == f"wikipedia-{case_id}")
    wrong_page = case.request[0].model_copy(
        update={"url_prefix": "https://www.wikidata.org/w/api.php?action=unrelated"}
    )
    wrong_case = case.model_copy(update={"request": (wrong_page,)})

    positive, negative = await run_lookup_matrix(
        Corpus(case=(case, wrong_case)),
        config,
        [MatrixMode.NATIVE_HTTP],
        transport=replay(scenario),
    )

    assert positive.result is Outcome.PASS
    (exchange,) = positive.fact_attempts
    assert exchange == positive.request_checks[0].attempts[0]
    attempt = positive.attempts[exchange - 1]
    assert attempt.source == "wikipedia"
    assert attempt.responding_transport == "httpx"
    assert "?" not in positive.request_checks[0].url_prefix
    assert negative.extracted_fact is Outcome.PASS
    assert negative.result is Outcome.TRANSPORT_UNCONFIRMED
    assert not negative.fact_attempts
