"""Assembling one component's row: drift, dates, releases and findings.

Drift, the "last updated" date and the release a cell is running are all
comparisons a single cell cannot make, which is why they are decided here.
"""

import json

from tests.dashboard_helpers import _comp, _Probes
from translator_diagram.payload_details import releases_detail
from translator_diagram.rows import (
    _instant,
    _last_updated,
    _mark_drift,
    _release_chips,
    build_rows,
    otel_presence,
)


class TestDrift:
    def test_the_minority_environment_is_flagged(self):
        cells = {
            "ci": {"deployed": True, "version": "2.0.0"},
            "test": {"deployed": True, "version": "2.0.0"},
            "prod": {"deployed": True, "version": "1.0.0"},
        }
        _mark_drift(cells, "version")
        assert "version" in cells["prod"]["drift"]
        assert "drift" not in cells["ci"]

    def test_agreement_flags_nothing(self):
        cells = {e: {"deployed": True, "version": "1.0"} for e in ("ci", "test")}
        _mark_drift(cells, "version")
        assert all("drift" not in c for c in cells.values())

    def test_a_single_environment_is_never_the_odd_one_out(self):
        cells = {"prod": {"deployed": True, "version": "1.0"}}
        _mark_drift(cells, "version")
        assert "drift" not in cells["prod"]

    def test_an_even_split_marks_every_environment(self):
        # Two against two has no majority worth the name: leaving both
        # unmarked would hide a genuine disagreement, and marking one side
        # would pick it by column order — the pair further right was always
        # the deviant, whichever pair was newer.
        cells = {
            "dev": {"deployed": True, "version": "a"},
            "ci": {"deployed": True, "version": "a"},
            "test": {"deployed": True, "version": "b"},
            "prod": {"deployed": True, "version": "b"},
        }
        _mark_drift(cells, "version")
        marked = [e for e, c in cells.items() if c.get("drift")]
        assert marked == ["dev", "ci", "test", "prod"]

    def test_two_environments_that_disagree_are_both_marked(self):
        # One against one: neither is in the minority, so calling either of
        # them the odd one out is a coin toss dressed up as a finding.
        cells = {
            "test": {"deployed": True, "version": "a"},
            "prod": {"deployed": True, "version": "b"},
        }
        _mark_drift(cells, "version")
        assert [e for e, c in cells.items() if c.get("drift")] == ["test", "prod"]

    def test_a_plurality_is_still_a_majority(self):
        # Three ways, one of them twice: the two that agree are the baseline
        # and the other two are each marked against it.
        cells = {
            "dev": {"deployed": True, "version": "a"},
            "ci": {"deployed": True, "version": "a"},
            "test": {"deployed": True, "version": "b"},
            "prod": {"deployed": True, "version": "c"},
        }
        _mark_drift(cells, "version")
        assert [e for e, c in cells.items() if c.get("drift")] == ["test", "prod"]

    def test_missing_values_are_not_drift(self):
        # An environment that reports nothing is not disagreeing.
        cells = {
            "ci": {"deployed": True, "version": "1.0"},
            "test": {"deployed": True, "version": None},
        }
        _mark_drift(cells, "version")
        assert all("drift" not in c for c in cells.values())

    def test_end_to_end_prod_is_flagged(self, component, synced):
        row = build_rows([component], synced)[0]
        assert row["environments"]["prod"]["drift"] == ["version"]


