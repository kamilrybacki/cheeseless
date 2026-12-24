---
status: proposed
date: 2026-12-23
reviewers: []
---
# 0035. Keep hidden tests off the network until the task is published, and drop traffic inspection

## Context
Tests were merged to GitHub before the coder started, so every allowed host was a way to read them.
That is why ADR 0007 put a TLS-intercepting proxy with k-gram matching in front of the model API.
Code written to a spec shares short strings with its tests, so honest requests matched: ADRs 0026,
0027, 0029 and 0030 each made one more exception, and a hit ended the session and rotated the holdout.

## Options
- **Tune the matcher**: the false positives come from the method, not from its thresholds.
- **Keep the proxy, only warn**: all of the code and the CA setup, none of the protection.
- **Remove what it guards against**: hidden tests are not published while anyone works on the task.

## Decision
Hidden tests live only in the host's state directory until `publish` creates one branch with the
tests and the code. No box of a coder, reference, build or program mounts them. Agents get an
allowlist of hosts through a plain CONNECT proxy that never looks inside a connection.
- **Text is checked where it crosses.** Answers, hints, spec changes and operator messages to a coder
  pass one function that finds values and names occurring only in hidden files. A hit goes back to
  its author; it stops nobody.
- **CI needs no secrets.** Agents have no way to push or to trigger CI, so there is nothing to
  meter there: the ledger repository, the two GitHub Apps and the signed bundle go. CI runs the
  published tests on the published code.

Supersedes 0006, 0007, 0018, 0026, 0027, 0029 and 0030. The held-back share of 0005 stays; its CI
budget and sentinels go. In 0002 the projection stays, the sparse checkout goes.

## Consequences
- ✅ No CA, no stream parsing, no false positives on an agent's own work.
- ✅ Setup in a repository is one short workflow.
- ⚠️ A model's own web tools run at the provider. They are switched off by flag, not by the proxy;
  what they could find is tests of earlier tasks, never the current ones.
- ⚠️ The check on text finds copies, not paraphrases.
- ⚠️ Reviewing the tests before the code exists now means reading them on the host.
