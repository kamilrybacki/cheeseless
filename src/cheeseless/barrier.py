"""The one check between the hidden side and the public side.

Hidden tests are kept from coders by not being there. What can still carry them across is
text: an answer, a hint, a change to the spec, a message from the operator. ``quoted`` finds
values and names in such a text that occur only in hidden files. Its caller sends the text
back to be rephrased; nothing is ever blocked for good or torn down.

It catches copies, not paraphrases. A single plain word or a short number proves nothing, unless
the text marks it as a value: in quotes, as code, or as an item of a list.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass

_MIN_CHARS = 3
_WINDOW = 6  # so many words in a row that are the same are a copy of a longer text
_ACRONYM = 4  # and words in capitals that are longer look like values
_READ = 1_000_000  # bytes of each file: more of it is not a test but its data
_FIELDS = re.compile(r"[;,|=:\t]")
_PHRASE = re.compile(r"[^\W\d_]+(?: [^\W\d_]+)+")
_ESCAPED = re.compile(r"\\[nrt]")
_FEW_DIGITS = re.compile(r"[\d.,%+-]{0,4}")
_DASHES = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-"))


@dataclass(frozen=True, slots=True)
class _Family:
    """Languages that write comments and strings alike."""

    names: str  # as files end
    note: str  # a comment
    long: str  # what opens and closes a string of several lines, and ...
    short: str = r"(?!)"  # ... one that ends in its line


_FAMILIES = (
    # What is in `...` is a command there, and no string.
    _Family("sh bash bats zsh rb pl pm t ex exs r jl", r"(?:^|(?<=[\s;]))\#[^\n]*", r"\"{3}|[\"']"),
    _Family(
        "js mjs cjs jsx ts mts cts tsx go java kt kts scala groovy swift rs c cc cpp h cs dart php",
        r"(?:^|(?<=[\s;,(){}]))//[^\n]*|/\*.*?\*/",
        r"\"{3}|`",
        r"[\"']",
    ),
    _Family("lua hs", r"(?:^|(?<=\s))--\s[^\n]*", r"(?!)", r"[\"']"),
)
_LANGUAGES = {name: family for family in _FAMILIES for name in family.names.split()}
_WORDS = re.compile(r"""[\s"'`()\[\]{}<>|&;,]+""")
_NUMBER = re.compile(r"(?<![\w.])\d[\d_]*(?:\.\d+)?(?![\w.])")
_TEST_NAME = re.compile(r"\b(?:[Tt]est[A-Z_]\w*|\w+_test)\b")
_SPELLED = re.compile(
    r"\\(?:u([0-9a-f]{4})|u\{([0-9a-f]{1,6})\}|x([0-9a-f]{2})|([\"'`\\$]))", re.IGNORECASE
)
_QUOTES = "`'\"“”„‘’‚«»*"
# What a text marks as a value: words in quotes or in bold; a line of code, or an item of a list.
_MARKED = re.compile(
    rf"[{_QUOTES}](?=([^{_QUOTES}\s](?:[^{_QUOTES}]*[^{_QUOTES}\s])?)[{_QUOTES}])"
    r"|^(?:[ ]{4}|\t|[ ]*(?:[-*+•]|\d+[.)])[ ])[ \t]*(?=(\S.*))",
    re.MULTILINE,
)
_PROSE = {  # arguments that are about a test, not in it, and the calls that take them
    "hint": (),
    "id": ("param",),
    "ids": ("parametrize", "fixture"),
    "reason": ("skip", "skipif", "xfail", "fail", "exit", "importorskip"),
    "match": ("raises", "warns"),
}
_MARKS = ("criterion", "tell")  # what they say is public
_SAYS = ("fail", "skip", "xfail")  # calls that only talk about a test


def _flat(text: str) -> str:
    """Spaces as spaces and dashes as dashes, however they are written: some models never write a
    plain dash in a date."""
    return " ".join(_ESCAPED.sub(" ", text).translate(_DASHES).split())