class TestDerivedDeployments:
    """Environments found by convention rather than registered anywhere."""

    def test_a_derived_environment_is_used_and_marked(self, tmp_path):
        synced = (
            _Probes(tmp_path)
            .confirmed("ci", "https://svc.ci.transltr.io/", location="ITRB")
            .body("openapi", "ci", {"info": {"version": "0.8.2"}})
            .build()
        )
        cell = build_rows([_comp("svc")], synced)[0]["environments"]["ci"]
        assert cell["deployed"] and cell["version"] == "0.8.2"

    def test_a_registered_environment_wins_over_a_derived_one(self, tmp_path):
        # Precedence is recorded, then registered, then derived. A derived URL
        # is a discovery; anything stated explicitly outranks it.
        synced = _Probes(tmp_path).registry([{
            "_id": "abc", "info": {},
            "servers": [{"url": "https://registered.ci/", "x-maturity": "staging"}],
        }]).confirmed("ci", "https://derived.ci/", location="ITRB").build()
        component = _comp("svc", identifiers={"smartapi": "abc"})
        cell = build_rows([component], synced)[0]["environments"]["ci"]
        assert cell["url"] == "https://registered.ci/"

    def test_no_derived_file_is_not_an_error(self, tmp_path):
        assert _Probes(tmp_path).build().derived == {}

    def test_the_derived_urls_are_loaded(self, tmp_path):
        synced = (
            _Probes(tmp_path)
            .confirmed("ci", "https://svc.ci.transltr.io/")
            .confirmed("test", "https://svc.test.transltr.io/")
            .build()
        )
        assert set(synced.derived["svc"]) == {"ci", "test"}


def _release(tag, **kwargs):
    return {
        "tag_name": tag,
        "name": kwargs.pop("name", tag),
        "html_url": kwargs.pop("html_url", f"https://github.com/a/b/releases/tag/{tag}"),
        "published_at": kwargs.pop("published_at", "2026-08-01T00:00:00Z"),
        **kwargs,
    }


def _chips(entries, running):
    return _release_chips(releases_detail(entries, running))


class TestReleaseChips:
    def test_the_newest_few(self):
        entries = [_release(f"v{n}.0.0") for n in (9, 8, 7, 6, 5)]
        assert [c["tag"] for c in _chips(entries, set())] == [
            "v9.0.0", "v8.0.0", "v7.0.0"]

    def test_a_deployed_older_release_is_kept(self):
        # answer-appraiser's prod trails its ci by two minor versions; the
        # notes for what prod is running are the ones worth a link.
        entries = [_release(f"v0.{n}.0") for n in (8, 7, 6, 5, 4)]
        chips = _chips(entries, {"0.4.0"})
        assert [c["tag"] for c in chips] == ["v0.8.0", "v0.7.0", "v0.6.0", "v0.4.0"]
        assert [c["deployed"] for c in chips] == [False, False, False, True]

    def test_a_deployed_newest_release_is_marked_not_duplicated(self):
        chips = _chips([_release("v2.0.0"), _release("v1.0.0")], {"2.0.0"})
        assert [(c["tag"], c["deployed"]) for c in chips] == [
            ("v2.0.0", True), ("v1.0.0", False)]

    def test_published_order_beats_the_order_github_returned(self):
        # Real: NameResolution's v1.5.2 was created after v1.6.2, so GitHub
        # lists it first while its date says otherwise.
        entries = [
            _release("v1.7.0", published_at="2026-07-23T00:00:00Z"),
            _release("v1.5.2", published_at="2026-04-08T00:00:00Z"),
            _release("v1.6.2", published_at="2026-02-20T00:00:00Z"),
        ]
        assert [c["published"] for c in _chips(entries, set())] == [
            "2026-07-23", "2026-04-08", "2026-02-20"]

    def test_drafts_are_dropped(self):
        # Invisible without a token, visible with one: a link that works only
        # for whoever ran the sync is worse than no link.
        chips = _chips(
            [_release("v2.0.0", draft=True), _release("v1.0.0")], set()
        )
        assert [c["tag"] for c in chips] == ["v1.0.0"]

    def test_drafts_do_not_use_up_the_three_places(self):
        # The two newest entries are drafts, so the three chips worth showing
        # are the three published releases below them.
        entries = [
            _release("v9.0.0", draft=True, published_at="2026-08-09T00:00:00Z"),
            _release("v8.0.0", draft=True, published_at="2026-08-08T00:00:00Z"),
            _release("v7.0.0", published_at="2026-08-07T00:00:00Z"),
            _release("v6.0.0", published_at="2026-08-06T00:00:00Z"),
            _release("v5.0.0", published_at="2026-08-05T00:00:00Z"),
            _release("v4.0.0", published_at="2026-08-04T00:00:00Z"),
        ]
        assert [c["tag"] for c in _chips(entries, set())] == [
            "v7.0.0", "v6.0.0", "v5.0.0"]

    def test_a_tagless_entry_does_not_either(self):
        entries = [
            {"html_url": "https://x/", "published_at": "2026-08-09T00:00:00Z"},
            _release("v7.0.0", published_at="2026-08-07T00:00:00Z"),
            _release("v6.0.0", published_at="2026-08-06T00:00:00Z"),
            _release("v5.0.0", published_at="2026-08-05T00:00:00Z"),
        ]
        assert [c["tag"] for c in _chips(entries, set())] == [
            "v7.0.0", "v6.0.0", "v5.0.0"]

    def test_the_fields_the_page_renders(self):
        chip = _chips([_release("v1.0.0", prerelease=True)], set())[0]
        assert chip["url"] == "https://github.com/a/b/releases/tag/v1.0.0"
        assert chip["published"] == "2026-08-01"
        assert chip["prerelease"] is True

    def test_an_entry_without_a_tag_is_skipped(self):
        assert _chips([{"html_url": "https://x/"}], set()) == []

    def test_no_releases_at_all(self):
        assert _chips([], {"1.0.0"}) == []


