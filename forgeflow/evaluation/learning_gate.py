"""Offline snapshot comparison only. This does not grant publication rights."""

from collections.abc import Mapping


def select_snapshot(first: Mapping[str, bool], second: Mapping[str, bool]) -> str:
    incumbent = "round1" if first.get("baseline") is True else "baseline"
    if second.get("baseline") is True and second.get(incumbent) is True:
        return "round2"
    return incumbent
