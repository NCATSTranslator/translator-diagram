"""Withholding rows and fields from a build that will be published."""

import json
import pathlib
import re

import click
import pytest

from tests.dashboard_helpers import _Probes
from translator_diagram.components import ComponentFile, parse_component
from translator_diagram.dashboard import build_payload
from translator_diagram.files import manifest_path
from translator_diagram.privacy import (
    UNCLAIMED_CHART_FREE_TEXT,
    Policy,
    Redaction,
    apply,
    load_policy,
    patterns_for,
    scrub,
    verify,
)
from translator_diagram.rows import build_rows


def _policy(components=(), fields=(), environment_fields=()):
    return Policy(
        components=tuple(Redaction(name) for name in components),
        fields=tuple(Redaction(name) for name in fields),
        environment_fields=tuple(Redaction(name) for name in environment_fields),
    )


def _rows():
    return [
        {
            "id": "keep",
            "helm_images": ["img:1"],
            "helm_version": "0.1.0",
            "environments": {"ci": {"deployed": True, "uptime": "pass"}},
        },
        {
            "id": "drop",
            "helm_images": ["img:2"],
            "helm_version": "0.2.0",
            "environments": {"ci": {"deployed": True, "uptime": "fail"}},
        },
    ]


class TestApply:
    def test_a_withheld_component_leaves_the_rows(self):
        kept, report = apply(_rows(), _policy(components=["drop"]))
        assert [row["id"] for row in kept] == ["keep"]
        assert report.components == ("drop",)

    def test_a_withheld_field_is_emptied_not_deleted(self):
        """overview.json's shape is a contract: a null reads as "not
        available", a missing key breaks whoever is parsing it."""
        kept, _ = apply(_rows(), _policy(fields=["helm_images", "helm_version"]))
        assert kept[0]["helm_images"] == []
        assert kept[0]["helm_version"] is None
        assert "helm_images" in kept[0] and "helm_version" in kept[0]

    def test_environment_fields_are_emptied_in_every_cell(self):
        kept, report = apply(_rows(), _policy(environment_fields=["uptime"]))
        assert kept[0]["environments"]["ci"]["uptime"] is None
        assert report.environment_fields == ("uptime",)

    def test_a_cell_reading_its_version_from_a_withheld_field_loses_it(self):
        """Emptying `helm_version` on the row is not enough: the number it
        supplied is also sitting in the table with a Helm badge on it."""
        rows = [
            {
                "id": "keep",
                "helm_images": [],
                "helm_version": "0.1.0",
                "environments": {
                    "ci": {
                        "deployed": True,
                        "version": "0.1.0",
                        "version_source": "helm",
                        "uptime": "pass",
                    },
                    "prod": {
                        "deployed": True,
                        "version": "2.0.0",
                        "version_source": "openapi",
                        "uptime": "pass",
                    },
                },
            }
        ]
        kept, _ = apply(rows, _policy(fields=["helm_version"]))
        ci = kept[0]["environments"]["ci"]
        assert ci["version"] is None and ci["version_source"] is None
        # A version read from somewhere else is untouched.
        assert kept[0]["environments"]["prod"]["version"] == "2.0.0"

    def test_a_data_axis_from_a_withheld_source_goes_with_it(self):
        # The rule is the `_source` suffix, not a list of names, so the next
        # axis added to cells.DATA_AXES is covered without this module
        # importing it.
        rows = [{
            "id": "keep", "helm_version": "0.1.0",
            "environments": {"ci": {
                "deployed": True, "version": "1.0", "version_source": "openapi",
                "babel": "2025sep1", "babel_source": "helm",
            }},
        }]
        ci = apply(rows, _policy(fields=["helm_version"]))[0][0]["environments"]["ci"]
        assert ci["babel"] is None and ci["babel_source"] is None
        assert ci["version"] == "1.0"

    def test_nothing_happens_under_an_empty_policy(self):
        kept, report = apply(_rows(), Policy())
        assert [row["id"] for row in kept] == ["keep", "drop"]
        assert not report

    def test_withholding_the_images_alone_leaves_the_chart_version(self):
        """The narrowing that gave three cells their Helm badge back.

        `helm_images` is not where any version on the page came from — the
        chart's appVersion is — so mapping it to the `helm` source blanked
        cells that had nothing to do with the images being withheld.
        """
        rows = [
            {
                "id": "keep",
                "helm_images": ["img:1"],
                "helm_version": "0.1.0",
                "environments": {
                    "ci": {
                        "deployed": True,
                        "version": "0.1.0",
                        "version_source": "helm",
                    }
                },
            }
        ]
        kept, _ = apply(rows, _policy(fields=["helm_images"]))
        assert kept[0]["helm_images"] == []
        assert kept[0]["helm_version"] == "0.1.0"
        ci = kept[0]["environments"]["ci"]
        assert (ci["version"], ci["version_source"]) == ("0.1.0", "helm")

    def test_a_withheld_id_is_pruned_from_connections(self):
        """Nine component files record `calls: [jaeger]`. Without this the
        published build fails `verify` the moment rows carry connections."""
        rows = [
            {
                "id": "keep",
                "connections": {
                    "gets_results_from": ["other"],
                    "calls": ["drop", "other"],
                    "planned_gets_results_from": [],
                    "planned_calls": [],
                },
                "environments": {},
            },
            {"id": "drop", "connections": {}, "environments": {}},
        ]
        kept, _ = apply(rows, _policy(components=["drop"]))
        assert kept[0]["connections"]["calls"] == ["other"]
        assert kept[0]["connections"]["gets_results_from"] == ["other"]

    def test_a_planned_reference_to_a_withheld_component_goes_too(self):
        """node-annotator records `~jaeger`. The tilde says the edge is
        planned; it is not part of the id, and it does not make the mention
        less of one."""
        rows = [
            {
                "id": "keep",
                "connections": {"planned_calls": ["~jaeger", "~other"]},
                "environments": {},
            },
            {"id": "jaeger", "connections": {}, "environments": {}},
        ]
        kept, _ = apply(rows, _policy(components=["jaeger"]))
        assert kept[0]["connections"]["planned_calls"] == ["~other"]

    def test_the_component_file_is_pruned_scrubbed_and_emptied_too(self):
        """`recorded` is the row's own file, so the three rules that apply to
        the row apply to it: references pruned, prose scrubbed, and a withheld
        field spelled like one of its keys emptied."""
        rows = [
            {
                "id": "keep",
                "notes": "ours",
                "connections": {"calls": ["other"]},
                "recorded": {
                    "notes": "Sends spans to drop.",
                    "summary": "Talks to drop.",
                    "connections": {"calls": ["drop", "other"], "gets_results_from": ["~drop"]},
                    "repositories": [{"url": "https://x", "note": "forked from drop"}],
                },
                "environments": {},
            },
            {"id": "drop", "environments": {}},
        ]
        kept, _ = apply(rows, _policy(components=["drop"]))
        recorded = kept[0]["recorded"]
        assert recorded["connections"] == {"calls": ["other"], "gets_results_from": []}
        assert recorded["summary"] == "Talks to …."
        assert recorded["repositories"][0]["note"] == "forked from …"
        kept, _ = apply(rows, _policy(fields=["notes"]))
        assert kept[0]["recorded"]["notes"] is None

    def test_a_list_pruned_to_nothing_is_listed_as_withheld(self):
        """The file says `calls: [jaeger]`. Once pruned that is `[]`, which in
        this format means "checked, there are none", and that is not what the
        file says. A list the file really wrote empty is not listed, and nor
        is one that still has something left in it."""
        rows = [
            {
                "id": "keep",
                "recorded": {
                    "connections": {
                        "calls": ["~drop"],
                        "gets_results_from": ["drop", "other"],
                        "externals": [],
                    },
                },
                "environments": {},
            },
            {"id": "drop", "environments": {}},
        ]
        kept, _ = apply(rows, _policy(components=["drop"]))
        assert kept[0]["recorded"]["connections"]["calls"] == []
        assert kept[0]["recorded_withheld"] == ["connections.calls"]

    def test_a_withheld_field_is_emptied_wherever_the_file_keeps_it(self):
        """Not only a top-level key: most of the file's identifiers sit one
        block down, and some of its keys are spelled differently from the row
        field that carries them."""
        rows = [
            {
                "id": "keep",
                "infores": "infores:keep",
                "docs": [{"url": "https://docs/"}],
                "recorded": {
                    "identifiers": {"infores": "infores:keep", "smartapi": "abc"},
                    "documentation": [{"url": "https://docs/", "kind": "wiki"}],
                },
                "environments": {},
            },
        ]
        kept, _ = apply(rows, _policy(fields=["infores", "docs"]))
        recorded = kept[0]["recorded"]
        assert recorded["identifiers"] == {"infores": None, "smartapi": "abc"}
        assert recorded["documentation"] == []
        assert kept[0]["recorded_withheld"] == ["documentation", "identifiers.infores"]

    def test_an_environment_field_is_emptied_in_the_file_too(self):
        rows = [
            {
                "id": "keep",
                "recorded": {
                    "environments": {
                        "ci": {"url": "https://ci/", "location": "ITRB"},
                        "prod": {"url": "https://prod/"},
                    },
                },
                "environments": {"ci": {"url": "https://ci/"}},
            },
        ]
        kept, _ = apply(rows, _policy(environment_fields=["url"]))
        envs = kept[0]["recorded"]["environments"]
        assert envs == {"ci": {"url": None, "location": "ITRB"}, "prod": {"url": None}}
        assert kept[0]["recorded_withheld"] == [
            "environments.ci.url",
            "environments.prod.url",
        ]

    def test_withholding_a_block_keeps_its_absent_and_null_keys_truthful(self):
        """Replacing the block with `{}` would turn a key the file wrote as
        null into "not recorded". Only what held a value reads as withheld."""
        rows = [
            {
                "id": "keep",
                "endpoints": {"openapi": "openapi.json", "status": None},
                "recorded": {"endpoints": {"openapi": "openapi.json", "status": None}},
                "environments": {},
            },
        ]
        kept, _ = apply(rows, _policy(fields=["endpoints"]))
        assert kept[0]["recorded"]["endpoints"] == {"openapi": None, "status": None}
        assert kept[0]["recorded_withheld"] == ["endpoints.openapi"]

    def test_a_row_field_holding_a_file_value_takes_it_out_of_the_file(self, tmp_path):
        """Every row field that carries something the file says, whatever the
        two are called. The file fills every key the schema allows, so a new
        one fails here until `_recorded_slots` can find it, and a new row field
        fails until `FIELD_RECORDED_KEYS` names the key it reads."""
        schema = json.loads(
            pathlib.Path("catalog/schema/component.schema.json").read_text()
        )
        raw = {
            "id": "svc",
            "name": "Name-zz01",
            "owner": "Owner-zz02",
            "summary": "Summary-zz03",
            "description": "Description-zz04",
            "component_type": "KP",
            # An enum, like component_type, so it cannot carry a marker. No
            # row field reads it yet; one that does needs a marked check.
            "kind": "service",
            "third_party": {"software": "Software-zz05", "url": "https://zz06.example/"},
            "refactor_status": "Status-zz07",
            "layer": "Layer-zz08",
            "part_of": "Part-zz09",
            "hosted_at": "Host-zz10",
            "identifiers": {
                "infores": "infores:zz11",
                "smartapi": "zz12",
                "helm_chart": "chart-zz13",
                "translator_all_wiki": "wiki-zz14",
                "otel_services": ["otel-zz15"],
            },
            "itrb": {"app": "app-zz16", "group": "group-zz17"},
            "connections": {
                "gets_results_from": ["from-zz18"],
                "calls": ["calls-zz19"],
                "externals": [{"direction": "in", "name": "ext-zz20"}],
            },
            "repositories": [{"url": "https://zz21.example/", "role": "source"}],
            "documentation": [{"url": "https://zz22.example/", "kind": "wiki"}],
            "endpoints": {"openapi": "zz23.json", "status": "zz24"},
            "examples": [{"description": "Example-zz28", "path": "zz29"}],
            "environments": {"ci": {"url": "https://zz25.example/", "location": "zz26"}},
            "diagram": {"ubiquitous": True, "hide": True},
            "notes": "Notes-zz27",
        }
        assert set(raw) == set(schema["properties"])
        row = build_rows(
            [parse_component(raw)], _Probes(tmp_path).build(counts={})
        )[0]
        carrying = [
            key
            for key, value in row.items()
            if key not in ("id", "recorded") and "zz" in json.dumps(value)
        ]
        assert "repository" in carrying and "chart_names" in carrying
        for field in carrying:
            fresh = json.loads(json.dumps(row))
            before = {
                value
                for value in re.findall(r"zz\d\d", json.dumps(row[field]))
                if value in json.dumps(raw)
            }
            kept, _ = apply([fresh], _policy(fields=[field]))
            left = json.dumps(kept[0]["recorded"])
            if field == "environments":
                # A cell's document URL is built from the file's shared
                # `endpoints` paths, which are a row field of their own and
                # say nothing about any one environment.
                before -= {"zz23", "zz24"}
            if field == "findings":
                # Sentences the build wrote, one of which quotes a service name.
                # Withholding the sentences does not withhold the identifier.
                before -= {"zz15"}
            assert not [value for value in before if value in left], field
            verify({"rows": kept}, _policy(fields=[field]))

    def test_row_fields_reading_one_file_key_are_withheld_together(self):
        """Withholding the names and leaving `otel_presence` would publish
        every one of them, as the Component view's Telemetry fact."""
        rows = [
            {
                "id": "keep",
                "otel_services": ["svc"],
                "otel_presence": [{"service": "svc", "seen_in": ["ci"]}],
                "helm_chart": "chart",
                "chart_names": ["chart"],
                "helm_charts": [{"chart": "chart"}],
                "environments": {},
            },
        ]
        kept, report = apply(rows, _policy(fields=["otel_services", "helm_chart"]))
        assert kept[0]["otel_presence"] == []
        assert kept[0]["chart_names"] == [] and kept[0]["helm_charts"] == []
        # The page names what was asked for, not what came with it.
        assert report.fields == ("otel_services", "helm_chart")

    def test_a_finding_quoting_a_withheld_value_goes_too(self):
        def finding(text):
            return {"key": "k", "severity": "warning", "about": "row", "text": text}

        rows = [
            {
                "id": "keep",
                "otel_services": ["svc-name"],
                "findings": [
                    finding("telemetry name svc-name has been seen by no collector"),
                    finding("hosted at ITRB with no chart in translator-devops"),
                ],
                "environments": {
                    "ci": {
                        "biolink": "4.2.1",
                        "biolink_source": "status",
                        "biolink_declared": "4.2.0",
                        "findings": [finding("loads Biolink 4.2.1 but its API document declares 4.2.0")],
                    },
                    "prod": {"findings": [finding("serves a web page")]},
                },
            },
        ]
        kept, _ = apply(rows, _policy(fields=["otel_services"], environment_fields=["biolink"]))
        row = kept[0]
        assert [f["text"] for f in row["findings"]] == [
            "hosted at ITRB with no chart in translator-devops"
        ]
        ci = row["environments"]["ci"]
        # Absent when empty, as a finding list always is.
        assert "findings" not in ci
        assert (ci["biolink"], ci["biolink_source"], ci["biolink_declared"]) == (None, None, None)
        assert row["environments"]["prod"]["findings"][0]["text"] == "serves a web page"

    def test_data_release_goes_with_either_axis_and_takes_both(self):
        def cell():
            return {
                "babel": "2025sep1", "biolink": "v4.2.0",
                "data_release": "babel 2025sep1 · biolink v4.2.0",
            }
        for withheld, emptied in (
            ("biolink", {"biolink", "data_release"}),
            ("babel", {"babel", "data_release"}),
            ("data_release", {"babel", "biolink", "data_release"}),
        ):
            rows = [{"id": "keep", "environments": {"ci": cell()}}]
            kept, _ = apply(rows, _policy(environment_fields=[withheld]))
            ci = kept[0]["environments"]["ci"]
            assert {key for key, value in ci.items() if value is None} == emptied

    def test_a_withheld_id_in_a_finding_is_scrubbed_not_fatal(self):
        """`unreleased` quotes a repository's name, which is not ours to edit."""
        rows = [
            {
                "id": "keep",
                "environments": {
                    "ci": {"findings": [{"text": "1.0 matches no release of org/jaeger"}]}
                },
            },
            {"id": "jaeger", "environments": {}},
        ]
        kept, report = apply(rows, _policy(components=["jaeger"]))
        text = kept[0]["environments"]["ci"]["findings"][0]["text"]
        assert text == "1.0 matches no release of org/…"
        assert report.mentions == 1
        verify({"rows": kept}, _policy(components=["jaeger"]))

    def test_a_mention_in_free_text_is_scrubbed_and_counted(self):
        """Third-party prose we cannot edit at the source: a note, a registry
        description, a release title. A withheld id as a word there must not
        abort the nightly publish."""
        rows = [
            {
                "id": "keep",
                "notes": "Traces go to jaeger, then to Jaeger's console.",
                "summary": "A jaeger forwarder.",
                "description": "Forwards spans to jaeger.",
                "smartapi_record": {
                    "title": "jaeger bridge",
                    "description_text": "Reads from jaeger.",
                    "tags": ["jaeger", "tracing"],
                },
                "releases_detail": [
                    {"name": "jaeger support", "body_excerpt": "Adds jaeger."}
                ],
                "environments": {},
            },
            {"id": "jaeger", "environments": {}},
        ]
        kept, report = apply(rows, _policy(components=["jaeger"]))
        record = kept[0]["smartapi_record"]
        assert kept[0]["notes"] == "Traces go to …, then to …'s console."
        assert kept[0]["summary"] == "A … forwarder."
        assert kept[0]["description"] == "Forwards spans to …."
        assert record["title"] == "… bridge"
        assert record["description_text"] == "Reads from …."
        assert record["tags"] == ["…", "tracing"]
        assert kept[0]["releases_detail"][0]["name"] == "… support"
        assert kept[0]["releases_detail"][0]["body_excerpt"] == "Adds …."
        assert report.mentions == 9

    def test_every_free_text_field_on_a_row_is_scrubbed(self):
        """Repository topics, chart commit subjects, catalog prose and the
        rest: any of them saying "jaeger" would otherwise fail `verify`."""
        rows = [
            {
                "id": "keep",
                "smartapi_record": {
                    "servers": [{"url": "https://x/", "description": "jaeger"}],
                    "contact": {"name": "jaeger team"},
                },
                "smartapi_candidates": [{"smartapi_id": "a", "title": "jaeger"}],
                "releases": [{"tag": "v1", "name": "jaeger"}],
                "repository_meta": {"description": "jaeger", "topics": ["jaeger"]},
                "helm_charts": [
                    {"description": "jaeger", "last_changed": {"subject": "bump jaeger"}}
                ],
                "catalog": {"name": "jaeger", "description": "jaeger"},
                "third_party": {"software": "jaeger"},
                "environments": {
                    "ci": {"status_message": "jaeger ok", "openapi_title": "jaeger API"}
                },
            },
            {"id": "jaeger", "environments": {}},
        ]
        kept, report = apply(rows, _policy(components=["jaeger"]))
        assert "jaeger" not in json.dumps(kept)
        assert report.mentions == 13

    def test_unclaimed_chart_descriptions_are_scrubbed(self):
        charts = [{"name": "tracing", "description": "Deploys jaeger."}]
        found = scrub(
            charts, UNCLAIMED_CHART_FREE_TEXT, patterns_for(_policy(components=["jaeger"]))
        )
        assert (charts[0]["description"], found) == ("Deploys ….", 1)

    def test_a_word_that_merely_contains_a_withheld_id_is_left_alone(self):
        """The same boundary `verify` uses. Scrubbing `ars` out of `parsers`
        would rewrite prose that names nothing."""
        rows = [
            {"id": "keep", "notes": "Two parsers and a guide.", "environments": {}},
            {"id": "ars", "environments": {}},
        ]
        kept, report = apply(rows, _policy(components=["ars"]))
        assert kept[0]["notes"] == "Two parsers and a guide."
        assert report.mentions == 0


