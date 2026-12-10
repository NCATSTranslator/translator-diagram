"""What sync plans, in which wave, and what it records — driven by an injected
fetcher so nothing here reaches the network. The fetch itself is test_fetch.py."""

import json
import threading
from pathlib import Path

from tests.dashboard_helpers import FakeFetcher, _comp, _Probes, _registry
from translator_diagram.components import OTEL_ENVIRONMENTS, Deployment
from translator_diagram.deployment_records import APP_FILES, BRANCH, REPOSITORY
from translator_diagram.fetch import _headers, now
from translator_diagram.files import (
    SMARTAPI,
    chart_commit_path,
    deployment_apps_index_path,
    deployment_file_path,
    derived_path,
    endpoint_key,
    endpoint_path,
    helm_file_path,
    infores_catalog_path,
    manifest_path,
    releases_path,
    repo_meta_path,
    smartapi_path,
)
from translator_diagram.sync import (
    DEPLOYMENTS_APPS_INDEX,
    DEPLOYMENTS_RAW,
    DEVOPS_HELM_INDEX,
    HELM_FILES,
    INFORES_CATALOG,
    OTEL_COLLECTORS,
    SMARTAPI_QUERY,
    _chart_totals,
    _confirm_derived,
    _plan_app_fetches,
    _plan_chart_commits,
    _plan_chart_fetches,
    _plan_index_app_fetches,
    _plan_index_chart_fetches,
    _plan_release_fetches,
    _plan_repo_meta,
    _plan_root_probes,
    _still_fresh,
    chart_reviews,
    sync,
)


def _repo(url, role="source"):
    """A component recording one repository link."""
    return _comp("svc", repositories=[{"url": url, "role": role}])


def _openapi(infores):
    """A served OpenAPI document reporting `infores`, as the fetcher returns it."""
    return json.dumps({"info": {"version": "1.0", "x-translator": {
        "infores": infores}}}).encode()


class TestSync:
    def test_it_plans_endpoints_from_the_registry(self, tmp_path):
        hits = [{"_id": "abc", "servers": [
            {"url": "https://svc.ci/", "x-maturity": "staging"}]}]
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, _registry(hits)),
            "https://svc.ci/openapi.json": (200, b'{"info":{"version":"1.0"}}'),
        })
        component = _comp("svc", identifiers={"smartapi": "abc"})
        sync([component], tmp_path, fetcher=fetcher, max_age=0)
        assert "https://svc.ci/openapi.json" in fetcher.urls
        assert endpoint_path(tmp_path, "openapi", "svc", "ci").exists()

    def test_a_recorded_environment_beats_a_discovered_one(self, tmp_path):
        # node-annotator is recorded precisely because SmartAPI registers it at
        # a host that does not serve its OpenAPI.
        hits = [{"_id": "abc", "servers": [
            {"url": "https://wrong.ci/", "x-maturity": "staging"}]}]
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, _registry(hits))})
        component = _comp(
            "svc",
            identifiers={"smartapi": "abc"},
            environments={"ci": Deployment(env="ci", url="https://right.ci/")},
        )
        sync([component], tmp_path, fetcher=fetcher, max_age=0)
        assert "https://right.ci/openapi.json" in fetcher.urls
        assert "https://wrong.ci/openapi.json" not in fetcher.urls

    def test_an_explicit_null_endpoint_is_never_fetched(self, tmp_path):
        # ploverdb records `openapi: null` — checked, there is none. Defaulting
        # over that would send the fetcher back to a known dead end every run.
        #
        # The deployment's own URL is still probed, and that is the distinction
        # this test now draws: "this component serves no OpenAPI document" is
        # not "this host is not there", and the four UI environments spent a
        # release being reported as unreachable because the two were answered
        # with one request that was never made.
        hits = [{"_id": "abc", "servers": [
            {"url": "https://svc.ci/", "x-maturity": "staging"}]}]
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, _registry(hits))})
        component = _comp("svc", identifiers={"smartapi": "abc"},
                          endpoints={"openapi": None})
        sync([component], tmp_path, fetcher=fetcher, max_age=0)
        assert not [u for u in fetcher.urls if "openapi.json" in u]
        assert fetcher.urls.count("https://svc.ci/") == 1

    def test_the_manifest_records_failures_too(self, tmp_path):
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, _registry([]))})
        report = sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
        manifest = json.loads(manifest_path(tmp_path).read_text())
        assert manifest["counts"]["attempted"] == len(report.fetches)
        assert manifest["counts"]["failed"] >= 1  # the OTel collectors 404 here
        assert manifest["finished_at"]

    def test_helm_files_are_fetched_for_a_charted_component(self, tmp_path):
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, _registry([]))})
        sync([_comp("svc", identifiers={"helm_chart": "my-chart"})],
             tmp_path, fetcher=fetcher, max_age=0)
        assert any("helm/my-chart/Chart.yaml" in url for url in fetcher.urls)

    def test_a_record_found_by_infores_is_fetched_too(self, tmp_path):
        # The page attaches a record by infores when exactly one claims it,
        # so sync has to fetch what that record points at. It used to look
        # records up by recorded id only, and dogpark-tier-0's registered
        # deployments were shown without ever being asked for anything.
        hits = [{"_id": "abc",
                 "info": {"x-translator": {"infores": "infores:svc"}},
                 "servers": [{"url": "https://svc.ci/", "x-maturity": "staging"}]}]
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, _registry(hits))})
        sync([_comp("svc", identifiers={"infores": "infores:svc"})],
             tmp_path, fetcher=fetcher, max_age=0)
        assert "https://svc.ci/openapi.json" in fetcher.urls
        assert "https://svc.ci/" in fetcher.urls

    def test_records_sharing_an_infores_attach_nothing_here_either(self, tmp_path):
        hits = [{"_id": n, "info": {"x-translator": {"infores": "infores:svc"}},
                 "servers": [{"url": f"https://{n}.ci/", "x-maturity": "staging"}]}
                for n in ("one", "two")]
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, _registry(hits))})
        sync([_comp("svc", identifiers={"infores": "infores:svc"})],
             tmp_path, fetcher=fetcher, max_age=0)
        assert not [u for u in fetcher.urls if u.startswith(("https://one", "https://two"))]

    def test_a_component_being_down_does_not_fail_the_run(self, tmp_path):
        # The whole point: "was this endpoint reachable" is the question, so an
        # unreachable one is an answer.
        hits = [{"_id": "abc", "servers": [
            {"url": "https://down.ci/", "x-maturity": "staging"}]}]
        fetcher = FakeFetcher(
            {SMARTAPI_QUERY: (200, _registry(hits))},
            default=ConnectionError("refused"),
        )
        report = sync([_comp("svc", identifiers={"smartapi": "abc"})],
                      tmp_path, fetcher=fetcher, max_age=0)
        assert report.succeeded >= 1
        assert any(f.error for f in report.fetches)


