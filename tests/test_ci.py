import http.client
import json
import urllib.error
from pathlib import Path

import pytest

from sdlc import ci
from sdlc.dependabot import Response
from sdlc.record import validate_record  # noqa: F401 - the shape is checked by prepare_record tests

FIXTURES = Path(__file__).parent / "fixtures" / "ci"
REPO = "alanta/azure-egress-proxy"
HEAD = "a" * 40
URL = f"https://api.github.com/repos/{REPO}/commits/{HEAD}/check-runs?filter=latest&per_page=100"
TOKEN = "a-token"  # noqa: S105 - a fake


def read_ci(repository, head, token, *, get=None):
    """The record's `ci` object for a head commit, as `ci.read` gives it."""
    return ci.read(repository, head, token, **({"get": get} if get else {}))[0]


def body(name: str) -> bytes:
    return (FIXTURES / f"{name}.json").read_bytes()


def ok(name: str, **headers: str) -> Response:
    return Response(200, headers, body(name))


SUITES = f"https://api.github.com/repos/{REPO}/commits/{HEAD}/check-suites?per_page=100"


def serving(pages: dict[str, Response]):
    """GitHub's answers by URL; the check suites, when not given, are none."""
    seen = []
    pages = {SUITES: ok("suites-none")} | pages

    def get(url, token):
        assert token == TOKEN
        seen.append(url)
        return pages[url]

    get.seen = seen
    return get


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
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: ok(fixture)}))
    assert result["state"] == state
    assert result["head"] == HEAD
    assert ("reason" in result) == (state == "unknown")
    assert all(set(r) == {"name", "status", "conclusion"} for r in result["check_runs"])


def test_no_runs_and_no_suite_awaiting_approval_is_unknown():
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: ok("none")}))
    assert result["state"] == "unknown" and "awaiting_approval" not in result
    assert "don't await approval" in result["reason"]
    assert result["check_runs"] == []


def test_a_suite_awaiting_approval_without_runs_is_pending_and_says_so():
    get = serving({URL: ok("none"), SUITES: ok("suites-awaiting")})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert result == {
        "state": "pending",
        "head": HEAD,
        "check_runs": [],
        "awaiting_approval": True,
        "reason": ci.AWAITING_APPROVAL,
    }
    assert result["reason"].startswith("CI awaits approval:")
    assert get.seen == [URL, SUITES]


def test_another_apps_passed_run_doesnt_pass_ci_that_awaits_approval():
    get = serving({URL: ok("passed"), SUITES: ok("suites-awaiting")})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert result["state"] == "pending" and result["awaiting_approval"] is True
    assert result["reason"] == ci.AWAITING_APPROVAL


def test_another_apps_failed_run_doesnt_fail_ci_that_awaits_approval():
    get = serving({URL: ok("scanner-failed"), SUITES: ok("suites-awaiting")})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert result["state"] == "pending" and result["awaiting_approval"] is True
    assert result["check_runs"][0]["app"] == "aikido-pr-checks"
    assert result["reason"] == ci.AWAITING_APPROVAL


@pytest.mark.parametrize("app", [None, {"slug": "github-actions"}, {"slug": ""}, "x"])
def test_a_failed_run_of_actions_or_no_known_app_fails_ci_that_awaits_approval(app):
    run = {"id": 9, "name": "test", "status": "completed", "conclusion": "failure"}
    if app is not None:
        run["app"] = app
    page = json.dumps({"total_count": 1, "check_runs": [run]}).encode()
    get = serving({URL: Response(200, {}, page), SUITES: ok("suites-awaiting")})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert result["state"] == "failed" and result["awaiting_approval"] is True
    assert result["reason"] == ci.AWAITING_APPROVAL


def test_runs_that_say_nothing_while_a_suite_awaits_approval_are_unknown_and_say_both():
    run = {"id": 9, "name": "build", "status": "completed", "conclusion": "stale"}
    stale = json.dumps({"total_count": 1, "check_runs": [run]}).encode()
    get = serving({URL: Response(200, {}, stale), SUITES: ok("suites-awaiting")})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert result["state"] == "unknown" and result["awaiting_approval"] is True
    assert result["reason"] == f"{ci.AWAITING_APPROVAL} {ci.NOTHING_SAID}"


def test_suites_that_dont_await_approval_leave_the_state_to_the_runs():
    get = serving({URL: ok("passed"), SUITES: ok("suites-passed")})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert result == {"state": "passed", "head": HEAD, "check_runs": result["check_runs"]}


@pytest.mark.parametrize(
    "answer",
    [
        Response(403, {}, b'{"message": "Resource not accessible by personal access token"}'),
        Response(200, {}, b'{"total_count": 3, "check_suites": [{"status": "queued"}]}'),
        Response(200, {}, b'{"total_count": 1, "check_suites": [{"conclusion": 1}]}'),
        Response(200, {}, b'{"check_suites": []}'),
    ],
    ids=["refused", "fewer-than-total", "odd-conclusion", "no-total"],
)
def test_check_suites_that_cant_be_read_make_ci_unknown(answer):
    result, found = ci.read(REPO, HEAD, TOKEN, get=serving({URL: ok("passed"), SUITES: answer}))
    assert result["state"] == "unknown" and result["check_runs"] == [] and found == []
    assert result["reason"].startswith("Whether CI awaits approval couldn't be read")
    assert "awaiting_approval" not in result