class TestWithholdingTheChartNames:
    """`helm_chart` and `chart_names` carry the same names as `helm_charts`,
    and `helm_status` says whether there is one at all."""

    def _row(self, tmp_path):
        probes = _Probes(tmp_path)
        probes.chart_index(["chart-zz13"])
        probes.chart("chart-zz13", chart="name: chart-zz13\nversion: 1.0.0\n")
        component = parse_component({
            "id": "svc", "name": "svc", "owner": "X",
            "identifiers": {"helm_chart": "chart-zz13"},
        })
        row = build_rows([component], probes.build(counts={}))[0]
        assert row["helm_status"] == "recorded" and row["helm_charts"]
        return row

    @pytest.mark.parametrize("field", ["helm_chart", "chart_names"])
    def test_withholding_the_names_withholds_that_there_is_one(self, tmp_path, field):
        kept, _ = apply([self._row(tmp_path)], _policy(fields=[field]))
        row = kept[0]
        assert row["helm_chart"] is None
        assert row["chart_names"] == [] and row["helm_charts"] == []
        # Left as `recorded`, the Helm column would still say translator-devops.
        assert row["helm_status"] is None
        assert "zz13" not in json.dumps(row)

    def test_withholding_the_detail_blocks_withholds_the_names(self, tmp_path):
        # Each block names its chart, and the copy of the component file on
        # the row already loses `helm_chart` here, so the table must too.
        kept, _ = apply([self._row(tmp_path)], _policy(fields=["helm_charts"]))
        row = kept[0]
        assert row["helm_charts"] == [] and row["chart_names"] == []
        assert row["helm_chart"] is None and row["helm_status"] is None
        assert "zz13" not in json.dumps(row)

    def test_withholding_the_status_alone_keeps_the_names(self, tmp_path):
        kept, _ = apply([self._row(tmp_path)], _policy(fields=["helm_status"]))
        row = kept[0]
        assert row["helm_status"] is None
        assert row["chart_names"] == ["chart-zz13"]

    def test_withholding_the_names_drops_the_finding_that_there_is_none(self, tmp_path):
        # ITRB hosts it and no chart claims it: `no-chart` says so in words,
        # quoting nothing, and would say what the emptied helm_status did.
        component = parse_component({"id": "svc", "name": "svc", "owner": "X"})
        row = build_rows([component], _Probes(tmp_path).build(counts={}))[0]
        assert row["helm_status"] == "none-in-devops"
        assert [f["key"] for f in row["findings"]] == ["no-chart"]
        kept, _ = apply([row], _policy(fields=["helm_chart"]))
        assert kept[0]["helm_status"] is None
        assert "findings" not in kept[0]

    def test_the_finding_stays_when_the_status_does(self, tmp_path):
        component = parse_component({"id": "svc", "name": "svc", "owner": "X"})
        row = build_rows([component], _Probes(tmp_path).build(counts={}))[0]
        kept, _ = apply([row], _policy(fields=["helm_images"]))
        assert [f["key"] for f in kept[0]["findings"]] == ["no-chart"]

    def test_a_row_without_a_field_also_withheld_does_not_gain_it(self):
        kept, _ = apply([{"id": "keep", "helm_chart": "c", "environments": {}}],
                        _policy(fields=["helm_chart"]))
        assert kept[0] == {"id": "keep", "helm_chart": None, "environments": {}}