class TestReleasesOnRows:
    def _with_releases(self, synced, entries):
        _Probes(synced.root).releases("a/b", entries)
        return synced

    def test_the_row_carries_the_repository_releases(self, synced, component):
        self._with_releases(synced, [_release("v2.0.0"), _release("v1.0.0")])
        component.repositories = [
            {"url": "https://github.com/a/b", "role": "source"}
        ]
        row = build_rows([component], synced)[0]
        # The fixture runs 2.0.0 in ci and test, 1.0.0 in prod: both releases
        # are deployed somewhere, which is the whole point of the column.
        assert [(c["tag"], c["deployed"]) for c in row["releases"]] == [
            ("v2.0.0", True), ("v1.0.0", True)]

    def test_a_component_with_no_repository(self, synced, component):
        assert build_rows([component], synced)[0]["releases"] == []

    def test_a_rate_limited_body_is_not_a_release_list(self, synced, component):
        # GitHub answers a throttled request with an object, not an array.
        self._with_releases(synced, {"message": "API rate limit exceeded"})
        component.repositories = [
            {"url": "https://github.com/a/b", "role": "source"}
        ]
        assert build_rows([component], synced)[0]["releases"] == []


class TestLastUpdated:
    def _record(self, last_updated):
        return {"_meta": {"last_updated": last_updated}}

    def test_a_release_alone(self):
        got = _last_updated([_release("v1.0.0", published_at="2026-08-01T00:00:00Z")], {})
        assert got["date"] == "2026-08-01"
        assert got["source"] == "release"
        assert got["tag"] == "v1.0.0"

    def test_a_registration_alone(self):
        got = _last_updated([], self._record("2026-07-28T07:00:57.687292+00:00"))
        assert (got["date"], got["source"], got["tag"]) == ("2026-07-28", "registry", None)

    def test_neither_is_none_not_an_error(self):
        # True for 13 of 26 components: no releases, and in no registry.
        assert _last_updated([], {}) is None
        assert _last_updated([], {"_meta": {}}) is None

    def test_the_newer_signal_wins_either_way(self):
        older = "2026-01-01T00:00:00Z"
        newer = "2026-08-01T00:00:00Z"
        assert _last_updated(
            [_release("v1", published_at=newer)], self._record(older)
        )["source"] == "release"
        assert _last_updated(
            [_release("v1", published_at=older)], self._record(newer)
        )["source"] == "registry"

    def test_the_newest_of_several_releases(self):
        entries = [
            _release("v1.0.0", published_at="2026-01-01T00:00:00Z"),
            _release("v2.0.0", published_at="2026-08-01T00:00:00Z"),
        ]
        assert _last_updated(entries, {})["tag"] == "v2.0.0"

    def test_a_draft_dates_nothing(self):
        entries = [_release("v9", published_at="2026-08-01T00:00:00Z", draft=True)]
        assert _last_updated(entries, {}) is None

    def test_the_two_formats_compare_as_instants_not_strings(self):
        # The load-bearing one. GitHub writes Z, SmartAPI writes +00:00, and
        # "Z" > "+", so comparing the strings hands every near-tie to GitHub.
        # Delete _instant and this is the test that notices.
        got = _last_updated(
            [_release("v1", published_at="2026-08-01T09:00:00Z")],
            self._record("2026-08-01T09:00:00.500000+00:00"),
        )
        assert got["source"] == "registry"

    def test_a_tie_goes_to_the_release(self):
        moment = "2026-08-01T09:00:00+00:00"
        assert _last_updated(
            [_release("v1", published_at=moment)], self._record(moment)
        )["source"] == "release"

    def test_unparseable_dates_are_skipped_not_raised(self):
        assert _last_updated([_release("v1", published_at="whenever")], {}) is None
        assert _last_updated([], self._record(None)) is None
        assert _last_updated([], self._record(12345)) is None

    def test_a_naive_timestamp_does_not_raise(self):
        got = _last_updated(
            [_release("v1", published_at="2026-08-01T09:00:00Z")],
            self._record("2026-08-02T09:00:00"),
        )
        assert got["source"] == "registry"


