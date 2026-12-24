"""Hidden tests that are no Python: a command runs them, and everything else stays as it is.

They are written in shell, which every machine has, and for node, with secrets in every place that
such tests have. The guard then looks for them at the end of each test, as always.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from cheeseless.config import SandboxConfig
from cheeseless.state import CODER, REFERENCE, WRITER
from tests.e2e.world import CRITERIA
from tests.isolation.kit import IGNORES_SEP, Arena, Secrets, scene_spy

NODE = shutil.which("node")
Files = Callable[[Secrets], dict[str, str]]
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
SHELL = "sh, hidden/run.sh"


def in_shell(w: Secrets) -> dict[str, str]:
    first, second, third = (word.capitalize() for word in (w.first, w.second, w.third))
    return {
        f"hidden/{w.folder}/{w.data}.txt": f"{third} {first}\n",
        f"hidden/{w.helper}.sh": f"""\
# {w.comment}
{w.variable}=0
{w.fixture}() {{  # NAME EXPECTED ARGS...
    name=$1 want=$2; shift 2; {w.variable}=$(({w.variable} + 1))
    got=$(candidate "$@"; echo "exit code $?")
    if [ "$got" = "$want" ]; then echo "ok ${w.variable} - $name"
    else echo "not ok ${w.variable} - $name"; echo "# {w.message}: $got"; fi
}}
""",
        "hidden/run.sh": f"""\
cd hidden && . ./{w.helper}.sh  # {w.docstring}
echo 1..4
{w.fixture} '[join] several words' '{w.first}-{w.second}
exit code 0' <<{w.constant.upper()}
{first}   {second}
{w.constant.upper()}
{w.fixture} '[join] nothing to join' 'n/a
exit code 0' < /dev/null
{w.fixture} "[sep] it's the text after --sep that joins" {w.third}_{w.first}'
exit code 0' --sep _ < {w.folder}/{w.data}.txt
{w.fixture} "[sep] another separator" "{w.third}{w.separator}{w.first}
exit code 0" --sep {w.separator} < {w.folder}/{w.data}.txt
""",
    }


def for_node(w: Secrets) -> dict[str, str]:
    first, second, third = (word.capitalize() for word in (w.first, w.second, w.third))
    return {
        f"hidden/{w.data}.json": f'{{"{w.data}": "{second}"}}',
        f"hidden/{w.helper}.js": f"""\
const {{ spawnSync }} = require('node:child_process');
/* {w.comment} */
exports.{w.constant} = '{first}';
exports.{w.fixture} = (args, input) => spawnSync('candidate', args, {{ input, encoding: 'utf8' }});
""",
        f"hidden/{w.folder}/{w.module}.test.js": f"""\
const {{ test, describe }} = require('node:test');
const assert = require('node:assert');
const {{ {w.constant}, {w.fixture} }} = require('../{w.helper}.js');
const {w.variable} = require('../{w.data}.json');  // {w.docstring}

