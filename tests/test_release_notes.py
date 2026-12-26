import base64
import json
import urllib.request

import pytest

from sdlc import dependabot, release_notes
from sdlc.dependabot import Response
from sdlc.release_notes import MAX_LENGTH, collect

TOKEN = "a-token"  # noqa: S105 - a fake, never sent anywhere
SMOKESCREEN = {
    "ecosystem": "gomod",
    "name": "github.com/stripe/smokescreen",
    "source_repository": "stripe/smokescreen",
}
SCALAR = {
    "ecosystem": "nuget",
    "name": "Scalar.AspNetCore",
    "source_repository": "scalar/scalar",
}
CRYPTOGRAPHY = {
    "ecosystem": "nuget",
    "name": "Microsoft.Bcl.Cryptography",
    "source_repository": "dotnet/dotnet",
}
CHANGELOG = "https://github.com/scalar/scalar/blob/main/integrations/dotnet/aspnetcore/CHANGELOG.md"
CHANGELOG_API = (
    "https://api.github.com/repos/scalar/scalar/contents/"
    "integrations/dotnet/aspnetcore/CHANGELOG.md?ref=main"
)
SCALAR_NUSPEC = (
    "https://api.nuget.org/v3-flatcontainer/scalar.aspnetcore/3.6.0/scalar.aspnetcore.nuspec"
)
SCALAR_RELEASES = "https://api.github.com/repos/scalar/scalar/releases?per_page=100"
SMOKESCREEN_RELEASES = "https://api.github.com/repos/stripe/smokescreen/releases?per_page=100"


def nuspec(notes: str | None, *, before: str = "") -> bytes:
    element = "" if notes is None else f"<releaseNotes>{notes}</releaseNotes>"
    return (
        f'<?xml version="1.0" encoding="utf-8"?>{before}'
        '<package xmlns="http://schemas.microsoft.com/packaging/2012/06/nuspec.xsd">'
        f"<metadata><id>A</id>{element}</metadata></package>"
    ).encode()


def release(tag: str, body: str | None = "Notes.", **fields) -> dict:
    return {"tag_name": tag, "body": body, "draft": False, "prerelease": False, **fields}


def content(text: str) -> dict:
    encoded = base64.encodebytes(text.encode()).decode()
    return {"type": "file", "encoding": "base64", "content": encoded}


