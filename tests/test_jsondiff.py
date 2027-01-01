from copy import deepcopy
import io
import json
import logging
import os.path
import sys
import unittest
import pytest
import yaml

import jsondiff
from jsondiff import cli
from jsondiff import diff, replace, add, discard, insert, delete, JsonDiffer

from .utils import generate_random_json, perturbate_json

from hypothesis import given, settings, strategies


logging.basicConfig(
    level=logging.INFO,
    format=(
        '%(asctime)s %(pathname)s[line:%(lineno)d] %(levelname)s %(message)s'
    ),
)
logging.getLogger("jsondiff").setLevel(logging.DEBUG)


def generate_scenario(rng):
    a = generate_random_json(rng, sets=True)
    b = perturbate_json(a, rng, sets=True)
    return a, b


def generate_scenario_no_sets(rng):
    a = generate_random_json(rng, sets=False)
    b = perturbate_json(a, rng, sets=False)
    return a, b


@pytest.mark.parametrize("syntax", ["compact", "explicit", "symmetric", "rightonly"])
@pytest.mark.parametrize(("number", "boolean"), [(0, False), (1, True)])
def test_diff_distinguishes_booleans_from_numbers(syntax, number, boolean):
    differ = JsonDiffer(syntax=syntax)
    assert differ.similarity(number, boolean) == 0.0
    assert differ.similarity(boolean, number) == 0.0
    assert differ.similarity(number, float(number)) == 1.0

    # Test one value directly, one through the object diff, and one through
    # list alignment. Check changed output even in non-patchable syntaxes.
    assert differ.diff(number, boolean) != {}
    assert differ.diff({"value": boolean}, {"value": number}) != {}
    assert differ.diff([number], [boolean]) != {}


def test_identical_dom_lists_do_not_compare_leaves_exponentially():
    """Identical childNodes lists take the linear shortcut, not the LCS matrix."""

    class _Leaf:
        def __init__(self, counter):
            self.counter = counter

        def __ne__(self, other):
            self.counter[0] += 1
            return not isinstance(other, _Leaf)

    def build(depth, width, counter):
        if depth == 0:
            return {
                "nodeName": "#text",
                "nodeValue": _Leaf(counter),
                "childNodes": [],
                "attributes": {},
            }
        return {
            "nodeName": "DIV",
            "childNodes": [build(depth - 1, width, counter) for _ in range(width)],
            "attributes": {},
        }

    # On master each list level multiplies comparisons by width * (width + 1).
    depth, width = 8, 2
    counter = [0]
    before = build(depth, width, counter)
    after = build(depth, width, counter)
    assert diff(before, after) == {}
    assert counter[0] <= width ** depth

    assert diff([True], [1]) != {}


@pytest.mark.parametrize("syntax", ["compact", "explicit", "symmetric", "rightonly"])
def test_identical_lists_with_repeated_elements_use_shortcut(syntax):
    class _Item:
        def __init__(self, value, counter):
            self.value = value
            self.counter = counter

        def __ne__(self, other):
            self.counter[0] += 1
            return not isinstance(other, _Item) or self.value != other.value

    differ = JsonDiffer(syntax=syntax)
    counter = [0]
    a = [_Item("x", counter), _Item("x", counter), _Item("y", counter)]
    b = [_Item("x", counter), _Item("x", counter), _Item("y", counter)]

    assert differ.diff(a, b) == {}
    assert counter[0] == 3  # LCS matrix + backtracking would compare 12 pairs
    assert differ.similarity(a, b) == 1.0
    assert counter[0] == 6


def test_list_diff_shortcut_skipped_when_obj_diff_overridden():
    class StrictNumberDiffer(JsonDiffer):
        def _obj_diff(self, a, b, exclude_paths=None, path=""):
            if type(a) is not type(b):
                return self.options.syntax.emit_value_diff(a, b, 0.0), 0.0
            return super()._obj_diff(a, b, exclude_paths, path)

    differ = StrictNumberDiffer()
    assert differ.diff([1], [1.0]) == [1.0]
    assert differ.similarity([1], [1.0]) == 0.0
    assert differ.diff([{"a": 1}, {"a": 2}], [{"a": 1.0}, {"a": 2}]) == {0: {"a": 1.0}}
    assert differ.similarity([{"a": 1}, {"a": 2}], [{"a": 1.0}, {"a": 2}]) == 0.75


