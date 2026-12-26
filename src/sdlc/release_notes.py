"""Collect the release notes of a major update, for the versions between the current one and
the target.

A NuGet package's publisher comes first: the release notes its nuspec on nuget.org gives. When
they link a changelog file in the package's source repository, that file's sections are the
notes; when they are text of their own, that text is the target's. Otherwise the notes are the
source repository's GitHub releases (explain-major-updates, design decision 2).

Everything read is untrusted. Only nuget.org's and GitHub's APIs are asked, at addresses built
here from checked parts, with every answer's size bounded. Of the links in a package's notes
only one to a file in its own source repository is read; any other is kept to show. GitHub's
token goes to GitHub's API only.
"""

import base64
import http.client
import itertools
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from sdlc import ci, dependabot, msbuild, semver
from sdlc.dependabot import API, Response, TooLong, Unavailable

NUGET_API = "https://api.nuget.org/v3-flatcontainer"
GITHUB = "https://github.com"
PERMISSION = "Contents: read"
TIMEOUT = 30

# The notes' total length, in characters. A normal major is far below it (Aspire's three 17.x
# releases are about 13,000), and at some 15,000 tokens it leaves an agent's step most of its
# budget for reading the subject.
MAX_LENGTH = 60_000
# One answer's size, in bytes. A page of 100 releases with their files is 2 MB for Aspire.
MAX_ANSWER = 16 * 1024 * 1024
MAX_NUSPEC = 1024 * 1024
# A repository with more releases than this isn't read, rather than read in part: they aren't
# listed in the order of their versions, so any that are missing could be the ones asked for.
MAX_RELEASES = 1000
# With a link in it, text shorter than this only says where the notes are ("Please checkout …").
MIN_PROSE = 200
# Longer than any real version, and short enough for Python to read its numbers.
MAX_VERSION = 100

_PACKAGE_ID = re.compile(r"\w+(?:[.-]\w+)*", re.ASCII)
_REPOSITORY = re.compile(r"[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9._-]+")
_LINK = re.compile(r"https?://[A-Za-z0-9.-]+(?::\d+)?(?:[/?#][A-Za-z0-9._~:/?#@!$&+,;=%-]*)?")
_HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*)")
_HEADING_VERSION = re.compile(r"(?:version |release )?\[?v?(\d+\.\d[0-9A-Za-z.+-]*)", re.I | re.A)
_FENCE = re.compile(r" {0,3}(```|~~~)")

GitHubGet = Callable[..., Response]  # as dependabot.get: url, token and max_bytes
NuGetGet = Callable[[str], Response]


@dataclass(frozen=True)
class Note:
    version: str  # as its source writes it, such as a release's tag
    text: str  # untrusted
    link: str


@dataclass(frozen=True)
class Collected:
    notes: tuple[Note, ...]  # newest first
    left_out: bool  # whether notes were cut or left out to stay within MAX_LENGTH
    unread: tuple[str, ...]  # each source that couldn't be read and why, also beside notes
    none: str | None  # why there are none, when every source was read
    link: str | None  # to show: the publisher's, or else the repository's releases page


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def nuget_get(url: str) -> Response:
    """One GET to nuget.org, without a credential and following no redirect. An HTTP error is
    a response; a network error, or an answer over MAX_NUSPEC, raises."""
    request = urllib.request.Request(url, headers={"User-Agent": "sdlc"})  # noqa: S310 - built here
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_NUSPEC + 1)
    except urllib.error.HTTPError as error:
        return Response(error.code, {}, b"")
    if len(body) > MAX_NUSPEC:
        raise TooLong(f"the answer is longer than {MAX_NUSPEC} bytes")
    return Response(response.status, {}, body)


def collect(
    entry: Mapping[str, Any],
    current: str,
    target: str,
    token: str | None,
    *,
    get: GitHubGet = dependabot.get,
    nuget: NuGetGet = nuget_get,
) -> Collected:
    """The notes of an inventory entry's versions above `current`, up to and including
    `target`. Pre-releases count only when the target is one."""
    name = entry.get("source_repository")
    repository = None
    if isinstance(name, str) and _REPOSITORY.fullmatch(name):
        repository = _Repository(name, token, get)
    link = f"{GITHUB}/{name}/releases" if repository else None
    span = _Span.between(current, target)
    if span is None:
        return Collected((), False, (), "Its versions can't be put in order.", link)

    notes: list[Note] = []
    unread: list[str] = []
    none: list[str] = []
    if entry["ecosystem"] == "nuget":
        published = _published(entry["name"], span, repository, nuget)
        notes, unread, link = published.notes, published.unread, published.link or link
        none.append(published.none)
    if not notes and repository:
        try:
            notes = repository.release_notes(span)
        except Unavailable as error:
            unread.append(f"The releases of {name}: {error}")
        else:
            none.append(f"{name} has no release with notes for {target}.")
    elif not notes:
        none.append("No source repository on GitHub is known for it.")

    kept, left_out = _bounded(notes, span)
    why = None if kept or unread else " ".join(none)
    return Collected(kept, left_out, tuple(unread), why, link)