def test_runs_are_recorded():
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: ok("in-progress")}))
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
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert [r["name"] for r in result["check_runs"]] == ["a", "b"]
    assert result["state"] == "failed"
    assert get.seen == [URL, second, SUITES]


def test_pagination_loop_is_unknown():
    get = serving({URL: ok("page1", link=f'<{URL}>; rel="next"')})
    assert read_ci(REPO, HEAD, TOKEN, get=get)["state"] == "unknown"


def test_pagination_outside_the_api_is_not_followed():
    get = serving({URL: ok("page1", link='<https://evil.example/x>; rel="next"')})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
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
        (Response(200, {}, b'{"total_count": 1, "check_runs": "x"}'), "isn't a list"),
        (
            Response(200, {}, b'{"total_count": 1, "check_runs": [{"name": "a"}]}'),
            "isn't understood",
        ),
        (
            Response(
                200,
                {},
                (
                    b'{"total_count": 1, "check_runs":'
                    b' [{"name":"a","status":"completed","conclusion":null}]}'
                ),
            ),
            "isn't understood",
        ),
    ],
)
def test_failed_read_is_unknown(response, fragment):
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: response}))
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
    result = read_ci(REPO, HEAD, TOKEN, get=_raises(error))
    assert result["state"] == "unknown"
    assert "couldn't be read" in result["reason"]


def test_no_token_is_unknown():
    result = read_ci(REPO, HEAD, None, get=_raises(AssertionError()))
    assert result["state"] == "unknown"


def test_token_is_not_in_the_reason():
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: Response(500, {}, TOKEN.encode())}))
    assert TOKEN not in json.dumps(result)


def test_same_name_from_different_suites_both_count():
    runs = [
        {"name": "build", "status": "completed", "conclusion": "success"},
        {"name": "build", "status": "completed", "conclusion": "failure"},
    ]
    page = json.dumps({"total_count": 2, "check_runs": runs}).encode()
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: Response(200, {}, page)}))
    assert result["state"] == "failed"
    assert len(result["check_runs"]) == 2


def test_fewer_runs_than_total_is_unknown():
    page = (
        b'{"total_count": 3, "check_runs":'
        b' [{"name":"a","status":"completed","conclusion":"success"}]}'
    )
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: Response(200, {}, page)}))
    assert result["state"] == "unknown"
    assert "1 of 3" in result["reason"]


@pytest.mark.parametrize("raw", [b"[]", b'"x"', b"null", b'{"total_count": 0}'])
def test_unexpected_body_is_unknown(raw):
    result = read_ci(REPO, HEAD, TOKEN, get=serving({URL: Response(200, {}, raw)}))
    assert result["state"] == "unknown"


def test_read_keeps_each_runs_id_apart_from_the_record():
    record, found = ci.read(REPO, HEAD, TOKEN, get=serving({URL: ok("failed")}))
    assert record == read_ci(REPO, HEAD, TOKEN, get=serving({URL: ok("failed")}))
    assert [(r["name"], r["conclusion"], r["id"]) for r in found] == [
        ("build", "success", 726),
        ("test", "failure", 201),
    ]
    assert all("id" not in r for r in record["check_runs"])


@pytest.mark.parametrize("value", [None, "201", True, 0, -1])
def test_an_id_that_isnt_a_positive_number_is_none(value):
    page = {
        "total_count": 1,
        "check_runs": [{"id": value, "name": "t", "status": "completed", "conclusion": "failure"}],
    }
    response = Response(200, {}, json.dumps(page).encode())
    record, found = ci.read(REPO, HEAD, TOKEN, get=serving({URL: response}))
    assert record["state"] == "failed" and found[0]["id"] is None


def test_an_unreadable_read_has_no_runs():
    record, found = ci.read(REPO, HEAD, TOKEN, get=serving({URL: Response(500, {}, b"")}))
    assert record["state"] == "unknown" and found == []


def test_another_apps_suite_that_requires_action_isnt_awaiting_approval():
    other = {"id": 7, "status": "completed", "conclusion": "action_required", "app": {"slug": "x"}}
    suites = json.dumps({"total_count": 1, "check_suites": [other]}).encode()
    get = serving({URL: ok("passed"), SUITES: Response(200, {}, suites)})
    result = read_ci(REPO, HEAD, TOKEN, get=get)
    assert result["state"] == "passed" and "awaiting_approval" not in result


def test_a_suite_without_a_status_or_app_is_still_read():
    odd = {"id": 8, "status": None, "conclusion": None, "app": None}
    suites = json.dumps({"total_count": 1, "check_suites": [odd]}).encode()
    get = serving({URL: ok("passed"), SUITES: Response(200, {}, suites)})
    assert read_ci(REPO, HEAD, TOKEN, get=get)["state"] == "passed"
