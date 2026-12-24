# Example: a bug in a library

> Splitting a bill loses cents: 10.00 for three people gives 3.33 three times. Fix it, but nothing else
> may change.

## What the project had

`billing/split.py` with one function and no command:

```python
def split(amount: Decimal, people: int) -> list[Decimal]:
    if people < 1:
        raise ValueError("there has to be at least one person")
    return [(amount / people).quantize(CENT, ROUND_HALF_UP)] * people
```

Trying it with other numbers showed more than the wish did: 20.00 for three gives 6.67 three times, which is
a cent too much.

## What was asked

1. Somebody has to pay the extra cent. The first ones in the list: 3.34, 3.33, 3.33?
2. The same rule would turn 20.00 into 6.67, 6.67, 6.66. Right?
3. Refunds are negative. The same parts with a minus, so -3.34, -3.33, -3.33?

Three times yes.

## What was committed before the task

Two criteria below are about things that work today. They are tried on the last commit, so the command that
shows them has to be in it. This is `billing/__main__.py`:

```python
"""python3 -m billing AMOUNT PEOPLE prints the parts, one on each line."""

import sys
from decimal import Decimal

from billing.split import split

try:
    parts = split(Decimal(sys.argv[1]), int(sys.argv[2]))
except ValueError as exc:
    sys.exit(f"billing: {exc}")
print(*parts, sep="\n")
```

## spec.md

```markdown
# Split an amount without losing a cent

`split(amount, people)` in `billing/split.py` divides money into parts. Today the parts do not always add
up: 10.00 for 3 people becomes 3.33 three times, and 20.00 becomes 6.67 three times.

## The command

`python3 -m billing AMOUNT PEOPLE` prints what `split` returns, one part on each line. It is there already
and stays as it is: it has no rules of its own, so the fix belongs in `split`.

## Rules

- The parts add up to AMOUNT exactly.
- Two parts differ by 0.01 at most, and the larger ones come first: `10.00 3` prints `3.34`, `3.33` and
  `3.33`.
- An amount below zero is a refund. It gives the parts of the positive amount in the same order, each with
  a minus. A part of nothing is `0.00`, never `-0.00`.
- Every part has two decimal places.
- PEOPLE below 1 is an error: nothing on stdout, a message on stderr, exit code 1.

## Open, and not tested

- The wording of the message.
- An AMOUNT with more than two decimal places, or written in another way than `12.34`.
```

## criteria.yaml

```yaml
task: split-bill
run: [python3, -m, billing]
criteria:
  - id: adds-up
    description: The parts add up to the amount, where a cent used to be lost and where one was too many.
  - id: larger-first
    description: Two parts differ by 0.01 at most, and the larger ones come first.
  - id: refund
    description: A negative amount gives the parts of the positive one, each with a minus unless it is 0.00.
  - id: even
    description: An amount that divides evenly gives equal parts with two decimal places.
    regression: true
  - id: nobody
    description: PEOPLE below 1 prints a message on stderr, nothing on stdout, and ends with exit code 1.
    regression: true
```

## Why it looks like this

- "Nothing else may change" cannot be tested. `even` and `nobody` can: they are what people rely on today.
- `adds-up` covers both directions, although the user had seen only one.
- That the fix belongs in `split` is for the coder. No test can see it, so the review has to look.