@dataclass(frozen=True)
class _Span:
    """The versions above one, up to and including the target."""

    above: tuple
    upto: tuple
    target: str

    @classmethod
    def between(cls, current: str, target: str) -> "_Span | None":
        above, upto = _key(current), _key(target)
        return cls(above, upto, target) if above and upto else None

    def holds(self, version: str) -> bool:
        key = _key(version)
        if key is None or not self.above < key <= self.upto:
            return False
        return _released(key) or not _released(self.upto)


def _key(version: Any) -> tuple | None:
    """A version's place in the order, or None when it isn't one, or too long to be one."""
    if not isinstance(version, str) or len(version) > MAX_VERSION or not version.isascii():
        return None
    return semver.key(version)


def _released(key: tuple) -> bool:
    return key[1] == 1


@dataclass(frozen=True)
class _Published:
    """What a package's publisher gave on nuget.org."""

    notes: list[Note]
    unread: list[str]
    none: str  # why there are no notes, when they were read
    link: str | None  # to the changelog, or else the first one given


def _published(
    name: str, span: _Span, repository: "_Repository | None", nuget: NuGetGet
) -> _Published:
    try:
        said = _nuspec_notes(name, span.target, nuget)
    except Unavailable as error:
        return _Published([], [f"The release notes on nuget.org: {error}"], "", None)
    if not said:
        return _Published([], [], "It has no release notes on nuget.org.", None)

    links = [found.rstrip(".,;:!?") for found in _LINK.findall(said)]
    none = "Its release notes on nuget.org only link elsewhere."
    link = links[0] if links else None
    unread: list[str] = []
    if repository and (changelog := repository.linked_changelog(links)):
        link = changelog.link
        none = "The changelog its release notes link has none for these versions."
        try:
            if notes := _sections(repository.read(changelog), span, link):
                return _Published(notes, [], "", link)
        except Unavailable as error:
            unread.append(f"The changelog {link}: {error}")
    if links and len(_LINK.sub("", said).strip()) < MIN_PROSE:
        return _Published([], unread, none, link)
    page = f"https://www.nuget.org/packages/{name}/{urllib.parse.quote(span.target)}"
    return _Published([Note(span.target, said, page)], unread, "", link)


def _nuspec_notes(name: str, version: str, nuget: NuGetGet) -> str:
    """The text of a package's release notes, empty when it has none. Raises Unavailable."""
    if not _PACKAGE_ID.fullmatch(name):
        raise Unavailable("its name isn't a NuGet package id.")
    package = name.lower()
    # nuget.org's addresses leave out build metadata.
    number = urllib.parse.quote(version.partition("+")[0].lower(), safe="")
    try:
        response = nuget(f"{NUGET_API}/{package}/{number}/{package}.nuspec")
    except OSError as error:  # URLError, timeouts, refused connections, an answer too long
        reason = getattr(error, "reason", None) or error
        raise Unavailable(f"nuget.org couldn't be read: {reason}.") from error
    except http.client.HTTPException as error:  # a cut-off or garbled answer
        raise Unavailable(f"nuget.org's answer broke off: {error!r}.") from error
    if response.status != 200:
        raise Unavailable(f"nuget.org answered {response.status}.")
    try:
        nuspec = response.body.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise Unavailable("the nuspec isn't UTF-8.") from error
    if msbuild.UNSAFE.search(nuspec):
        raise Unavailable("the nuspec has a DTD or an entity declaration.")
    try:
        root = ET.fromstring(nuspec)  # noqa: S314 - no DTD, so no entities
    except (ET.ParseError, ValueError) as error:
        raise Unavailable("the nuspec isn't XML.") from error
    return (root.findtext("{*}metadata/{*}releaseNotes") or "").strip()


@dataclass(frozen=True)
class _File:
    """A file in a repository at a ref, both quoted, and its page on GitHub."""

    ref: str
    path: str
    link: str