class TestFindingsThatConclude:
    """A finding that says what a field concludes without quoting it goes
    when the field does: FINDINGS_CONCLUDING."""

    def test_every_concluding_finding_is_one_the_build_makes(self):
        from translator_diagram.cells import FINDINGS
        from translator_diagram.privacy import FINDINGS_CONCLUDING
        assert set(FINDINGS_CONCLUDING) <= set(FINDINGS)

    def test_every_field_a_finding_concludes_from_is_one_the_build_writes(self, tmp_path):
        # A renamed field would leave its entry naming nothing, and the
        # finding published under a policy that withholds the new name.
        from translator_diagram.privacy import FINDINGS_CONCLUDING
        # Two flags are written only when true: `unregistered` for a ci the
        # record does not list, `inferred` for a ci read off a server's words.
        synced = _Probes(tmp_path).registry([
            {"_id": "abc", "info": {"version": "1.0"},
             "servers": [{"url": "https://reg/", "x-maturity": "production"}]},
            {"_id": "def", "info": {"version": "1.0"},
             "servers": [{"url": "https://inf.ci/", "description": "Staging server"}]},
        ]).build(counts={})
        rows = build_rows([
            parse_component({"id": "reg", "name": "reg", "owner": "X",
                             "identifiers": {"smartapi": "abc"},
                             "environments": {"ci": {"url": "https://reg.ci/"}}}),
            parse_component({"id": "inf", "name": "inf", "owner": "X",
                             "identifiers": {"smartapi": "def"}}),
        ], synced)
        keys = set().union(*(set(row) for row in rows),
                           *(set(cell) for row in rows for cell in row["environments"].values()))
        named = {field for fields in FINDINGS_CONCLUDING.values() for field in fields}
        assert named <= keys, named - keys

    def test_withholding_an_environment_field_drops_the_finding_it_concludes(self):
        row = {"id": "keep", "environments": {"ci": {
            "deployed": True, "unregistered": True,
            "findings": [{"key": "unregistered", "text": "deployed, but absent"},
                         {"key": "unreleased", "text": "1.0 matches no release of a/b"}],
        }}}
        kept, _ = apply([row], _policy(environment_fields=["unregistered"]))
        ci = kept[0]["environments"]["ci"]
        assert not ci["unregistered"]
        assert [f["key"] for f in ci["findings"]] == ["unreleased"]