class TestInstant:
    def test_both_upstream_formats(self):
        assert _instant("2026-08-01T00:00:00Z") == _instant("2026-08-01T00:00:00+00:00")

    def test_junk_is_none(self):
        assert _instant("") is None
        assert _instant(None) is None
        assert _instant("2026-13-45") is None


class TestRunningRelease:
    def _synced_with(self, synced, entries):
        _Probes(synced.root).releases("a/b", entries)
        return synced

    def test_each_environment_is_dated_by_what_it_runs(self, synced, component):
        # The fixture runs 2.0.0 in ci and test, 1.0.0 in prod — the real
        # shape: prod trailing on an older release.
        self._synced_with(synced, [
            _release("v2.0.0", published_at="2026-08-01T00:00:00Z"),
            _release("v1.0.0", published_at="2024-10-04T00:00:00Z"),
        ])
        component.repositories = [{"url": "https://github.com/a/b", "role": "source"}]
        envs = build_rows([component], synced)[0]["environments"]
        assert envs["ci"]["released"] == "2026-08-01"
        assert envs["prod"]["released"] == "2024-10-04"
        assert envs["prod"]["release_tag"] == "v1.0.0"
        assert envs["prod"]["release_url"].endswith("/v1.0.0")

    def test_a_version_matching_nothing_leaves_the_key_absent(self, synced, component):
        # Absent, not null: a null would sort as though it were a date.
        self._synced_with(synced, [_release("v9.9.9")])
        component.repositories = [{"url": "https://github.com/a/b", "role": "source"}]
        assert "released" not in build_rows([component], synced)[0]["environments"]["ci"]

    def test_no_repository_dates_no_cell(self, synced, component):
        cells = build_rows([component], synced)[0]["environments"]
        assert all("released" not in cell for cell in cells.values())


class TestOtelPresence:
    def test_a_name_no_collector_has_seen_is_the_finding(self):
        # Recorded names with an empty seen_in are why this exists: a service
        # that has stopped tracing, or a name written down wrong. Dropping them
        # would leave the page showing only the names needing no attention.
        found = otel_presence(
            ["gandalf", "ghost"],
            {"ci": ["gandalf"], "test": ["gandalf"], "prod": []},
        )
        assert found == [
            {"service": "gandalf", "seen_in": ["ci", "test"]},
            {"service": "ghost", "seen_in": []},
        ]

    def test_the_match_is_case_sensitive(self):
        # shepherd-arax records `arax`; prod reports `ARAX`, which is the
        # separate `arax` component. Folding case makes the page say the ARAX
        # worker is tracing when it is its neighbour that is.
        assert otel_presence(["arax"], {"prod": ["ARAX"]}) == [
            {"service": "arax", "seen_in": []}]
        assert otel_presence(["ARAX"], {"prod": ["ARAX"]}) == [
            {"service": "ARAX", "seen_in": ["prod"]}]

    def test_it_reaches_the_row_in_ladder_order(self, tmp_path):
        probes = _Probes(tmp_path)
        for env, names in (("ci", ["a"]), ("test", []), ("prod", ["a"])):
            probes.otel(env, names)
        component = _comp("svc", identifiers={"otel_services": ["a"]})
        row = build_rows([component], probes.build())[0]
        assert row["otel_presence"] == [{"service": "a", "seen_in": ["ci", "prod"]}]