class TestRootProbe:
    """The deployment URL itself, contacted so `reachable` can mean something."""

    def test_every_deployment_is_probed(self, tmp_path):
        # Recorded, registered and confirmed-derived alike: the question is
        # whether a host answers, and how we came to know the host is beside
        # the point.
        hits = [{"_id": "abc", "servers": [
            {"url": "https://svc.ci/", "x-maturity": "staging"}]}]
        _Probes(tmp_path).confirmed("prod", "https://svc.prod/", location="ITRB")
        component = _comp(
            "svc",
            identifiers={"smartapi": "abc"},
            environments={"test": Deployment(env="test", url="https://svc.test/")},
        )
        jobs = _plan_root_probes(
            [component],
            {"abc": hits[0]},
            {"svc": {"prod": Deployment(env="prod", url="https://svc.prod/")}},
            tmp_path,
        )
        assert [url for url, _ in jobs] == [
            "https://svc.ci/", "https://svc.test/", "https://svc.prod/"
        ]
        assert jobs[0][1] == endpoint_path(tmp_path, "root", "svc", "ci")

    def test_a_component_with_no_deployment_is_not_probed(self, tmp_path):
        assert _plan_root_probes([_comp("svc")], {}, {}, tmp_path) == []

    def test_sync_probes_and_the_manifest_records_it(self, tmp_path):
        # The manifest promises every attempt this run made, and a probe is
        # one -- the Fetches tile counts more than the endpoints for exactly
        # this reason.
        hits = [{"_id": "abc", "servers": [
            {"url": "https://svc.ci/", "x-maturity": "staging"}]}]
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, _registry(hits)),
            "https://svc.ci/": (200, b"<html>a whole page</html>"),
        })
        report = sync([_comp("svc", identifiers={"smartapi": "abc"})],
                      tmp_path, fetcher=fetcher, max_age=0)
        assert "https://svc.ci/" in fetcher.urls
        assert any(f.path == endpoint_key("root", "svc", "ci") for f in report.fetches)
        manifest = json.loads(manifest_path(tmp_path).read_text())
        assert any(f["path"] == endpoint_key("root", "svc", "ci") for f in manifest["fetches"])


class TestReleaseFetches:
    def test_a_source_repository_is_fetched(self, tmp_path):
        jobs = _plan_release_fetches(
            [_repo("https://github.com/RTXteam/RTX")], tmp_path
        )
        assert jobs == [(
            "https://api.github.com/repos/RTXteam/RTX/releases?per_page=100",
            releases_path(tmp_path, "RTXteam/RTX"),
        )]

    def test_one_repository_shared_by_three_components_is_fetched_once(self, tmp_path):
        # The three shepherds. GitHub allows sixty calls an hour unauthenticated;
        # spending three of them on one answer is how that budget disappears.
        shepherds = [
            _comp(cid, repositories=[
                {"url": "https://github.com/BioPack-team/shepherd", "role": "source"}
            ])
            for cid in ("shepherd-arax", "shepherd-bte", "shepherd-aragorn")
        ]
        assert len(_plan_release_fetches(shepherds, tmp_path)) == 1

    def test_a_helm_chart_path_is_not_a_repository(self, tmp_path):
        assert _plan_release_fetches([_repo(
            "https://github.com/helxplatform/translator-devops"
            "/tree/develop/helm/jaeger", role="helm-chart")], tmp_path) == []

    def test_only_the_source_role_counts(self, tmp_path):
        # jaeger links jaegertracing/jaeger as `related`: upstream's releases
        # are not this deployment's.
        assert _plan_release_fetches(
            [_repo("https://github.com/jaegertracing/jaeger", role="related")],
            tmp_path,
        ) == []

    def test_sync_fetches_them(self, tmp_path):
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode())})
        sync([_repo("https://github.com/a/b")], tmp_path,
             fetcher=fetcher, max_age=0)
        assert "https://api.github.com/repos/a/b/releases?per_page=100" in fetcher.urls


class TestChartFetches:
    def test_one_chart_shared_by_three_components_is_fetched_once(self, tmp_path):
        # The three shepherds share one Helm chart. The loop this planner
        # replaced scheduled all three components, spending eighteen requests
        # on fifteen files and racing three threads over one destination.
        shepherds = [
            _comp(cid, identifiers={"helm_chart": "shepherd"})
            for cid in ("shepherd-arax", "shepherd-bte", "shepherd-aragorn")
        ]
        assert len(_plan_chart_fetches(shepherds, tmp_path)) == len(HELM_FILES)

    def test_a_component_with_no_chart_plans_nothing(self, tmp_path):
        assert _plan_chart_fetches([_comp("svc")], tmp_path) == []

    def test_every_chart_file_is_planned(self, tmp_path):
        jobs = _plan_chart_fetches(
            [_comp("svc", identifiers={"helm_chart": "my-chart"})], tmp_path
        )
        assert {destination.name for _, destination in jobs} == set(HELM_FILES)

    def test_a_component_deployed_by_two_charts_gets_both(self, tmp_path):
        # nodenorm-redis is a web server chart, a loader chart and more. Planning only
        # the first would cache half the component and look complete doing it.
        jobs = _plan_chart_fetches(
            [_comp("svc", identifiers={"helm_chart": ["web-server", "loader"]})],
            tmp_path,
        )
        assert {d.parent.name for _, d in jobs} == {"web-server", "loader"}


class TestChartIndex:
    """One call names every chart in translator-devops; the rest is raw."""

    def _index(self, root, entries):
        _Probes(root).chart_index(entries=entries)

    def test_it_asks_for_the_branch_the_raw_fetches_use(self):
        assert "ref=develop" in DEVOPS_HELM_INDEX

    def test_every_directory_gets_a_chart_yaml(self, tmp_path):
        self._index(tmp_path, [
            {"name": "aragorn", "type": "dir"},
            {"name": "strider", "type": "dir"},
        ])
        jobs = _plan_index_chart_fetches(tmp_path)
        assert [d for _, d in jobs] == [
            helm_file_path(tmp_path, "aragorn", "Chart.yaml"),
            helm_file_path(tmp_path, "strider", "Chart.yaml"),
        ]
        assert jobs[0][0].endswith("/develop/helm/aragorn/Chart.yaml")

    def test_a_claimed_chart_is_not_planned_twice(self, tmp_path):
        # Two jobs in one pool writing one destination is the race that keying
        # _plan_chart_fetches by chart was meant to end.
        self._index(tmp_path, [
            {"name": "shepherd", "type": "dir"},
            {"name": "strider", "type": "dir"},
        ])
        claimed = _plan_chart_fetches(
            [_comp("svc", identifiers={"helm_chart": "shepherd"})], tmp_path
        )
        jobs = _plan_index_chart_fetches(tmp_path, [d for _, d in claimed])
        assert [d.parent.name for _, d in jobs] == ["strider"]

    def test_a_file_in_helm_is_not_a_chart(self, tmp_path):
        # helm/ holds loose files, and `redirects` is raw Ingress manifests
        # with no Chart.yaml — planning either would 404 every run.
        self._index(tmp_path, [
            {"name": "README.md", "type": "file"},
            {"name": "aragorn", "type": "dir"},
        ])
        assert [d.parent.name for _, d in _plan_index_chart_fetches(tmp_path)] == [
            "aragorn"
        ]

    def test_no_index_plans_nothing(self, tmp_path):
        assert _plan_index_chart_fetches(tmp_path) == []

    def test_an_index_of_the_wrong_shape_is_not_an_empty_repository(self, tmp_path):
        # A throttled contents call answers with an object carrying a message.
        for body in ({"message": "API rate limit exceeded"}, "nope"):
            self._index(tmp_path, body)
            assert _plan_index_chart_fetches(tmp_path) == []

    def test_sync_fetches_the_index_then_the_charts_it_names(self, tmp_path):
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
            DEVOPS_HELM_INDEX: (200, json.dumps(
                [{"name": "strider", "type": "dir"}]).encode()),
        })
        sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
        assert DEVOPS_HELM_INDEX in fetcher.urls
        assert any(u.endswith("/helm/strider/Chart.yaml") for u in fetcher.urls)


