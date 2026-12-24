"""The skills that come with cheeseless, and the directories where agents look for them.

They are copied. A link into this package would lead nowhere once cheeseless is updated with another
Python or removed, and a copy can be committed to a project or changed by its owner. Each copy holds
a list of what was written. By that an old copy, which is replaced, can be told from one that
somebody has changed, which is kept.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import yaml

from cheeseless.operator import OperatorError

SOURCE = Path(__file__).with_name("skills")
RECORD = ".installed.json"
_INSIDE = re.compile(r"\w[\w.-]*(/\w[\w.-]*)*")  # a path that stays in the directory it starts from
PLACES: Mapping[str, Callable[[], Path]] = {
    "claude": lambda: Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude", "skills"),
    "codex": lambda: Path("~/.agents/skills"),  # several other agents look here as well
}
_STATES = {
    "missing": "not installed",
    "current": "installed",
    "old": "from another version of cheeseless",
    "theirs": "changed by somebody",
}
_NEXT = """
Next: tell your agent what you want, and that it should use cheeseless. /cheeseless in Claude Code
and $cheeseless in Codex do that, too. Run this command again after an update of cheeseless."""
_CODEX = """
Codex also needs the MCP server, because cheeseless cannot start boxes in the sandbox of its shell:
  codex mcp add cheeseless -- cheeseless mcp"""


def names() -> list[str]:
    return sorted(path.parent.name for path in SOURCE.glob("*/SKILL.md"))


def about(name: str) -> str:
    """The first sentence of a skill's description: what it does. The others say when to use it."""
    _, head, _ = (SOURCE / name / "SKILL.md").read_text("utf-8").split("---\n", 2)
    return str(yaml.safe_load(head)["description"]).partition(". ")[0]


def _digest(path: Path) -> str:
    """What is in a file, in short; "" when there is no file."""
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


@dataclass(frozen=True)
class Copy:
    """One skill in one directory: the digests of what belongs there, was put there and is there."""

    name: str
    folder: Path

    @cached_property
    def wanted(self) -> dict[str, str]:
        top = SOURCE / self.name
        return {str(p.relative_to(top)): _digest(p) for p in sorted(top.rglob("*")) if p.is_file()}

    @cached_property
    def written(self) -> dict[str, str]:
        """The list from last time. It may have come with a project, so it is not trusted."""
        try:
            found = json.loads((self.folder / RECORD).read_text("utf-8"))
        except (OSError, ValueError, RecursionError):
            return {}
        known = found.items() if isinstance(found, dict) else ()
        return {name: str(digest) for name, digest in known if _INSIDE.fullmatch(name)}

    @cached_property
    def there(self) -> dict[str, str]:
        """Files that never were ours are left out: they are nobody's business."""
        return {n: _digest(self.folder / n) for n in sorted({*self.wanted, *self.written})}

    @property
    def obstacle(self) -> str:
        """Why this is not ours to replace, or ""."""
        if self.folder.is_symlink():
            return f"it is a link to {self.folder.resolve()}"
        known = {n: (self.written.get(n, ""), self.wanted.get(n, "")) for n in self.there}
        changed = [name for name, digest in self.there.items() if digest not in known[name]]
        return f"somebody has changed {', '.join(changed)}" if changed else ""

    @property
    def state(self) -> str:
        """One of ``_STATES``."""
        if not self.folder.is_symlink() and not any(self.there.values()):
            return "missing"
        if self.obstacle:
            return "theirs"
        return "current" if self.there == self.wanted else "old"

    def write(self) -> None:
        if self.folder.is_symlink():
            self.folder.unlink()
        elif self.there == self.wanted == self.written:
            return
        for name in self.wanted:
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((SOURCE / self.name / name).read_bytes())
        self._drop(self.written.keys() - self.wanted.keys())
        (self.folder / RECORD).write_text(json.dumps(self.wanted, indent=1) + "\n")

    def remove(self) -> None:
        if self.folder.is_symlink():
            self.folder.unlink()
        else:
            self._drop([*self.there, RECORD])

    def _drop(self, files: Iterable[str]) -> None:
        """Delete files, and every directory that is empty then."""
        for name in files:
            (self.folder / name).unlink(missing_ok=True)
            for parent in Path(name).parents:  # the last one is ".", the skill's own directory
                with suppress(OSError):
                    (self.folder / parent).rmdir()