class TestDerivedRejected:
    """Hosts the convention predicted and the probe did not confirm."""

    def test_the_rejections_reach_the_row(self, tmp_path):
        # "We looked here and this is not it", which is a different claim from
        # "this deployment is down" — there is no evidence one exists.
        synced = _Probes(tmp_path).rejected("prod", "https://svc.transltr.io/").build()
        row = build_rows([_comp("svc")], synced)[0]
        assert row["derived_rejected"] == [
            {"env": "prod", "url": "https://svc.transltr.io/"}]

    def test_they_come_out_in_ladder_order(self, tmp_path):
        # dev, ci, test, prod — the order every other row of environments on
        # the page reads in, whatever order the JSON happened to be written.
        synced = (
            _Probes(tmp_path)
            .rejected("prod", "https://svc.transltr.io/")
            .rejected("test", "https://svc.test.transltr.io/")
            .build()
        )
        row = build_rows([_comp("svc")], synced)[0]
        assert [entry["env"] for entry in row["derived_rejected"]] == ["test", "prod"]

    def test_no_derived_file_is_not_an_error(self, tmp_path):
        synced = _Probes(tmp_path).build()
        assert synced.rejected == {}
        assert build_rows([_comp("svc")], synced)[0]["derived_rejected"] == []


class TestRecorded:
    def test_the_row_carries_a_copy_of_the_file(self, tmp_path):
        """A copy, because privacy.apply edits rows in place and must not
        reach back into the ComponentFile the next build reads."""
        raw = {"id": "svc", "notes": "as written", "connections": {"calls": ["other"]}}
        component = _comp("svc", raw=raw)
        row = build_rows([component], _Probes(tmp_path).build())[0]
        assert row["recorded"] == raw
        row["recorded"]["connections"]["calls"].clear()
        assert raw["connections"]["calls"] == ["other"]

    def test_a_component_built_in_code_has_none(self, tmp_path):
        assert build_rows([_comp("svc")], _Probes(tmp_path).build())[0]["recorded"] is None


