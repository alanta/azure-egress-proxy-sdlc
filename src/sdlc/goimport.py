"""The import paths of a Go source file, read as far as the guard on `testing` needs (design
decision 15, the coordinator's decision on the evidence review).

Code that isn't a test can ask whether it runs under `go test` (`testing.Testing()`), and so
behave in a test otherwise than in the build CI checks. An agent's change that adds an import
of `testing` to a file that isn't a `_test.go` file refuses the attempt: a cheap, deterministic
guard, not a proof.

The reader is a small tokenizer: it skips comments, reads string literals, and collects the
literals of every `import` declaration. It fails closed: an import path with an escape, or text
it can't tokenize, is unknown, which counts as importing `testing` in the change and as not
importing it in the base.
"""

TESTING = "testing"


def imports_testing(source: bytes) -> bool:
    """Whether the Go source imports `testing`, or can't be read well enough to tell."""
    return testing_import(source) is not False


def testing_import(source: bytes) -> bool | None:
    """Whether the Go source imports `testing`, or None when it can't be read well enough to
    tell: text that isn't UTF-8 or can't be tokenized, or an import path with an escape."""
    try:
        paths = _imports(source.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if any("\\" in p for p in paths):
        return None
    return TESTING in paths


def _imports(text: str) -> list[str]:
    tokens = list(_tokens(text))
    found = []
    at = 0
    while at < len(tokens):
        if tokens[at] != ("word", "import"):
            at += 1
            continue
        at += 1
        if at < len(tokens) and tokens[at] == ("punct", "("):
            at += 1
            while at < len(tokens) and tokens[at] != ("punct", ")"):
                if tokens[at][0] == "string":
                    found.append(tokens[at][1])
                at += 1
        else:
            # An optional name (`.`, `_` or an identifier), then the path.
            while at < len(tokens) and tokens[at][0] != "string":
                if tokens[at] not in (("punct", "."),) and tokens[at][0] != "word":
                    break
                at += 1
            if at < len(tokens) and tokens[at][0] == "string":
                found.append(tokens[at][1])
    return found


def _tokens(text: str):
    """Words, string literals (their raw content) and single punctuation characters, with
    comments and runes skipped. Raises ValueError on an unterminated literal or comment."""
    at = 0
    end = len(text)
    while at < end:
        char = text[at]
        if text.startswith("//", at):
            newline = text.find("\n", at)
            at = end if newline < 0 else newline + 1
        elif text.startswith("/*", at):
            close = text.find("*/", at + 2)
            if close < 0:
                raise ValueError("an unterminated comment")
            at = close + 2
        elif char == "`":
            close = text.find("`", at + 1)
            if close < 0:
                raise ValueError("an unterminated raw string")
            yield ("string", text[at + 1 : close])
            at = close + 1
        elif char in "\"'":
            close = at + 1
            while close < end and text[close] != char:
                if text[close] == "\n":
                    raise ValueError("a literal across lines")
                close += 2 if text[close] == "\\" else 1
            if close >= end:
                raise ValueError("an unterminated literal")
            if char == '"':
                yield ("string", text[at + 1 : close])
            at = close + 1
        elif char.isalnum() or char == "_":
            start = at
            while at < end and (text[at].isalnum() or text[at] == "_"):
                at += 1
            yield ("word", text[start:at])
        elif char.isspace():
            at += 1
        else:
            yield ("punct", char)
            at += 1
