import http.client
import json
import urllib.error
from pathlib import Path

import pytest

from sdlc import ci
from sdlc.dependabot import Response, Unavailable
from sdlc.record import validate_record  # noqa: F401 - the shape is checked by prepare_record tests

FIXTURES = Path(__file__).parent / "fixtures" / "ci"
REPO = "alanta/azure-egress-proxy"
HEAD = "a" * 40
URL = f"https://api.github.com/repos/{REPO}/commits/{HEAD}/check-runs?per_page=100"
TOKEN = "a-token"  # noqa: S105 - a fake


def body(name: str) -> bytes:
    return (FIXTURES / f"{name}.json").read_bytes()


def serving(pages: dict[str, Response]):
    seen = []

    def get(url, token):
        assert token == TOKEN
        seen.append(url)
        return pages[url]

    get.seen = seen
    return get


def ok(name: str, **headers: str) -> Response:
    return Response(200, headers, body(name))


@pytest.mark.parametrize(
    ("fixture", "state"),
    [
        ("passed", "passed"),
        ("failed", "failed"),
        ("in-progress", "pending"),
        ("action-required", "pending"),
        ("none", "unknown"),
        ("skipped", "unknown"),
    ],
)
def test_states(fixture, state):
    result = ci.read_ci(REPO, HEAD, TOKEN, get=serving({URL: ok(fixture)}))
    assert result["state"] == state
    assert result["head"] == HEAD
    assert ("reason" in result) == (state == "unknown")
    assert all(set(r) == {"name", "status", "conclusion"} for r in result["check_runs"])


def test_no_runs_mentions_approval():
    result = ci.read_ci(REPO, HEAD, TOKEN, get=serving({URL: ok("none")}))
    assert "awaiting approval" in result["reason"]
    assert result["check_runs"] == []


def test_runs_are_recorded():
    result = ci.read_ci(REPO, HEAD, TOKEN, get=serving({URL: ok("in-progress")}))
    assert result["check_runs"] == [
        {"name": "build", "status": "completed", "conclusion": "success"},
        {"name": "test", "status": "in_progress", "conclusion": None},
    ]


def test_pagination():
    second = URL + "&page=2"
    get = serving(
        {
            URL: ok("page1", link=f'<{second}>; rel="next"'),
            second: ok("page2"),
        }
    )
    result = ci.read_ci(REPO, HEAD, TOKEN, get=get)
    assert [r["name"] for r in result["check_runs"]] == ["a", "b"]
    assert result["state"] == "failed"
    assert get.seen == [URL, second]


def test_pagination_loop_is_unknown():
    get = serving({URL: ok("page1", link=f'<{URL}>; rel="next"')})
    assert ci.read_ci(REPO, HEAD, TOKEN, get=get)["state"] == "unknown"


def test_pagination_outside_the_api_is_not_followed():
    get = serving({URL: ok("page1", link='<https://evil.example/x>; rel="next"')})
    result = ci.read_ci(REPO, HEAD, TOKEN, get=get)
    assert result["state"] == "unknown"
    assert "outside its API" in result["reason"]


def _raises(error):
    def get(url, token):
        raise error

    return get


@pytest.mark.parametrize(
    ("response", "fragment"),
    [
        (Response(500, {}, b'{"message": "boom"}'), "500"),
        (
            Response(
                403,
                {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1800000000"},
                b'{"message": "API rate limit exceeded"}',
            ),
            "rate limit",
        ),
        (Response(404, {}, b"{}"), "404"),
        (Response(200, {}, b"<html>not json"), "isn't JSON"),
        (Response(200, {}, b'{"check_runs": "x"}'), "isn't a list"),
        (Response(200, {}, b'{"check_runs": [{"name": "a"}]}'), "isn't understood"),
        (
            Response(
                200, {}, b'{"check_runs": [{"name":"a","status":"completed","conclusion":null}]}'
            ),
            "isn't understood",
        ),
    ],
)
def test_failed_read_is_unknown(response, fragment):
    result = ci.read_ci(REPO, HEAD, TOKEN, get=serving({URL: response}))
    assert result["state"] == "unknown"
    assert fragment in result["reason"]
    assert result["check_runs"] == []


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("connection refused"),
        TimeoutError("timed out"),
        http.client.IncompleteRead(b""),
    ],
)
def test_network_error_is_unknown(error):
    result = ci.read_ci(REPO, HEAD, TOKEN, get=_raises(error))
    assert result["state"] == "unknown"
    assert "couldn't be read" in result["reason"]


def test_no_token_is_unknown():
    result = ci.read_ci(REPO, HEAD, None, get=_raises(AssertionError()))
    assert result["state"] == "unknown"


def test_token_is_not_in_the_reason():
    result = ci.read_ci(REPO, HEAD, TOKEN, get=serving({URL: Response(500, {}, TOKEN.encode())}))
    assert TOKEN not in json.dumps(result)


PULLS = f"https://api.github.com/repos/{REPO}/pulls?state=open&per_page=100"


def test_managed_prs_are_the_forks_sdlc_branches():
    prs = ci.managed_prs(REPO, "Fork-Acct", TOKEN, get=serving({PULLS: ok_file("pulls")}))
    assert [(p["number"], p["branch"], p["head"]) for p in prs] == [
        (1, "sdlc/go-crypto", "a" * 40),
        (4, "sdlc/nuget-otel", "d" * 40),
    ]
    assert prs[0]["url"].endswith("/pull/1")


def ok_file(name):
    return ok(name)


def test_managed_prs_unreadable_raises():
    with pytest.raises(Unavailable):
        ci.managed_prs(REPO, "fork-acct", TOKEN, get=serving({PULLS: Response(500, {}, b"")}))
    with pytest.raises(Unavailable):
        ci.managed_prs(REPO, "fork-acct", None)
