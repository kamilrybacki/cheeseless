"""The one check between the hidden side and the public side.

Hidden tests are kept from coders by not being there. What can still carry them across is
text: an answer, a hint, a change to the spec, a message from the operator. ``quoted`` finds
values and names in such a text that occur only in hidden files. Its caller sends the text
back to be rephrased; nothing is ever blocked for good or torn down.

It catches copies, not paraphrases, and it ignores plain words, which prove nothing.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Mapping

_MIN_CHARS = 4
_SHOWN = 5
_QUOTED = re.compile(r"""(["'])(.{4,}?)\1""")
_PLAIN_WORD = re.compile(r"[a-z]+|[A-Z][a-z]+|[A-Z]+")
_FEW_DIGITS = re.compile(r"[\d.,%+-]{0,4}")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _python_values(tree: ast.Module) -> Iterator[str]:
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # docstrings
    hints = {
        id(part)
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        for keyword in call.keywords
        if keyword.arg == "hint"
        for part in ast.walk(keyword.value)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
            yield node.name
        if not isinstance(node, ast.Constant) or id(node) in prose or id(node) in hints:
            continue
        if isinstance(node.value, bytes):
            yield from node.value.decode(errors="replace").splitlines()
        elif isinstance(node.value, str):
            yield from node.value.splitlines()
        elif isinstance(node.value, int | float) and not isinstance(node.value, bool):
            yield repr(node.value)


def _values(path: str, content: bytes) -> Iterator[str]:
    """What a reader could copy out of one hidden file."""
    yield path.rsplit("/", 1)[-1]
    text = content.decode(errors="replace")
    if path.endswith(".py"):
        try:
            yield from _python_values(ast.parse(text))
            return
        except (SyntaxError, ValueError):
            pass  # not valid Python: treat it like any other text file
    for line in text.splitlines():
        yield line
        yield from (match[2] for match in _QUOTED.finditer(line))


def _telling(value: str) -> bool:
    """Would seeing this value in public text prove that somebody read a hidden file?"""
    if len(value) < _MIN_CHARS or not any(c.isalnum() for c in value):
        return False
    return not _PLAIN_WORD.fullmatch(value) and not _FEW_DIGITS.fullmatch(value)


def _occurs(value: str, text: str) -> bool:
    """``value`` in ``text`` as a whole: ``1234`` does not occur in ``512345``."""
    before = r"(?<!\w)" if value[0].isalnum() else ""
    after = r"(?!\w)" if value[-1].isalnum() else ""
    return re.search(before + re.escape(value) + after, text) is not None


def quoted(text: str, hidden: Mapping[str, bytes], public: str) -> list[str]:
    """Hidden values that ``text`` gives away, leaving out whatever ``public`` already says."""
    text, public = _flat(text), _flat(public)
    found: list[str] = []
    for path, content in sorted(hidden.items()):
        for raw in _values(path, content):
            value = _flat(raw)
            if value in found or not _telling(value):
                continue
            if _occurs(value, text) and not _occurs(value, public):
                found.append(value)
                if len(found) == _SHOWN:
                    return found
    return found