class TestAppFetches:
    """A recorded translator-deployments app: four raw files, in wave one."""

    def test_the_urls_name_the_repository_and_branch_the_records_link(self):
        # The page links `deployment_records.app_url`; what is fetched has to
        # be the same tree.
        for url in (DEPLOYMENTS_RAW, DEPLOYMENTS_APPS_INDEX):
            assert REPOSITORY in url
        assert f"/{BRANCH}/apps/" in DEPLOYMENTS_RAW
        assert f"/contents/apps?ref={BRANCH}" in DEPLOYMENTS_APPS_INDEX

    def test_only_the_listing_spends_the_api_budget(self, tmp_path):
        # The token is sent to api.github.com alone, and that host is the one
        # with an hourly limit. Every per-app file is raw.
        assert DEPLOYMENTS_APPS_INDEX.startswith("https://api.github.com/")
        jobs = _plan_app_fetches(
            [_comp("svc", identifiers={"deployment_app": "gandalf"})], tmp_path
        )
        assert all(
            url.startswith("https://raw.githubusercontent.com/") for url, _ in jobs
        )

    def test_a_recorded_app_gets_its_app_yaml_and_every_level(self, tmp_path):
        jobs = _plan_app_fetches(
            [_comp("svc", identifiers={"deployment_app": "gandalf"})], tmp_path
        )
        assert [destination for _, destination in jobs] == [
            deployment_file_path(tmp_path, "gandalf", name)
            for name in ("app.yaml", "values-ci.yaml", "values-test.yaml",
                         "values-prod.yaml")
        ]
        assert jobs[1][0].endswith("/main/apps/gandalf/values-ci.yaml")

    def test_an_app_shared_by_components_is_fetched_once(self, tmp_path):
        shepherds = [
            _comp(cid, identifiers={"deployment_app": "shepherd"})
            for cid in ("shepherd-arax", "shepherd-bte", "shepherd-aragorn")
        ]
        assert len(_plan_app_fetches(shepherds, tmp_path)) == len(APP_FILES)

    def test_a_component_with_no_app_plans_nothing(self, tmp_path):
        assert _plan_app_fetches([_comp("svc")], tmp_path) == []
        # Recording a chart is not recording an app.
        charted = _comp("svc", identifiers={"helm_chart": "gandalf"})
        assert _plan_app_fetches([charted], tmp_path) == []

    def test_a_name_that_would_leave_the_cache_plans_nothing(self, tmp_path):
        # The schema refuses these in a real file; this is the second lock.
        odd = _comp("svc", identifiers={"deployment_app": ["../../x", "a/b", "ok"]})
        jobs = _plan_app_fetches([odd], tmp_path)
        assert {destination.parent.name for _, destination in jobs} == {"ok"}


class TestAppsIndex:
    """One call lists every app in translator-deployments; the rest is raw."""

    def test_every_directory_gets_an_app_yaml_and_nothing_else(self, tmp_path):
        # An unrecorded app's values files are never cached: nothing shows
        # its pins, and they hold a level's whole environment configuration.
        _Probes(tmp_path).apps_index(["gandalf", "jaeger"])
        jobs = _plan_index_app_fetches(tmp_path)
        assert [destination for _, destination in jobs] == [
            deployment_file_path(tmp_path, "gandalf", "app.yaml"),
            deployment_file_path(tmp_path, "jaeger", "app.yaml"),
        ]
        assert jobs[0][0].endswith("/main/apps/gandalf/app.yaml")

    def test_a_recorded_app_is_not_planned_twice(self, tmp_path):
        _Probes(tmp_path).apps_index(["gandalf", "jaeger"])
        recorded = _plan_app_fetches(
            [_comp("svc", identifiers={"deployment_app": "gandalf"})], tmp_path
        )
        jobs = _plan_index_app_fetches(tmp_path, [d for _, d in recorded])
        assert [d.parent.name for _, d in jobs] == ["jaeger"]

    def test_a_file_in_apps_is_not_an_app(self, tmp_path):
        _Probes(tmp_path).apps_index(entries=[
            {"name": "README.md", "type": "file"},
            {"name": "gandalf", "type": "dir"},
        ])
        assert [d.parent.name for _, d in _plan_index_app_fetches(tmp_path)] == [
            "gandalf"
        ]

    def test_no_listing_plans_nothing(self, tmp_path):
        assert _plan_index_app_fetches(tmp_path) == []

    def test_a_listing_of_the_wrong_shape_plans_nothing(self, tmp_path):
        for body in ({"message": "API rate limit exceeded"}, "nope"):
            _Probes(tmp_path).apps_index(entries=body)
            assert _plan_index_app_fetches(tmp_path) == []

    def test_sync_fetches_the_listing_then_the_apps_it_names(self, tmp_path):
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
            DEPLOYMENTS_APPS_INDEX: (200, json.dumps(
                [{"name": "gandalf", "type": "dir"}]).encode()),
        })
        sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
        assert DEPLOYMENTS_APPS_INDEX in fetcher.urls
        wanted = [u for u in fetcher.urls if "/translator-deployments/" in u
                  and "raw.githubusercontent.com" in u]
        assert wanted == [DEPLOYMENTS_RAW.format(app="gandalf", file="app.yaml")]

    def test_a_recorded_app_is_fetched_without_the_listing(self, tmp_path):
        # A throttled listing must not cost the page a record somebody
        # wrote down: the recorded app's files wait on nothing.
        fetcher = FakeFetcher(
            {SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
             DEPLOYMENTS_RAW.format(app="gandalf", file="app.yaml"): (
                 200, b"chart: oci://x/gandalf\n")},
            default=(403, b'{"message": "API rate limit exceeded"}'),
        )
        component = _comp("svc", identifiers={"deployment_app": "gandalf"})
        sync([component], tmp_path, fetcher=fetcher, max_age=0)
        assert deployment_file_path(tmp_path, "gandalf", "app.yaml").read_text() == (
            "chart: oci://x/gandalf\n"
        )
        # A failed fetch writes no body, so the listing is absent, not wrong.
        assert not deployment_apps_index_path(tmp_path).exists()


