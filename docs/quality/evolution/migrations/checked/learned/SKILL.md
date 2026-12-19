---
name: python-import-migration
description: Repair verified standard library import moves in Python projects.
---

# Python import migration

Reproduce the missing symbol before editing. Preserve aliases and unmoved names.
Run the original checks again. Reject any regression. Do not apply unlisted moves.

- collections.Callable -> collections.abc.Callable
- collections.Container -> collections.abc.Container
- collections.Hashable -> collections.abc.Hashable
- collections.ItemsView -> collections.abc.ItemsView
- collections.Iterable -> collections.abc.Iterable
- collections.KeysView -> collections.abc.KeysView
- collections.Mapping -> collections.abc.Mapping
- collections.MutableMapping -> collections.abc.MutableMapping
- collections.MutableSequence -> collections.abc.MutableSequence
- collections.MutableSet -> collections.abc.MutableSet
- collections.Sequence -> collections.abc.Sequence
- collections.Set -> collections.abc.Set
- collections.ValuesView -> collections.abc.ValuesView