class TestTheMetadataBlock:
    def test_the_file_speaks_for_itself(self, synced):
        component = _comp(
            "svc",
            component_type="ARA",
            third_party={"software": "Jaeger", "url": "https://www.jaegertracing.io/"},
            summary="An ARA.",
            description="Answers `questions`.",
            hosted_at="ITRB",
            part_of="Shepherd",
            itrb={"app": "shepherd-ci-pipeline", "group": "shepherd"},
            identifiers={
                "infores": "infores:svc",
                "helm_chart": ["one", "two"],
                "translator_all_wiki": "Some-Page",
                "otel_services": ["svc"],
            },
            repositories=[{"url": "https://github.com/a/b", "role": "source",
                           "visibility": "public"}],
            documentation=[{"url": "https://wiki/one", "kind": "wiki"},
                           {"url": "https://docs/two", "kind": "technical-documentation"}],
            endpoints={"openapi": "openapi.json", "status": None},
            diagram={"ubiquitous": True},
            connections={"calls": ["other", "~later"]},
        )
        row = build_rows([component], synced)[0]
        assert row["component_type"] == "ARA"
        assert row["third_party"] == {
            "software": "Jaeger", "url": "https://www.jaegertracing.io/"}
        assert row["summary"] == "An ARA."
        assert row["description"] == "Answers `questions`."
        assert (row["hosted_at"], row["part_of"]) == ("ITRB", "Shepherd")
        assert row["itrb"] == {"app": "shepherd-ci-pipeline", "group": "shepherd"}
        assert row["chart_names"] == ["one", "two"]
        assert row["helm_chart"] == "one"
        assert row["translator_all_wiki"] == "Some-Page"
        assert row["repositories"] == [
            {"url": "https://github.com/a/b", "role": "source", "visibility": "public"}]
        # The full list is new; `documentation` stays the first URL, because a
        # payload key that changes type is the rename this contract forbids.
        assert row["docs"] == [
            {"url": "https://wiki/one", "kind": "wiki"},
            {"url": "https://docs/two", "kind": "technical-documentation"},
        ]
        assert row["documentation"] == "https://wiki/one"
        assert row["endpoints"] == {"openapi": "openapi.json", "status": None}
        assert row["diagram"] == {"ubiquitous": True, "hide": False}
        assert row["connections"]["calls"] == ["other"]
        assert row["connections"]["planned_calls"] == ["later"]

    def test_the_component_type_has_no_registry_fallback(self, tmp_path):
        # `type` answers the same question with the registry standing in;
        # `component_type` is the file's own claim, so a reader can tell "nobody
        # wrote this down" from "the registry says KP".
        synced = _Probes(tmp_path).registry([{
            "_id": "abc",
            "info": {"x-translator": {"component": "KP"}},
            "servers": [{"url": "https://svc.ci/", "x-maturity": "staging"}],
        }]).build()
        component = _comp("svc", identifiers={"smartapi": "abc"})
        row = build_rows([component], synced)[0]
        assert row["type"] == "KP"
        assert row["component_type"] is None

    def test_the_helm_block_and_the_releases_reach_the_row(self, synced, component):
        _Probes(synced.root).chart(
            "my-chart",
            chart="name: my-chart\nversion: 0.5.2\nappVersion: 1.16.0\n",
            values="resources:\n  requests:\n    cpu: 800m\n",
        ).releases("a/b", [_release("v2.0.0", body="Notes <b>here</b>")])
        component.identifiers = {"smartapi": "abc", "helm_chart": "my-chart"}
        component.repositories = [{"url": "https://github.com/a/b", "role": "source"}]
        row = build_rows([component], synced)[0]
        assert [c["chart"] for c in row["helm_charts"]] == ["my-chart"]
        assert row["helm_charts"][0]["app_version"] == "1.16.0"
        assert [s["name"] for s in row["helm_charts"][0]["services"]] == ["my-chart"]
        assert [r["tag"] for r in row["releases_detail"]] == ["v2.0.0"]
        assert row["releases_detail"][0]["body_excerpt"] == "Notes here"

    def test_each_helm_block_links_its_own_chart(self, synced, component):
        # nodenorm-redis records three charts and three links; every block
        # used to get the first one.
        base = "https://github.com/helxplatform/translator-devops/tree/develop/helm"
        for chart in ("web", "loader"):
            _Probes(synced.root).chart(chart, chart=f"name: {chart}\n")
        component.identifiers = {"helm_chart": ["web", "loader"]}
        component.repositories = [
            {"url": f"{base}/web", "role": "helm-chart"},
            {"url": f"{base}/loader/", "role": "helm-chart"},
        ]
        blocks = build_rows([component], synced)[0]["helm_charts"]
        assert {b["chart"]: b["source_url"] for b in blocks} == {
            "web": f"{base}/web", "loader": f"{base}/loader/"}

    def test_one_chart_keeps_its_one_link_whatever_it_ends_in(self, synced, component):
        _Probes(synced.root).chart("shepherd", chart="name: shepherd\n")
        component.identifiers = {"helm_chart": "shepherd"}
        component.repositories = [
            {"url": "https://github.com/a/deploy/tree/main/charts", "role": "helm-chart"}]
        [block] = build_rows([component], synced)[0]["helm_charts"]
        assert block["source_url"] == "https://github.com/a/deploy/tree/main/charts"

    def test_the_smartapi_record_is_shaped_for_the_panel(self, synced, component):
        record = build_rows([component], synced)[0]["smartapi_record"]
        assert record["id"] == "abc"
        assert record["registry_url"] == "https://smart-api.info/ui/abc"
        assert record["trapi"]["version"] == "1.4.0"

    def test_no_registration_is_none_not_an_empty_block(self, synced):
        # Different from a record whose fields are blank, and the Component view says
        # so: "not registered" is a finding the page already counts.
        assert build_rows([_comp("svc")], synced)[0]["smartapi_record"] is None