class TestTheAppSummary:
    """What a sync says about translator-deployments, and what it suggests."""

    GANDALF = json.dumps({
        "chart": "oci://ghcr.io/ranking-agent/charts/gandalf",
        "images": [{"repo": "ranking-agent/gandalf",
                    "image": "ghcr.io/ranking-agent/gandalf"}],
    }).encode()

    def _sync(self, tmp_path, components, apps, files=None, index=None):
        lines: list[str] = []
        listing = index if index is not None else (
            200, json.dumps([{"name": a, "type": "dir"} for a in apps]).encode())
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
            DEPLOYMENTS_APPS_INDEX: listing,
            **{DEPLOYMENTS_RAW.format(app=app, file="app.yaml"): (200, body)
               for app, body in (files or {}).items()},
        })
        sync(components, tmp_path, fetcher=fetcher, max_age=0, echo=lines.append)
        return [line for line in lines if "translator-deployments" in line
                and not line.startswith("Fetching")]

    def test_all_three_lines_at_zero(self, tmp_path):
        assert self._sync(tmp_path, [_comp("svc")], []) == [
            "Apps in translator-deployments: 0; recorded by component files: 0",
            "translator-deployments apps no component file records: 0",
            "Apps recorded in component files but not in translator-deployments: 0",
        ]

    def test_a_recorded_app_is_counted_and_not_suggested(self, tmp_path):
        component = _comp("svc", identifiers={"deployment_app": "gandalf"})
        lines = self._sync(tmp_path, [component], ["gandalf"])
        assert lines[0] == (
            "Apps in translator-deployments: 1; recorded by component files: 1")
        assert lines[1].endswith(": 0")

    def test_an_unrecorded_app_is_named_beside_the_component_it_looks_like(
        self, tmp_path
    ):
        # The nudge: this component has moved, add one line to its file.
        component = _comp("dogpark-tier-0", repositories=[
            {"url": "https://github.com/ranking-agent/gandalf", "role": "source"}])
        lines = self._sync(tmp_path, [component], ["gandalf", "mystery"],
                           files={"gandalf": self.GANDALF})
        assert lines[1] == (
            "translator-deployments apps no component file records: 2 "
            "(gandalf → dogpark-tier-0 (strong: image repository: "
            "ranking-agent/gandalf, dogpark-tier-0's source repository); "
            "mystery → no component suggested)"
        )

    def test_a_name_match_is_marked_as_only_a_suggestion(self, tmp_path):
        component = _comp("jaeger", identifiers={"helm_chart": ["jaeger", "jaeger_v2"]})
        lines = self._sync(tmp_path, [component], ["jaeger"])
        assert "jaeger → jaeger (suggested: chart name:" in lines[1]

    def test_a_recorded_app_missing_upstream_is_named(self, tmp_path):
        component = _comp("svc", identifiers={"deployment_app": "gone"})
        lines = self._sync(tmp_path, [component], ["gandalf"])
        assert lines[2] == (
            "Apps recorded in component files but not in translator-deployments: "
            "1 (gone)"
        )

    def test_without_a_listing_nothing_is_judged(self, tmp_path):
        # "Not checked", never "no apps": the second would name every
        # recorded app as gone on the day GitHub throttles one call.
        component = _comp("svc", identifiers={"deployment_app": "gandalf"})
        for index in ((403, b'{"message": "API rate limit exceeded"}'),
                      (200, b'{"message": "API rate limit exceeded"}')):
            lines = self._sync(tmp_path / str(index[0]), [component], [],
                               index=index)
            assert lines == [
                ("Apps in translator-deployments: not checked, "
                 "no apps listing was read")
            ]

    def test_an_unrecorded_app_does_not_fail_the_run(self, tmp_path):
        lines: list[str] = []
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
            DEPLOYMENTS_APPS_INDEX: (200, json.dumps(
                [{"name": "brand-new", "type": "dir"}]).encode()),
            DEPLOYMENTS_RAW.format(app="brand-new", file="app.yaml"): (
                200, b"- not\n- a mapping\n"),
        })
        report = sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0,
                      echo=lines.append)
        assert report.finished_at
        assert any("brand-new → no component suggested" in line for line in lines)


class TestChartCommits:
    """The last commit on a chart directory — the intent to deploy, dated."""

    def test_one_plan_per_claimed_chart(self, tmp_path):
        jobs = _plan_chart_commits([
            _comp("a", identifiers={"helm_chart": "name-lookup"}),
            _comp("b", identifiers={"helm_chart": "jaeger"}),
        ], tmp_path)
        assert [d for _, d in jobs] == [
            chart_commit_path(tmp_path, "jaeger"),
            chart_commit_path(tmp_path, "name-lookup"),
        ]

    def test_one_chart_shared_by_three_components_is_asked_once(self, tmp_path):
        # An API call each, unlike the raw chart files: the three shepherds
        # spending three of GitHub's sixty on one answer is the budget going.
        shepherds = [
            _comp(cid, identifiers={"helm_chart": "shepherd"})
            for cid in ("shepherd-arax", "shepherd-bte", "shepherd-aragorn")
        ]
        assert len(_plan_chart_commits(shepherds, tmp_path)) == 1

    def test_the_url_names_the_chart_directory(self, tmp_path):
        (url, _), = _plan_chart_commits(
            [_comp("svc", identifiers={"helm_chart": "gandalf"})], tmp_path
        )
        assert "path=helm/gandalf" in url and "per_page=1" in url

    def test_a_component_with_no_chart_plans_nothing(self, tmp_path):
        assert _plan_chart_commits([_comp("svc")], tmp_path) == []

    def test_both_charts_of_a_two_chart_component(self, tmp_path):
        jobs = _plan_chart_commits(
            [_comp("svc", identifiers={"helm_chart": ["web-server", "loader"]})],
            tmp_path,
        )
        assert [d.parent.name for _, d in jobs] == ["loader", "web-server"]


class TestRepoMeta:
    """Repository descriptions, keyed by repository like the release lists."""

    def test_a_source_repository_is_fetched(self, tmp_path):
        assert _plan_repo_meta(
            [_repo("https://github.com/RTXteam/RTX")], tmp_path
        ) == [(
            "https://api.github.com/repos/RTXteam/RTX",
            repo_meta_path(tmp_path, "RTXteam/RTX"),
        )]

    def test_one_repository_shared_by_three_components_is_fetched_once(self, tmp_path):
        shepherds = [
            _comp(cid, repositories=[
                {"url": "https://github.com/BioPack-team/shepherd", "role": "source"}
            ])
            for cid in ("shepherd-arax", "shepherd-bte", "shepherd-aragorn")
        ]
        assert len(_plan_repo_meta(shepherds, tmp_path)) == 1

    def test_a_helm_chart_path_is_not_a_repository(self, tmp_path):
        # The same `github_repo` rule the release lists use: translator-devops'
        # own description is the devops team's, not this component's.
        assert _plan_repo_meta([_repo(
            "https://github.com/helxplatform/translator-devops"
            "/tree/develop/helm/jaeger", role="helm-chart")], tmp_path) == []

    def test_only_the_source_role_counts(self, tmp_path):
        assert _plan_repo_meta(
            [_repo("https://github.com/jaegertracing/jaeger", role="related")],
            tmp_path,
        ) == []

    def test_sync_fetches_them(self, tmp_path):
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode())})
        sync([_repo("https://github.com/a/b")], tmp_path,
             fetcher=fetcher, max_age=0)
        assert "https://api.github.com/repos/a/b" in fetcher.urls


class TestCatalog:
    def test_it_spends_nothing_from_the_github_api_budget(self):
        # raw.githubusercontent.com, so no Accept header, no token, no ceiling.
        assert INFORES_CATALOG.startswith("https://raw.githubusercontent.com/")
        assert "Authorization" not in _headers(INFORES_CATALOG)

    def test_sync_fetches_it(self, tmp_path):
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
            INFORES_CATALOG: (200, b"information_resources: []\n"),
        })
        sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
        assert infores_catalog_path(tmp_path).exists()


class TestTheChartSummary:
    """How much of the chart repository the component files account for."""

    def test_it_counts_directories_against_distinct_claims(self, tmp_path):
        _Probes(tmp_path).chart_index(entries=[
            {"name": "shepherd", "type": "dir"},
            {"name": "strider", "type": "dir"},
            {"name": "README.md", "type": "file"},
        ])
        # Two components, one chart between them: the claim is counted once.
        shepherds = [
            _comp(cid, identifiers={"helm_chart": "shepherd"})
            for cid in ("shepherd-arax", "shepherd-bte")
        ]
        assert _chart_totals(shepherds, tmp_path) == (2, 1)

    def test_an_unreadable_index_counts_nothing_rather_than_guessing(self, tmp_path):
        assert _chart_totals([_comp("svc")], tmp_path) == (0, 0)

    def test_sync_says_both_numbers(self, tmp_path):
        lines: list[str] = []
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
            DEVOPS_HELM_INDEX: (200, json.dumps([
                {"name": "shepherd", "type": "dir"},
                {"name": "strider", "type": "dir"},
            ]).encode()),
        })
        sync([_comp("svc", identifiers={"helm_chart": "shepherd"})], tmp_path,
             fetcher=fetcher, max_age=0, echo=lines.append)
        assert any(
            "Helm charts in translator-devops: 2; claimed by component files: 1"
            in line for line in lines
        )


