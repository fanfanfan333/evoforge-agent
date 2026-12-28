"""Public specifications and program structure can justify small, verifiable repairs."""

import ast

import pytest

from forgeflow.runtime.edit_plan import plan


def proposals(source: str):
    options = plan({"subject.py": source.encode()})
    assert options and len(options.choices) == 2
    assert len({tree["subject.py"] for _, tree in options.choices}) == 2
    before = ast.parse(source).body[0]
    results = []
    for action, tree in options.choices:
        node = ast.parse(tree["subject.py"]).body[0]
        assert ast.dump(node.args) == ast.dump(before.args)
        assert ast.get_docstring(node) == ast.get_docstring(before)
        assert node.name == before.name
        env = {}
        exec(tree["subject.py"], env)
        results.append((action, env[before.name]))
    return results


@pytest.mark.parametrize(
    "task,expected",
    [
        ("Output the union of two tuples in sorted order.", (1, 2, 3)),
        ("The symmetric difference of two lists, sorted.", [1, 2]),
        ("Find dissimilar elements of the two tuples.", (1, 2)),
        ("Return the intersection of two sets.", {3}),
        ("Give the difference between two sorted lists.", [2]),
    ],
)
def test_contract_operations_use_both_arguments_and_keep_the_originals(task, expected):
    source = f'def combine(a, b):\n    """{task}"""\n    pass'
    left, right = [3, 2, 2], [1, 3]
    variants = proposals(source)
    assert all(key.startswith("collection/") for key, _ in variants)
    assert expected in [f(left, right) for _, f in variants]
    assert left == [3, 2, 2] and right == [1, 3]


@pytest.mark.parametrize(
    "task",
    [
        "Return union and intersection of two lists.",
        "Print the intersection of two lists.",
        "Return union of lists in original order.",
        "Check whether the union of sets is empty.",
        "Count dissimilar elements of two tuples.",
        "Return the intersection of two lists, including duplicates.",
        "Return the union of two tuples as a dictionary.",
        "Return the difference of two numbers.",
        "Compute a union of two lists without converting to sets.",
        "For tuples, compute the difference in length.",
    ],
)
def test_uncertain_contracts_keep_regular_generation(task):
    source = f'def compare(left, right):\n    """{task}"""\n    pass'
    options = plan({"src.py": source.encode()})
    assert options is None or not options.choices


@pytest.mark.parametrize("args", ["self, data", "set, data", "x, y=()", "x, *, y", "a, b, c"])
def test_do_not_assume_two_simple_values(args):
    source = f'def merge({args}):\n    """Union of two lists."""\n    pass'
    options = plan({"a.py": source.encode()})
    assert options is None or not options.choices


def test_duplicate_specification_beats_an_unrelated_range_endpoint():
    source = '''def compact(values):
    """Remove duplicates from this list, keeping the first occurrences."""
    end = len(values)
    for cursor in range(end):
        if values[cursor] in values[:cursor]:
            del values[cursor]
    return values
'''
    variants = proposals(source)
    assert variants[0][0].startswith("sequence/multiplicity/")
    assert variants[0][1]([[1], [2], [1]]) == [[1], [2]]


def test_adjacent_interval_search_preserves_order_and_checks_the_empty_case():
    source = """def locate(key, data):
    for j in range(0, len(data) + 1):
        if data == ():
            return None
        elif key < data[0]:
            return 0
        elif data[j] < key <= data[j + 1]:
            return j + 1
        elif data[-1] < key:
            return len(data)
"""
    for code, values in ((source, [1, 3, 3, 5]), (source.replace("<", ">"), [5, 3, 3, 1])):
        variants = proposals(code)
        assert [fn(3, values) for _, fn in variants] == [1, 3]
        assert all(fn(3, []) == 0 for _, fn in variants)
        assert all(fn(4, values) == (3 if values[0] == 1 else 1) for _, fn in variants)


def test_count_crossed_values_does_not_reuse_an_enumeration_index():
    source = """def rank(target, records):
    for offset, record in enumerate(records):
        for record in records:
            if records == []:
                return 0
            elif target > record:
                offset += 1
        return offset
"""
    first, second = proposals(source)
    assert first[1](5, []) == 0
    assert first[1](5, [1, 5, 5, 7]) == 1
    assert second[1](5, [1, 5, 5, 7]) == 3


def test_explicit_sort_restriction_wins_over_changing_a_loop_count():
    source = '''def select(items, limit):
    """Return the highest limit values in a list, without using sort or sorted."""
    result = []
    for j in range(limit):
        result.append(items.remove(max(items)))
    return result
'''
    first, second = proposals(source)
    assert first[0].startswith("sequence/order/")
    assert first[1]([4, 3, 1, 2], 2) == [4, 3]
    assert second[1]([4, 3, 1, 2], 2) == [1, 2]
    assert not set(first[1].__code__.co_names) & {"sort", "sorted"}


def test_previous_element_and_length_alias_define_the_same_ordered_boundary():
    source = """def bucket(reading, limits):
    size = len(limits)
    for j in range(size):
        if reading < limits[0]:
            return 0
        elif reading <= limits[j] and reading >= limits[j - 1]:
            return j
        elif reading > limits[size - 1]:
            return size
"""
    first, second = proposals(source)
    assert first[1](2, [1, 2, 2, 4]) == 1
    assert second[1](2, [1, 2, 2, 4]) == 3
    assert all(fn(6, [1, 2]) == 2 for _, fn in (first, second))


@pytest.mark.parametrize("extra", ["del data[0]", "yield data", "audit(data)", "data[0] += 3"])
def test_loops_with_side_effects_do_not_become_insertions(extra):
    source = f"""def locate(key, data):
    for j in range(len(data)):
        {extra}
        if key < data[0]:
            return 0
        if data[j] < key <= data[j + 1]:
            return j + 1
        if key > data[-1]:
            return len(data)
"""
    options = plan({"src.py": source.encode()})
    assert options is None or not any(key.startswith("boundary/") for key, _ in options.choices)


def test_do_not_turn_an_arbitrary_interval_into_a_search():
    source = """def locate(key, data):
    for j in range(len(data)):
        if data[j] < key <= data[j + 1]:
            return j + 1
    return -1
"""
    options = plan({"src.py": source.encode()})
    assert options is None or not any(key.startswith("boundary/") for key, _ in options.choices)
