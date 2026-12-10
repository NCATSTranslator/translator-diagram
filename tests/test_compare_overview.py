"""`tools/compare_overview.py`: what counts as the same payload.

Loaded from its file, as `tests/test_shoot.py` loads its tool: `tools/` is
not a package.
"""

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "compare_overview.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("compare_overview", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules["compare_overview"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["compare_overview"]


def _payload():
    return {
        "rows": [
            {"id": "arax", "name": "ARAX", "environments": {"ci": {"version": "1.0"}}},
            {"id": "ui", "name": "UI", "environments": {"ci": {"version": "2.0"}}},
        ],
        "component_schema": {"properties": {"identifiers": {"properties": {"infores": {}}}}},
        "redacted": {"fields": ["helm_images"]},
    }


def _write(tmp_path, name, payload):
    directory = tmp_path / name
    directory.mkdir()
    (directory / "overview.json").write_text(json.dumps(payload))
    return directory


class TestDifferences:
    def test_the_same_payload_has_none(self, tool):
        assert tool.differences(_payload(), _payload()) == []

    def test_a_changed_value_is_named_by_its_row(self, tool):
        after = _payload()
        after["rows"][1]["environments"]["ci"]["version"] = "2.1"
        assert tool.differences(_payload(), after) == [
            ("rows[ui].environments.ci.version", '"2.0" → "2.1"')
        ]

    def test_a_key_on_one_side_says_which(self, tool):
        after = _payload()
        after["rows"][0]["config_home"] = "devops"
        del after["rows"][1]["name"]
        assert tool.differences(_payload(), after) == [
            ("rows[arax].config_home", "only in the second"),
            ("rows[ui].name", "only in the first"),
        ]

    def test_a_row_added_or_dropped_is_named(self, tool):
        after = _payload()
        after["rows"].append({"id": "new"})
        assert tool.differences(_payload(), after) == [("rows[new]", "only in the second")]
        assert tool.differences(after, _payload()) == [("rows[new]", "only in the first")]

    def test_reordered_rows_are_a_difference(self, tool):
        # The payload's order is the page's order.
        after = _payload()
        after["rows"].reverse()
        assert tool.differences(_payload(), after)

    def test_a_list_item_with_no_id_is_named_by_its_position(self, tool):
        found = tool.differences({"stages": ["a", "b"]}, {"stages": ["a", "c"]})
        assert found == [("stages[1]", '"b" → "c"')]

    @pytest.mark.parametrize("before, after", [(1, 1.0), (1, True), (0, False), ("1", 1),
                                               (None, ""), ([], {}), (None, [])])
    def test_values_python_calls_equal_are_not_the_same_json(self, tool, before, after):
        assert tool.differences({"v": before}, {"v": after})

    def test_a_long_value_is_cut_short(self, tool):
        [(_, what)] = tool.differences({"v": "x" * 500}, {"v": "y"})
        assert len(what) < 80 and what.endswith('→ "y"')


class TestRemove:
    def test_a_key_from_every_row(self, tool):
        payload = _payload()
        for row in payload["rows"]:
            row["config_home"] = None
        assert tool.remove(payload, "rows.*.config_home") == 2
        assert payload == _payload()

    def test_a_key_at_the_end_of_a_plain_path(self, tool):
        payload = _payload()
        path = "component_schema.properties.identifiers.properties.infores"
        assert tool.remove(payload, path) == 1
        assert payload["component_schema"]["properties"]["identifiers"]["properties"] == {}

    def test_a_value_from_a_list(self, tool):
        payload = _payload()
        payload["redacted"]["fields"].append("deployment_pins")
        assert tool.remove(payload, "redacted.fields.deployment_pins") == 1
        assert payload == _payload()

    def test_a_star_reaches_through_mappings_as_well_as_lists(self, tool):
        payload = _payload()
        assert tool.remove(payload, "rows.*.environments.*.version") == 2
        assert payload["rows"][0]["environments"] == {"ci": {}}

    def test_a_trailing_star_empties_what_it_reaches(self, tool):
        payload = _payload()
        assert tool.remove(payload, "redacted.fields.*") == 1
        assert payload["redacted"]["fields"] == []
        assert tool.remove(payload, "rows.*.environments.*") == 2

    @pytest.mark.parametrize("path", ["rows.*.no_such_key", "no_such.key", "rows.name",
                                      "rows.*.name.deeper", "redacted.fields.not_listed"])
    def test_a_path_that_names_nothing_removes_nothing(self, tool, path):
        payload = _payload()
        assert tool.remove(payload, path) == 0
        assert payload == _payload()

    @pytest.mark.parametrize("path", ["", ".", "rows.", ".rows", "rows..name"])
    def test_a_path_with_an_empty_segment_is_refused(self, tool, path):
        with pytest.raises(tool.Unusable):
            tool.remove(_payload(), path)


