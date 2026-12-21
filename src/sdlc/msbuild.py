"""How far an agent may change an ordinary MSBuild project file (design decision 15, the
coordinator's decision on the evidence review).

A project file in the footprint (`.csproj`, `.fsproj`, `.vbproj`) that isn't held to its
targets' lines may change beyond them only by adding, removing or changing `PackageReference`
and `ProjectReference` items, and plain properties, in the `ItemGroup` and `PropertyGroup`
elements directly under `Project`. A breaking upgrade can then add or adjust a reference, or a
setting such as `TargetFramework`, while a target, a task, an import, an SDK, a compile item or
a condition stays exactly as the base has it, but for a target's version. Anything else could
make verification and CI green without judging the change: a `<Target>` with an `<Exec>` hooked
into the build, an overridden `CoreCompile`, or `<Compile Remove>`.

Only a group without attributes gives up its references and properties to the comparison, so
nothing in a conditioned group may change. A plain property is one of `PROPERTIES`, the settings
a breaking upgrade needs, with no attribute, no child element and no property function (`$([`)
in its value: a list of what is allowed, not of what isn't, since MSBuild has many properties
that remove sources, switch imports off or move restore to another feed. It grows when a run
shows it needs to. A reference is taken out of the comparison only when it says no more than
which package or project, and which version: `Include`, `Update` or `Remove` without `$`, `@`,
`%` or a wildcard, and `Version` or `VersionOverride`, as an attribute or a child, without `$`.
Anything else on a reference, such as `AdditionalProperties`, `Targets` or `ExcludeAssets`,
keeps it in the comparison, exactly.

Both sides are parsed with the standard library and are untrusted: text that isn't UTF-8, a
DTD or an entity declaration, a file that doesn't parse, or one nested too deeply to compare
refuses the change. Comments and whitespace don't count. A value of the base may differ from
the change's only by a target's version replaced by its new version, as a whole version, and
only where a version is written on the target's recorded line: an SDK's (the `Sdk` attribute,
the `Version` next to it, an `Sdk` element's attributes), a reference's version, or a
property's value. A condition, an import's project or any other value stays as it is.

`versioned_sdks` reads, with the same parser, which SDKs a project declares with a version
for `nuget_transitive`; `package_versions` the versions a central file gives a package, and
`pin_reference` whether a project references it as a pin does, for `nuget_check`; and
`manages_centrally` whether a central file turns central package management on,
`sets_property` whether a project may set a property, and `unreferenced` whether a pin's
reference may be added to a project, for `nuget_apply`.
"""

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple
from xml.parsers import expat

PROJECT_FILES = (".csproj", ".fsproj", ".vbproj")
REFERENCES = ("PackageReference", "ProjectReference")
# The properties an agent may add, remove or change: the settings a breaking upgrade needs. Any
# other property is compared exactly, as any element is.
PROPERTIES = frozenset(
    p.lower()
    for p in (
        "TargetFramework",
        "TargetFrameworks",
        "LangVersion",
        "Nullable",
        "ImplicitUsings",
        "RuntimeIdentifier",
        "RuntimeIdentifiers",
        "OutputType",
        "IsAspireHost",
        "UserSecretsId",
        "RootNamespace",
        "AssemblyName",
    )
)
# What a reference may say: which package or project, and which version.
NAMING = ("Include", "Update", "Remove")
VERSIONS = ("Version", "VersionOverride")
UNSAFE = re.compile(r"(?i)<!(DOCTYPE|ENTITY)")
# A start tag's name, and each of its attributes with its quoted value, as bytes.
START_TAG = re.compile(rb"<[^\s/>]+")
ATTRIBUTE = re.compile(rb"\s+([^\s=/>]+)\s*=\s*(\"[^\"]*\"|'[^']*')")
LINE_BREAK = re.compile(rb"\r\n|\r|\n")


class NotAProject(ValueError):
    """The text can't be read safely as an MSBuild project."""


def is_project(path: str) -> bool:
    return path.rsplit("/", 1)[-1].lower().endswith(PROJECT_FILES)


class Sdk(NamedTuple):
    """An SDK a project declares with a version, and whether an `Import` declares it."""

    name: str
    version: str
    imported: bool = False