class TestRecordedChartsMissingUpstream:
    """A component file naming a chart the index does not list."""

    def _sync(self, tmp_path, charts):
        lines: list[str] = []
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode()),
            DEVOPS_HELM_INDEX: (200, json.dumps(
                [{"name": chart, "type": "dir"} for chart in charts]).encode()),
        })
        sync([_comp("svc", identifiers={"helm_chart": "shepherd"}),
              _comp("typo", identifiers={"helm_chart": "shepherdd"})],
             tmp_path, fetcher=fetcher, max_age=0, echo=lines.append)
        prefix = "Helm charts recorded in component files but not in translator-devops"
        return [line for line in lines if line.startswith(prefix)]

    def test_it_names_them(self, tmp_path):
        assert self._sync(tmp_path, ("shepherd",)) == [(
            "Helm charts recorded in component files but not in "
            "translator-devops: 1 (shepherdd)"
        )]

    def test_no_index_judges_nothing_missing(self, tmp_path):
        # A failed index fetch would otherwise name every recorded chart.
        assert self._sync(tmp_path, ()) == []


class TestTheMatchingSummary:
    """The two lines a data PR is written from."""

    def _sync(self, components, tmp_path, hits=(), charts=("shepherd", "strider"),
              reviews=()):
        lines: list[str] = []
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, json.dumps({"hits": list(hits)}).encode()),
            DEVOPS_HELM_INDEX: (200, json.dumps(
                [{"name": chart, "type": "dir"} for chart in charts]).encode()),
        })
        sync(components, tmp_path, fetcher=fetcher, max_age=0, echo=lines.append,
             reviews=None if reviews is None else dict(reviews))
        return lines

    def _line(self, lines, prefix):
        return next(line for line in lines if line.startswith(prefix))

    def _hit(self, api_id, infores, title):
        return {
            "_id": api_id,
            "info": {"title": title, "x-translator": {"infores": infores}},
        }

    def test_it_names_the_charts_no_component_claims(self, tmp_path):
        # By name, the way throttled fetches are: a count alone leaves whoever
        # reads it with the same matching problem the line exists to answer.
        lines = self._sync(
            [_comp("svc", identifiers={"helm_chart": "shepherd"})],
            tmp_path,
            charts=("shepherd", "strider", "robokop"),
        )
        assert self._line(lines, "Helm charts not yet reviewed:") == (
            "Helm charts not yet reviewed: 2 "
            "(not in catalog/unknown.yaml: robokop, strider)"
        )

    def test_a_chart_matched_by_an_otel_service_is_accounted_for(self, tmp_path):
        # The gandalf rule: nobody recorded the chart, and it is still not
        # unclaimed.
        lines = self._sync(
            [_comp("dogpark-tier-0", identifiers={"otel_services": ["gandalf"]})],
            tmp_path,
            charts=("gandalf",),
        )
        assert self._line(lines, "Helm charts not yet reviewed:") == (
            "Helm charts not yet reviewed: 0"
        )

    def test_it_names_the_records_matched_by_infores(self, tmp_path):
        lines = self._sync(
            [_comp("svc", identifiers={"infores": "infores:svc"})],
            tmp_path,
            hits=[self._hit("xyz", "infores:svc", "Service API")],
        )
        assert self._line(
            lines, "SmartAPI records matching a component by infores"
        ) == (
            "SmartAPI records matching a component by infores that records no "
            "id: 1 (svc ← Service API)"
        )

    def test_a_component_that_already_records_an_id_is_not_suggested(self, tmp_path):
        # It is matched by that id, and a suggestion to record what is already
        # recorded is noise in a line somebody is meant to act on.
        lines = self._sync(
            [_comp("svc", identifiers={"smartapi": "xyz", "infores": "infores:svc"})],
            tmp_path,
            hits=[self._hit("xyz", "infores:svc", "Service API")],
        )
        assert self._line(
            lines, "SmartAPI records matching a component by infores"
        ).endswith(": 0")

    def test_an_ambiguous_infores_suggests_nothing(self, tmp_path):
        # Two records claiming one infores attach to nothing, so there is no
        # id for a data PR to record.
        lines = self._sync(
            [_comp("svc", identifiers={"infores": "infores:svc"})],
            tmp_path,
            hits=[self._hit("one", "infores:svc", "First"),
                  self._hit("two", "infores:svc", "Second")],
        )
        assert self._line(
            lines, "SmartAPI records matching a component by infores"
        ).endswith(": 0")

    def test_both_lines_are_printed_even_at_zero(self, tmp_path):
        # Unlike the throttling warning: "nothing is unaccounted for" is a
        # finding, and a line that appears only on bad news reads as a check
        # that did not run.
        lines = self._sync(
            [_comp("svc", identifiers={"helm_chart": "shepherd"})],
            tmp_path,
            charts=("shepherd",),
        )
        assert self._line(lines, "Helm charts not yet reviewed:").endswith(": 0")
        assert self._line(lines, "Helm charts reviewed in").endswith(": 0")
        assert self._line(lines, "catalog/unknown.yaml charts no longer").endswith(": 0")
        assert self._line(
            lines, "SmartAPI records matching a component by infores"
        ).endswith(": 0")

    def test_it_reads_the_index_this_run_wrote(self, tmp_path):
        # The summary is computed from the freshly synced cache, not from a
        # list the planners happened to keep: a chart that appeared in
        # translator-devops during this run is in it.
        lines = self._sync([_comp("svc")], tmp_path, charts=("brand-new",))
        assert "brand-new" in self._line(lines, "Helm charts not yet reviewed:")

    def test_only_the_charts_nobody_has_looked_at_are_named(self, tmp_path):
        # translator-devops is mostly old charts; once a maintainer has
        # recorded a decision about one in unknown.yaml it is counted, not
        # named, so a new chart upstream is not lost among forty old ones.
        lines = self._sync(
            [_comp("svc", identifiers={"helm_chart": "shepherd"})],
            tmp_path,
            charts=("shepherd", "brand-new", "cqs", "legacy", "dead", "pending"),
            reviews={"cqs": "unattributed", "legacy": "out-of-scope",
                     "dead": "retired", "pending": "needs-decision"},
        )
        assert self._line(lines, "Helm charts not yet reviewed:") == (
            "Helm charts not yet reviewed: 2 (not in catalog/unknown.yaml: brand-new; "
            "unattributed in catalog/unknown.yaml: cqs)"
        )
        assert self._line(lines, "Helm charts reviewed in") == (
            "Helm charts reviewed in catalog/unknown.yaml: 3 "
            "(1 needs-decision: pending; 1 out-of-scope; 1 retired)"
        )

    def test_an_entry_whose_chart_left_upstream_is_named(self, tmp_path):
        # A chart deleted from translator-devops wants its entry retired; one
        # already retired is where it should be.
        lines = self._sync(
            [_comp("svc")], tmp_path, charts=("legacy",),
            reviews={"legacy": "out-of-scope", "gone": "out-of-scope", "dead": "retired"},
        )
        assert self._line(lines, "catalog/unknown.yaml charts no longer") == (
            "catalog/unknown.yaml charts no longer in translator-devops: 1 (gone)"
        )

    def test_no_reviews_given_checks_nothing_rather_than_reading_none(self, tmp_path):
        # Read as an empty file, a script calling sync() without them printed
        # every unclaimed chart as unreviewed and no entry as gone.
        lines = self._sync([_comp("svc")], tmp_path, charts=("legacy",), reviews=None)
        for prefix in ("Helm charts not yet reviewed:", "Helm charts reviewed in",
                       "catalog/unknown.yaml charts no longer"):
            assert self._line(lines, prefix).endswith(
                ": not checked, no unknown.yaml given")

    def test_no_index_judges_no_entry_gone(self, tmp_path):
        # A throttled index fetch would otherwise call every entry deleted.
        lines = self._sync([_comp("svc")], tmp_path, charts=(),
                           reviews={"legacy": "out-of-scope"})
        assert self._line(lines, "catalog/unknown.yaml charts no longer").endswith(
            "not checked, no chart index this run")