@dataclass(frozen=True)
class _Repository:
    """The package's source repository on GitHub."""

    name: str
    token: str | None
    http_get: GitHubGet

    def _get(self, url: str, token: str) -> Response:
        if not token:
            raise Unavailable("No token in SDLC_GITHUB_TOKEN; reading GitHub needs one.")
        return self.http_get(url, token, max_bytes=MAX_ANSWER)

    def linked_changelog(self, links: list[str]) -> _File | None:
        """The file of this repository among the links, one named a changelog before any
        other. A ref with a slash in it can't be told from the path, so its first part is
        taken for the ref, and GitHub then doesn't find the file."""
        files = []
        for link in links:
            url = urllib.parse.urlsplit(link)
            parts = [urllib.parse.unquote(part) for part in url.path.split("/")[1:]]
            if url.netloc.lower() != "github.com" or len(parts) < 5 or parts[2] != "blob":
                continue
            inside = parts[3:]
            climbs = any(p in ("", ".", "..") or "/" in p or not p.isprintable() for p in inside)
            if climbs or "/".join(parts[:2]).lower() != self.name.lower():
                continue
            ref, *folders = [urllib.parse.quote(part, safe="") for part in inside]
            path = "/".join(folders)
            files.append(_File(ref, path, f"{GITHUB}/{self.name}/blob/{ref}/{path}"))
        return min(files, key=lambda f: "changelog" not in f.path.lower(), default=None)

    def read(self, file: _File) -> str:
        """The file's text. Raises Unavailable."""
        url = f"{API}/repos/{self.name}/contents/{file.path}?ref={file.ref}"
        answer = dependabot.decode(
            dependabot.fetch(self._get, url, self.token or "", what="files", permission=PERMISSION)
        )
        # A directory is a list, and a file over 1 MB comes without its content.
        if not isinstance(answer, dict) or answer.get("encoding") != "base64":
            raise Unavailable("GitHub's answer doesn't hold a file's content.")
        try:
            return base64.b64decode(answer["content"]).decode("utf-8-sig")
        except (KeyError, TypeError, ValueError) as error:
            raise Unavailable("GitHub's answer doesn't hold a text file.") from error

    def release_notes(self, span: _Span) -> list[Note]:
        """The notes of the releases tagged with one of the versions. Raises Unavailable.

        None count unless one is tagged with the target itself. Without one the tags number
        something else: dotnet/dotnet's v10.0.116 is an SDK, not a version of
        Microsoft.Bcl.Cryptography after 10.0.16.
        """
        url = f"{API}/repos/{self.name}/releases?per_page=100"
        listed = ci.pages(self._get, url, self.token or "", "releases", PERMISSION, None)
        found = list(itertools.islice(listed, MAX_RELEASES + 1))
        if len(found) > MAX_RELEASES:
            raise Unavailable(f"it has more than {MAX_RELEASES}.")
        notes = []
        for release in found:
            tag = release.get("tag_name") if isinstance(release, dict) else None
            body = release.get("body") if isinstance(release, dict) else None
            if not isinstance(tag, str) or not (body is None or isinstance(body, str)):
                raise Unavailable("GitHub's answer has a release that isn't understood.")
            if span.holds(tag) and not release.get("draft"):
                page = f"{GITHUB}/{self.name}/releases/tag/{urllib.parse.quote(tag, safe='')}"
                notes.append(Note(tag, (body or "").strip(), page))
        if not any(_key(note.version) == span.upto for note in notes):
            return []
        return [note for note in notes if note.text]


def _sections(changelog: str, span: _Span, link: str) -> list[Note]:
    """The changelog's sections for the versions, each from the heading that starts with its
    version to the next version's, or the next heading of its level or above."""
    sections: list[tuple[str, list[str]]] = []
    level = 0  # of the open section's heading; 0 when none is open
    fence = None
    for line in changelog.splitlines():
        if mark := _FENCE.match(line):
            fence = None if fence == mark[1] else fence or mark[1]
        heading = None if fence else _HEADING.match(line)
        if heading:
            version = _HEADING_VERSION.match(heading[2])
            if version and _key(version[1]):
                level = len(heading[1])
                sections.append((version[1], []))
                continue
            if len(heading[1]) <= level:
                level = 0
        if level:
            sections[-1][1].append(line)
    return [
        Note(version, text, link)
        for version, lines in sections
        if span.holds(version) and (text := "\n".join(lines).strip())
    ]


def _bounded(notes: list[Note], span: _Span) -> tuple[tuple[Note, ...], bool]:
    """The notes newest first, cut where they pass MAX_LENGTH, and whether they were."""
    kept: list[Note] = []
    room = MAX_LENGTH
    for note in sorted(notes, key=lambda n: _key(n.version) or span.above, reverse=True):
        if len(note.text) > room:
            if room:
                kept.append(Note(note.version, note.text[:room], note.link))
            return tuple(kept), True
        kept.append(note)
        room -= len(note.text)
    return tuple(kept), False