def place(where: str) -> Path:
    """The directory that ``--for`` names."""
    if where not in PLACES and "/" not in where and not where.startswith((".", "~")):
        raise OperatorError(
            f"{where!r} is not an agent that cheeseless knows. Use {' or '.join(PLACES)}, or the "
            f"directory where your agent looks for skills. That one needs a slash: ./{where}"
        )
    path = PLACES[where]() if where in PLACES else Path(where)
    return path.expanduser().absolute()


def copies(where: Iterable[str]) -> list[Copy]:
    return [Copy(name, folder / name) for folder in map(place, where) for name in names()]


def outdated() -> list[str]:
    """The agents with copies that a new installation would replace."""
    return [agent for agent in PLACES if any(copy.state == "old" for copy in copies([agent]))]


# -- the command -------------------------------------------------------------------------------


def main(action: str, where: Sequence[str], *, force: bool) -> int:
    said: list[str] = []
    try:
        for line in {"list": _list, "install": _install, "remove": _remove}[action](where, force):
            said.append(line)
    except OSError as exc:
        raise OperatorError(f"cannot {action} the skills: {exc}") from exc
    finally:  # and not on the way, or `| head` could end the work half done
        if said:
            print("\n".join(said))
    return 0


def _list(where: Sequence[str], _force: bool) -> Iterator[str]:
    width = max(map(len, names()))
    yield from (f"{name:<{width}}  {about(name)}" for name in names())
    yield ""
    for agent in where or PLACES:
        found: dict[str, list[str]] = {}
        for copy in copies([agent]):
            found.setdefault(_STATES[copy.state], []).append(copy.name)
        parts = [f"{state} ({', '.join(them)})" for state, them in found.items()]
        yield f"{agent}, in {place(agent)}: {', '.join(parts if len(found) > 1 else found)}"
    yield (
        "\n`cheeseless skills install` copies them there and replaces old copies, "
        "`cheeseless skills remove` takes them away."
    )


def _install(where: Sequence[str], force: bool) -> Iterator[str]:
    agents = where or [agent for agent in PLACES if shutil.which(agent)]
    if not agents:
        raise OperatorError(
            f"Neither {' nor '.join(PLACES)} is on PATH here. Say who the skills are for, with "
            f"`--for {'`, `--for '.join(PLACES)}` or `--for DIRECTORY`."
        )
    for copy in copies(agents):
        state = copy.state
        if state == "theirs" and not force:
            yield _kept(copy, "replaces it")
        else:
            copy.write()
            word = {"missing": "written", "current": "current"}.get(state, "updated")
            yield f"{word:<8} {copy.folder}"
    yield _NEXT + (_CODEX if "codex" in agents else "")


def _remove(where: Sequence[str], force: bool) -> Iterator[str]:
    here = [copy for copy in copies(where or PLACES) if copy.state != "missing"]
    for copy in here:
        if copy.state == "theirs" and not force:
            yield _kept(copy, "removes it")
        else:
            copy.remove()
            left = ", except for files that somebody added" if copy.folder.exists() else ""
            yield f"removed  {copy.folder}{left}"
    if not here:
        yield "There are none to remove."


def _kept(copy: Copy, force: str) -> str:
    return (
        f"kept     {copy.folder}, because {copy.obstacle}\n"
        f"         `--force` {force}. The difference: diff -r {SOURCE / copy.name} {copy.folder}"
    )