def versioned_sdks(text: bytes) -> list[Sdk]:
    """Each SDK the project declares with a version: in the `Sdk` attribute of `Project`, which
    may list several (`A/1.0;B`), in an `Sdk` element under `Project`, or in an `Import`
    anywhere that names an SDK and its version (`imported`). An SDK without a version, which
    global.json or the .NET SDK resolves, isn't one. Raises NotAProject when the text can't be
    read safely."""
    root = _parse(text).root
    if root is None or _local(root.tag) != "Project":
        raise NotAProject("not an MSBuild project")
    found = []
    for sdk in root.get("Sdk", "").split(";"):
        name, slash, version = (part.strip() for part in sdk.partition("/"))
        if name and slash and version:
            found.append(Sdk(name, version))
    for element in root:
        name, version = (element.get(key, "").strip() for key in ("Name", "Version"))
        if _local(element.tag) == "Sdk" and name and version:
            found.append(Sdk(name, version))
    for element in root.iter():
        name, version = (element.get(key, "").strip() for key in ("Sdk", "Version"))
        if _local(element.tag) == "Import" and name and version:
            found.append(Sdk(name, version, imported=True))
    return found


def package_versions(text: bytes, package: str) -> list[str]:
    """The versions each `PackageVersion` item that names the package gives it, in a file such
    as Directory.Packages.props: as a `Version` attribute or child, or "" for an item that gives
    none, such as one that removes it. MSBuild compares item types and metadata names without
    case, and NuGet package names too (`_names`). Raises NotAProject when the text can't be read
    safely."""
    root = _parse(text).root
    if root is None:
        raise NotAProject("not parsed")
    found = []
    for element in root.iter():
        if not _named_as(element.tag, "PackageVersion") or not _names(element, package):
            continue
        given = [v.strip() for k, v in element.attrib.items() if _named_as(k, "Version")]
        given += [(c.text or "").strip() for c in element if _named_as(c.tag, "Version")]
        found += given or [""]
    return found


def pin_reference(text: bytes, package: str) -> bool:
    """Whether the project references the package once, as a pin does: one `PackageReference`
    names it (`_names`), and that one includes it alone, as its only attribute, with no
    version or other child, in an `ItemGroup` without attributes directly under `Project`. Not
    when another `PackageReference` may apply to it too: one that doesn't name its packages
    literally (`_literal`), such as `Update="*"`, or an item definition, which names none.
    Raises NotAProject when the text can't be read safely."""
    root = _parse(text).root
    if root is None:
        raise NotAProject("not parsed")
    references = [e for e in root.iter() if _named_as(e.tag, "PackageReference")]
    named = [e for e in references if _names(e, package)]
    if not all(_literal(e) for e in references) or len(named) != 1 or _local(root.tag) != "Project":
        return False
    (reference,) = named
    groups = [g for g in root if _local(g.tag) == "ItemGroup" and not g.attrib]
    return (
        any(reference in list(group) for group in groups)
        and list(reference.attrib) == ["Include"]
        and reference.get("Include", "").strip().casefold() == package.casefold()
        and len(reference) == 0
    )


def unreferenced(text: bytes, package: str) -> bool:
    """Whether a pin's reference to the package may be added to the project, so that it is the
    one item that applies to the package (`pin_reference`): no `PackageReference` names it, and
    each names its packages literally (`_literal`). Raises NotAProject when the text can't be
    read safely."""
    references = [e for e in _project(text).iter() if _named_as(e.tag, "PackageReference")]
    return all(_literal(e) and not _names(e, package) for e in references)


def manages_centrally(text: bytes) -> bool:
    """Whether a central file such as Directory.Packages.props turns on central package
    management for every project it governs: it sets `ManagePackageVersionsCentrally` to
    `true`, and every time it sets it, it does so directly in a `PropertyGroup` without
    attributes under `Project`, without a condition of its own. MSBuild keeps a property's
    whitespace and NuGet compares its value as MSBuild conditions do, `'$(…)' == 'true'`: exactly,
    but for case. Raises NotAProject when the text can't be read safely."""
    root = _project(text)
    groups = [g for g in root if _named_as(g.tag, "PropertyGroup") and not g.attrib]
    plain = {p for g in groups for p in g}
    found = _elements(root, "ManagePackageVersionsCentrally")
    return bool(found) and all(
        e in plain and not e.attrib and len(e) == 0 and (e.text or "").casefold() == "true"
        for e in found
    )


def sets_property(text: bytes, name: str) -> bool:
    """Whether the project may set the property: an element of that name anywhere in it, in a
    `PropertyGroup` with a condition or without, or in a target. Raises NotAProject when the
    text can't be read safely."""
    return bool(_elements(_project(text), name))


def _project(text: bytes) -> ET.Element:
    """The root of an MSBuild project. Raises NotAProject when the text can't be read safely or
    isn't a project."""
    root = _parse(text).root
    if root is None or _local(root.tag) != "Project":
        raise NotAProject("not an MSBuild project")
    return root


def _elements(root: ET.Element, name: str) -> list[ET.Element]:
    """The elements of that name, in any case, as MSBuild compares names."""
    return [e for e in root.iter() if _named_as(e.tag, name)]


