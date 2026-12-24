"""The public contract: the only thing every role may read.

It lives in ``acceptance/contract/``: ``spec.md`` is the spec in prose, ``criteria.yaml``
names the task, its criteria, and how the program is built and started. Parsing reports
every problem at once, in words the person or agent who wrote the file can act on.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import yaml

SPEC_FILE = "spec.md"
CRITERIA_FILE = "criteria.yaml"
MAX_CONTRACT_CHARS = 256 * 1024
_MOST_PROBLEMS = 25
# A dot only between two words: the task also names a directory and a git branch.
_ID = re.compile(r"[a-z0-9](?:[a-z0-9_-]|\.(?=[a-z0-9])){0,63}")
_NAME = "use up to 64 lowercase letters, digits and '-', such as"
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_RESERVED_ENV = frozenset({"PATH", "HOME"})
_HALF_A_CHARACTER = re.compile("[\ud800-\udfff]")
_TOP_KEYS = ("task", "run", "build", "tests", "env", "criteria")
_CRITERION_KEYS = ("id", "description", "examples", "regression")
_BOOLEANS = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False}


class ContractError(ValueError):
    """The contract cannot be used; ``problems`` lists everything that is wrong with it."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True, slots=True)
class Criterion:
    id: str
    description: str
    examples: tuple[tuple[str, str], ...] = ()
    # True for behaviour the project already has: its tests must pass before any work.
    regression: bool = False


