"""The one check between the hidden side and the public side.

Hidden tests are kept from coders by not being there. What can still carry them across is
text: an answer, a hint, a change to the spec, a message from the operator. ``quoted`` finds
values and names in such a text that occur only in hidden files. Its caller sends the text
back to be rephrased; nothing is ever blocked for good or torn down.

It catches copies, not paraphrases. A single plain word or a short number proves nothing, unless
the text marks it as a value by putting it in quotes.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator, Mapping

_MIN_CHARS = 3
_WINDOW = 6  # so many words in a row that are the same are a copy of a longer text
_ACRONYM = 4  # and words in capitals that are longer look like values
_SHOWN = 5
_READ = 1_000_000  # bytes of each file: more of it is not a test but its data
_FIELDS = re.compile(r"[;,|\t]")
_ESCAPED = re.compile(r"\\[nrt]")
_FEW_DIGITS = re.compile(r"[\d.,%+-]{0,4}")
_IN_QUOTES = "`'\"“”„"
_PROSE = ("hint", "id", "ids", "reason", "match")  # arguments that are about a test, not in it


def _flat(text: str) -> str:
    """Spaces as spaces, however they are written, and numbers without separators."""
    return " ".join(re.sub(r"(?<=\d)_(?=\d)", "", _ESCAPED.sub(" ", text)).split())


def _labels(value: ast.expr) -> list[ast.expr]:
    """What an argument about a test says: a text, a list of texts, or the keys of a table."""
    if isinstance(value, ast.Dict):
        return [key for key in value.keys if key]
    if isinstance(value, ast.List | ast.Tuple | ast.Set):
        return value.elts
    return [] if isinstance(value, ast.Call) else [value]


def _python_values(text: str) -> Iterator[str]:
    """Names of tests, and the constants they work with; not what is said about the tests."""
    nodes, lines = list(ast.walk(ast.parse(text))), text.encode().splitlines()
    prose: list[ast.expr] = [n.value for n in nodes if isinstance(n, ast.Expr)]  # docstrings
    prose += [n.msg for n in nodes if isinstance(n, ast.Assert) and n.msg]
    for call in (n for n in nodes if isinstance(n, ast.Call)):
        if isinstance(call.func, ast.Attribute) and call.func.attr == "criterion":
            prose += call.args
        prose += [k.value for k in call.keywords if k.arg in _PROSE]
    names = {n.id for n in prose if isinstance(n, ast.Name)}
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


def _json_values(value: object) -> Iterator[str]:
    if isinstance(value, dict | list):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _json_values(item)
    elif not isinstance(value, bool | None):
        yield str(value)


def _texts(path: str, content: bytes) -> Iterator[str]:
    """Every text in one hidden file that a reader could copy."""
    text = content.decode(errors="replace")
    try:
        if path.endswith(".py"):
            yield from _python_values(text)
            return
        if path.endswith(".json"):
            yield from _json_values(json.loads(text, parse_float=str, parse_int=str))
            return
    except (SyntaxError, ValueError, RecursionError):
        pass  # not what its name says: treat it like any other text
    yield text


def _values(text: str) -> Iterator[str]:
    """``text`` as a whole and in the parts that are quoted: lines, fields, runs of words."""
    yield text
    for line in text.splitlines():
        yield line
        yield from _FIELDS.split(line)
        yield from re.findall(r"""["']([^"']+)["']""", line)
        words = line.split()
        for start in range(len(words) - _WINDOW + 1):
            yield " ".join(words[start : start + _WINDOW])


def _plain(value: str) -> bool:
    """A single ordinary word or a short number: it can be there by chance."""
    word = value.strip(".,:;!?()")
    return bool(_FEW_DIGITS.fullmatch(value)) or (
        word.isalpha() and (word.islower() or word.istitle() or len(word) <= _ACRONYM)
    )


def _occurs(value: str, text: str, *, marked: bool = False) -> bool:
    """``value`` in ``text`` as a whole: ``1234`` does not occur in ``512345``."""
    if value not in text:  # nearly always, and much faster
        return False
    before = r"(?<!\w)" if value[0].isalnum() else ""
    after = r"(?!\w)" if value[-1].isalnum() else ""
    if marked:
        before, after = rf"[{_IN_QUOTES}]\s*", rf"\s*[{_IN_QUOTES}]"
    return re.search(before + re.escape(value) + after, text) is not None


def quoted(text: str, hidden: Mapping[str, bytes], public: str, *, most: int = _SHOWN) -> list[str]:
    """Hidden values that ``text`` gives away, leaving out whatever ``public`` already says."""
    text, known = _flat(text), _flat(public).casefold()
    found: list[str] = []
    seen: set[str] = set()
    for path, content in sorted(hidden.items()):
        parts = (value for text in _texts(path, content[:_READ]) for value in _values(text))
        for raw in (path.rsplit("/", 1)[-1], *parts):
            value = _flat(raw)
            if value in seen or len(value) < _MIN_CHARS or not any(c.isalnum() for c in value):
                continue
            seen.add(value)
            if not _occurs(value, text, marked=_plain(value)) or _occurs(value.casefold(), known):
                continue
            if not any(value in longer for longer in found):
                found.append(value)
            if len(found) == most:
                return found
    return found