class TestHelmStatus:
    """Four answers, never a blank."""

    def _row(self, synced, **kwargs):
        return build_rows([_comp("svc", **kwargs)], synced)[0]

    def test_a_recorded_chart(self, synced):
        row = self._row(synced, identifiers={"helm_chart": "my-chart"})
        assert row["helm_status"] == "recorded"

    def test_itrb_with_no_chart_in_devops(self, synced):
        # 13 ITRB-hosted components have no chart in translator-devops. That is
        # a gap in what we know, and saying so is the point.
        assert self._row(synced, hosted_at="ITRB")["helm_status"] == "none-in-devops"
        assert self._row(synced)["helm_status"] == "none-in-devops"

    def test_hosted_somewhere_else_entirely(self, synced):
        # dogpark-ranger runs at Scripps. Not a gap in our data — it is where
        # the component runs, and translator-devops would never have a chart.
        row = self._row(synced, hosted_at="Scripps")
        assert row["helm_status"] == "not-devops-hosted"

    def test_recorded_as_none(self, synced):
        # `helm_chart: null` is "checked, there is none": nothing to chase, so
        # it must not land among the components whose chart is unknown.
        row = self._row(synced, hosted_at="ITRB", identifiers={"helm_chart": None})
        assert row["helm_status"] == "none-expected"

    def test_a_library_needs_no_chart(self, synced):
        # translator-sdk and the toolkit are installed, not deployed.
        for kind in ("library", "cli"):
            assert self._row(synced, kind=kind)["helm_status"] == "none-expected"

    def test_a_deployed_kind_still_expects_one(self, synced):
        # A job or a pipeline runs somewhere, so a missing chart is a gap.
        for kind in ("job", "pipeline", "service", None):
            assert self._row(synced, kind=kind)["helm_status"] == "none-in-devops"

    def test_a_recorded_chart_wins(self, synced):
        row = self._row(synced, kind="library", hosted_at="Local",
                        identifiers={"helm_chart": "sdk-docs"})
        assert row["helm_status"] == "recorded"

    def test_absent_is_not_none(self, synced):
        # Only an explicit null says "checked"; an absent key says nobody looked.
        assert self._row(synced, identifiers={})["helm_status"] == "none-in-devops"


GANDALF_APP = {
    "chart": "oci://ghcr.io/ranking-agent/charts/gandalf",
    "images": [{"repo": "ranking-agent/gandalf",
                "image": "ghcr.io/ranking-agent/gandalf",
                "tagPath": ".image.gandalf.tag"}],
}


def _gandalf_values(chart_version, tag):
    return {"chartVersion": chart_version, "image": {"gandalf": {"tag": tag}},
            "ingress": {"host": "zz-host.example.org"}}


class TestConfigHome:
    """Which of the two repositories a component is recorded in."""

    def _row(self, synced, **identifiers):
        return build_rows([_comp("svc", identifiers=identifiers)], synced)[0]

    def test_the_four_answers(self, synced):
        assert self._row(synced)["config_home"] is None
        assert self._row(synced, helm_chart="gandalf")["config_home"] == "devops"
        assert self._row(synced, deployment_app="gandalf")["config_home"] == (
            "deployments")
        both = self._row(synced, helm_chart="gandalf", deployment_app="gandalf")
        assert both["config_home"] == "both"

    def test_it_is_what_the_file_records_not_what_a_sync_fetched(self, synced):
        # Nothing is cached for this app. The file still says it has one.
        row = self._row(synced, deployment_app="never-fetched")
        assert row["config_home"] == "deployments"
        assert row["deployment_apps"] == ["never-fetched"]
        assert row["deployment_records"] == [] and row["deployment_pins"] == []

    def test_a_chart_recorded_as_none_is_not_a_home(self, synced):
        assert self._row(synced, helm_chart=None)["config_home"] is None

    def test_a_record_does_not_change_the_helm_status(self, synced):
        # `helm_status` is about translator-devops alone, and its values are a
        # payload contract: a component that has moved keeps the one it had.
        for identifiers, expected in (
            ({"helm_chart": "gandalf"}, "recorded"),
            ({}, "none-in-devops"),
            ({"helm_chart": None}, "none-expected"),
        ):
            moved = {**identifiers, "deployment_app": "gandalf"}
            assert self._row(synced, **identifiers)["helm_status"] == expected
            assert self._row(synced, **moved)["helm_status"] == expected


