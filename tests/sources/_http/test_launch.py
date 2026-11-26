import pytest

from deadwax.sources._http.launch import bypassed


@pytest.mark.parametrize(
    ("host", "bypass", "expected"),
    [
        ("example.com", ("example.com",), True),
        ("EXAMPLE.com", ("example.com",), True),
        ("www.example.com", ("example.com",), False),
        ("www.example.com", (".example.com",), True),
        ("example.com", (".example.com",), False),
        ("a.b.example.com", ("*.example.com",), True),
        ("example.com", ("*.example.com",), False),
        ("intranet", ("<local>",), True),
        ("example.com", ("<local>",), False),
        ("2001:db8::1", ("<local>",), False),
        ("[2001:db8::1]", ("[2001:db8::1]",), True),
        ("localhost", (), True),
        ("api.localhost", (), True),
        ("127.0.0.1", (), True),
        ("::1", (), True),
        ("example.org", ("example.com", ".example.com"), False),
        ("not an address", (), False),
    ],
)
def test_bypassed_follows_chromium(host: str, bypass: tuple[str, ...], expected: bool) -> None:
    assert bypassed(host, bypass) is expected
