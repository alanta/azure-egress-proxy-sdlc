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
the change's only by one of the given versions replaced by its new version, as a whole version.
"""

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable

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


class NotAProject(ValueError):
    """The text can't be read safely as an MSBuild project."""


def is_project(path: str) -> bool:
    return path.rsplit("/", 1)[-1].lower().endswith(PROJECT_FILES)


def changed_beyond(base: bytes, new: bytes, versions: Iterable[tuple[str, str]]) -> bool:
    """Whether the project changed beyond its references, its plain properties, and the given
    versions (each a current version and its new one) replaced. Fails closed: True when either
    side can't be read safely."""
    try:
        old_tree, new_tree = _parse(base), _parse(new)
        return not _same(_skeleton(old_tree), _skeleton(new_tree), list(versions))
    except (NotAProject, RecursionError):
        return True


def _parse(text: bytes) -> ET.Element:
    """The project's root, read as UTF-8 whatever its declaration says. Raises NotAProject."""
    try:
        decoded = text.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise NotAProject("not UTF-8") from error
    if UNSAFE.search(decoded):
        raise NotAProject("a DTD or an entity declaration")
    parser = ET.XMLParser(encoding="utf-8")  # noqa: S314 - no DTD, so no entity can be declared
    try:
        parser.feed(decoded.encode("utf-8"))
        return parser.close()
    except (ET.ParseError, ValueError) as error:
        raise NotAProject("not XML") from error


def _local(tag: object) -> str:
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


Skeleton = tuple[str, tuple[tuple[str, str], ...], str, tuple["Skeleton", ...]]


def _skeleton(root: ET.Element) -> Skeleton:
    """The project as compared: everything, but the references and plain properties directly
    in its groups, and a group left empty and without attributes."""
    if _local(root.tag) != "Project":
        return _whole(root)
    kept = []
    for child in root:
        name = _local(child.tag)
        if name == "ItemGroup" and not child.attrib:
            inner = tuple(_whole(c) for c in child if not _reference(c))
        elif name == "PropertyGroup" and not child.attrib:
            inner = tuple(_whole(c) for c in child if not _plain(c))
        else:
            kept.append(_whole(child))
            continue
        if inner or child.attrib or (child.text or "").strip():
            kept.append((str(child.tag), _attributes(child), (child.text or "").strip(), inner))
    return (str(root.tag), _attributes(root), (root.text or "").strip(), tuple(kept))


def _whole(element: ET.Element) -> Skeleton:
    if not isinstance(element.tag, str):
        return ("", (), "", ())  # a comment or a processing instruction
    return (
        element.tag,
        _attributes(element),
        (element.text or "").strip(),
        tuple(_whole(c) for c in element if isinstance(c.tag, str)),
    )


def _attributes(element: ET.Element) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(element.attrib.items()))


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


def _same(old: Skeleton, new: Skeleton, versions: list[tuple[str, str]]) -> bool:
    if old[0] != new[0] or len(old[1]) != len(new[1]) or len(old[3]) != len(new[3]):
        return False
    for (key, value), (new_key, new_value) in zip(old[1], new[1], strict=True):
        if key != new_key or not _value(value, new_value, versions):
            return False
    if not _value(old[2], new[2], versions):
        return False
    return all(_same(o, n, versions) for o, n in zip(old[3], new[3], strict=True))


def _value(old: str, new: str, versions: list[tuple[str, str]]) -> bool:
    """Whether a value is the base's, or the base's with one version replaced, as a whole."""
    if old == new:
        return True
    for current, version in versions:
        whole = re.compile(rf"(?<![\w.]){re.escape(current)}(?![\w.])")
        if len(whole.findall(old)) == 1 and whole.sub(version.replace("\\", "\\\\"), old) == new:
            return True
    return False