class TestDeploymentRecords:
    """What translator-deployments records, on the row of the component that
    names the app."""

    def _row(self, synced, apps, **kwargs):
        component = _comp("svc", identifiers={"deployment_app": apps}, **kwargs)
        return build_rows([component], synced)[0]

    def test_a_record_and_its_pins_reach_the_row(self, synced):
        _Probes(synced.root).deployment_app(
            "gandalf", app=GANDALF_APP, ci=_gandalf_values("0.3.0", "2.3.1"),
            test=_gandalf_values("0.2.0", "2.3.1"),
            prod=_gandalf_values("0.2.0", "2.3.1"),
        )
        row = self._row(synced, "gandalf")
        assert row["deployment_apps"] == ["gandalf"]
        assert row["deployment_records"] == [{
            "app": "gandalf",
            "chart": "oci://ghcr.io/ranking-agent/charts/gandalf",
            "release": None,
            "source_url": ("https://github.com/NCATSTranslator/translator-deployments"
                           "/tree/main/apps/gandalf"),
        }]
        [pins] = row["deployment_pins"]
        assert list(pins) == ["ci", "test", "prod"]
        assert [pins[level]["chart_version"] for level in pins] == [
            "0.3.0", "0.2.0", "0.2.0"]
        assert pins["ci"]["images"] == [
            {"image": "ghcr.io/ranking-agent/gandalf", "tag": "2.3.1", "problem": None}]

    def test_the_pins_are_paired_by_position_and_name_no_app(self, synced):
        # Withholding the pins must not take the app's name out of the
        # Recorded section, which it would if they repeated it.
        probes = _Probes(synced.root)
        for app in ("web", "loader"):
            probes.deployment_app(app, app={"chart": f"oci://x/{app}"},
                                  ci={"chartVersion": f"1.0-{app}"})
        row = self._row(synced, ["web", "loader"])
        assert [record["app"] for record in row["deployment_records"]] == [
            "web", "loader"]
        assert [pins["ci"]["chart_version"] for pins in row["deployment_pins"]] == [
            "1.0-web", "1.0-loader"]
        assert "web" not in json.dumps(row["deployment_pins"][0]).replace("1.0-web", "")

    def test_an_app_the_sync_could_not_read_is_named_and_has_no_block(self, synced):
        _Probes(synced.root).deployment_app("web", app={"chart": "oci://x/web"})
        row = self._row(synced, ["web", "gone"])
        assert row["deployment_apps"] == ["web", "gone"]
        assert [record["app"] for record in row["deployment_records"]] == ["web"]
        assert len(row["deployment_pins"]) == 1

    def test_nothing_else_from_a_values_file_reaches_the_row(self, synced):
        _Probes(synced.root).deployment_app(
            "gandalf", app=GANDALF_APP, ci=_gandalf_values("0.3.0", "2.3.1"))
        assert "zz-host" not in json.dumps(self._row(synced, "gandalf"))

    def test_only_an_app_the_file_names_is_looked_up(self, synced):
        # `gandalf` is cached, listed upstream, named like this component's
        # chart and released from its repository. Until its file names the
        # app, none of that puts anything on its row.
        _Probes(synced.root).apps_index(["gandalf"]).deployment_app(
            "gandalf", app=GANDALF_APP, ci=_gandalf_values("0.3.0", "2.3.1"))
        component = _comp(
            "gandalf", identifiers={"helm_chart": "gandalf"},
            repositories=[{"url": "https://github.com/ranking-agent/gandalf",
                           "role": "source"}])
        row = build_rows([component], synced)[0]
        assert row["deployment_apps"] == [] and row["deployment_records"] == []
        assert row["deployment_pins"] == [] and row["config_home"] == "devops"

    def test_two_rows_sharing_an_app_do_not_share_its_block(self, synced):
        # privacy scrubs a row in place; one object on two rows would be
        # scrubbed twice, or once for a row that was never asked about.
        _Probes(synced.root).deployment_app("shepherd", app={"chart": "oci://x/s"})
        rows = build_rows([
            _comp("a", identifiers={"deployment_app": "shepherd"}),
            _comp("b", identifiers={"deployment_app": "shepherd"}),
        ], synced)
        assert rows[0]["deployment_records"] == rows[1]["deployment_records"]
        assert rows[0]["deployment_records"][0] is not rows[1]["deployment_records"][0]