class TestCompare:
    def _after(self):
        """What a change that adds a row key, a schema property and a
        withheld field does to the payload."""
        after = _payload()
        for row in after["rows"]:
            row["config_home"] = "devops"
        after["component_schema"]["properties"]["identifiers"]["properties"][
            "deployment_app"] = {"type": "string"}
        after["redacted"]["fields"].append("deployment_pins")
        return after

    IGNORE = ("rows.*.config_home",
              "component_schema.properties.identifiers.properties.deployment_app",
              "redacted.fields.deployment_pins")

    def test_identical_once_the_additions_are_named(self, tool):
        found, removed = tool.compare(_payload(), self._after(), list(self.IGNORE))
        assert found == []
        assert removed == {self.IGNORE[0]: 2, self.IGNORE[1]: 1, self.IGNORE[2]: 1}

    def test_an_addition_nobody_named_is_still_a_difference(self, tool):
        found, _ = tool.compare(_payload(), self._after(), list(self.IGNORE[:2]))
        assert found == [("redacted.fields[1]", "only in the second")]

    def test_an_ignored_value_that_changed_is_ignored_on_both_sides(self, tool):
        before, after = self._after(), self._after()
        after["rows"][0]["config_home"] = "both"
        found, removed = tool.compare(before, after, ["rows.*.config_home"])
        assert found == [] and removed == {"rows.*.config_home": 4}

    def test_something_else_changing_beside_the_additions_is_found(self, tool):
        after = self._after()
        after["rows"][0]["name"] = "Arax"
        found, _ = tool.compare(_payload(), after, list(self.IGNORE))
        assert found == [("rows[arax].name", '"ARAX" → "Arax"')]

    def test_an_ignore_that_matches_nothing_is_an_error(self, tool):
        # A typo here would otherwise sit unnoticed inside "identical".
        with pytest.raises(tool.Unusable, match="rows.\\*.config_hmoe"):
            tool.compare(_payload(), self._after(), ["rows.*.config_hmoe"])
        # Even when the payloads are the same anyway.
        with pytest.raises(tool.Unusable):
            tool.compare(_payload(), _payload(), ["rows.*.config_home"])


class TestTheCommand:
    def test_identical_builds_exit_zero(self, tool, tmp_path, capsys):
        before = _write(tmp_path, "before", _payload())
        after = _write(tmp_path, "after", _payload())
        assert tool.main([str(before), str(after)]) == 0
        assert capsys.readouterr().out == "identical\n"

    def test_a_file_or_its_directory_is_the_same_argument(self, tool, tmp_path):
        before = _write(tmp_path, "before", _payload())
        after = _write(tmp_path, "after", _payload())
        assert tool.main([str(before / "overview.json"), str(after)]) == 0

    def test_a_difference_exits_one_and_is_printed(self, tool, tmp_path, capsys):
        changed = _payload()
        changed["rows"][0]["name"] = "Arax"
        before = _write(tmp_path, "before", _payload())
        after = _write(tmp_path, "after", changed)
        assert tool.main([str(before), str(after)]) == 1
        out = capsys.readouterr().out
        assert "1 difference:" in out and 'rows[arax].name: "ARAX" → "Arax"' in out

    def test_what_was_ignored_is_said(self, tool, tmp_path, capsys):
        changed = _payload()
        for row in changed["rows"]:
            row["config_home"] = None
        before = _write(tmp_path, "before", _payload())
        after = _write(tmp_path, "after", changed)
        assert tool.main([str(before), str(after), "--ignore", "rows.*.config_home"]) == 0
        assert capsys.readouterr().out == (
            "ignored rows.*.config_home: 2 values across both\n"
            "identical apart from what was ignored\n"
        )

    def test_many_differences_are_counted_past_the_first_few(self, tool, tmp_path, capsys):
        before = {"rows": [{"id": f"c{n}", "v": 1} for n in range(tool.SHOWN + 5)]}
        after = copy.deepcopy(before)
        for row in after["rows"]:
            row["v"] = 2
        code = tool.main([str(_write(tmp_path, "before", before)),
                          str(_write(tmp_path, "after", after))])
        out = capsys.readouterr().out
        assert code == 1 and f"{tool.SHOWN + 5} differences:" in out
        assert out.rstrip().endswith("and 5 more")

    @pytest.mark.parametrize("body", [None, "not json", ""])
    def test_a_build_it_cannot_read_exits_two(self, tool, tmp_path, capsys, body):
        before = _write(tmp_path, "before", _payload())
        after = tmp_path / "after"
        after.mkdir()
        if body is not None:
            (after / "overview.json").write_text(body)
        assert tool.main([str(before), str(after)]) == 2
        assert "overview.json" in capsys.readouterr().err

    def test_an_ignore_that_matches_nothing_exits_two(self, tool, tmp_path, capsys):
        before = _write(tmp_path, "before", _payload())
        after = _write(tmp_path, "after", _payload())
        assert tool.main([str(before), str(after), "--ignore", "rows.*.typo"]) == 2
        captured = capsys.readouterr()
        assert "matched nothing" in captured.err and "identical" not in captured.out