class TestChartReviews:
    def test_it_reads_the_helm_charts_section(self, tmp_path):
        path = tmp_path / "unknown.yaml"
        path.write_text(
            "otel_services:\n  - name: svc\n    status: unattributed\n"
            "helm_charts:\n  - name: cqs\n    status: not-recorded\n"
            "  - name: old\n    status: retired\n  - status: orphan\n")
        assert chart_reviews(path) == {"cqs": "not-recorded", "old": "retired"}

    def test_missing_or_malformed_is_none(self, tmp_path):
        assert chart_reviews(tmp_path / "absent.yaml") is None
        (tmp_path / "bad.yaml").write_text("helm_charts: [\n")
        assert chart_reviews(tmp_path / "bad.yaml") is None

    def test_the_catalog_file_reads(self):
        # The real file, so a reshaped section fails here and not in a sync.
        catalog = Path(__file__).resolve().parent.parent / "catalog" / "unknown.yaml"
        reviews = chart_reviews(catalog)
        assert reviews and "redirects" in reviews


class TestThrottling:
    def test_every_kind_of_github_call_is_counted_by_the_one_summary(self, tmp_path):
        # A silent 403 reads as "no releases", "no commits" and "no such
        # repository" — three findings, none of them true.
        lines: list[str] = []
        fetcher = FakeFetcher(
            {SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode())},
            default=(403, b'{"message": "API rate limit exceeded"}'),
        )
        component = _comp(
            "svc",
            identifiers={"helm_chart": "shepherd"},
            repositories=[{"url": "https://github.com/a/b", "role": "source"}],
        )
        report = sync([component], tmp_path, fetcher=fetcher, max_age=0,
                      echo=lines.append)
        throttled = [
            f for f in report.fetches
            if f.status == 403 and f.url.startswith("https://api.github.com/")
        ]
        # The chart index, the commit, the repository description, the
        # releases and the translator-deployments apps listing.
        assert len(throttled) == 5
        assert any("rate-limited" in line for line in lines)
        assert report.finished_at  # and none of it failed the run


class TestSmartapiQuery:
    def test_every_field_the_dashboard_reads_is_requested(self):
        # A botched edit to this string fails silently: the request still
        # succeeds and the missing field looks like an upstream gap.
        for field in (
            "info.title", "info.version", "info.x-translator", "info.x-trapi",
            "servers", "_status", "_meta",
            "info.description", "info.contact", "tags",
        ):
            assert field in SMARTAPI_QUERY

    def test_meta_is_asked_for_by_name(self):
        # meta=1 is a different parameter — it is what makes _id appear — and
        # does not bring _meta with it.
        assert "meta=1" in SMARTAPI_QUERY and "_meta" in SMARTAPI_QUERY


class TestChangedUrlInvalidatesCache:
    def _manifest(self, tmp_path, path, url):
        manifest_path(tmp_path).write_text(json.dumps(
            {"fetches": [{"path": path, "url": url, "status": 200}]}
        ))

    def test_a_body_fetched_from_another_url_is_refetched(self, tmp_path):
        # The real case: adding a field to SMARTAPI_QUERY leaves a fresh
        # smartapi.json that answered the older question.
        smartapi_path(tmp_path).write_text('{"hits": []}')
        self._manifest(tmp_path, SMARTAPI, "https://smart-api.info/old")
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, b'{"hits": []}')})
        sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=9999)
        assert SMARTAPI_QUERY in fetcher.urls

    def test_the_same_url_still_comes_from_cache(self, tmp_path):
        smartapi_path(tmp_path).write_text('{"hits": []}')
        self._manifest(tmp_path, SMARTAPI, SMARTAPI_QUERY)
        fetcher = FakeFetcher({})
        report = sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=9999)
        assert SMARTAPI_QUERY not in fetcher.urls
        assert any(f.cached for f in report.fetches)


class TestConfirmDerived:
    """A derived host is believed only if it says it is the right component."""

    def test_a_matching_infores_is_accepted(self, tmp_path):
        component = _comp("svc", identifiers={"infores": "infores:svc"})
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        fetcher = FakeFetcher({
            "https://svc.ci.transltr.io/openapi.json":
                (200, _openapi("infores:svc"))})
        result, accepted, reported = _confirm_derived(component, candidate, fetcher, tmp_path, 0)
        assert accepted and result is not None and result.ok
        assert reported == "infores:svc"
        assert endpoint_path(tmp_path, "openapi", "svc", "ci").exists()

    def test_a_different_infores_is_rejected_and_the_body_removed(self, tmp_path):
        # A hostname in a shared namespace can answer for something adjacent.
        # Keeping the body would let a later run read it as this component's.
        component = _comp("svc", identifiers={"infores": "infores:svc"})
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        fetcher = FakeFetcher({
            "https://svc.ci.transltr.io/openapi.json":
                (200, _openapi("infores:something-else"))})
        result, accepted, reported = _confirm_derived(component, candidate, fetcher, tmp_path, 0)
        assert not accepted and reported == "infores:something-else"
        # The request still happened, so the manifest still has to hear about it.
        assert result is not None and result.ok
        assert not endpoint_path(tmp_path, "openapi", "svc", "ci").exists()

    def test_a_document_with_no_infores_is_rejected_and_says_so(self, tmp_path):
        # NameRes serves an OpenAPI document with no infores. It cannot
        # confirm the candidate, and the None it reports is what tells the
        # page this is no evidence of another service.
        component = _comp("svc", identifiers={"infores": "infores:svc"})
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        fetcher = FakeFetcher({
            "https://svc.ci.transltr.io/openapi.json": (200, _openapi(None))})
        result, accepted, reported = _confirm_derived(
            component, candidate, fetcher, tmp_path, 0)
        assert not accepted and reported is None and result.ok
        assert not endpoint_path(tmp_path, "openapi", "svc", "ci").exists()

    def test_no_recorded_infores_means_no_confirmation_is_possible(self, tmp_path):
        # An unverifiable guess is worth less than a gap, so it is dropped
        # rather than adopted on a bare 200 -- even a 200 that would have
        # matched, had there been anything to match it against.
        component = _comp("svc")
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        fetcher = FakeFetcher({
            "https://svc.ci.transltr.io/": (200, b"<html>something</html>"),
            "https://svc.ci.transltr.io/openapi.json": (200, _openapi(None))})
        result, accepted, _ = _confirm_derived(
            component, candidate, fetcher, tmp_path, 0)
        assert not accepted
        # The document is never asked for: there is no question it could
        # answer. The address is, so the rejection can say which kind of gap
        # this is -- a host that is not there reads differently from one
        # nobody looked for, and both used to arrive here as silence.
        assert "https://svc.ci.transltr.io/openapi.json" not in fetcher.urls
        assert result is not None and result.status == 200
        assert not endpoint_path(tmp_path, "openapi", "svc", "ci").exists()

    def test_a_candidate_that_does_not_resolve_records_the_failure(self, tmp_path):
        # Nine of the ten hostnames this repository derives do not resolve.
        # Recorded as an error, that is "no such host" in the cell; recorded as
        # nothing, it is indistinguishable from never having asked.
        component = _comp("svc")
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        fetcher = FakeFetcher(
            {}, default=OSError("nodename nor servname provided"))
        result, accepted, _ = _confirm_derived(
            component, candidate, fetcher, tmp_path, 0)
        assert not accepted
        assert "OSError" in result.error

    def test_an_unreachable_candidate_is_dropped(self, tmp_path):
        component = _comp("svc", identifiers={"infores": "infores:svc"})
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        result, accepted, _ = _confirm_derived(
            component, candidate, FakeFetcher({}), tmp_path, 0)
        assert not accepted and result is not None and not result.ok

    def test_a_body_that_is_not_json_is_rejected(self, tmp_path):
        # Several Translator hosts answer 200 with an HTML error page.
        component = _comp("svc", identifiers={"infores": "infores:svc"})
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        fetcher = FakeFetcher({
            "https://svc.ci.transltr.io/openapi.json": (200, b"<html>nope</html>")})
        assert _confirm_derived(component, candidate, fetcher, tmp_path, 0)[1] is False

    def test_json_of_an_unexpected_shape_is_rejected_not_raised(self, tmp_path):
        # Copilot: a guessed hostname answers with whatever it likes. All three
        # of these are valid JSON with no infores in them, and chaining `.get`
        # through any of them used to raise AttributeError and end the sync.
        component = _comp("svc", identifiers={"infores": "infores:svc"})
        candidate = Deployment(env="ci", url="https://svc.ci.transltr.io/")
        for body in (b"[]", b'{"info": null}', b'{"info": {"x-translator": 3}}'):
            fetcher = FakeFetcher({
                "https://svc.ci.transltr.io/openapi.json": (200, body)})
            assert _confirm_derived(
                component, candidate, fetcher, tmp_path, 0)[1] is False


