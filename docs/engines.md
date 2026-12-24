# Engines: where the agents run

You can let the agents work out of sight, or watch them. An **engine** decides where an agent's turn
runs: in the background, in a pane of [Herdr](https://herdr.dev) or tmux, in a new terminal window. If you
do not care, you need nothing from this page.

cheeseless prepares one complete command line for each turn, and the engine starts it. The box around the
agent, its messages, its result and stopping it are the same with every engine. So you can switch at any
time, even in the middle of a task.

| Engine | A turn runs | Use it when |
| --- | --- | --- |
| `process` | in the background, with its output in a log file | you want nothing to set up; this is the default |
| `herdr` | in a Herdr pane, one per role | you work in Herdr and want to watch, with every role's state in the sidebar |
| `tmux` | in a tmux window, one per role | you work in tmux, or want to look in over SSH |
| `command` | wherever your launcher puts it | you use kitty, WezTerm, Zellij or anything else that can start a command |
| `manual` | wherever you start it | something else delegates the work: an agent with its own pane tools, or you |

You choose it in `~/.config/cheeseless/config.toml`. A repository cannot choose it for you.

## process

```toml
engine = "process"
```

A turn keeps running when the terminal or the agent that started cheeseless goes away. Its
output is in `console.log` in the turn's directory,
`~/.local/state/cheeseless/<repository>/<task>/turns/0007-coder/`.

## herdr

```toml
engine = "herdr"
```

Herdr has to be running; cheeseless does not start it.

- **Where the panes are.** If you start cheeseless in a Herdr pane, the task gets a tab called
  `cheeseless TASK` in the same workspace. If you start it anywhere else, the task gets a
  workspace with that name. It is in your default session, unless `HERDR_SESSION` names another.
- **What you see.** Every role is an agent of its own in Herdr, with its own pane, which it keeps
  from turn to turn, and a line in the sidebar while it works. The title says which turn it was and
  how it ended. The pane shows what the agent does as it happens. It is not the window that
  `claude` or `codex` opens when you start it yourself.
- **What it leaves alone.** Your focus never moves, and cheeseless only uses panes that it made.
  Rename one of them and it is yours: the role gets a new one.
- **What you type there** does not reach the agent; `cheeseless tell` does.
- **Closing a pane** ends the turn in it, and cheeseless repeats the turn in a new pane. When a
  task is done, close its tab yourself: cheeseless never closes anything.

When cheeseless needs a decision or is done, it sends a Herdr notification. Herdr does not show any until
you allow it in `~/.config/herdr/config.toml`, with `"herdr"`, `"terminal"` or `"system"`:

```toml
[ui.toast]
delivery = "herdr"
```

## tmux

```toml
engine = "tmux"
```

Inside tmux, every role gets a window called `TASK ROLE` in your session, opened in the
background. Anywhere else, the windows are in a session of their own, which
`tmux attach -t cheeseless` shows. A window stays open when its turn ends, so that you can read
it, and the role's next turn starts there with a clean screen. When cheeseless needs a decision,
it says so in the status line for ten seconds. This needs tmux 3.2 or newer.

## command

```toml
[engine]
name = "command"
command = [
  "kitten", "@", "launch", "--type=tab",
  "--tab-title", "{title}",
  "--keep-focus", "--hold", "{command...}",
]
attention = ["notify-send", "--", "cheeseless {task}", "{text}"]
```

`command` is any launcher, as a list of arguments. These names are replaced:

| Name | Becomes |
| --- | --- |
| `{command...}` | the turn's command line, one argument each. It has to be an element of its own |
| `{command}` | the same as one string, quoted for a shell, for launchers such as `["sh", "-c", "... {command}"]` |
| `{title}` | `csv-export: coder, turn 2` |
| `{task}`, `{role}` | `csv-export`, `coder` |
| `{directory}` | the turn's directory |

One of the first two is required. Everything else is passed on as it is, other braces included.

The launcher may exit at once, or stay for as long as its window is open: both are fine. If it
fails within three seconds, you see what it printed.

`attention` is optional. cheeseless runs it when it needs a decision or is done, with `{task}` and `{text}`.
The text can contain words that an agent wrote, so never let a shell read it as code. cheeseless
refuses `["sh", "-c", "say {text}"]`; write `["sh", "-c", "say \"$1\"", "sh", "{text}"]`.

For other terminals, replace the `command` line:

```toml
# WezTerm
command = [
  "wezterm", "cli", "spawn",
  "--cwd", "{directory}",
  "--", "{command...}",
]

# Zellij
command = [
  "zellij", "run", "--name", "{title}",
  "--no-focus", "--", "{command...}",
]

# xterm; most terminals have an option like its -e
command = ["xterm", "-T", "{title}", "-e", "{command...}"]
```

kitty needs `allow_remote_control yes` and `listen_on unix:/tmp/kitty` in `kitty.conf`. Start
cheeseless inside kitty, WezTerm or Zellij, so that their commands find the right window. These
templates follow the programs' documentation; they are not part of cheeseless's own tests.

## manual

```toml
engine = "manual"
```

cheeseless prepares the turn, tells you the command line, and waits until somebody runs it, for
as long as it takes. Use it when your operator has its own way to delegate. An agent with the
Herdr skill, for example, can open a pane itself and start the turn there:

```bash
herdr pane run w1:p4 "/usr/bin/python3 -P -m cheeseless turn /..."
```

Run the line exactly as cheeseless gives it, once, on the same machine and as the same user.

## Write your own

An engine is a class with one method. This is a complete one, which gives every turn a kitty tab
of its own:

```python
"""cheeseless turns in kitty."""

from cheeseless.engines import Engine, EngineError, ask


class Kitty(Engine):
    def __init__(self, options):
        self.type = options.get("type", "tab")

    def launch(self, job, places):
        look = [f"--type={self.type}", "--title", job.title]
        stay = ["--keep-focus", "--hold"]
        done = ask("kitten", "@", "launch", *look, *stay, *job.command)
        if done.returncode:
            raise EngineError(f"kitty: {done.stderr.strip()}")
        return f"kitty {done.stdout.strip()}"
```

`ask` runs a command line tool and returns its `subprocess.CompletedProcess`. A tool that is
missing or does not answer within ten seconds is an `EngineError` already.

Register it in the `pyproject.toml` of its package, and install that package next to cheeseless,
for example with `uv tool install git+https://github.com/kamilrybacki/cheeseless --with ./cheeseless-kitty`:

```toml
[project.entry-points."cheeseless.engines"]
kitty = "cheeseless_kitty:Kitty"
```

Then choose it by that name. Everything else in the table is given to your class as `options`:

```toml
[engine]
name = "kitty"
type = "os-window"
```

| Part | What it is for |
| --- | --- |
| `launch(job, places)` | Start `job.command` and return a short name of the place, for people. If nothing was started, raise `EngineError` with a message that says what to do. |
| `job` | `command`; `title`, `task` and `role` for labels; `directory`, a safe place to start in and for logs. |
| `places` | What `launch` returned for each role's last turn of this task, so that you can use a pane again. It may come from another engine. |
| `finished(job, place, ok)` | Optional: the turn is over, so update a title or a badge. It must not raise. |
| `attention(task, text)` | Optional: call the operator. It must not raise, and the text may contain an agent's words. |
| `patience` | Optional: how many seconds a turn may take to come alive after `launch`, 60 by default. After that it counts as not started. `math.inf` means that somebody else starts it: cheeseless shows them what `launch` returned, and waits. |

### What an engine must not do

- **Change the command.** It is complete as it is. Do not add options, drop arguments, or join
  them into a string for a shell without quoting them (`shlex.join` does that).
- **Run it on another machine that does not share the state directory.** The turn reads its
  instructions there and leaves its result there, and a file lock there shows that it is alive.
- **Wait for it to finish.** cheeseless watches the turn itself, and can only do that once
  `launch` has returned.

You also never have to check whether a turn is still running, read its output or stop it.
