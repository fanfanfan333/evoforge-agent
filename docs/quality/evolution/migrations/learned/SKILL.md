---
name: python-import-migration
description: Repair verified standard library import moves in Python projects.
---

# Python import migration

Reproduce the missing symbol before editing. Preserve aliases and unmoved names.
Run the original checks again. Reject any regression. Do not apply unlisted moves.

- collections.Container -> collections.abc.Container
- collections.Iterable -> collections.abc.Iterable
- collections.Mapping -> collections.abc.Mapping
- collections.MutableMapping -> collections.abc.MutableMapping
- collections.MutableSet -> collections.abc.MutableSet
- collections.Sequence -> collections.abc.Sequence
