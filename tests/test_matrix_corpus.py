import pytest
from scripts.matrix_corpus import load_corpus, matches_prefix, report_url, validate_coverage

from deadwax import describe_sources


def test_scenario_corpus_covers_the_registry() -> None:
    validate_coverage(load_corpus(), describe_sources())


def test_new_source_and_kind_require_corpus_entries() -> None:
    registry = describe_sources()
    extra_source = registry[0].model_copy(update={"source": "additional_source"})

    with pytest.raises(ValueError, match=r"missing: additional_source/album/search"):
        validate_coverage(load_corpus(), [*registry, extra_source])


def test_urls_for_the_report_exclude_credentials_and_query() -> None:
    url = "https://operator:password@EXAMPLE.com:443/a/b?token=credential#fragment"

    assert report_url(url) == "https://example.com/a/b"
    assert report_url("http://[::1]:8191/health") == "http://[::1]:8191/health"
    assert report_url("https://example.com:invalid/a/b") == ""
    assert matches_prefix(url, "https://example.com/a/")
    assert not matches_prefix("https://example.com.invalid/a/b", "https://example.com")


def test_public_provenance_query_must_match_the_record() -> None:
    expected = "https://music.apple.com/us/album/demo/1000?i=1234"

    assert matches_prefix(f"{expected}&utm_campaign=ignored", expected)
    assert not matches_prefix(expected.replace("1234", "12345"), expected)
