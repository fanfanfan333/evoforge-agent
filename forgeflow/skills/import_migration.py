"""Constrained, offline Python import migrations. Never execute model-generated code."""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Failure:
    module: str
    name: str

    @classmethod
    def parse(cls, error: str) -> Failure | None:
        m = re.match(r"ImportError: cannot import name '(\w+)' from '(\w+)'(?: |$)", error)
        if m:
            return cls(m[2], m[1])
        m = re.fullmatch(r"AttributeError: module '(\w+)' has no attribute '(\w+)'", error)
        return cls(m[1], m[2]) if m else None


@dataclass(frozen=True)
class Move:
    module: str
    target: str
    names: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            self.module not in sys.stdlib_module_names
            or not self.target.startswith(self.module + ".")
            or not self.names
            or len(self.names) > 128
            or any(
                not re.fullmatch(r"[a-zA-Z]\w{0,63}", v, re.ASCII)
                for v in (*self.target.split("."), *self.names)
            )
        ):
            raise ValueError("expected a public standard-library submodule and symbols")


def _bindings(tree: ast.Module, module: str) -> dict[str, ast.Import]:
    names = {
        a.asname or a.name: n
        for n in tree.body
        if isinstance(n, ast.Import)
        for a in n.names
        if a.name == module
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.arg):
            names.pop(node.arg, None)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.pop(node.id, None)
    return names


def symbols(files: dict[str, bytes], module: str) -> list[str]:
    found: set[str] = set()
    for path, raw in files.items():
        if not path.endswith(".py") or module.encode() not in raw:
            continue
        try:
            tree = ast.parse(raw.decode())
        except (SyntaxError, UnicodeError):
            continue
        bindings = _bindings(tree, module)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and not node.level and node.module == module:
                found.update(a.name for a in node.names)
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in bindings
            ):
                found.add(node.attr)
    return sorted(x for x in found if x.isidentifier() and x.isascii() and not x.startswith("_"))


def rewrite(files: dict[str, bytes], move: Move) -> dict[str, bytes]:
    output = files.copy()
    for path, raw in files.items():
        if not path.endswith(".py") or move.module.encode() not in raw:
            continue
        try:
            tree = ast.parse(raw.decode())
        except (UnicodeError, SyntaxError):
            continue
        # AST columns are UTF-8 byte offsets. Replace individual statements from the end.
        starts = [0] + [m.end() for m in re.finditer(b"\n", raw)]
        edits = []
        bindings = _bindings(tree, move.module)
        loaded = any(
            a.name == move.target for n in tree.body if isinstance(n, ast.Import) for a in n.names
        )
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Load)
                and node.attr in move.names
                and isinstance(node.value, ast.Name)
                and node.value.id in bindings
            ):
                pos = (
                    starts[node.value.lineno - 1]
                    + node.value.col_offset
                    + len(node.value.id.encode())
                )
                edits.append((pos, pos, move.target[len(move.module) :].encode()))
                if not loaded:
                    at = starts[bindings[node.value.id].lineno - 1]
                    edits.append((at, at, b"import " + move.target.encode() + b"\n"))
                    loaded = True
            if not isinstance(node, ast.ImportFrom) or node.level or node.module != move.module:
                continue
            moved = [a for a in node.names if a.name in move.names]
            if not moved:
                continue
            remaining = [a for a in node.names if a not in moved]
            parts = [
                ast.unparse(ast.ImportFrom(mod, names, 0))
                for mod, names in ((move.module, remaining), (move.target, moved))
                if names
            ]
            start = starts[node.lineno - 1] + node.col_offset
            end = starts[(node.end_lineno or node.lineno) - 1] + (node.end_col_offset or 0)
            indent = raw[starts[node.lineno - 1] : start]
            sep = b"\n" + indent if not indent.strip() else b"; "
            if b"#" in raw[start:end]:
                continue
            edits.append((start, end, sep.join(x.encode() for x in parts)))
        for start, end, value in sorted(edits, reverse=True):
            raw = raw[:start] + value + raw[end:]
        if edits:
            ast.parse(raw.decode())
            output[path] = raw
    return output


class Library:
    """A local workspace's history. Only verified edits produce revisions."""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def to_json(self) -> str:
        import json

        return json.dumps({"format": 1, "events": self.events}, sort_keys=True, indent=2)

    @classmethod
    def from_json(cls, data: str) -> Library:
        import json

        history = json.loads(data)
        if history["format"] != 1:
            raise ValueError("unsupported library")
        obj = cls()
        for row in history["events"]:
            obj.record(
                row["source"],
                Move(row["module"], row["target"], tuple(row["names"])),
                row["action"],
            )
        return obj

    def record(self, source: str, move: Move, action: str) -> None:
        if not re.fullmatch("[0-9a-f]{64}", source) or action not in ("verified", "retired"):
            raise ValueError("invalid observation")
        current = self.active(move.module)
        changes = [
            name
            for name in move.names
            if (current.get(name) == move.target) == (action == "retired")
        ]
        if changes:
            event = dict(
                source=source, module=move.module, target=move.target, names=changes, action=action
            )
            self.events.append(event)

    def active(self, module: str) -> dict[str, str]:
        current = {}
        for item in self.events:
            if item["module"] == module:
                for name in item["names"]:
                    if item["action"] == "verified":
                        current[name] = item["target"]
                    else:
                        current.pop(name, None)
        return current

    def markdown(self) -> str:
        lines = [
            "---",
            "name: python-import-migration",
            "description: Repair verified standard library import moves in Python projects.",
            "---",
            "",
            "# Python import migration",
            "",
            "Reproduce the missing symbol before editing. Preserve aliases and unmoved names.",
            "Run the original checks again. Reject any regression. Do not apply unlisted moves.",
            "",
        ]
        for module in sorted({e["module"] for e in self.events}):
            for name, dest in sorted(self.active(module).items()):
                lines.append(f"- {module}.{name} -> {dest}.{name}")
        return "\n".join(lines) + "\n"

    def infer_target(self, issue: Failure) -> str | None:
        """A relocation can generalise only with independent supporting sources."""
        evidence: dict[str, tuple[str, str]] = {}
        blocked = set()
        for event in self.events:
            if event["module"] != issue.module:
                continue
            for name in event["names"]:
                if event["action"] == "retired":
                    evidence.pop(name, None)
                    blocked.add(name)
                else:
                    blocked.discard(name)
                    evidence[name] = (event["target"], event["source"])
        if blocked or len({s for _, s in evidence.values()}) < 2:
            return None
        targets = {dest for dest, _ in evidence.values()}
        return targets.pop() if len(targets) == 1 else None

    def recall(self, issue: Failure, available: list[str]) -> Move | None:
        current = self.active(issue.module)
        dest = current.get(issue.name)
        if not dest or issue.name not in available:
            return None
        return Move(issue.module, dest, tuple(k for k in available if current.get(k) == dest))
