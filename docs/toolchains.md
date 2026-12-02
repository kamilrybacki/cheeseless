# Toolchains: tools outside /usr for build and candidate runs

The build and candidate sandboxes see `/usr`, `/bin`, `/lib*` and the workdir, with no network.
A project that needs more (for example a uv-managed Python) uses an operator-declared
**toolchain** (ADR 0020). It is never read from `criteria.yaml`.

## Config

`$XDG_CONFIG_HOME/cheeseless/toolchains.toml` (default `~/.config/cheeseless/toolchains.toml`).
Same trust rules as `launchers.toml`: a regular file you own, not group or other writable, in a
directory that is likewise yours, outside the repository.

```toml
default = "uv"                    # optional: used when nothing is selected

[toolchains.uv]
path = ["/opt/toolchain/uv/bin"]  # prepended to PATH; inside paths only

[toolchains.uv.env]               # extra variables (no PATH, LD_*, CHEESELESS_* ...)
UV_OFFLINE = "1"
UV_CACHE_DIR = "/opt/toolchain/uv-cache"
UV_PYTHON_INSTALL_DIR = "/opt/toolchain/uv-python"
UV_LINK_MODE = "copy"
UV_PYTHON_DOWNLOADS = "never"

[[toolchains.uv.mounts]]
host = "~/.local/bin"             # "~" expands
inside = "/opt/toolchain/uv/bin"  # always below /opt/toolchain; need not equal host

[[toolchains.uv.mounts]]
host = "~/.local/share/uv/python"
inside = "/opt/toolchain/uv-python"

[[toolchains.uv.mounts]]
host = "~/.cache/uv"
inside = "/opt/toolchain/uv-cache"
mode = "overlay"                  # "ro" (default) or "overlay"
```

Mount `mode`: `ro` is a read-only bind. `overlay` mounts the host directory as a lower layer
with a throwaway tmpfs on top: the tool can write (lock files), the host is never changed and
the writes vanish with the sandbox. Use it for caches. Refused host paths: `/`, `/proc`,
`/dev`, `/sys`, `$HOME` and its ancestors, the trusted store, the repository, and anything
containing them; the host path must exist. Subdirectories of `$HOME` are fine.

## Selecting it

`cheeseless --toolchain NAME dev ...`, or `CHEESELESS_TOOLCHAIN=NAME`, or the file's `default`
(in that order). The same selection applies to `dev`, `dev-reference`, `freeze`, `promote`,
`ci-judge` and `ci-branch`, so hidden tests run on the toolchain the dev runs used. A name
that is missing from the file, or a missing or untrusted file, refuses with exit 2.

## Worked example: uv, Python 3.12, offline

Prewarm on the host once (the sandbox has no network): `uv sync` in the project so the wheels
are in `~/.cache/uv`, and make sure `uv python list --only-installed` shows 3.12. Then the
task contract's build step is `["uv", "sync", "--offline", "--frozen", "--no-editable"]` and
the run command `[".venv/bin/python", "-m", "pkg.entry"]`.

Verified end to end under bwrap with a throwaway project (one dependency, hatchling build,
`uv.lock` committed): build succeeded, `.venv/bin/python` ran `pkg.entry` and printed the
dependency's version.

Things this depends on:
- uv itself needs `/opt/toolchain/uv/bin` on PATH, hence `path` and the `~/.local/bin` mount.
- The venv's python is a symlink to `$UV_PYTHON_INSTALL_DIR/...`. The build step runs inside
  the sandbox with `UV_PYTHON_INSTALL_DIR=/opt/toolchain/uv-python`, so the symlink points at
  the inside path, which exists in the candidate run too. `inside` therefore need not equal
  `host`.
- A read-only cache fails ("Could not acquire lock ... Read-only file system"); hence
  `mode = "overlay"` for `~/.cache/uv`.
- `--no-editable` is required: an editable install writes the workdir's path into a `.pth`
  file, and the build step and the candidate run mount the workdir at different inside paths.
  Without it, `import pkg` fails in the candidate run. Plain `PYTHONPATH=src` in the contract
  env also works.

## Limits

- Selection is per process, not per lineage.
- The author, agent and reviewer profiles get no toolchain. The reference run does, because it
  runs through the candidate profile.
- Project code can read everything mounted. Mount only what the project needs.