class TestConfirmedDerivedHosts:
    """A host an earlier run confirmed, on the run after."""

    def _component(self):
        return _comp(
            "svc",
            identifiers={"infores": "infores:svc"},
            endpoints={"status": "status"},
            environments={
                "ci": Deployment(env="ci", url="https://svc.ci.transltr.io/")},
        )

    def test_its_status_is_fetched_and_its_openapi_only_once(self, tmp_path):
        # The confirmation re-fetches the OpenAPI document; nothing fetched
        # /status, so a confirmed host never showed a status-sourced version.
        _Probes(tmp_path).confirmed("prod", "https://svc.transltr.io/", location="ITRB")
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, b'{"hits": []}'),
            "https://svc.transltr.io/openapi.json": (200, _openapi("infores:svc")),
            "https://svc.transltr.io/status": (200, b'{"svc_version": "2.0"}'),
        })
        sync([self._component()], tmp_path, fetcher=fetcher, max_age=0)
        assert fetcher.urls.count("https://svc.transltr.io/status") == 1
        assert fetcher.urls.count("https://svc.transltr.io/openapi.json") == 1
        manifest = json.loads(manifest_path(tmp_path).read_text())
        assert any(f["path"] == endpoint_key("status", "svc", "prod") and f["status"] == 200
                   for f in manifest["fetches"])

    def test_a_cached_document_from_another_url_is_not_evidence(self, tmp_path):
        # The previous run fetched this file from an older candidate URL. Fresh
        # by its mtime, it still answers a different question, and confirming
        # the new hostname from it would accept a host nobody contacted.
        cached = endpoint_path(tmp_path, "openapi", "svc", "prod")
        cached.parent.mkdir(parents=True)
        cached.write_bytes(_openapi("infores:svc"))
        manifest_path(tmp_path).write_text(json.dumps({"fetches": [{
            "path": endpoint_key("openapi", "svc", "prod"),
            "url": "https://old-svc.transltr.io/openapi.json", "status": 200}]}))
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, b'{"hits": []}')})
        sync([self._component()], tmp_path, fetcher=fetcher, max_age=9999)
        assert "https://svc.transltr.io/openapi.json" in fetcher.urls
        derived = json.loads(derived_path(tmp_path).read_text())
        assert "prod" not in derived["confirmed"].get("svc", {})
        assert derived["rejected"]["svc"]["prod"]["url"] == "https://svc.transltr.io/"


class TestAMalformedRegistry:
    """The registry is whatever came back, and the run has to survive it."""

    def test_an_html_error_page_does_not_end_the_run(self, tmp_path):
        # Copilot: parsing this in the open ended the sync after the registries,
        # the charts and the release lists had all already succeeded.
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, b"<html>bad gateway</html>")})
        report = sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
        assert manifest_path(tmp_path).exists()
        assert report.finished_at

    def test_a_registry_of_the_wrong_shape_is_ignored(self, tmp_path):
        for n, body in enumerate((b"[]", b'{"hits": "nope"}', b'{"hits": [1, 2]}')):
            root = tmp_path / f"run{n}"
            root.mkdir()
            fetcher = FakeFetcher({SMARTAPI_QUERY: (200, body)})
            sync([_comp("svc")], root, fetcher=fetcher, max_age=0)
            assert manifest_path(root).exists()


class TestTheManifestRecordsEveryAttempt:
    def test_a_rejected_probe_is_still_a_fetch(self, tmp_path):
        # Copilot: the counts omitted exactly the unsuccessful probes, against
        # this module's promise to record every attempt including the failures.
        component = _comp(
            "svc",
            identifiers={"infores": "infores:svc"},
            environments={"prod": Deployment(env="prod", url="https://svc.transltr.io/")},
        )
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode())})
        report = sync([component], tmp_path, fetcher=fetcher, max_age=0)
        probes = [f for f in report.fetches if "transltr.io" in f.url]
        assert probes, "the derived probes should be in the manifest"
        assert all(not f.ok for f in probes)
        counts = report.to_dict()["counts"]
        assert counts["attempted"] == len(report.fetches)
        assert counts["failed"] >= len(probes)