def _names(element: ET.Element, package: str) -> bool:
    """Whether the item includes, updates or removes the package: each of `Include`, `Update`
    and `Remove`, in any case, is a `;` list. NuGet's package names compare without case."""
    return any(
        package.casefold() in {p.strip().casefold() for p in value.split(";")}
        for value in _naming(element)
    )


def _literal(element: ET.Element) -> bool:
    """Whether the item names its packages literally: by `Include`, `Update` or `Remove`, none
    with a property, an item list, metadata or a wildcard, which may name any package."""
    naming = _naming(element)
    return bool(naming) and not any(c in value for value in naming for c in "$@%*?")


def _naming(element: ET.Element) -> list[str]:
    """The values of the item's `Include`, `Update` and `Remove`, in any case."""
    return [v for k, v in element.attrib.items() if any(_named_as(k, n) for n in NAMING)]


def _named_as(name: object, wanted: str) -> bool:
    """Whether a tag or an attribute has that name: MSBuild compares item types and metadata
    names without case."""
    return _local(name).casefold() == wanted.casefold()


def changed_beyond(base: bytes, new: bytes, lines: Mapping[int, Iterable[tuple[str, str]]]) -> bool:
    """Whether the project changed beyond its references, its plain properties, and its
    targets' versions (`lines`: by the base's line a target is recorded on, each current
    version and its new one) replaced where a version is written on that line. Fails closed:
    True when either side can't be read safely."""
    allowed = {line: list(pairs) for line, pairs in lines.items()}
    try:
        old, changed = _parse(base), _parse(new)
        return not _same(old.skeleton(), changed.skeleton(), allowed)
    except (NotAProject, RecursionError):
        return True


class _Parsed:
    """A project's tree, with where each element's start tag and text are in its text."""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.starts: dict[ET.Element, int] = {}  # the start tag's byte offset
        self.text_lines: dict[ET.Element, int] = {}  # the line its text starts on
        self.root: ET.Element | None = None

    def skeleton(self) -> "Skeleton":
        if self.root is None:
            raise NotAProject("not parsed")
        return _skeleton(self.root, self)

    def attribute_line(self, element: ET.Element, key: str) -> int | None:
        """The line an attribute's value starts on, read from the element's start tag one
        attribute at a time, so that a name inside another attribute's value isn't taken for
        it. Lines break as XML breaks them: at CRLF, CR or LF."""
        start = self.starts.get(element)
        if start is None:
            return None
        tag = START_TAG.match(self.raw, start)
        at = tag.end() if tag else len(self.raw)
        while found := ATTRIBUTE.match(self.raw, at):
            if found.group(1).decode() == key:
                return len(LINE_BREAK.findall(self.raw, 0, found.start(2))) + 1
            at = found.end()
        return None


def _parse(text: bytes) -> _Parsed:
    """The project, read as UTF-8 whatever its declaration says. Raises NotAProject."""
    try:
        decoded = text.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise NotAProject("not UTF-8") from error
    if UNSAFE.search(decoded):
        raise NotAProject("a DTD or an entity declaration")
    parsed = _Parsed(decoded.encode("utf-8"))
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate("utf-8", "}")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    # The open elements, each with whether a child has started: text after one is a tail.
    stack: list[list[Any]] = []

    def start(tag: str, attributes: dict[str, str]) -> None:
        if stack:
            stack[-1][1] = True
        element = builder.start(_name(tag), {_name(k): v for k, v in attributes.items()})
        parsed.starts[element] = parser.CurrentByteIndex
        stack.append([element, False])

    def end(tag: str) -> None:
        builder.end(_name(tag))
        stack.pop()

    def data(chunk: str) -> None:
        builder.data(chunk)
        if stack and not stack[-1][1] and chunk.strip() and stack[-1][0] not in parsed.text_lines:
            leading = chunk[: len(chunk) - len(chunk.lstrip())]
            parsed.text_lines[stack[-1][0]] = parser.CurrentLineNumber + leading.count("\n")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data
    try:
        parser.Parse(parsed.raw, True)
        parsed.root = builder.close()
    except (expat.ExpatError, ValueError) as error:
        raise NotAProject("not XML") from error
    return parsed


def _name(name: str) -> str:
    """A name as ElementTree writes it: `{namespace}local`."""
    return f"{{{name}" if "}" in name else name


def _local(tag: object) -> str:
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


# An element as compared: its tag, its attributes, its text, and its children. An attribute,
# and the text, carry the line they are on where a target's version may be replaced in them,
# else None.
Skeleton = tuple[
    str, tuple[tuple[str, str, int | None], ...], tuple[str, int | None], tuple["Skeleton", ...]
]


