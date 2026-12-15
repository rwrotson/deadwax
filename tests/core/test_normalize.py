import pytest

from deadwax.core import (
    VARIOUS_ARTISTS,
    country_code,
    country_name,
    fold,
    is_various,
    normalize_artist,
    normalize_barcode,
    normalize_code,
    normalize_copyright,
    normalize_key,
    normalize_label,
    normalize_text,
    split_featuring,
    year_of,
)
from deadwax.core.normalize import normalize_country, shingle_overlap, split_artists, strip_ellipsis


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Beyoncé", "beyonce"),
        ("Sigur Rós", "SIGUR ROS"),
        ("Mø", "mo"),
        ("Motörhead", "Motorhead"),
        ("Simon & Garfunkel", "simon and garfunkel"),
        ("AC/DC", "ac dc"),
        ("Don\u2019t Stop", "don't stop"),
        ("\uff21\uff22\uff23", "abc"),
        ("Hello,   World!", "hello world"),
    ],
)
def test_normalize_text_equates_spelling_variants(left: str, right: str) -> None:
    assert normalize_text(left) == normalize_text(right)


def test_cyrillic_letters_keep_their_marks() -> None:
    assert normalize_text("Мой Йошкар-Ола") == "мой йошкар ола"
    assert normalize_text("Ёлка") != normalize_text("Елка")


def test_japanese_text_is_kept_and_width_folded() -> None:
    assert normalize_text("ﾊﾟﾌｭｰﾑ") == normalize_text("パフューム")
    assert normalize_text("細野晴臣") == "細野晴臣"


def test_fold_unifies_dashes_and_quotes() -> None:
    assert fold("A\u2013B “C”") == "a-b 'c'"


@pytest.mark.parametrize(
    ("text", "base", "featured"),
    [
        ("Song (feat. Artist)", "Song", ["Artist"]),
        ("Song [ft. A & B] (Remix)", "Song (Remix)", ["A & B"]),
        ("Main Artist featuring Guest", "Main Artist", ["Guest"]),
        ("Daft Punk", "Daft Punk", []),
        ("Soft Cell", "Soft Cell", []),
    ],
)
def test_split_featuring(text: str, base: str, featured: list[str]) -> None:
    assert split_featuring(text) == (base, featured)


@pytest.mark.parametrize(
    ("left", "right"),
    [("The Beatles", "Beatles"), ("Burial feat. Kode9", "Burial"), ("THE  the", "the")],
)
def test_normalize_artist(left: str, right: str) -> None:
    assert normalize_artist(left) == normalize_artist(right)


def test_lone_the_is_kept() -> None:
    assert normalize_artist("The") == "the"


def test_split_artists() -> None:
    assert split_artists("Burial & Four Tet x Thom Yorke") == [
        "burial",
        "four tet",
        "thom yorke",
    ]


def test_codes_and_barcodes() -> None:
    assert normalize_code("gb-aaa 07 00001") == "GBAAA0700001"
    assert normalize_code("HDBCD001") == normalize_code("hdbcd 001")
    assert normalize_barcode("5 055300 315829") == normalize_barcode("05055300315829")


def test_copyright_lines() -> None:
    assert normalize_copyright("℗ 2007 Hyperdub Ltd.") == normalize_copyright(
        "(P) 2007 hyperdub ltd",
    )
    assert normalize_copyright("© 2007 Hyperdub") == normalize_copyright("Copyright 2007 Hyperdub")
    assert normalize_copyright("℗ 2007 Hyperdub") != normalize_copyright("© 2007 Hyperdub")
    assert normalize_copyright("2007 Hyperdub") == "|2007 hyperdub"


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("A Minor", "Am"),
        ("A min", "8A"),
        ("8A", "1m"),
        ("C Major", "8B"),
        ("C", "1d"),
        ("F# Major", "G♭ Major"),
        ("Ebm", "D#  minor"),
        ("Bb min", "3A"),
        ("E major", "12B"),
    ],
)
def test_keys_compare_across_notations(left: str, right: str) -> None:
    assert normalize_key(left) is not None
    assert normalize_key(left) == normalize_key(right)


