"""Fixed-denominator, paired evaluation. Never count an unknown receipt as a win."""

from __future__ import annotations

from random import Random
from typing import Any


def compare(ids: list[str], old: dict[str, str], new: dict[str, str]) -> dict[str, Any]:
    n = len(ids)
    if not n or n != len(set(ids)) or (set(old) | set(new)) - set(ids) or n > 5000:
        raise ValueError("expected unique frozen case IDs")
    measured = {"verified", "failed", "regression"}
    missing = [i for i in ids if old.get(i) not in measured or new.get(i) not in measured]
    wins = [i for i in ids if i not in missing and new[i] == "verified" != old[i]]
    losses = [i for i in ids if i not in missing and old[i] == "verified" != new[i]]
    delta = (len(wins) - len(losses)) / n
    rng = Random(20261217)
    differences = [1] * len(wins) + [-1] * len(losses) + [0] * (n - len(wins) - len(losses))
    # A one-case replay has no information about between-task uncertainty.
    samples = (
        sorted(sum(rng.choices(differences, k=n)) / n for _ in range(2000))
        if not missing and n >= 30
        else []
    )
    regressions = [i for i in ids if new.get(i) == "regression"]
    return dict(
        total=n,
        wins=wins,
        losses=losses,
        missing=missing,
        regressions=regressions,
        baseline=sum(x == "verified" for x in old.values()) / n,
        candidate=sum(x == "verified" for x in new.values()) / n,
        delta=delta if not missing else None,
        ci95=[samples[49], samples[1949]] if samples else None,
        allowed=not missing and not regressions and n >= 30 and delta >= 0.05 and samples[49] > 0,
    )