class TestThePolicyMustStillMatchTheData:
    """The failure this module exists to avoid is withholding nothing.

    A renamed component, or a renamed payload key, would leave the policy
    pointing at something that no longer exists — and the next publish would
    quietly include what it was meant to hold back.
    """

    def test_an_unknown_component_id_is_an_error(self):
        with pytest.raises(click.ClickException, match="do not exist"):
            apply(_rows(), _policy(components=["renamed-away"]))

    def test_an_unknown_field_is_an_error(self):
        with pytest.raises(click.ClickException, match="no row has"):
            apply(_rows(), _policy(fields=["helm_imagez"]))

    def test_an_unknown_environment_field_is_an_error(self):
        with pytest.raises(click.ClickException, match="no cell has"):
            apply(_rows(), _policy(environment_fields=["uptimes"]))


class TestLoading:
    def test_a_policy_round_trips(self, tmp_path):
        path = tmp_path / "privacy.yaml"
        path.write_text(
            "components:\n"
            "  - id: jaeger\n"
            "    reason: The tracing console.\n"
            "fields:\n"
            "  - name: helm_images\n"
            "environment_fields: []\n"
        )
        policy = load_policy(path)
        assert policy.component_ids == ("jaeger",)
        assert policy.components[0].reason == "The tracing console."
        assert policy.field_names == ("helm_images",)

    def test_a_missing_file_is_an_error_not_an_empty_policy(self, tmp_path):
        """The whole point of defaulting to redaction: "no policy found" must
        stop a publishing build, never produce a full-fidelity one."""
        with pytest.raises(click.ClickException, match="not found"):
            load_policy(tmp_path / "absent.yaml")

    def test_a_mistyped_section_is_an_error(self, tmp_path):
        """The one way a policy can withhold nothing with every other check
        passing: `component:` parses, yields no entries, and there is then
        nothing left for `apply` or `verify` to object to."""
        path = tmp_path / "privacy.yaml"
        path.write_text("component:\n  - id: jaeger\n    reason: singular\n")
        with pytest.raises(click.ClickException, match="unknown section"):
            load_policy(path)

    def test_an_entry_without_a_name_is_an_error(self, tmp_path):
        path = tmp_path / "privacy.yaml"
        path.write_text("fields:\n  - reason: forgot the name\n")
        with pytest.raises(click.ClickException, match="needs a `name`"):
            load_policy(path)

    def test_the_repositorys_own_policy_is_valid(self):
        """config/privacy.yaml parses, and says why for everything it holds."""
        policy = load_policy()
        assert policy.component_ids
        assert all(item.reason for item in policy.components)
        assert all(item.reason for item in policy.fields)