def test_differing_lists_use_banded_alignment_and_preserve_repeated_order():
    class _Item:
        def __init__(self, value, counter):
            self.value = value
            self.counter = counter

        def __ne__(self, other):
            self.counter[0] += 1
            return not isinstance(other, _Item) or self.value != other.value

    counter = [0]
    n = 40
    a = [_Item(i, counter) for i in range(n)]
    b = [_Item(i, counter) for i in range(n)]
    b[n // 2] = _Item(-1, counter)

    assert diff(a, b) == {delete: [n // 2], insert: [(n // 2, b[n // 2])]}
    assert counter[0] < n * 6  # Full LCS compares n * n = 1600 pairs

    assert diff(["x", "x", "y"], ["x", "y"]) == {delete: [0]}
    assert diff(["x", "y"], ["x", "x", "y"]) == {insert: [(0, "x")]}


@pytest.mark.parametrize("syntax", ["compact", "symmetric", "rightonly"])  # explicit has no patch
@pytest.mark.parametrize(("number", "boolean"), [(0, False), (1, True)])
@pytest.mark.parametrize("shape", [lambda v: v, lambda v: {"value": v}, lambda v: [v]], ids=["value", "object", "list"])
def test_patch_round_trip_keeps_booleans_and_numbers_apart(syntax, number, boolean, shape):
    differ = JsonDiffer(syntax=syntax)
    for a, b in ((shape(number), shape(boolean)), (shape(boolean), shape(number))):
        patched = differ.patch(a, differ.diff(a, b))
        # True == 1 and [0] == [False] in Python, so compare the JSON text
        assert json.dumps(patched) == json.dumps(b)


@pytest.mark.parametrize("syntax", ["compact", "rightonly", "symmetric"])
@pytest.mark.parametrize(("a", "b"), [
    ({"delete": 1, "old": 2}, {"delete": 3, "new": 4}),
    ([1, 2, 3], [1, 4, 3]),
])
def test_patch_copied_diff(syntax, a, b):
    differ = JsonDiffer(syntax=syntax)
    delta = deepcopy(differ.diff(a, b))

    assert differ.patch(a, delta) == b
    if syntax == "symmetric":
        assert differ.unpatch(b, delta) == a


class JsonDiffTests(unittest.TestCase):

    def test_a(self):

        self.assertEqual({}, diff(1, 1))
        self.assertEqual({}, diff(True, True))
        self.assertEqual({}, diff('abc', 'abc'))
        self.assertEqual({}, diff([1, 2], [1, 2]))
        self.assertEqual({}, diff((1, 2), (1, 2)))
        self.assertEqual({}, diff({1, 2}, {1, 2}))
        self.assertEqual({}, diff({'a': 1, 'b': 2}, {'a': 1, 'b': 2}))
        self.assertEqual({}, diff([], []))
        self.assertEqual({}, diff(None, None))
        self.assertEqual({}, diff({}, {}))
        self.assertEqual({}, diff(set(), set()))

        self.assertEqual(2, diff(1, 2))
        self.assertEqual(False, diff(True, False))
        self.assertEqual('def', diff('abc', 'def'))
        self.assertEqual([3, 4], diff([1, 2], [3, 4]))
        self.assertEqual((3, 4), diff((1, 2), (3, 4)))
        self.assertEqual({3, 4}, diff({1, 2}, {3, 4}))
        self.assertEqual({replace: {'c': 3, 'd': 4}}, diff({'a': 1, 'b': 2}, {'c': 3, 'd': 4}))

        self.assertEqual({replace: {'c': 3, 'd': 4}}, diff([1, 2], {'c': 3, 'd': 4}))
        self.assertEqual(123, diff({'a': 1, 'b': 2}, 123))

        self.assertEqual({delete: ['b']}, diff({'a': 1, 'b': 2}, {'a': 1}))
        self.assertEqual({'b': 3}, diff({'a': 1, 'b': 2}, {'a': 1, 'b': 3}))
        self.assertEqual({'c': 3}, diff({'a': 1, 'b': 2}, {'a': 1, 'b': 2, 'c': 3}))
        self.assertEqual({delete: ['b'], 'c': 3}, diff({'a': 1, 'b': 2}, {'a': 1, 'c': 3}))

        self.assertEqual({add: {3}}, diff({1, 2}, {1, 2, 3}))
        self.assertEqual({add: {3}, discard: {4}}, diff({1, 2, 4}, {1, 2, 3}))
        self.assertEqual({discard: {4}}, diff({1, 2, 4}, {1, 2}))

        self.assertEqual({insert: [(1, 'b')]}, diff(['a', 'c'], ['a', 'b', 'c']))
        self.assertEqual({insert: [(1, 'b')], delete: [3, 0]}, diff(['x', 'a', 'c', 'x'], ['a', 'b', 'c']))
        self.assertEqual(
            {insert: [(2, 'b')], delete: [4, 0], 1: {'v': 20}},
            diff(['x', 'a', {'v': 11}, 'c', 'x'], ['a', {'v': 20}, 'b', 'c'])
        )
        self.assertEqual(
            {insert: [(2, 'b')], delete: [4, 0],  1: {'v': 20}},
            diff(['x', 'a', {'u': 10, 'v': 11}, 'c', 'x'], ['a', {'u': 10, 'v': 20}, 'b', 'c'])
        )

    def test_marshal(self):
        differ = JsonDiffer()

        d = {
            delete: 3,
            '$delete': 4,
            insert: 4,
            '$$something': 1
        }

        dm = differ.marshal(d)

        self.assertEqual(d, differ.unmarshal(dm))

    def test_marshal_multi_char_escape_str(self):
        differ = JsonDiffer(escape_str='__')

        d = {
            delete: 3,
            '__delete': 4,
            insert: 4,
            '____something': 1
        }

        dm = differ.marshal(d)

        self.assertEqual(d, differ.unmarshal(dm))

    def test_patch_multi_char_escape_str(self):
        a = {'__x': 1}
        b = {'__x': 2}

        d = diff(a, b, marshal=True, escape_str='__')

        self.assertEqual(b, jsondiff.patch(a, d, marshal=True, escape_str='__'))

    @given(strategies.randoms().map(generate_scenario_no_sets))
    @settings(max_examples=1000)
    def test_dump(self, scenario):
        a, b = scenario
        diff(a, b, syntax='compact', dump=True)
        diff(a, b, syntax='explicit', dump=True)
        diff(a, b, syntax='symmetric', dump=True)

    @given(strategies.randoms().map(generate_scenario))
    @settings(max_examples=1000)
    def test_compact_syntax(self, scenario):
        a, b = scenario
        differ = JsonDiffer(syntax='compact')
        d = differ.diff(a, b)
        self.assertEqual(b, differ.patch(a, d))
        dm = differ.marshal(d)
        self.assertEqual(d, differ.unmarshal(dm))


    @given(strategies.randoms().map(generate_scenario))
    @settings(max_examples=1000)
    def test_explicit_syntax(self, scenario):
        a, b = scenario
        differ = JsonDiffer(syntax='explicit')
        d = differ.diff(a, b)
        # self.assertEqual(b, differ.patch(a, d))
        dm = differ.marshal(d)
        self.assertEqual(d, differ.unmarshal(dm))

    @given(strategies.randoms().map(generate_scenario))
    @settings(max_examples=1000)
    def test_symmetric_syntax(self, scenario):
        a, b = scenario
        differ = JsonDiffer(syntax='symmetric')
        d = differ.diff(a, b)
        self.assertEqual(b, differ.patch(a, d))
        self.assertEqual(a, differ.unpatch(b, d))
        dm = differ.marshal(d)
        self.assertEqual(d, differ.unmarshal(dm))

    def test_long_arrays(self):
        size = 100
        a = [{'a': i, 'b': 2 * i} for i in range(1, size)]
        b = [{'a': i, 'b': 3 * i} for i in range(1, size)]
        r = sys.getrecursionlimit()
        sys.setrecursionlimit(size - 1)

        try:
            diff(a, b)
        except RecursionError:
            self.fail('cannot diff long arrays')
        finally:
            sys.setrecursionlimit(r)


@pytest.mark.parametrize(
    ("a", "b", "syntax", "expected"),
    [
        pytest.param([], [{"a": True}], "explicit", {insert: [(0, {"a": True})]},
                     id="issue59_"),
        pytest.param([{"a": True}], [], "explicit", {delete: [0]},
                     id="issue59_"),
        pytest.param([], [{"a": True}], "compact", [{"a": True}],
                     id="issue59_"),
        pytest.param([{"a": True}], [], "compact", [],
                     id="issue59_"),
        pytest.param([], [{"a": True}], "symmetric", {insert: [(0, {"a": True})]},
                     id="issue59_"),
        pytest.param([{"a": True}], [], "symmetric", {delete: [(0, {"a": True})]},
                     id="issue59_"),
        pytest.param({1: 2}, {5: 3}, "symmetric", {delete: {1: 2}, insert: {5: 3}},
                     id="issue36_"),
        pytest.param({1: 2}, {5: 3}, "compact", {replace: {5: 3}},
                     id="issue36_"),
    ],
)
class TestSpecificIssue:
    def test_issue(self,  a, b, syntax, expected):
        actual = diff(a, b, syntax=syntax)
        assert actual == expected


class TestRightOnly(unittest.TestCase):
    def test_right_only_syntax(self):
        a = {"poplist": [1, 2, 3]}
        b = {}
        self.assertEqual(
            diff(a, b, syntax="rightonly", marshal=True),
            {
                "$delete": ["poplist"],
            }
        )
        a = {1: 2, 2: 3, 'list': [1, 2, 3], 'samelist': [1, 2, 3], "poplist": [1, 2, 3]}
        b = {1: 2, 2: 4, 'list': [1, 3], 'samelist': [1, 2, 3]}
        self.assertEqual(
            diff(a, b, syntax="rightonly", marshal=True),
            {
                2: 4,
                "list": [1, 3],
                "$delete": ["poplist"],
            }
        )
        self.assertEqual(
            diff(a, b, syntax="rightonly"),
            {
                2: 4,
                "list": [1, 3],
                delete: ["poplist"],
            }
        )
        c = [1, 2, 3]
        d = [4, 5, 6]
        self.assertEqual(
            diff(c, d, syntax="rightonly", marshal=True),
            [4, 5, 6],
        )


@pytest.mark.parametrize(("fmt", "loads"), [("json", json.loads), ("yaml", yaml.safe_load)])
@pytest.mark.parametrize(("before", "after"), [("42", "null"), ("null", "42")])
def test_cli_null_round_trip(tmp_path, monkeypatch, capsys, fmt, loads, before, after):
    source = tmp_path / "source"
    target = tmp_path / "target"
    delta = tmp_path / "delta"
    source.write_text(before)
    target.write_text(after)

    monkeypatch.setattr(sys, "argv", ["jdiff", "-f", fmt, str(source), str(target)])
    assert cli.main() == 0
    delta.write_text(capsys.readouterr().out)

    monkeypatch.setattr(sys, "argv", ["jdiff", "-p", "-f", fmt, str(source), str(delta)])
    assert cli.main() == 0
    output = capsys.readouterr().out
    assert output.strip()
    assert loads(output) == loads(after)


@pytest.mark.parametrize(("fmt", "loads"), [("json", json.loads), ("yaml", yaml.safe_load)])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_cli_unicode_input(tmp_path, monkeypatch, capsys, fmt, loads, encoding):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.write_bytes('{"city": "Paris"}'.encode(encoding))
    target.write_bytes('{"city": "東京"}'.encode(encoding))

    monkeypatch.setattr(sys, "argv", ["jdiff", "-f", fmt, str(source), str(target)])
    assert cli.main() == 0
    assert loads(capsys.readouterr().out) == {"city": "東京"}


@pytest.mark.parametrize("syntax", ["compact", "symmetric"])
@pytest.mark.parametrize(("fmt", "loads"), [("json", json.loads), ("yaml", yaml.safe_load)])
def test_cli_list_round_trip(tmp_path, monkeypatch, capsys, fmt, loads, syntax):
    source = tmp_path / "source"
    target = tmp_path / "target"
    delta = tmp_path / "delta"
    source.write_text('{"a": [1, 2, 3]}')
    target.write_text('{"a": [1, 3, 4]}')

    monkeypatch.setattr(sys, "argv", ["jdiff", "-f", fmt, "-s", syntax, str(source), str(target)])
    assert cli.main() == 0
    delta.write_text(capsys.readouterr().out)

    monkeypatch.setattr(sys, "argv", ["jdiff", "-p", "-f", fmt, "-s", syntax, str(source), str(delta)])
    assert cli.main() == 0
    assert loads(capsys.readouterr().out) == {"a": [1, 3, 4]}


@pytest.mark.parametrize(
    ("fmt", "invalid", "message"),
    [
        ("json", "[", "is not valid json"),
        ("json", None, "does not exist"),
        ("yaml", "", "is not valid yaml"),
        ("yaml", "# comment only\n", "is not valid yaml"),
    ],
)
def test_cli_invalid_patch(tmp_path, monkeypatch, capsys, fmt, invalid, message):
    source = tmp_path / "source"
    delta = tmp_path / "delta"
    source.write_text("42")
    if invalid is not None:
        delta.write_text(invalid)

    monkeypatch.setattr(sys, "argv", ["jdiff", "-p", "-f", fmt, str(source), str(delta)])
    assert cli.main() == 1
    assert capsys.readouterr().out == f"{delta} {message}\n"


class TestLoaders(unittest.TestCase):

    here = os.path.dirname(__file__)
    data_dir = os.path.join(here, "data")

    def test_json_string_loader(self):
        json_str = '{"hello": "world", "data": [1,2,3]}'
        expected = {"hello": "world", "data": [1, 2, 3]}
        loader = jsondiff.JsonLoader()
        actual = loader(json_str)
        self.assertEqual(expected, actual)

    def test_json_file_loader(self):
        json_file = os.path.join(TestLoaders.data_dir, "test_01.json")
        expected = {"hello": "world", "data": [1, 2, 3]}
        loader = jsondiff.JsonLoader()
        with open(json_file) as f:
            actual = loader(f)
        self.assertEqual(expected, actual)

    def test_yaml_string_loader(self):
        json_str = """---
hello: world
data:
  - 1
  - 2
  - 3
        """
        expected = {"hello": "world", "data": [1, 2, 3]}
        loader = jsondiff.YamlLoader()
        actual = loader(json_str)
        self.assertEqual(expected, actual)

    def test_yaml_empty_stream_vs_null(self):
        loader = jsondiff.YamlLoader()
        with self.assertRaises(ValueError):
            loader("  \n")
        self.assertIsNone(loader("~"))

    def test_yaml_file_loader(self):
        yaml_file = os.path.join(TestLoaders.data_dir, "test_01.yaml")
        expected = {"hello": "world", "data": [1, 2, 3]}
        loader = jsondiff.YamlLoader()
        with open(yaml_file) as f:
            actual = loader(f)
        self.assertEqual(expected, actual)


class TestDumpers(unittest.TestCase):

    def test_json_dump_string(self):
        data = {"hello": "world", "data": [1, 2, 3]}
        expected = '{"hello": "world", "data": [1, 2, 3]}'
        dumper = jsondiff.JsonDumper()
        actual = dumper(data)
        self.assertEqual(expected, actual)

    def test_json_dump_string_indented(self):
        data = {"hello": "world", "data": [1, 2, 3]}
        expected = """{
    "hello": "world",
    "data": [
        1,
        2,
        3
    ]
}"""
        dumper = jsondiff.JsonDumper(indent=4)
        actual = dumper(data)
        self.assertEqual(expected, actual)

    def test_json_dump_string_fp(self):
        data = {"hello": "world", "data": [1, 2, 3]}
        expected = """{
    "hello": "world",
    "data": [
        1,
        2,
        3
    ]
}"""
        dumper = jsondiff.JsonDumper(indent=4)
        buffer = io.StringIO()
        dumper(data, buffer)
        self.assertEqual(expected, buffer.getvalue())

    def test_yaml_dump_string(self):
        data = {"hello": "world", "data": [1, 2, 3]}
        expected = """data:
- 1
- 2
- 3
hello: world
"""
        # Sort keys just to make things deterministic
        dumper = jsondiff.YamlDumper(sort_keys=True)
        actual = dumper(data)
        self.assertEqual(expected, actual)

    def test_yaml_dump_string_fp(self):
        data = {"hello": "world", "data": [1, 2, 3]}
        expected = """data:
- 1
- 2
- 3
hello: world
"""
        # Sort keys just to make things deterministic
        dumper = jsondiff.YamlDumper(sort_keys=True)
        buffer = io.StringIO()
        dumper(data, buffer)
        self.assertEqual(expected, buffer.getvalue())

    def test_yaml_dump_tuple(self):
        dumper = jsondiff.YamlDumper()
        self.assertEqual("- - 1\n  - a\n", dumper([(1, "a")]))

    def test_exclude_paths(self):
        differ = JsonDiffer()

        a = {'a': 1, 'b': {'b1': 20, 'b2': 21}, 'c': 3}
        b = {'a': 1, 'b': {'b1': 22, 'b2': 23}, 'c': 30}

        exclude_paths = ['b.b1', 'c']

        d = differ.diff(a, b, exclude_paths=exclude_paths)

        # The diff should only contain changes that are not in the exclude_paths
        self.assertEqual({'b': {'b2': 23}}, d)


@pytest.mark.parametrize(("before", "after"), [
    ({"stamp": "old"}, {"stamp": "new"}),
    ({"stamp": "old"}, {}),
    ({}, {"stamp": "new"}),
])
def test_compact_excluded_key_with_no_other_shared_keys(before, after):
    differ = JsonDiffer()
    a = {"data": {**before, "x": 1}}
    b = {"data": {**after, "y": 2}}

    delta = differ.diff(a, b, exclude_paths=["data.stamp"])

    assert delta == {"data": {"y": 2, delete: ["x"]}}
    assert differ.patch(a, delta) == {"data": {**before, "y": 2}}