class TestNegativeCaching:
    """Most derived hostnames do not resolve. Do not keep asking."""

    def _smartapi(self, servers):
        return _registry([{"_id": "abc", "servers": servers}])

    def _component(self):
        return _comp("svc", identifiers={
            "smartapi": "abc", "infores": "infores:svc"})

    def test_a_fresh_rejection_is_not_reprobed(self, tmp_path):
        _Probes(tmp_path).rejected("test", "https://svc.test.transltr.io/", checked_at=now())
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, self._smartapi(
            [{"url": "https://svc.ci.transltr.io/", "x-maturity": "staging"}]))})
        sync([self._component()], tmp_path, fetcher=fetcher, max_age=9999)
        assert not [u for u in fetcher.urls if "svc.test.transltr.io" in u]
        # ...and the rejection is carried forward rather than dropped.
        after = json.loads(derived_path(tmp_path).read_text())
        assert "test" in after["rejected"]["svc"]

    def test_a_stale_rejection_is_reprobed(self, tmp_path):
        _Probes(tmp_path).rejected(
            "test", "https://svc.test.transltr.io/", checked_at="2020-01-01T00:00:00+00:00"
        )
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, self._smartapi(
            [{"url": "https://svc.ci.transltr.io/", "x-maturity": "staging"}]))})
        sync([self._component()], tmp_path, fetcher=fetcher, max_age=60)
        assert [u for u in fetcher.urls if "svc.test.transltr.io" in u]

    def test_a_rejection_for_a_different_url_is_reprobed(self, tmp_path):
        # The component moved host. The old answer says nothing about the new
        # one, so it must not suppress the probe.
        _Probes(tmp_path).rejected(
            "test", "https://elsewhere.test.transltr.io/", checked_at=now()
        )
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, self._smartapi(
            [{"url": "https://svc.ci.transltr.io/", "x-maturity": "staging"}]))})
        sync([self._component()], tmp_path, fetcher=fetcher, max_age=9999)
        assert [u for u in fetcher.urls if "svc.test.transltr.io" in u]

    def test_a_confirmed_url_survives_being_recorded(self, tmp_path):
        # Once a discovered URL is written into a component file it stops being
        # derived, so this run derives nothing for it. Dropping the old entry
        # would look like the deployment had disappeared.
        _Probes(tmp_path).confirmed("ci", "https://svc.ci.transltr.io/")
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, self._smartapi([]))})
        sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
        after = json.loads(derived_path(tmp_path).read_text())
        assert after["confirmed"]["svc"]["ci"]["url"] == "https://svc.ci.transltr.io/"

    def test_a_rejection_this_run_beats_an_older_confirmation(self, tmp_path):
        # Copilot (suppressed): the carry-forward reinstated a confirmation the
        # same run had just probed and rejected, so a derived deployment stayed
        # published for good once it had been confirmed a single time.
        _Probes(tmp_path).confirmed("ci", "https://svc.ci.transltr.io/")
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, self._smartapi([]))})
        component = _comp(
            "svc",
            identifiers={"infores": "infores:svc"},
            environments={"prod": Deployment(env="prod", url="https://svc.transltr.io/")},
        )
        sync([component], tmp_path, fetcher=fetcher, max_age=0)
        after = json.loads(derived_path(tmp_path).read_text())
        assert "ci" not in after["confirmed"].get("svc", {})
        assert "ci" in after["rejected"]["svc"]

    def test_a_rejection_records_the_infores_the_document_reported(self, tmp_path):
        # The page tells "another component" from "unconfirmed" by this field
        # alone, so a run that stops writing it hides the case the check is for.
        component = _comp(
            "svc",
            identifiers={"infores": "infores:svc"},
            environments={"prod": Deployment(env="prod", url="https://svc.transltr.io/")},
        )
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, self._smartapi([])),
            "https://svc.ci.transltr.io/openapi.json": (200, _openapi("infores:other")),
            "https://svc.test.transltr.io/openapi.json": (200, _openapi(None)),
        })
        sync([component], tmp_path, fetcher=fetcher, max_age=0)
        rejected = json.loads(derived_path(tmp_path).read_text())["rejected"]["svc"]
        assert rejected["ci"]["infores"] == "infores:other"
        assert "infores" in rejected["test"] and rejected["test"]["infores"] is None

    def test_a_rejection_that_predates_infores_is_reprobed(self, tmp_path):
        # Fresh, but it cannot say whether the host named another component.
        _Probes(tmp_path).rejected(
            "test", "https://svc.test.transltr.io/", checked_at=now(),
            status=200, error=None, checked="document",
        )
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, self._smartapi(
            [{"url": "https://svc.ci.transltr.io/", "x-maturity": "staging"}]))})
        sync([self._component()], tmp_path, fetcher=fetcher, max_age=9999)
        assert [u for u in fetcher.urls if "svc.test.transltr.io" in u]

    def test_an_unreadable_derived_file_does_not_stop_the_run(self, tmp_path):
        derived_path(tmp_path).write_text("{not json")
        fetcher = FakeFetcher({SMARTAPI_QUERY: (200, self._smartapi([]))})
        sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
        assert json.loads(derived_path(tmp_path).read_text())["confirmed"] == {}


class TestStillFresh:
    def test_a_recent_check_is_fresh(self):
        assert _still_fresh({"checked_at": now()}, 3600)

    def test_an_old_check_is_not(self):
        assert not _still_fresh({"checked_at": "2020-01-01T00:00:00+00:00"}, 60)

    def test_max_age_zero_never_reuses(self):
        assert not _still_fresh({"checked_at": now()}, 0)

    def test_a_malformed_timestamp_is_not_fresh(self):
        # Re-probing costs a DNS lookup; trusting a bad record costs a wrong page.
        assert not _still_fresh({"checked_at": "yesterday"}, 3600)
        assert not _still_fresh({}, 3600)
        assert not _still_fresh(None, 3600)


def test_sync_writes_derived_json_even_when_nothing_is_found(tmp_path):
    # The dashboard reads this file unconditionally; a missing one would make
    # "nothing was discovered" indistinguishable from "discovery never ran".
    fetcher = FakeFetcher({SMARTAPI_QUERY: (200, json.dumps({"hits": []}).encode())})
    sync([_comp("svc")], tmp_path, fetcher=fetcher, max_age=0)
    assert json.loads(derived_path(tmp_path).read_text()) == {
        "confirmed": {}, "rejected": {}}


class TestCandidatesShareWaveTwo:
    """The conventional hostnames go out in wave two's pool, not after it (#47)."""

    def _smartapi(self, url):
        return _registry([{"_id": "abc", "servers": [{"url": url, "x-maturity": "production"}]}])

    def test_the_candidates_do_not_wait_for_the_endpoints(self, tmp_path):
        # This endpoint answers only once a candidate has been asked for, which
        # a pool started after wave two could never do in time.
        component = _comp("svc", identifiers={
            "smartapi": "abc", "infores": "infores:svc"})
        smartapi = self._smartapi("https://svc.transltr.io/")
        candidate_asked = threading.Event()
        waited = []

        def fetcher(url):
            if url == SMARTAPI_QUERY:
                return 200, smartapi
            if url.startswith("https://svc.test.transltr.io/"):
                candidate_asked.set()
            if url == "https://svc.transltr.io/openapi.json":
                waited.append(candidate_asked.wait(timeout=5))
            return 404, b""

        sync([component], tmp_path, fetcher=fetcher, max_age=0, workers=4)
        assert waited == [True]

    def test_a_confirmed_host_that_can_only_be_probed_is_asked_once(self, tmp_path):
        # Confirmed last run, and its component has since lost the infores
        # that confirmed it, so it is both a known deployment to root-probe
        # and a candidate to root-probe — at the same path. In one pool, two
        # requests would race to write that file.
        _Probes(tmp_path).confirmed("ci", "https://svc.ci.transltr.io/", location="ITRB")
        fetcher = FakeFetcher({
            SMARTAPI_QUERY: (200, self._smartapi("https://svc.transltr.io/"))})
        report = sync([_comp("svc", identifiers={"smartapi": "abc"})], tmp_path,
                      fetcher=fetcher, max_age=0)
        assert fetcher.urls.count("https://svc.ci.transltr.io/") == 1
        assert [f.path for f in report.fetches].count(endpoint_key("root", "svc", "ci")) == 1


def test_one_collector_per_otel_environment():
    # `SyncedData.otel` reads one file per OTEL_ENVIRONMENTS entry, and sync
    # fetches one collector per OTEL_COLLECTORS entry; the two must agree or a
    # collector is fetched and never read, or read and never fetched.
    assert set(OTEL_COLLECTORS) == set(OTEL_ENVIRONMENTS)
