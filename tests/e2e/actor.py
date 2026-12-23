"""A scripted agent. Runs inside a real box, as the ``command`` driver would run any agent.

``python3 actor.py SCENES`` keeps its prompt in ``~/prompts/N.md`` and then plays
``SCENES/N.py``: one scene per turn, with a few helpers in scope. A turn without a scene does
nothing, like an agent that decides there is nothing left to do.
"""

import pathlib
import subprocess
import sys

prompt = sys.stdin.read()
seen = pathlib.Path.home() / "prompts"
seen.mkdir(exist_ok=True)
turn = len(list(seen.iterdir())) + 1
(seen / f"{turn}.md").write_text(prompt)


def write(path: str, text: str) -> None:
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def ask(text: str) -> None:
    write("/outbox/question.md", text)


def answer(text: str) -> None:
    write("/outbox/answer.md", text)


def shell(command: str) -> str:
    done = subprocess.run(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.stdout.decode(errors="replace")


scene = pathlib.Path(sys.argv[1]) / f"{turn}.py"
if scene.exists():
    exec(compile(scene.read_text(), str(scene), "exec"))
print(f"turn {turn} is done")