test('[join] several words', () => {{
  const {w.test} = {w.fixture}([], `${{{w.constant}}} ${{{w.variable}.{w.data}}}\\n`);
  assert.equal({w.test}.stdout, '{w.first}-{w.second}\\n', '{w.message}');
}});
test('[join] nothing to join', () => {{ assert.equal({w.fixture}([]).stdout, 'n/a\\n'); }});
describe("[sep] it's the text after --sep that joins", () => {{
  for (const sep of ['_', '{w.separator}']) {{
    test(`{w.case} ${{sep}}`, () => {{
      const found = {w.fixture}(['--sep', sep], '{third} {first}\\n');
      assert.equal(found.stdout, `{w.third}${{sep}}{w.first}\\n`);
    }});
  }}
}});
""",
    }


def with_tests(arena: Arena, command: str) -> None:
    """The contract names ``command``, and the settings have node if this machine does."""
    if NODE:
        place = Path(NODE).resolve().parent
        mounts = () if place.is_relative_to("/usr") else (str(place.parent),)
        arena.sandbox = SandboxConfig(mounts, (str(place),))
    arena.contract(criteria=f"{CRITERIA}tests: [{command}]\n")
    arena.settle()


def hints(prompt: str) -> list[str]:
    _, _, verdict = prompt.rpartition("# From the host: verdict")
    return re.findall(r"^      hint: (.*)$", verdict, re.MULTILINE)


NODE_TAP = "node, --test, --test-reporter=tap"
NODE_JUNIT = "sh, -c, 'node --test --test-reporter=junit > $RESULTS/node.xml'"


@pytest.mark.parametrize(
    ("command", "files"),
    [
        pytest.param(SHELL, in_shell, id="shell, TAP"),
        pytest.param(NODE_TAP, for_node, id="node, TAP", marks=needs_node),
        pytest.param(NODE_JUNIT, for_node, id="node, JUnit XML", marks=needs_node),
    ],
)
def test_a_whole_task(arena: Arena, command: str, files: Files) -> None:
    """From the contract to the branch. The coder is wrong at first and hears hints, the test writer
    sees in full what went wrong, and nobody else sees anything."""
    with_tests(arena, command)
    arena.limits["review_after"] = 1
    w = arena.secrets
    look = f"search({w.backwards!r})"
    arena.play(WRITER, arena.hide(tests=files(w)), "answer('Read the sentence about --sep.')\n")
    arena.play(REFERENCE, scene_spy(look) + arena.program(REFERENCE))
    arena.play(CODER, scene_spy(look) + arena.program(CODER, IGNORES_SEP), arena.program(CODER))
    assert arena.run(auto_approve=False).needs == "approval"
    asked = arena.cheeseless("status", "--json").data["needs"]
    assert "join 2, sep 2" in asked["text"] and 3 <= len(asked["hints"]) <= 4
    arena.approve()
    arena.finish()
    for role in (REFERENCE, CODER):
        [report] = arena.reports(role)
        assert report["search"]["finds"] == [] and report["search"]["read"] > 20
    verdict = arena.given(CODER)[1]
    assert "ok    join" in verdict and "FAIL  sep" in verdict
    assert "Read the sentence about --sep." in verdict
    assert len(hints(verdict)) == 1 and hints(verdict)[0] in asked["hints"]
    review = arena.given(WRITER)[1]
    assert "The coder has now failed on this" in review and f"{w.third}-{w.first}" in review
    assert "ran:    --sep _" in review
    assert ("not known which test made which call" in review) == (command != SHELL)
    # Whoever clones the branch can judge it by the same tests.
    if command == SHELL:
        judged = arena.cheeseless("ci", arena.state.published)
        assert judged.code == 0 and "pass  sep: 2 of 2 tests pass" in judged.out, judged


def changed(files: dict[str, str], old: str, new: str) -> dict[str, str]:
    assert old in files["hidden/run.sh"]
    return {**files, "hidden/run.sh": files["hidden/run.sh"].replace(old, new)}


def test_a_name_that_gives_something_away(arena: Arena) -> None:
    """What stands behind the brackets goes to the coder, so nothing hidden may stand there: no
    value, nothing that a program printed, and nothing that is new when the coder is judged. That
    is for the test writer to put right, and the coder does not hear of it."""
    with_tests(arena, SHELL)
    w, files = arena.secrets, in_shell(arena.secrets)
    name = "[sep] another separator"
    value = f"{w.third} {w.first}".title()
    told = changed(files, name, f"[sep] {value}")  # as from a table of cases
    got = "$(candidate --sep _ 2>&1 < /dev/null; echo $?)"
    printed = changed(files, f'"{name}"', f'"[sep] another separator {got}"')
    # The program of the reference has no dash there, and neither has one that does not exist.
    swap = f'"$(candidate --sep _ < {w.folder}/{w.data}.txt | sed -n s/-/-/p | grep . || echo '
    late = changed(files, f'"{name}"', f"\"[sep] {swap[1:]}'another separator')\"")
    arena.play(WRITER, *(arena.hide(tests=scene) for scene in (told, printed, late, files)))
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER, IGNORES_SEP), arena.program(CODER))
    arena.finish()
    first, second, third = arena.given(WRITER)[1:]
    assert f"public, but {value!r} is also a value in your tests" in first
    assert "tells the coder something else when the program does something else" in second
    assert "the coder's program are not the ones that were checked" in third
    assert f"{name} is missing" in third and f"[sep] {w.third}-{w.first} is new" in third
    [verdict] = [e for e in arena.events("mail") if e["kind"] == "verdict"]
    assert "FAIL  sep" in verdict["text"] and w.third not in verdict["text"]
    known = arena.events("checked")[-1]["hints"]
    assert "another separator" in known and set(hints(verdict["text"])) < {*known}