def _skeleton(root: ET.Element, parsed: _Parsed) -> Skeleton:
    """The project as compared: everything, but the references and plain properties directly
    in its groups, and a group left empty and without attributes."""
    if _local(root.tag) != "Project":
        return _whole(root, parsed)
    kept = []
    for child in root:
        name = _local(child.tag)
        if name == "ItemGroup" and not child.attrib:
            inner = tuple(_whole(c, parsed) for c in child if not _reference(c))
        elif name == "PropertyGroup" and not child.attrib:
            inner = tuple(_whole(c, parsed, property_=True) for c in child if not _plain(c))
        else:
            kept.append(_whole(child, parsed))
            continue
        if inner or child.attrib or (child.text or "").strip():
            kept.append(
                (str(child.tag), _attributes(child, parsed), _text(child, parsed, False), inner)
            )
    return (str(root.tag), _attributes(root, parsed), _text(root, parsed, False), tuple(kept))


def _whole(
    element: ET.Element, parsed: _Parsed, *, property_: bool = False, version: bool = False
) -> Skeleton:
    """The element and everything in it. `property_` says it is a property, directly in a
    `PropertyGroup` (with a condition or without), whose value may hold a target's version;
    `version`, that it is the version child of a reference."""
    if not isinstance(element.tag, str):
        return ("", (), ("", None), ())  # a comment or a processing instruction
    name = _local(element.tag)
    return (
        element.tag,
        _attributes(element, parsed),
        _text(element, parsed, property_ or version),
        tuple(
            _whole(
                c,
                parsed,
                property_=name == "PropertyGroup",
                version=name in REFERENCES and _local(c.tag) in VERSIONS,
            )
            for c in element
            if isinstance(c.tag, str)
        ),
    )


def _attributes(element: ET.Element, parsed: _Parsed) -> tuple[tuple[str, str, int | None], ...]:
    return tuple(
        (key, value, parsed.attribute_line(element, key) if _versioned(element, key) else None)
        for key, value in sorted(element.attrib.items())
    )


def _versioned(element: ET.Element, key: str) -> bool:
    """Whether a target's version may be written in the attribute: an SDK's (the `Sdk`
    attribute, the `Version` of an element that names an SDK, any attribute of an `Sdk`
    element) or a reference's version. Never a condition, an import's project, or any other
    value of the file."""
    name = _local(element.tag)
    return (
        key == "Sdk"
        or (key == "Version" and "Sdk" in element.attrib)
        or name == "Sdk"
        or (name in REFERENCES and key in VERSIONS)
    )


def _text(element: ET.Element, parsed: _Parsed, versioned: bool) -> tuple[str, int | None]:
    return (element.text or "").strip(), parsed.text_lines.get(element) if versioned else None


def _reference(element: ET.Element) -> bool:
    """Whether the element is a reference that says only which package or project, and which
    version."""
    if _local(element.tag) not in REFERENCES:
        return False
    named = False
    for key, value in element.attrib.items():
        if key in NAMING and value and not any(c in value for c in "$@%*?"):
            named = True
        elif key not in VERSIONS or "$" in value:
            return False
    return named and all(
        isinstance(c.tag, str)
        and c.tag in VERSIONS
        and not c.attrib
        and len(c) == 0
        and "$" not in (c.text or "")
        for c in element
    )


def _plain(element: ET.Element) -> bool:
    return (
        isinstance(element.tag, str)
        and element.tag.lower() in PROPERTIES
        and not element.attrib
        and len(element) == 0
        and "$([" not in (element.text or "")
    )


def _same(old: Skeleton, new: Skeleton, lines: dict[int, list[tuple[str, str]]]) -> bool:
    """Whether the change's element is the base's, but for a target's version replaced in a
    value of the base that may hold one, on that target's recorded line."""
    if old[0] != new[0] or len(old[1]) != len(new[1]) or len(old[3]) != len(new[3]):
        return False
    for (key, value, line), (new_key, new_value, _) in zip(old[1], new[1], strict=True):
        if key != new_key or not _value(value, new_value, _at(lines, line)):
            return False
    if not _value(old[2][0], new[2][0], _at(lines, old[2][1])):
        return False
    return all(_same(o, n, lines) for o, n in zip(old[3], new[3], strict=True))


def _at(lines: dict[int, list[tuple[str, str]]], line: int | None) -> list[tuple[str, str]]:
    return [] if line is None else lines.get(line, [])


def _value(old: str, new: str, versions: list[tuple[str, str]]) -> bool:
    """Whether a value is the base's, or the base's with one version replaced, as a whole."""
    if old == new:
        return True
    for current, version in versions:
        whole = re.compile(rf"(?<![\w.]){re.escape(current)}(?![\w.])")
        if len(whole.findall(old)) == 1 and whole.sub(version.replace("\\", "\\\\"), old) == new:
            return True
    return False