@dataclass(frozen=True, slots=True)
class Contract:
    task: str
    spec: str
    criteria: tuple[Criterion, ...]
    run: tuple[str, ...]
    build: tuple[tuple[str, ...], ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    tests: tuple[str, ...] = ()  # the command that runs the hidden tests; without one, pytest does

    @property
    def commands(self) -> tuple[tuple[str, ...], ...]:
        """Everything that is started in a box, so that its tool has to be in there."""
        return (*self.build, self.run, *([self.tests] if self.tests else []))

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(c.id for c in self.criteria)

    def describe(self, criterion_id: str) -> str:
        found = next((c for c in self.criteria if c.id == criterion_id), None)
        return " ".join(found.description.split()) if found else ""


class _Loader(yaml.BaseLoader):
    """YAML in which every value is the text that was written.

    The usual rules turn ``12:30`` into 750, ``007`` into 7 and ``no`` into False, and of two
    keys with one name they drop the first without a word. All of that changes a contract behind
    its author's back.
    """

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.problems: list[str] = []

    def construct_scalar(self, node: yaml.ScalarNode) -> str:
        text = str(super().construct_scalar(node))
        if half := _HALF_A_CHARACTER.search(text):
            self.problems.append(
                f"line {node.start_mark.line + 1}: \\u{ord(half[0]):x} is only half of a "
                "character: write the character itself"
            )
        return text

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        lines: dict[str, int] = {}
        for key, _value in node.value:
            line = key.start_mark.line + 1
            if isinstance(key, yaml.ScalarNode) and lines.setdefault(key.value, line) != line:
                self.problems.append(
                    f"line {line}: {_shown(key.value)} is already on line {lines[key.value]}, and "
                    "only one of them can count: merge them"
                )
        return dict(super().construct_mapping(node, deep))


def _load(text: str, problems: list[str]) -> object:
    """The document as nested dicts, lists and texts, or None when it cannot be read."""
    try:
        loader = _Loader(text)
        data: object = loader.get_single_data()
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        mark = getattr(exc, "problem_mark", None)
        what = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        problems.append(
            f"{f'line {mark.line + 1}: ' if mark else ''}this is not valid YAML: {what}. If that "
            "is inside a text, put the text in quotes"
        )
        return None
    problems += loader.problems
    if data is None:
        problems.append("the file is missing or empty: it needs task, run and criteria")
    elif not isinstance(data, dict):
        problems.append(f"the file is {_shown(data)}: it needs the keys task, run and criteria")
    return data


def _shown(value: object) -> str:
    """A value as a message can show it, however long or deeply nested it is."""
    if isinstance(value, str):
        return repr(value[:60]) if value else "empty"
    if isinstance(value, dict):
        return "a mapping"
    return "a list" if isinstance(value, list) else "missing"


def _unknown(item: Mapping[str, object], known: Sequence[str], where: str) -> list[str]:
    names = [_shown(key) for key in item if key not in known]
    text = f"{where} has unknown keys: {', '.join(names[:5])} (known: {', '.join(known)})"
    return [text] if names else []


def _argv(value: object, where: str, problems: list[str]) -> tuple[str, ...]:
    args = value if isinstance(value, list) else []
    if not args or not args[0] or not all(isinstance(arg, str) for arg in args):
        example = '["python3", "-m", "app"]'
        problems.append(f"{where} must be one command as a list of texts, such as {example}")
        return ()
    if any("\0" in arg for arg in args):
        problems.append(f"{where} has a NUL character, which a command cannot carry: remove it")
    return tuple(args)


def _build(value: object, problems: list[str]) -> tuple[tuple[str, ...], ...]:
    if not isinstance(value, list) or any(isinstance(step, str) for step in value):
        example = '[["npm", "ci"], ["npm", "run", "build"]]'
        problems.append(
            f"build must be a list of commands, each a list of texts, such as {example}"
        )
        return ()
    return tuple(_argv(step, f"build[{i}]", problems) for i, step in enumerate(value))


def _env(value: object, problems: list[str]) -> dict[str, str]:
    if not isinstance(value, dict):
        problems.append("env must be a mapping of names and texts, such as {TZ: UTC}")
        return {}
    for name, item in value.items():
        if name in _RESERVED_ENV:
            problems.append(f"env: {name} is set by the box: remove it")
        elif not _ENV_NAME.fullmatch(name):
            problems.append(f"env: {_shown(name)} is no variable name: use letters, digits and '_'")
        elif not isinstance(item, str) or "\0" in item:
            problems.append(f"env: {name} must be a text without NUL characters")
    return value


def _examples(value: object, where: str, problems: list[str]) -> tuple[tuple[str, str], ...]:
    pairs = []
    for index, item in enumerate(value if isinstance(value, list) else [value]):
        texts = item if isinstance(item, dict) else {}
        first, second = texts.get("input"), texts.get("expected_output")
        if len(texts) == 2 and isinstance(first, str) and isinstance(second, str):
            pairs.append((first, second))
        else:
            problems.append(
                f"{where}: examples[{index}] must be the two texts 'input' and 'expected_output'"
            )
    return tuple(pairs)


def _criterion(item: object, where: str, problems: list[str]) -> Criterion:
    if not isinstance(item, dict):
        problems.append(f"{where} is {_shown(item)}: write '- id: ...' and 'description: ...'")
        return Criterion("", "")
    cid, description = item.get("id"), item.get("description")
    if isinstance(cid, str) and _ID.fullmatch(cid):
        where += f" ({cid})"
    else:
        problems.append(f"{where}: id is {_shown(cid)}: {_NAME} 'bad-row'")
        cid = ""
    if not isinstance(description, str) or not description.strip():
        problems.append(
            f"{where}: description is {_shown(description)}: say what the program has to do"
        )
        description = ""
    regression = str(item.get("regression", "false")).lower()
    if regression not in _BOOLEANS:
        problems.append(f"{where}: regression must be true or false")
    problems += _unknown(item, _CRITERION_KEYS, where)
    examples = _examples(item.get("examples") or [], where, problems)
    return Criterion(cid, description, examples, _BOOLEANS.get(regression, False))


def _task(value: object) -> str:
    """``value`` if it can be the name of a task, or ""."""
    right = isinstance(value, str) and _ID.fullmatch(value) and not value.endswith(".lock")
    return str(value) if right else ""


def _contract(data: Mapping[str, object], spec: str, problems: list[str]) -> Contract:
    problems += _unknown(data, _TOP_KEYS, "the file")
    task = _task(data.get("task"))
    if not task:
        problems.append(f"task is {_shown(data.get('task'))}: {_NAME} 'csv-export'")
    run = _argv(data.get("run"), "run", problems)
    build = _build(data.get("build") or [], problems)
    tests = _argv(data["tests"], "tests", problems) if data.get("tests") else ()
    env = _env(data.get("env") or {}, problems)
    items = data.get("criteria")
    if not isinstance(items, list) or not items:
        problems.append("criteria must be a list of '- id: ...', each with a 'description: ...'")
        items = []
    criteria = [_criterion(item, f"criteria[{i}]", problems) for i, item in enumerate(items)]
    ids = [criterion.id for criterion in criteria]
    problems += [
        f"criteria[{i}]: the id {cid!r} is taken by criteria[{ids.index(cid)}]: use another one"
        for i, cid in enumerate(ids)
        if cid and ids.index(cid) != i
    ]
    return Contract(task, spec, tuple(criteria), run, build, env, tests)


def named(criteria_yaml: str) -> str:
    """The task that a contract is about, or "". The rest of it may be half-written."""
    data = _load(criteria_yaml, []) if len(criteria_yaml) <= MAX_CONTRACT_CHARS else None
    return _task(data.get("task")) if isinstance(data, dict) else ""


def parse(criteria_yaml: str, spec: str) -> Contract:
    """Build a :class:`Contract`, or raise :class:`ContractError` naming every problem."""
    problems = []
    if not spec.strip():
        problems.append(f"{SPEC_FILE} is missing or empty: write down what the program does")
    size = len(spec) + len(criteria_yaml)
    if size > MAX_CONTRACT_CHARS:  # stop here: a parser has no limit of its own
        problems.append(
            f"{SPEC_FILE} and {CRITERIA_FILE} have {size} characters together, and the limit is "
            f"{MAX_CONTRACT_CHARS}: shorten them"
        )
        raise ContractError(problems)
    found: list[str] = []
    data = _load(criteria_yaml, found)
    contract = _contract(data, spec, found) if isinstance(data, dict) else None
    problems += [f"{CRITERIA_FILE}: {problem}" for problem in found]
    if len(problems) > _MOST_PROBLEMS:
        problems[_MOST_PROBLEMS:] = [f"and {len(problems) - _MOST_PROBLEMS} more problems"]
    if problems or contract is None:
        raise ContractError(problems)
    return contract