class TestInThePayload:
    """The reason the filter is applied where it is."""

    @pytest.fixture
    def components(self):
        return [
            ComponentFile(
                id=cid,
                name=cid,
                owner="DOGSLED",
                refactor_status="New in Refactor",
            )
            for cid in ("alpha", "hidden", "omega")
        ]

    @pytest.fixture
    def synced(self, tmp_path):
        return _Probes(tmp_path).build(finished_at="2026-09-01T00:00:00+00:00", counts={})

    def test_the_tiles_cannot_disagree_with_the_table(self, components, synced):
        """source_tally and unregistered_count are computed from the rows the
        policy left behind, not from the rows before it ran."""
        payload = build_payload(components, synced, _policy(components=["hidden"]))
        assert [row["id"] for row in payload["rows"]] == ["alpha", "omega"]
        cells = [
            cell
            for row in payload["rows"]
            for cell in row["environments"].values()
            if cell.get("deployed")
        ]
        assert sum(payload["source_tally"].values()) == len(cells)

    def test_a_published_build_is_the_full_build_minus_rows(
        self, components, synced
    ):
        """Depths and order come from the whole platform, so a withheld
        component cannot move the components that remain."""
        full = build_payload(components, synced)
        held = build_payload(components, synced, _policy(components=["hidden"]))
        kept = {row["id"]: row for row in full["rows"] if row["id"] != "hidden"}
        assert [row["id"] for row in held["rows"]] == list(kept)
        for row in held["rows"]:
            assert row["depth"] == kept[row["id"]]["depth"]
            assert row["step"] == kept[row["id"]]["step"]

    def test_the_payload_says_something_was_withheld(self, components, synced):
        payload = build_payload(
            components, synced, _policy(components=["hidden"], fields=["notes"])
        )
        assert payload["redacted"] == {
            "components": 1,
            "fields": ["notes"],
            "environment_fields": [],
            "mentions": 0,
        }

    def test_a_full_build_carries_no_redaction_block(self, components, synced):
        assert "redacted" not in build_payload(components, synced)
        assert "redacted" not in build_payload(components, synced, Policy())

    def test_no_edge_touches_a_withheld_component(self, synced):
        """The reason `build_edges` runs after the policy rather than before.

        Nine component files record `calls: [jaeger]`. An edge list built from
        every component and filtered afterwards would need a second filter that
        knows the policy; built from the kept rows, it cannot name a withheld
        component at all.
        """
        components = [
            ComponentFile(
                id="alpha",
                name="alpha",
                owner="DOGSLED",
                refactor_status="New in Refactor",
                connections={"calls": ["hidden", "~hidden"], "gets_results_from": ["omega"]},
            ),
            ComponentFile(id="hidden", name="hidden", owner="DOGSLED"),
            ComponentFile(id="omega", name="omega", owner="DOGSLED"),
        ]
        payload = build_payload(components, synced, _policy(components=["hidden"]))
        assert payload["edges"] == [
            {"from": "omega", "to": "alpha", "kind": "results", "planned": False}
        ]
        verify(payload, _policy(components=["hidden"]))

    def test_the_stage_roster_never_names_a_withheld_component(
        self, components, synced
    ):
        """Bands are built from the rows, so the roster is the table."""
        payload = build_payload(components, synced, _policy(components=["hidden"]))
        rostered = [cid for stage in payload["stages"] for cid in stage["components"]]
        assert rostered == ["alpha", "omega"]

    def test_the_schema_prose_is_scrubbed(self, synced):
        """The schema names Jaeger as an example of third-party software, and
        it ships whole, so a published build withholding jaeger scrubs it."""
        components = [
            ComponentFile(id=cid, name=cid, owner="DOGSLED", refactor_status="New in Refactor")
            for cid in ("alpha", "jaeger")
        ]
        policy = _policy(components=["jaeger"])
        payload = build_payload(components, synced, policy)
        verify(payload, policy)
        assert "such as … or" in json.dumps(payload["component_schema"], ensure_ascii=False)

    def test_the_withheld_row_is_gone_from_the_json_entirely(
        self, components, synced
    ):
        """Not hidden by CSS, not filtered in the browser: absent from the
        payload, which is what the page inlines and what Pages serves."""
        payload = build_payload(components, synced, _policy(components=["hidden"]))
        assert "hidden" not in json.dumps(payload)