class Web:
    """The two APIs, by address. An answer is a body, a Response or an error to raise; an
    address it doesn't have is a 404."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.asked: list[str] = []

    def _answer(self, url: str) -> Response:
        self.asked.append(url)
        answer = self.answers.get(url, Response(404, {}, b"{}"))
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Response):
            return answer
        body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        return Response(200, {}, body)

    def github(self, url: str, token: str, max_bytes: int | None = None) -> Response:
        assert url.startswith("https://api.github.com/")
        assert token == TOKEN
        assert max_bytes == release_notes.MAX_ANSWER
        return self._answer(url)

    def nuget(self, url: str) -> Response:
        assert url.startswith("https://api.nuget.org/")
        return self._answer(url)

    def collect(self, entry: dict, current: str, target: str, token: str | None = TOKEN):
        return collect(entry, current, target, token, get=self.github, nuget=self.nuget)


def versions(collected) -> list[str]:
    return [note.version for note in collected.notes]


def test_only_the_releases_above_the_current_version_are_collected():
    web = Web({SMOKESCREEN_RELEASES: [release("v1.0.1", "New."), release("v0.1.0", "Old.")]})
    found = web.collect(SMOKESCREEN, "v0.1.0", "v1.0.1")
    assert [(n.version, n.text, n.link) for n in found.notes] == [
        ("v1.0.1", "New.", "https://github.com/stripe/smokescreen/releases/tag/v1.0.1")
    ]
    assert (found.left_out, found.unread) == (False, ())


def test_releases_are_newest_first_without_later_ones_and_drafts():
    tags = [
        "v1.0.0",
        "v2.0.0",
        "v1.10.0",
        "1.9.0",
        "v2.0.1",
        "v2.0.0-rc.1",
        "nightly",
        "\ud800",
        "v9" * 99,
    ]
    web = Web({SMOKESCREEN_RELEASES: [*map(release, tags), release("v1.11.0", draft=True)]})
    found = web.collect(SMOKESCREEN, "v1.0.0", "v2.0.0")
    assert versions(found) == ["v2.0.0", "v2.0.0-rc.1", "v1.10.0", "1.9.0"]


def test_every_page_of_releases_is_read():
    second = f"{SMOKESCREEN_RELEASES}&page=2"
    first = Response(
        200, {"link": f'<{second}>; rel="next"'}, json.dumps([release("v2.0.0")]).encode()
    )
    web = Web({SMOKESCREEN_RELEASES: first, second: [release("v1.5.0")]})
    assert versions(web.collect(SMOKESCREEN, "v1.0.0", "v2.0.0")) == ["v2.0.0", "v1.5.0"]


def test_a_changelog_the_nuspec_links_gives_the_sections_between():
    changelog = (
        "# @scalar/aspnetcore\n\n## 3.6.0\n\n### Minor Changes\n\n- Six.\n\n"
        "## 3.0.0 (2026-06-01)\n\n```sh\n# 1.0.0 is a comment\n```\n\n- Three.\n\n"
        "## [2.18.0] - 2026-01-01\n- Two.\n\n## 3.0.0-beta.1\n- Beta.\n\n"
        "## Unreleased\n- Not yet.\n\n## 2.17.10\n\n## 2.17.9\n- Current.\n"
    )
    web = Web(
        {SCALAR_NUSPEC: nuspec(f"Please checkout {CHANGELOG}"), CHANGELOG_API: content(changelog)}
    )
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert [(n.version, n.text) for n in found.notes] == [
        ("3.6.0", "### Minor Changes\n\n- Six."),
        ("3.0.0", "```sh\n# 1.0.0 is a comment\n```\n\n- Three."),
        ("3.0.0-beta.1", "- Beta."),
        ("2.18.0", "- Two."),
    ]
    assert {n.link for n in found.notes} == {CHANGELOG}
    assert web.asked == [SCALAR_NUSPEC, CHANGELOG_API]


def test_of_several_linked_files_the_changelog_is_read():
    text = f"Highlights: https://github.com/scalar/scalar/blob/main/NEWS.md. Changes: {CHANGELOG}."
    web = Web({SCALAR_NUSPEC: nuspec(text), CHANGELOG_API: content("## 3.6.0\n- Six.\n")})
    assert versions(web.collect(SCALAR, "2.17.9", "3.6.0")) == ["3.6.0"]


def test_notes_that_are_only_a_link_to_another_site_are_none_found_with_that_link():
    link = "https://go.microsoft.com/fwlink/?LinkID=799421"
    base = "https://api.nuget.org/v3-flatcontainer/microsoft.bcl.cryptography/11.0.1"
    web = Web(
        {
            f"{base}/microsoft.bcl.cryptography.nuspec": nuspec(link),
            # The repository's tags number SDKs, some of which fall between the two versions.
            "https://api.github.com/repos/dotnet/dotnet/releases?per_page=100": [
                release("v11.0.101"),
                release("v10.0.116"),
            ],
        }
    )
    found = web.collect(CRYPTOGRAPHY, "10.0.16", "11.0.1")
    assert found.notes == ()
    assert found.unread == ()
    assert found.link == link


@pytest.mark.parametrize(
    "link",
    [
        "https://github.com/other/scalar/blob/main/CHANGELOG.md",
        "https://github.com.evil.example/scalar/scalar/blob/main/CHANGELOG.md",
        "https://raw.example/scalar/scalar/blob/main/CHANGELOG.md",
        "https://github.com/scalar/scalar/blob/main/../../../../user/CHANGELOG.md",
        "https://github.com/scalar/scalar/blob/main/%2e%2e/CHANGELOG.md",
        "https://github.com/scalar/scalar/blob/main/a%2F..%2F..%2FCHANGELOG.md",
        "https://github.com/scalar/scalar/blob/../CHANGELOG.md",
    ],
)
def test_a_link_to_anything_but_a_file_in_the_source_repository_isnt_read(link):
    web = Web({SCALAR_NUSPEC: nuspec(link), SCALAR_RELEASES: []})
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert web.asked == [SCALAR_NUSPEC, SCALAR_RELEASES]
    assert found.notes == ()
    assert found.link == link


def test_a_links_parts_are_quoted():
    link = "https://github.com/scalar/scalar/blob/v1%26ref=x/a%3Fb/CHANGELOG.md"
    web = Web({SCALAR_NUSPEC: nuspec(link), SCALAR_RELEASES: []})
    web.collect(SCALAR, "2.17.9", "3.6.0")
    assert web.asked[1] == (
        "https://api.github.com/repos/scalar/scalar/contents/a%3Fb/CHANGELOG.md?ref=v1%26ref%3Dx"
    )


@pytest.mark.parametrize(
    "text",
    ["Removed the old options.", "Removed an option. " * 20 + "See https://example.com/more."],
)
def test_notes_that_are_text_are_the_targets(text):
    web = Web({SCALAR_NUSPEC: nuspec(text)})
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert [(n.version, n.text, n.link) for n in found.notes] == [
        ("3.6.0", text, "https://www.nuget.org/packages/Scalar.AspNetCore/3.6.0")
    ]
    assert web.asked == [SCALAR_NUSPEC]


def test_a_package_without_notes_or_repository_has_none():
    entry = {"ecosystem": "nuget", "name": "Scalar.AspNetCore"}
    found = Web({SCALAR_NUSPEC: nuspec(None)}).collect(entry, "2.17.9", "3.6.0")
    assert (found.notes, found.unread, found.link) == ((), (), None)


def test_versions_that_cant_be_ordered_are_unread_and_ask_nothing():
    web = Web({})
    found = web.collect(SMOKESCREEN, "latest", "v2.0.0")
    assert found.unread == ("The versions latest and v2.0.0 can't be put in order.",)
    assert found.link == "https://github.com/stripe/smokescreen/releases"
    assert web.asked == []


def size(note) -> int:
    return len(note.version) + len(note.text) + len(note.link)


def test_the_length_is_bounded_newest_first():
    bodies = {"v3.0.0": "c" * (MAX_LENGTH - 200), "v2.0.0": "b" * 200, "v1.1.0": "a"}
    web = Web({SMOKESCREEN_RELEASES: [release(t, b) for t, b in reversed(bodies.items())]})
    found = web.collect(SMOKESCREEN, "v1.0.0", "v3.0.0")
    assert versions(found) == ["v3.0.0", "v2.0.0"]
    assert found.notes[1].text.strip("b") == ""
    assert sum(map(size, found.notes)) == MAX_LENGTH
    assert found.left_out


def test_notes_that_just_fit_are_whole():
    link = "https://github.com/stripe/smokescreen/releases/tag/v2.0.0"
    text = "b" * (MAX_LENGTH - len(link) - len("v2.0.0"))
    web = Web({SMOKESCREEN_RELEASES: [release("v2.0.0", text)]})
    found = web.collect(SMOKESCREEN, "v1.0.0", "v2.0.0")
    assert (found.notes[0].text, found.left_out) == (text, False)


def scalar_with(changelog: str, *releases: dict) -> Web:
    return Web(
        {
            SCALAR_NUSPEC: nuspec(CHANGELOG),
            CHANGELOG_API: content(changelog),
            SCALAR_RELEASES: list(releases),
        }
    )


def test_many_tiny_sections_stay_within_the_length():
    tiny = "".join(f"## 3.0.{n}\n-\n" for n in range(5000))
    found = scalar_with(f"## 3.6.0\n-\n{tiny}").collect(SCALAR, "2.17.9", "3.6.0")
    assert found.left_out
    assert sum(map(size, found.notes)) <= MAX_LENGTH


def test_a_link_too_long_to_show_is_ignored():
    link = "https://example.com/" + "x" * 900_000
    web = Web({SCALAR_NUSPEC: nuspec(link), SCALAR_RELEASES: []})
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert (found.notes, found.link) == ((), "https://github.com/scalar/scalar/releases")


@pytest.mark.parametrize(
    "section",
    [
        "- intro\n### 10.0.0 SDK required\n- BREAKING\n### Removed\n- Foo gone",
        "### 1.1 Removed APIs\n- x",
        "## Features Added\n- Same level as the version.",
        "```foo``` is gone",
        "````md\n```\n## 1.0.0\n```\n````",
    ],
)
def test_a_section_goes_on_to_the_next_version(section):
    web = scalar_with(f"## 3.6.0\n{section}\n\n## 2.17.9\n- OLD")
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert [(n.version, n.text) for n in found.notes] == [("3.6.0", section)]


@pytest.mark.parametrize("changelog", ["3.6.0\n-----\n- Six.", "## Scalar 3.6.0\n- Six."])
def test_a_changelog_whose_form_isnt_recognised_is_unread(changelog):
    found = scalar_with(changelog).collect(SCALAR, "2.17.9", "3.6.0")
    assert found.notes == ()
    assert found.unread == (
        f"The changelog {CHANGELOG}: none of its headings is recognised as a version.",
    )


def test_a_changelog_without_the_target_leaves_it_to_the_releases():
    web = scalar_with("## 2.18.0\n- Two.\n", release("3.6.0", "Six."))
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert [(n.version, n.text) for n in found.notes] == [("3.6.0", "Six.")]
    assert found.unread == ()


@pytest.mark.parametrize("releases", [[], [release("3.6.0", "Six.")]])
def test_short_text_beside_a_link_counts_when_no_release_has_notes(releases):
    text = "BREAKING: dropped netstandard2.0, Foo.Bar is removed. https://example.com/x"
    web = Web({SCALAR_NUSPEC: nuspec(text), SCALAR_RELEASES: releases})
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert [n.text for n in found.notes] == ["Six." if releases else text]


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (nuspec("&x;", before='<!DOCTYPE p [<!ENTITY x "y">]>'), "DTD or an entity"),
        (nuspec("a", before='<!DOCTYPE p SYSTEM "https://evil.example/x">'), "DTD or an entity"),
        (nuspec("&undeclared;"), "isn't XML"),
        (b"<package>", "isn't XML"),
        ("<package/>".encode("utf-16"), "isn't UTF-8"),
        (Response(503, {}, b""), "nuget.org answered 503"),
        (TimeoutError("timed out"), "timed out"),
        (dependabot.TooLong("the answer is longer than 1 bytes"), "longer than"),
    ],
)
def test_a_nuspec_that_cant_be_read_is_unread(body, why):
    web = Web({SCALAR_NUSPEC: body, SCALAR_RELEASES: []})
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert found.notes == ()
    assert len(found.unread) == 1
    assert "nuget.org" in found.unread[0]
    assert why in found.unread[0]


def test_a_name_that_isnt_a_package_id_asks_nothing():
    entry = {"ecosystem": "nuget", "name": "../evil"}
    web = Web({})
    assert "isn't a NuGet package id" in web.collect(entry, "1.0.0", "2.0.0").unread[0]
    assert web.asked == []


@pytest.mark.parametrize(
    "answer",
    [
        OSError("refused"),
        Response(500, {}, b""),
        [],
        {"encoding": "none", "content": ""},
        {"encoding": "base64", "content": "/w=="},
    ],
)
def test_a_changelog_that_cant_be_read_is_unread(answer):
    web = Web({SCALAR_NUSPEC: nuspec(CHANGELOG), CHANGELOG_API: answer, SCALAR_RELEASES: []})
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert (found.notes, found.link) == ((), CHANGELOG)
    assert [u.startswith(f"The changelog {CHANGELOG}: ") for u in found.unread] == [True]


@pytest.mark.parametrize(
    "answer",
    [OSError("refused"), Response(403, {}, b""), {}, [{"tag_name": 1}], [release("v1", body=2)]],  # type: ignore[arg-type]
)
def test_releases_that_cant_be_read_are_unread(answer):
    found = Web({SMOKESCREEN_RELEASES: answer}).collect(SMOKESCREEN, "v0.1.0", "v1.0.1")
    assert found.notes == ()
    assert [u.startswith("The releases of stripe/smokescreen: ") for u in found.unread] == [True]


def test_more_releases_than_are_read_is_unread(monkeypatch):
    monkeypatch.setattr(release_notes, "MAX_RELEASES", 1)
    web = Web({SMOKESCREEN_RELEASES: [release("v1.0.1"), release("v0.1.0")]})
    assert "more than 1" in web.collect(SMOKESCREEN, "v0.1.0", "v1.0.1").unread[0]


def test_without_a_token_github_is_unread():
    web = Web({})
    assert "No token" in web.collect(SMOKESCREEN, "v0.1.0", "v1.0.1", None).unread[0]
    assert web.asked == []


def test_an_unread_source_shows_beside_the_notes_of_another():
    web = Web({SCALAR_RELEASES: [release("3.6.0")]})
    found = web.collect(SCALAR, "2.17.9", "3.6.0")
    assert versions(found) == ["3.6.0"]
    assert "nuget.org answered 404" in found.unread[0]


class Answer:
    status = 200

    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def read(self, size: int) -> bytes:
        return self.body[:size]


def test_nuget_org_is_asked_without_a_credential_and_within_a_size(monkeypatch):
    asked = []

    def answer(request, timeout):
        asked.append(request)
        return Answer(b"x" * (release_notes.MAX_NUSPEC + len(asked) - 1))

    monkeypatch.setattr(release_notes._OPENER, "open", answer)
    assert release_notes.nuget_get(SCALAR_NUSPEC).status == 200
    assert not asked[0].has_header("Authorization")
    with pytest.raises(dependabot.TooLong):
        release_notes.nuget_get(SCALAR_NUSPEC)


def test_a_redirect_from_nuget_org_isnt_followed():
    handler = next(
        h
        for h in release_notes._OPENER.handlers  # type: ignore[attr-defined]
        if isinstance(h, urllib.request.HTTPRedirectHandler)
    )
    request = urllib.request.Request(SCALAR_NUSPEC)
    assert handler.redirect_request(request, None, 302, "", {}, "https://evil.example/") is None  # type: ignore[arg-type]
