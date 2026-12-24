# CI

CI means that another computer checks every change to your project, for example at GitHub. Once a branch
is merged, its tests are a normal part of your project, and `cheeseless ci` can run them there, so that a
later change does not break what works today.

`cheeseless ci [COMMIT]` takes the tests from the commit, builds the project without them, runs every test
once and prints pass or fail for each point. Failures are shown in full, because published tests are no
secret any more. Exit codes: 0 everything passes, 1 something fails, 2 the computer could not find out.

For GitHub, save this as `.github/workflows/acceptance.yml`:

```yaml
name: acceptance
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  acceptance:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: astral-sh/setup-uv@v6
      - run: |
          sudo apt-get update
          sudo apt-get install -y bubblewrap
      # Ubuntu 24.04 keeps programs from making boxes. This allows it.
      - run: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
      - run: |
          url=git+https://github.com/kamilrybacki/cheeseless
          uvx --from $url cheeseless ci
```

Add it when the first branch is merged, or together with it: a commit without `acceptance/contract` fails.
Pin the address to a commit you trust (`...cheeseless@<commit>`). It needs no secrets, so it is safe on
pull requests from strangers.

Boxes see `/usr` and nothing else of the computer. If the tools of your project or of its tests live
elsewhere, or the build downloads packages, write settings before the last step, as you would at home:

```yaml
      - run: |
          mkdir -p ~/.config/cheeseless
          cat > ~/.config/cheeseless/config.toml <<'END'
          [sandbox]
          mounts = ["/opt/hostedtoolcache"]
          path = ["/opt/hostedtoolcache/node/22.12.0/x64/bin"]
          build_hosts = ["registry.npmjs.org"]
          END
```

## What it proves, and what it does not

It proves that this commit, merged the way the pull request would merge it, passes the tests on a clean
computer that no agent has touched. So it catches what changed after the task was done: a merge, a later
commit, a file that somebody forgot to commit.

It does not prove that the coder never saw the tests. That was settled earlier, on the computer where the
task ran. And it trusts the tests in the commit: whoever may push can change them. So have changes under
`acceptance/` reviewed like any other code, for example with a `CODEOWNERS` entry.