class TestVerify:
    """The check that does not depend on knowing the payload's shape."""

    def test_a_clean_payload_passes(self):
        kept, _ = apply(_rows(), _policy(components=["drop"], fields=["helm_images"]))
        verify({"rows": kept}, _policy(components=["drop"], fields=["helm_images"]))

    def test_a_withheld_id_surviving_anywhere_is_caught(self):
        """The case `apply` cannot see: a field added later that mentions a
        withheld component by id, in a row that was itself kept."""
        payload = {"rows": [{"id": "keep", "referenced_by": ["drop"]}]}
        with pytest.raises(click.ClickException, match="still appear"):
            verify(payload, _policy(components=["drop"]))

    def test_a_short_id_inside_a_longer_word_is_not_a_leak(self):
        """The false alarm that would make the check unrunnable: withholding
        `ars` must not fail a build over the `ars` in `parsers`, and the only
        way to clear a false alarm is to stop checking."""
        payload = {"rows": [{"id": "keep", "notes": "Two parsers and a guide."}]}
        verify(payload, _policy(components=["ars"]))
        verify(payload, _policy(components=["ui"]))

    def test_a_short_id_as_a_word_still_is(self):
        """Every shape a stray reference actually takes: a hostname, a path
        segment, a list entry, a sentence."""
        for value in ("https://ars.transltr.io/", "/ars/status", "the ars is down"):
            with pytest.raises(click.ClickException, match="still appear"):
                verify({"rows": [{"id": "keep", "notes": value}]},
                       _policy(components=["ars"]))

    def test_a_hyphenated_id_is_found_whole(self):
        payload = {"rows": [{"id": "keep", "referenced_by": ["test-harness"]}]}
        with pytest.raises(click.ClickException, match="still appear"):
            verify(payload, _policy(components=["test-harness"]))

    def test_a_field_that_survived_emptying_is_caught(self):
        payload = {"rows": [{"id": "keep", "helm_version": "0.1.0"}]}
        with pytest.raises(click.ClickException, match="still set on row"):
            verify(payload, _policy(fields=["helm_version"]))

    def test_a_field_also_withheld_that_survived_is_caught(self):
        # The policy names helm_chart; helm_status goes with it, and a
        # `recorded` left behind would still put the chart on the page.
        payload = {"rows": [{"id": "keep", "helm_chart": None, "helm_status": "recorded"}]}
        with pytest.raises(click.ClickException, match="`helm_status` is still set"):
            verify(payload, _policy(fields=["helm_chart"]))

    def test_a_finding_saying_what_a_withheld_field_concludes_is_caught(self):
        payload = {"rows": [{"id": "keep", "helm_status": None,
                             "findings": [{"key": "no-chart", "text": "no chart"}]}]}
        with pytest.raises(click.ClickException, match=r"`no-chart`.*\(helm_status\)"):
            verify(payload, _policy(fields=["helm_chart"]))

    def test_an_environment_field_that_survived_is_caught(self):
        payload = {
            "rows": [{"id": "keep", "environments": {"ci": {"uptime": "pass"}}}]
        }
        with pytest.raises(click.ClickException, match="still set on"):
            verify(payload, _policy(environment_fields=["uptime"]))

    def test_a_row_field_saying_the_same_thing_is_caught(self):
        payload = {"rows": [{"id": "keep", "otel_presence": [{"service": "svc"}]}]}
        with pytest.raises(click.ClickException, match="otel_presence"):
            verify(payload, _policy(fields=["otel_services"]))

    def test_the_joined_data_release_is_caught_with_either_axis(self):
        payload = {
            "rows": [{"id": "keep", "environments": {"ci": {"data_release": "biolink v4.2.0"}}}]
        }
        for axis in ("biolink", "babel"):
            with pytest.raises(click.ClickException, match="data_release"):
                verify(payload, _policy(environment_fields=[axis]))

    def test_a_cell_key_spelled_after_a_withheld_one_is_caught(self):
        payload = {
            "rows": [{"id": "keep", "environments": {"ci": {"biolink_declared": "4.2.0"}}}]
        }
        with pytest.raises(click.ClickException, match="biolink_declared"):
            verify(payload, _policy(environment_fields=["biolink"]))

    def test_a_field_surviving_in_the_component_file_is_caught(self):
        payload = {
            "rows": [
                {
                    "id": "keep",
                    "infores": None,
                    "recorded": {"identifiers": {"infores": "infores:keep"}},
                }
            ]
        }
        with pytest.raises(click.ClickException, match="identifiers.infores"):
            verify(payload, _policy(fields=["infores"]))

    def test_an_environment_field_surviving_in_the_file_is_caught(self):
        payload = {
            "rows": [
                {
                    "id": "keep",
                    "recorded": {"environments": {"ci": {"url": "https://ci/"}}},
                    "environments": {"ci": {"url": None}},
                }
            ]
        }
        with pytest.raises(click.ClickException, match="environments.ci.url"):
            verify(payload, _policy(environment_fields=["url"]))

    def test_the_real_public_build_verifies(self):
        """What `build-dashboard` does before it writes, on real data."""
        from translator_diagram.components import load_components
        from translator_diagram.synced_data import SyncedData

        sync_dir = pathlib.Path("data/sync")
        if not manifest_path(sync_dir).exists():
            pytest.skip("no local sync; run sync-components")
        policy = load_policy()
        payload = build_payload(
            load_components(pathlib.Path("catalog/components")), SyncedData(sync_dir), policy
        )
        verify(payload, policy)


def test_build_rows_is_unchanged_by_the_policy_argument(tmp_path):
    """build_rows itself never redacts — the filter sits above it, so every
    existing test of row-building keeps testing the whole platform."""
    components = [
        ComponentFile(
            id="one",
            name="one",
            owner="DOGSLED",
            refactor_status="New in Refactor",
        )
    ]
    rows = build_rows(components, _Probes(tmp_path).build(counts={}))
    assert [row["id"] for row in rows] == ["one"]