def _labels(value: ast.expr) -> list[ast.expr]:
    """What an argument about a test says: a text, a list of texts, or the keys of a table."""
    if isinstance(value, ast.Dict):
        return [key for key in value.keys if key]
    if isinstance(value, ast.List | ast.Tuple | ast.Set):
        return value.elts
    return [] if isinstance(value, ast.Call) else [value]


def _is_prose(argument: ast.keyword, call: str) -> bool:
    """``id="A-7"`` names a case in ``param(...)``. Everywhere else it is data."""
    calls = _PROSE.get(argument.arg or "")
    return calls is not None and (not calls or call in calls)


def _python_values(text: str) -> Iterator[str]:
    """Names of tests, and the constants they work with; not what is said about the tests."""
    nodes, lines = list(ast.walk(ast.parse(text))), text.encode().splitlines()
    alone = (n.value for n in nodes if isinstance(n, ast.Expr))
    prose: list[ast.expr] = [value for value in alone if isinstance(value, ast.Constant)]
    prose += [n.msg for n in nodes if isinstance(n, ast.Assert) and n.msg]
    raised = [n.exc for n in nodes if isinstance(n, ast.Raise)]
    names: set[str] = set()
    for call in (n for n in nodes if isinstance(n, ast.Call)):
        name = getattr(call.func, "attr", "") or getattr(call.func, "id", "")
        if name in _MARKS:  # also after tell = pytest.mark.tell
            prose += call.args
            names |= {arg.id for arg in call.args if isinstance(arg, ast.Name)}
        elif name in _SAYS or call in raised:
            prose += call.args
        said = [k for k in call.keywords if _is_prose(k, name)]
        prose += [k.value for k in said]
        names |= {k.value.id for k in said if k.arg != "id" and isinstance(k.value, ast.Name)}
    for made in (n for n in nodes if isinstance(n, ast.Assign)):  # HINT = "...", hint=HINT
        if any(isinstance(target, ast.Name) and target.id in names for target in made.targets):
            prose.append(made.value)
    skipped = {id(part) for value in prose for label in _labels(value) for part in ast.walk(label)}
    for node in nodes:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
            yield node.name
        elif isinstance(node, ast.Constant) and id(node) not in skipped:
            value = node.value
            if isinstance(value, bytes):
                yield value.decode(errors="replace")
            elif isinstance(value, str):
                yield value
            elif isinstance(value, int | float) and not isinstance(value, bool):
                yield repr(value)
                yield lines[node.lineno - 1][node.col_offset : node.end_col_offset].decode()


def _code_values(text: str, family: _Family) -> Iterator[str]:
    """Other languages: strings and here-documents, numbers, the names of tests, and all words that
    are in no comment, because in a shell a value needs no quotes."""
    parts = re.compile(
        rf"(?P<note>{family.note})"
        r"|<<<?[-~]?[ ]*([\"'`]?)(?P<tag>[A-Za-z_]\w*)\2[^\n]*\n(?P<body>.*?)^\s*(?P=tag)\b"
        rf"|(?P<long>{family.long})(?P<lines>(?:\\.|(?!(?P=long)).)*)(?P=long)"
        rf"|(?P<short>{family.short})(?P<line>(?:\\.|(?!(?P=short))[^\n])*)(?P=short)",
        re.DOTALL | re.MULTILINE,
    )
    code, at = [], 0
    for found in parts.finditer(text):
        string = found["lines"] or found["line"] or ""
        yield from (found["body"] or "", string, _SPELLED.sub(_character, string))
        if found["note"] or (string and "$(" not in string):
            code.append(text[at : found.start()])
            at = found.end()
    words = " ".join([*code, text[at:]])
    yield from _WORDS.split(words)
    yield from (
        form for number in _NUMBER.findall(words) for form in (number, number.replace("_", ""))
    )
    yield from _TEST_NAME.findall(words)
    yield parts.sub(lambda found: "" if found["note"] else found[0], text)


def _character(spelled: re.Match[str]) -> str:
    code = spelled[1] or spelled[2] or spelled[3]
    return chr(min(int(code, 16), 0x10FFFF)) if code else spelled[4]