def test_keys_keep_mode_and_reject_unknown_text() -> None:
    assert normalize_key("A Minor") == "9|minor"
    assert normalize_key("A Major") != normalize_key("A Minor")
    assert normalize_key("13A") is None
    assert normalize_key("H minor") is None
    assert normalize_key("") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("A long story…", "A long story"),
        ("A long story ...", "A long story"),
        ("Wait... and see", "Wait... and see"),
        ("Plain", "Plain"),
    ],
)
def test_trailing_ellipsis_is_stripped(text: str, expected: str) -> None:
    assert strip_ellipsis(text) == expected


def test_shingle_overlap_counts_the_shorter_text() -> None:
    longer = "one two three four five six seven eight"
    shorter = "one two three four five six"

    assert shingle_overlap(shorter, longer) == 1.0
    assert shingle_overlap(longer, "nine ten eleven twelve thirteen") == 0.0
    assert shingle_overlap("too short", longer) == 0.0


@pytest.mark.parametrize(
    ("left", "right"),
    [("Warp Records", "Warp"), ("XL Recordings", "xl"), ("R&S Records", "R & S")],
)
def test_label_names_compare_without_a_generic_suffix(left: str, right: str) -> None:
    assert normalize_label(left) == normalize_label(right)


def test_a_label_named_records_keeps_its_name() -> None:
    assert normalize_label("Records") == "records"
    assert normalize_label("Warp") != normalize_label("Warped")


@pytest.mark.parametrize(
    "label",
    [
        " Not\N{EN DASH}On  LABEL ",
        "not_on_label",
        "Self\N{NON-BREAKING HYPHEN}Released",
        "SELFreleased",
        "Self\N{SOFT HYPHEN}Published",
        "self  published",
        "SELF_PUBLISHED",
    ],
)
def test_self_release_spellings_have_one_label_key(label: str) -> None:
    assert normalize_label(label) == "self-released"


@pytest.mark.parametrize(
    ("label", "key"),
    [
        ("No Label", "no label"),
        ("White Label", "white label"),
        ("Independent", "independent"),
        ("NOTON Label", "noton label"),
        ("Self-Released Records", "self released"),
        ("Not On Label (Artist)", "not on label artist"),
    ],
)
def test_other_label_names_keep_their_keys(label: str, key: str) -> None:
    assert normalize_label(label) == key


@pytest.mark.parametrize(
    ("country", "code", "name", "key"),
    [
        ("United Kingdom", "GB", "UK", "GB"),
        ("gb", "GB", "UK", "GB"),
        ("UK", "GB", "UK", "GB"),
        ("fi", "FI", "fi", "FI"),
        ("UK & Europe", None, "UK & Europe", "uk and europe"),
    ],
)
def test_countries(country: str, code: str | None, name: str, key: str) -> None:
    assert country_code(country) == code
    assert country_name(country) == name
    assert normalize_country(country) == key


@pytest.mark.parametrize(
    ("date", "year"),
    [("1994-03", 1994), ("2007-11-05T00:00:00Z", 2007), ("0000", None), ("", None), (None, None)],
)
def test_year_of(date: str | None, year: int | None) -> None:
    assert year_of(date) == year


VARIOUS = [
    "VA",
    "va",
    "V.A.",
    "V/A",
    "Various",
    "Various Artist",
    "Various Artists",
    " VARIOUS ARTISTS ",
]


@pytest.mark.parametrize("name", VARIOUS)
def test_various_names(name: str) -> None:
    assert is_various(name)
    assert normalize_artist(name) == normalize_artist(VARIOUS_ARTISTS)


@pytest.mark.parametrize(
    "name", ["Various Production", "Vanessa", "The Various", "VA VA", "Various & X"]
)
def test_ordinary_names_are_not_various(name: str) -> None:
    assert not is_various(name)
    assert normalize_artist(name) != normalize_artist(VARIOUS_ARTISTS)


def test_a_collaborator_named_various_stays_a_collaborator() -> None:
    assert split_artists("X & Various") == ["x", "various"]
