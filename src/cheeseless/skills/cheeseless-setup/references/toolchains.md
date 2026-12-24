# Tools in the boxes

Agents, builds and tests run in boxes that see `/usr`, the project, and nothing of the home directory. Their
PATH is `/usr/local/bin:/usr/bin:/bin`. What the distribution installed is there. Everything else has to be
handed in, in `~/.config/cheeseless/config.toml`:

```toml
[sandbox]
mounts = ["~/.local/bin/uv"]              # read-only, at the same path as outside
path = ["~/.local/bin"]                   # comes before the usual PATH
env = { CI = "1" }                        # taken as it is written: `~` is not replaced here
build_hosts = ["pypi.org"]                # what the contract's `build` may reach
```

Only the build gets a network. The program and the tests have none, so whatever they need has to be in the
project when the build is over.

## Find out what to mount

`readlink -f "$(command -v TOOL)"` shows where a tool really is.

- **Below `/usr`**: nothing to mount. If its directory is not on the PATH above, add it to `path`.
- **Anywhere else**: mount the directory that holds the whole tool, usually the one above its `bin`, and add
  that `bin` to `path`.
- **Behind a version manager** such as rustup or pyenv, the command is a small program that looks for the real
  one in the home directory, and that fails in a box. Mount the version itself: `rustup which cargo` and
  `pyenv which python` print its path.

Never mount the home directory or `~/.local`. cheeseless refuses whatever would show the hidden tests to a box.

`cheeseless contract` names the tools that are still missing. The first turn's check runs the build.

## Settings that were tried

Each of these built and started a small project in a box. Replace versions and paths with your own.

**Python with uv.** `build: [[uv, sync, --locked]]`, `run: [.venv/bin/python, -m, app]`.

```toml
mounts = ["~/.local/bin/uv"]
path = ["~/.local/bin"]
build_hosts = ["pypi.org", "files.pythonhosted.org"]
```

If the project wants a Python that the system does not have, uv tries to download one and cannot. Hand in those
that uv has installed outside, with the whole path in `env`:

```toml
mounts = ["~/.local/bin/uv", "~/.local/share/uv/python"]
env = { UV_PYTHON_INSTALL_DIR = "/home/YOU/.local/share/uv/python" }
```

**Python with pip.** `build: [[python3, -m, venv, .venv], [.venv/bin/pip, install, -r, requirements.txt]]`,
`run: [.venv/bin/python, -m, app]`. It needs the two `build_hosts` above and nothing else.

**Node from nvm or an archive.** `build: [[npm, ci]]`, `run: [node, main.js]`.

```toml
mounts = ["~/.nvm/versions/node/v22.12.0"]
path = ["~/.nvm/versions/node/v22.12.0/bin"]
build_hosts = ["registry.npmjs.org"]
```

**Rust from rustup.** `build: [[cargo, build, --release]]`, `run: [target/release/app]`.

```toml
mounts = ["~/.rustup/toolchains/stable-x86_64-unknown-linux-gnu"]
path = ["~/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin"]
build_hosts = ["index.crates.io", "static.crates.io"]
```

**Go in `/usr/local/go`.** `build: [[go, build, -o, app, .]]`, `run: [./app]`. This was tried without modules.
With them the build also needs Go's servers, `proxy.golang.org` and `sum.golang.org`.

```toml
path = ["/usr/local/go/bin"]
```
