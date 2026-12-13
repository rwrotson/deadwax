import json
import sys

import httpx
import pytest
from scripts import probe_access

from deadwax import HttpSettings
from deadwax.sources import Escalation
from deadwax.sources._http import HttpResources


@pytest.mark.asyncio
async def test_raw_matrix_remote_without_local_extras(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "solution": {
                    "url": "https://radiohead.bandcamp.com/track/paranoid-android?token=hidden",
                    "status": 404,
                    "response": "<html>test page</html>",
                },
            },
        )

    monkeypatch.setattr(
        probe_access,
        "HttpResources",
        lambda: HttpResources(transport=httpx.MockTransport(respond), installed=lambda _: False),
    )

    def unexpected_browser(package: str) -> None:
        pytest.fail(f"checked a local browser dependency: {package}")

    monkeypatch.setattr(probe_access, "find_spec", unexpected_browser)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "probe_access.py",
            "matrix",
            "--live",
            "--targets",
            "all",
            "--sources",
            "bandcamp,beatport,phonica",
            "--transports",
            "flaresolverr",
            "--flaresolverr-url",
            "http://solver.example/v1",
            "--format",
            "json",
        ],
    )
    await probe_access.main()
    output = capsys.readouterr().out
    rows = {row["source"]: row for row in json.loads(output)["rows"]}

    assert [str(request.url) for request in requests] == ["http://solver.example/v1"]
    assert requests[0].method == "POST"
    assert json.loads(requests[0].content)["cmd"] == "request.get"
    assert rows["bandcamp"]["result"] == "pass"
    assert rows["bandcamp"]["url"] == "https://radiohead.bandcamp.com"
    assert rows["bandcamp"]["status"] is None
    assert rows["bandcamp"]["responding_transport"] == "flaresolverr"
    assert rows["bandcamp"]["attempts"] == 1
    assert rows["beatport"]["result"] == "skipped"
    assert "API approval" in rows["beatport"]["detail"]
    assert rows["phonica"]["result"] == "skipped"
    assert "GET" in rows["phonica"]["detail"]
    assert "token=hidden" not in output
    assert "solver.example" not in output


@pytest.mark.asyncio
async def test_raw_matrix_stops_on_refusal_and_sanitizes_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(403, headers={"server": "nginx/1.26 sensitive-header"})

    monkeypatch.setattr(
        probe_access, "HttpResources", lambda: HttpResources(transport=httpx.MockTransport(respond))
    )
    target = probe_access.Target("bandcamp", "https://music.example/private-path?token=secret")
    await probe_access.matrix(
        [target],
        [(Escalation.HTTPX, Escalation.FLARESOLVERR), (Escalation.HTTPX,)],
        HttpSettings(),
        format_="json",
    )
    output = capsys.readouterr().out
    blocked, skipped = json.loads(output)["rows"]

    assert len(requests) == 1
    assert blocked["url"] == "https://music.example"
    assert blocked["responding_transport"] == "httpx"
    assert blocked["status"] == 403
    assert blocked["result"] == "blocked"
    assert blocked["server"] == "nginx"
    assert skipped["result"] == "skipped"
    assert skipped["attempts"] == 0
    assert "private-path" not in output
    assert "secret" not in output
    assert "sensitive-header" not in output


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["matrix", "fingerprint"])
async def test_raw_commands_require_live_opt_in(
    command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["probe_access.py", command])

    def unexpected_browser(package: str) -> None:
        pytest.fail(f"checked a local browser dependency: {package}")

    monkeypatch.setattr(probe_access, "find_spec", unexpected_browser)
    with pytest.raises(SystemExit) as caught:
        await probe_access.main()

    assert caught.value.code == 2
    assert "requires --live" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_lookup_matrix_force_live_requires_live(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys, "argv", ["probe_access.py", "lookup-matrix", "--force-live", "--check"]
    )
    with pytest.raises(SystemExit) as caught:
        await probe_access.main()

    assert caught.value.code == 2
    assert "--force-live requires --live" in capsys.readouterr().err