def _json_values(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        yield from value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _json_values(item)
    elif not isinstance(value, bool | None):
        yield str(value)


def _texts(path: str, content: bytes) -> Iterator[str]:
    """Every text in one hidden file that a reader could copy."""
    text = content.decode(errors="replace")
    kind = path.rpartition(".")[2]
    family = _LANGUAGES.get("sh" if text.startswith("#!") and "/" in kind else kind)
    try:
        if path.endswith(".py"):
            yield from _python_values(text)
            return
        if path.endswith(".json"):
            yield from _json_values(json.loads(text, parse_float=str, parse_int=str))
            return
    except (SyntaxError, ValueError, RecursionError, MemoryError):  # MemoryError: nested too deeply
        pass  # not what its name says: treat it like any other text
    if family:
        yield from _code_values(text, family)
    else:
        yield text


def _values(text: str) -> Iterator[str]:
    """``text`` as a whole and in the parts that are quoted: lines, fields, runs of words."""
    yield text
    for line in text.splitlines():
        yield line
        yield from (match[1] for match in re.finditer(r"""(?=["'](.+?)["'])""", line))
        for field in _FIELDS.split(line):
            if not (_PHRASE.fullmatch(field.strip()) and field.islower()):  # a piece of prose
                yield field
        words = line.split()
        # Out of a line, a date or an amount is a value and an ordinary word is none.
        yield from (word.strip(".,:;!?()[]{}\"'") for word in words if re.search(r"\d", word))
        for start in range(len(words) - _WINDOW + 1):
            yield " ".join(words[start : start + _WINDOW])


def _size(value: str) -> int:
    return sum(c.isalnum() for c in value)


def _plain(value: str) -> bool:
    """A single ordinary word or a short number: it can be there by chance."""
    word = value.strip(".,:;!?()")
    if _size(value) < _MIN_CHARS or _FEW_DIGITS.fullmatch(value):
        return True
    return word.isalpha() and (word.islower() or word.istitle() or len(word) <= _ACRONYM)


def _occurs(value: str, text: str) -> bool:
    """``value`` in ``text`` as a whole: ``1234`` does not occur in ``512345``."""
    if not value or value not in text:  # nearly always, and much faster
        return False
    before = r"(?<!\w)" if value[0].isalnum() else ""
    after = r"(?!\w)" if value[-1].isalnum() else ""
    return re.search(before + re.escape(value) + after, text) is not None


def _without_names(text: str, criteria: Collection[str]) -> str:
    """``text`` without what follows ``[criterion]``, up to the end of the string or the line. In
    the name of a test that is public. An apostrophe in a word does not end a string."""
    either = "|".join(map(re.escape, criteria))
    behind = r"""(?:\\.|[^"'`\\\n]|["'`](?=\w))*"""
    return re.sub(rf"\[(?:{either})\]{behind}", "", text)


def quoted(
    text: str, hidden: Mapping[str, bytes], public: str, *, named: Collection[str] = ()
) -> list[str]:
    """Hidden values that ``text`` gives away, leaving out whatever ``public`` already says.

    ``named``: criteria that stand in brackets in the names of tests, see ``inside/command.py``.
    """
    marks = (_flat(match[1] or match[2]) for match in _MARKED.finditer(text))
    marked = sorted({mark for mark in marks if _size(mark) >= _MIN_CHARS})
    text, known = _flat(text), _flat(public).casefold()
    found: list[str] = []
    for path, content in sorted(hidden.items()):
        content = content[:_READ]
        if named:
            content = _without_names(content.decode(errors="replace"), named).encode()
        # Folders have names as well, but this one is no secret.
        names = [part for part in path.split("/") if part != "hidden"]
        for whole in (*names, *_texts(path, content)):
            flat = _flat(whole)
            copied = (v for v in map(_flat, _values(whole)) if _occurs(v, text) and not _plain(v))
            for value in (*copied, *(mark for mark in marked if _occurs(mark, flat))):
                if not _occurs(value.casefold(), known) and not any(value in v for v in found):
                    found.append(value)
    return found
