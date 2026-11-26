import pytest

from deadwax.core import ConfigurationError
from deadwax.sources._http.launch import bypassed, proxy_args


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


@pytest.mark.parametrize(
    ("proxy", "bypass", "expected"),
    [
        (None, ("example.com",), []),
        ("direct", ("example.com",), ["--no-proxy-server"]),
        ("http://proxy.test:8080", (), ["--proxy-server=http://proxy.test:8080"]),
        (
            "http://proxy.test:8080",
            ("a.test", ".b.test"),
            ["--proxy-server=http://proxy.test:8080", "--proxy-bypass-list=a.test;.b.test"],
        ),
    ],
)
def test_proxy_args(proxy: str | None, bypass: tuple[str, ...], expected: list[str]) -> None:
    assert proxy_args(proxy, bypass, "Chrome") == expected


def test_proxy_args_name_the_transport_that_refuses_credentials() -> None:
    with pytest.raises(ConfigurationError, match=r"^Chrome does not support"):
        proxy_args("http://user:secret@proxy.test:8080", (), "Chrome")
