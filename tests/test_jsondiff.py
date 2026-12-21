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

from hypothesis import example, given, settings, strategies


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


@pytest.mark.parametrize("syntax", ["compact", "symmetric", "rightonly"])  # explicit has no patch
@pytest.mark.parametrize(("number", "boolean"), [(0, False), (1, True)])
@pytest.mark.parametrize("shape", [lambda v: v, lambda v: {"value": v}, lambda v: [v]], ids=["value", "object", "list"])
def test_patch_round_trip_keeps_booleans_and_numbers_apart(syntax, number, boolean, shape):
    differ = JsonDiffer(syntax=syntax)
    for a, b in ((shape(number), shape(boolean)), (shape(boolean), shape(number))):
        patched = differ.patch(a, differ.diff(a, b))
        # True == 1 and [0] == [False] in Python, so compare the JSON text
        assert json.dumps(patched) == json.dumps(b)


# Small JSON values, including empty containers. Independent a/b pairs and tiny alphabets give lone
# key additions and near-identical structures, which generate_random_json/perturbate_json never make.
json_leaves = (strategies.none() | strategies.booleans() | strategies.integers(-3, 3)
               | strategies.text("abc", max_size=2))
json_values = strategies.recursive(
    json_leaves,
    lambda kids: strategies.lists(kids, max_size=3)
    | strategies.dictionaries(strategies.text("abc", max_size=2), kids, max_size=3),
    max_leaves=8)


@given(json_values, json_values)
@example({}, {"": {}})  # an added key holding {} must not read as "no change"
@example({"k": 1}, {"k": 1, "x": {"y": {}}})
@settings(max_examples=1000)
def test_compact_unpatch_is_exact_or_refuses(a, b):
    differ = JsonDiffer()
    try:
        r = differ.unpatch(b, differ.diff(a, b))
    except ValueError:
        return
    assert r == a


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

    def test_compact_unpatch_says_what_the_diff_lost(self):
        """The compact syntax keeps neither a removed key's value nor a replaced one, so unpatch must say
        so instead of failing on a method that was never there."""
        differ = JsonDiffer()
        a, b = {"x": 1, "y": 2}, {"x": 1}
        d = differ.diff(a, b)
        self.assertEqual(b, differ.patch(a, d))
        with self.assertRaises(ValueError) as caught:
            differ.unpatch(b, d)
        self.assertIn("symmetric", str(caught.exception))

        a, b = {"x": 1}, {"x": 2}
        d = differ.diff(a, b)
        with self.assertRaises(ValueError):
            differ.unpatch(b, d)

        a, b = [1, 2, 3], [1, 3]
        d = differ.diff(a, b)
        with self.assertRaises(ValueError):
            differ.unpatch(b, d)

    def test_compact_unpatch_a_diff_that_lost_nothing(self):
        differ = JsonDiffer()
        for a, b in (({"x": {"y": 1}}, {"x": {"y": 1}}), ([1, 2], [1, 2]), ({"x": 1}, {"x": 1})):
            self.assertEqual(a, differ.unpatch(b, differ.diff(a, b)))

    def test_compact_unpatch_removes_inserted_items(self):
        differ = JsonDiffer()
        a, b = [1, 2], [1, 9, 8, 2]
        d = differ.diff(a, b)
        self.assertEqual(b, differ.patch(a, d))
        self.assertEqual(a, differ.unpatch(b, d))

    def test_compact_unpatch_puts_set_members_back(self):
        differ = JsonDiffer()
        a, b = {1, 2}, {1, 3, 4}
        d = differ.diff(a, b)
        self.assertEqual(b, differ.patch(a, d))
        self.assertEqual(a, differ.unpatch(b, d))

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
