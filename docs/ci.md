# CI

`cheeseless ci [COMMIT]` judges a commit by the acceptance tests it carries. It takes `acceptance/`
from the commit, builds the rest without it, runs every test once in boxes and prints pass or fail
per criterion, with the failures in full: once a branch is published, its tests are no secret.
Exit codes: 0 all criteria pass, 1 something fails, 2 the machine could not find out.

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
      - run: sudo apt-get update && sudo apt-get install -y bubblewrap
      # Ubuntu 24.04 lets only programs with an AppArmor profile make boxes.
      - run: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
      - run: uvx --from git+https://github.com/kamilrybacki/cheeseless cheeseless ci
```

A commit without `acceptance/contract` fails, so add this once the first branch is merged, or together
with it. Pin the last line to a commit you trust (`...cheeseless@<commit>`). It needs no secrets, so it is safe
on pull requests from forks.

Boxes see `/usr` and nothing else of the machine. A project whose tools live elsewhere, or whose
build downloads packages, needs settings before the last step, as on your own machine:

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

It proves that this commit, merged as the pull request would merge it, passes the accepted tests on
a clean machine that no agent has touched. So it catches what changed after publishing: a merge, a
later commit, a file that was never committed.

It does not prove that the coder did not see the tests. That was settled earlier and elsewhere: on
the machine where the task ran, the hidden tests were in no box but the test writer's and the
test runner's, and on no network. It also trusts the tests in the commit: whoever may push can
change them, so have changes under `acceptance/` reviewed like any other code, for example with a
`CODEOWNERS` entry.

Earlier versions needed two GitHub Apps, an environment with secrets and a private ledger
repository. They let agents push their work and have CI judge it against tests that were still
hidden, so CI had to keep the tests secret, count the attempts and defend its own verdict. Now
agents cannot push and cannot start CI: attempts are judged and counted on your machine, and only
a finished branch, published by you, ever gets here.
