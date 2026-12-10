"""Following the pointers in catalog/components/*.yaml out to their sources.

Writes raw responses under data/sync/ and a manifest recording every fetch it
attempted, including the ones that failed. The dashboard reads that directory;
nothing here renders anything, and nothing here decides what a version *is* —
that judgement lives in cells.py, so it can be tested without a network.

A service being down is data, not an error. The manifest records what
happened and the run still succeeds, because "was this endpoint reachable at
14:05" is exactly the question the dashboard exists to answer.
"""

import json
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .charts import CHART_META_FILES, chart_dirs, chart_meta, unclaimed_charts
from .components import (
    ComponentFile,
    Deployment,
    endpoint_url_in,
    github_repo,
)
from .deployment_records import (
    APP_FILES,
    app_dirs,
    app_matches,
    app_meta,
    safe_app_name,
)
from .deployments import (
    deployments_from_smartapi,
    derive_deployments,
    merge_deployments,
    record_infores,
    smartapi_record_for,
)
from .fetch import (
    DEFAULT_MAX_AGE,
    GITHUB_API_PREFIX,
    Fetcher,
    FetchResult,
    fetch_to,
    http_fetch,
    now,
    probe_to,
)
from .files import (
    chart_commit_path,
    confirmed_hosts,
    deployment_apps_index_path,
    deployment_file_path,
    derived_path,
    endpoint_path,
    helm_file_path,
    helm_index_path,
    infores_catalog_path,
    manifest_fetches,
    manifest_path,
    otel_path,
    read_json,
    read_yaml,
    rejected_hosts,
    releases_path,
    repo_meta_path,
    smartapi_hits,
    smartapi_path,
)

# Parallel fetches. Enough to hide one slow host behind the rest without
# reading as a burst to any one of the services asked.
DEFAULT_WORKERS = 12

SMARTAPI_QUERY = (
    "https://smart-api.info/api/query"
    "?q=tags.name:translator&size=200&meta=1"
    "&fields=info.title,info.version,info.x-translator,info.x-trapi,servers"
    ",_status,_meta,info.description,info.contact,tags"
)
"""Every Translator-tagged SmartAPI record.

`meta=1` is not optional: without it the response carries no `_id` at all, so
records cannot be matched to the smartapi identifiers in the component files.
It is a different parameter from the `_meta` field, which has to be asked for
by name like any other: `_meta.last_updated` is when the registered document
last changed, and it is the only date SmartAPI offers that moves when something
about a component does. `_status.refresh_ts` is not that date — it is when
SmartAPI last polled the API, and it reads as this morning on all 127 records.
"""

OTEL_COLLECTORS = {
    "ci": "https://translator-otel.ci.transltr.io/api/services",
    "test": "https://translator-otel.test.transltr.io/api/services",
    "prod": "https://translator-otel.transltr.io/api/services",
}

GITHUB_RELEASES = "https://api.github.com/repos/{repo}/releases?per_page=100"
"""Every release of one repository, newest first.

The whole list rather than the newest few, because prod routinely runs an
older release than dev does — answer-appraiser's prod is two minor versions
behind its ci — and a release-notes link is worth most for exactly the version
someone is looking at.

ponytail: one page. A repository with more than 100 releases would lose its
oldest, which nothing here has; paginating means following the Link header.
"""

DEVOPS_RAW = (
    "https://raw.githubusercontent.com/helxplatform/translator-devops"
    "/develop/helm/{chart}/{file}"
)
# The three files fetched per claimed chart: `charts.CHART_META_FILES` is the
# one list, keyed by what the matcher calls each.
HELM_FILES = tuple(CHART_META_FILES.values())

DEVOPS_HELM_INDEX = (
    "https://api.github.com/repos/helxplatform/translator-devops"
    "/contents/helm?ref=develop"
)
"""Every chart directory under `helm/`, in one call.

`develop` is both this repository's default branch and the branch ITRB deploys
from. It is named explicitly rather than left to the default so this and
`DEVOPS_RAW` cannot come to mean two different trees.
"""

DEVOPS_CHART_COMMIT = (
    "https://api.github.com/repos/helxplatform/translator-devops"
    "/commits?path=helm/{chart}&per_page=1"
)
"""The last commit touching one chart directory.

It dates the *intent* to deploy, not a deployment: a chart change that was
never rolled out, and a rollout of an unchanged chart, both make it wrong.
Whatever renders it has to say which of the two it is — see FUTURE.md.
"""

DEPLOYMENTS_RAW = (
    "https://raw.githubusercontent.com/NCATSTranslator/translator-deployments"
    "/main/apps/{app}/{file}"
)
"""One file out of one app's directory: `app.yaml` or a level's values file
(`deployment_records.APP_FILES`)."""

DEPLOYMENTS_APPS_INDEX = (
    "https://api.github.com/repos/NCATSTranslator/translator-deployments"
    "/contents/apps?ref=main"
)
"""Every app directory under `apps/`, in one call.

The repository keeps no list of its apps on purpose (its helmfile reads the
directory), so the listing is the only index there is. `main` is named here
and in `DEPLOYMENTS_RAW` for the reason `develop` is above; maturity levels
are files in that repository, not branches.
"""

GITHUB_REPO_META = "https://api.github.com/repos/{repo}"
"""One repository's own metadata — description, default branch, `pushed_at`,
archived, licence, topics. A second call per repository, keyed the same way the
release lists are so the three shepherds still cost one between them."""

INFORES_CATALOG = (
    "https://raw.githubusercontent.com/biolink/information-resource-registry"
    "/main/infores_catalog.yaml"
)
"""The Biolink information-resource registry, as the one YAML file it ships as.

Verified with `curl -sI` on 2026-09-02: 200 on the `main` branch at that path.
`raw.githubusercontent.com`, so it spends nothing from the API budget below.
"""


@dataclass
class SyncReport:
    started_at: str = ""
    finished_at: str = ""
    fetches: list[FetchResult] = field(default_factory=list)

    @property
    def succeeded(self) -> int:
        return sum(1 for f in self.fetches if f.ok)

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "counts": {
                "attempted": len(self.fetches),
                "succeeded": self.succeeded,
                "cached": sum(1 for f in self.fetches if f.cached),
                "failed": len(self.fetches) - self.succeeded,
            },
            "fetches": [asdict(f) for f in self.fetches],
        }


def _record_for(
    component: ComponentFile, by_smartapi: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """The registry record the page will attach to this component, or `{}`.

    `smartapi_record_for`, the same lookup `build_rows` makes: by recorded id,
    or by infores where exactly one record claims it. Looking up by id alone
    here left the infores-matched components — dogpark-tier-0 among them —
    showing registered deployments that sync never fetched or probed.
    """
    record, _, _ = smartapi_record_for(component, list(by_smartapi.values()))
    return record or {}


def _plan_endpoint_fetches(
    components: Iterable[ComponentFile],
    by_smartapi: dict[str, dict[str, Any]],
    derived: dict[str, dict[str, Deployment]],
    root: Path,
) -> list[tuple[str, Path]]:
    """Every (url, destination) for the OpenAPI and status endpoints.

    A host confirmed by an earlier run's derived probe (`derived`) gets its
    `/status` only. Its OpenAPI document is fetched by this run's
    `_confirm_derived`, which re-derives and re-checks it into the same file,
    and two fetches of one path in one pool would race to write it.
    """
    jobs: list[tuple[str, Path]] = []
    for component in components:
        registered = deployments_from_smartapi(_record_for(component, by_smartapi))
        known = merge_deployments(component, registered)
        deployments = merge_deployments(
            component, registered, derived.get(component.id, {})
        )
        for env, deployment in deployments.items():
            kinds = ("openapi", "status") if env in known else ("status",)
            for kind in kinds:
                url = endpoint_url_in(component, deployment, kind)
                if url:
                    jobs.append((url, endpoint_path(root, kind, component.id, env)))
    return jobs


def _plan_root_probes(
    components: Iterable[ComponentFile],
    by_smartapi: dict[str, dict[str, Any]],
    derived: dict[str, dict[str, Deployment]],
    root: Path,
) -> list[tuple[str, Path]]:
    """Every (url, destination) for the deployment URLs themselves.

    One per deployment, whichever way we came to know about it — recorded in
    the component file, declared in a registry record, or confirmed by an
    earlier run's probe of a conventional hostname. Deliberately not per
    endpoint: this asks whether a *host* is answering, which is a different
    question from whether it serves an API document, and the two were being
    answered with one number.

    The gap it closes: the four UI deployments record `openapi: null`, so
    nothing was ever fetched for them and the page reported them as not
    reachable with no HTTP status beside it — a claim about four hosts that
    were up the whole time, made on the strength of never having asked.

    `probe_to`, not `fetch_to`: what these hosts answer with is HTML, and the
    manifest wants the attempt while `data/sync/` does not want the page.
    """
    jobs: list[tuple[str, Path]] = []
    for component in components:
        deployments = merge_deployments(
            component,
            deployments_from_smartapi(_record_for(component, by_smartapi)),
            derived.get(component.id, {}),
        )
        for env, deployment in deployments.items():
            jobs.append(
                (deployment.url, endpoint_path(root, "root", component.id, env))
            )
    return jobs


def _confirmed_deployments(
    previous: dict[str, Any],
) -> dict[str, dict[str, Deployment]]:
    """The previous run's confirmed derived hosts, as Deployments.

    Read from last run's `derived.json`, because the root probes and the
    candidate probes go out together in wave two and a host confirmed last run
    is a host worth contacting this run. This run's own confirmations land in
    `derived.json` at the end and are probed by the next sync — a root probe
    cannot wait on a confirmation sharing its pool, and probing the same host a
    second time after the pool to close that one-run gap would cost every
    deployment a second request.
    """
    return {
        cid: {
            env: Deployment(env=env, url=spec["url"], location=spec.get("location"))
            for env, spec in envs.items()
        }
        for cid, envs in confirmed_hosts(previous).items()
    }


# What one sync spends from GitHub's API budget, and why it is close to the
# floor: 1 chart index + 1 apps listing + ~19 repository descriptions + ~6
# chart commits + ~20 release lists ≈ 47 calls. That fits under the 60-an-hour unauthenticated
# ceiling once, and is nothing against the 5000 a GITHUB_TOKEN raises it to
# (see `fetch._headers`). Every planner below is keyed by the thing being
# fetched rather than by the component asking for it, which is what keeps the
# count at the number of distinct answers -- the three shepherds share a
# repository and a chart, and pay for one of each between them. Everything else
# this module fetches is raw.githubusercontent.com or a public API, and costs
# nothing here.
#
# A run that runs out of budget loses facts, not the run: a 403 is recorded
# like any other status, named in the wave-one summary, and picked up by the
# next sync.


def _source_repos(components: Iterable[ComponentFile]) -> list[str]:
    """Every distinct source repository, as `owner/name`, sorted.

    Planners are keyed by the repository rather than by the component, because
    three shepherd components share one repository and fetching it three times
    would spend three of GitHub's sixty hourly calls on the same answer. The
    `github_repo` rule also rejects a `helm-chart` URL, which names a path
    *inside* translator-devops: that repository is the devops team's, not this
    component's.
    """
    return sorted(
        {repo for c in components if (repo := github_repo(c.repository("source")))}
    )


def _plan_release_fetches(
    components: Iterable[ComponentFile], root: Path
) -> list[tuple[str, Path]]:
    """Every (url, destination) for a source repository's GitHub releases."""
    return [
        (GITHUB_RELEASES.format(repo=repo), releases_path(root, repo))
        for repo in _source_repos(components)
    ]


def _plan_chart_fetches(
    components: Iterable[ComponentFile], root: Path
) -> list[tuple[str, Path]]:
    """Every (url, destination) for a component's Helm chart files.

    Keyed by the chart rather than by the component, the same way
    `_plan_release_fetches` is keyed by the repository. Three shepherd
    components share one chart, and the loop this replaced scheduled all three
    -- eighteen requests for fifteen files, with three threads in the same pool
    writing one destination at once. GitHub's raw host is not rate-limited the
    way the API is, so the cost was the race, not the budget.
    """
    return [
        (DEVOPS_RAW.format(chart=chart, file=name), helm_file_path(root, chart, name))
        for chart in _claimed_charts(components)
        for name in HELM_FILES
    ]


def _claimed_charts(components: Iterable[ComponentFile]) -> list[str]:
    """Every chart a component file claims, sorted and deduped.

    Read through `helm_charts` rather than `helm_chart`, which is the first of
    them: a component deployed by a web server chart and a loader chart records
    both, and planning only the first would cache half of it.
    """
    return sorted({chart for c in components for chart in c.helm_charts})


def _plan_repo_meta(
    components: Iterable[ComponentFile], root: Path
) -> list[tuple[str, Path]]:
    """Every (url, destination) for a source repository's own metadata."""
    return [
        (GITHUB_REPO_META.format(repo=repo), repo_meta_path(root, repo))
        for repo in _source_repos(components)
    ]


def _chart_names(root: Path) -> list[str]:
    """Chart directory names from the cached index, tolerating its absence."""
    return chart_dirs(read_json(helm_index_path(root)))


def _plan_index_chart_fetches(
    root: Path, planned: Iterable[Path] = ()
) -> list[tuple[str, Path]]:
    """A `Chart.yaml` for every chart the index named, minus the ones planned.

    Chart.yaml is the cheap half of a chart — a name, a version, an appVersion,
    a description — and it is raw, not API-budgeted, so it is worth having for
    all fifty charts including the forty-odd no component claims: that list is
    the answer to "what else is deployed from translator-devops". `values.yaml`
    and `ncats-images-meta.yaml` stay in `_plan_chart_fetches`, claimed charts
    only, so the cache stays proportional to what the page can show.

    Deduped on the destination rather than the chart name, because that is what
    the collision would be: two jobs in one pool writing one file, which is the
    race `_plan_chart_fetches` was keyed by chart to end.
    """
    already = set(planned)
    jobs = []
    for chart in _chart_names(root):
        destination = helm_file_path(root, chart, "Chart.yaml")
        if destination not in already:
            jobs.append(
                (DEVOPS_RAW.format(chart=chart, file="Chart.yaml"), destination)
            )
    return jobs


def _claimed_apps(components: Iterable[ComponentFile]) -> list[str]:
    """Every translator-deployments app a component file records, sorted and
    deduped.

    Names that are not one safe directory name are left out: the schema
    refuses them in a real file, and this is what keeps a hand-built
    component from planning a fetch outside `deployments/apps/`.
    """
    return sorted(
        {app for c in components for app in c.deployment_apps if safe_app_name(app)}
    )


def _plan_app_fetches(
    components: Iterable[ComponentFile], root: Path
) -> list[tuple[str, Path]]:
    """Every (url, destination) for a recorded app's four files.

    Wave one, like the claimed charts: a recorded app's files depend on
    nothing but the component file, so a throttled listing call still leaves
    the page its records. All four come from the raw host and cost nothing
    against the API budget. Keyed by app, so components sharing one pay once.
    """
    return [
        (DEPLOYMENTS_RAW.format(app=app, file=name), deployment_file_path(root, app, name))
        for app in _claimed_apps(components)
        for name in APP_FILES.values()
    ]


def _apps_index(root: Path) -> list[Any] | None:
    """The cached `apps/` listing, or None when there is none to read.

    None and an empty list are different answers, and the summary says so: a
    listing that could not be read means "not checked", where an empty one
    would mean every recorded app has gone.
    """
    index = read_json(deployment_apps_index_path(root))
    return index if isinstance(index, list) else None


def _app_names(root: Path) -> list[str]:
    """App directory names from the cached listing, tolerating its absence."""
    return app_dirs(_apps_index(root))


def _plan_index_app_fetches(
    root: Path, planned: Iterable[Path] = ()
) -> list[tuple[str, Path]]:
    """An `app.yaml` for every app the listing named, minus the ones planned.

    `app.yaml` is what `deployment_records.app_matches` reads to say which
    component an unrecorded app looks like. The values files stay in
    `_plan_app_fetches`, recorded apps only: nothing shows an unrecorded
    app's pins, so its environment configuration is never cached at all.
    Deduped on the destination, as `_plan_index_chart_fetches` is.
    """
    already = set(planned)
    jobs = []
    for app in _app_names(root):
        destination = deployment_file_path(root, app, APP_FILES["app"])
        if destination not in already:
            jobs.append(
                (DEPLOYMENTS_RAW.format(app=app, file=APP_FILES["app"]), destination)
            )
    return jobs


def _cached_app_meta(root: Path, apps: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Every cached app, in the shape `deployment_records.app_matches` reads."""
    def read_file(app: str, name: str) -> dict[str, Any] | None:
        return read_yaml(deployment_file_path(root, app, name))

    return {app: app_meta(read_file, app) for app in apps}


def _plan_chart_commits(
    components: Iterable[ComponentFile], root: Path
) -> list[tuple[str, Path]]:
    """The last commit touching each claimed chart's directory.

    Claimed charts only: this one is an API call each, unlike the raw
    `Chart.yaml` fetches, and only a component that records a chart has a row
    the date can be shown on. Keyed by chart, so the three shepherds cost one
    call between them.
    """
    return [
        (
            DEVOPS_CHART_COMMIT.format(chart=chart),
            chart_commit_path(root, chart),
        )
        for chart in _claimed_charts(components)
    ]


def _chart_totals(
    components: Iterable[ComponentFile], root: Path
) -> tuple[int, int]:
    """(charts in translator-devops, distinct charts the component files claim).

    The second is not "how many components record a chart": three shepherds
    share one. Which of the remaining charts belong to which component is a
    different question, needing evidence out of the chart files themselves, and
    it is deliberately not answered here — this pair says only how much of the
    chart repository is currently accounted for.
    """
    return (
        len(_chart_names(root)),
        len(_claimed_charts(components)),
    )


def _cached_chart_meta(root: Path, charts: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Every cached chart, in the shape `charts.chart_matches` reads.

    The same three files `HELM_FILES` fetches, keyed by what the matcher calls
    them rather than by filename — `CHART_META_FILES` owns that vocabulary, so
    this and the dashboard's own reader cannot come to disagree about it.

    Most charts have only a `Chart.yaml`: `values.yaml` and
    `ncats-images-meta.yaml` are fetched for claimed charts only. A missing or
    malformed file is None, which is a rule that cannot fire rather than an
    error — this runs at the end of a sync to print two lines, and it must not
    be able to fail a run that has already fetched everything.
    """
    def read_file(chart: str, name: str) -> dict[str, Any] | None:
        return read_yaml(helm_file_path(root, chart, name))

    return {chart: chart_meta(read_file, chart) for chart in charts}


def _previous_urls(root: Path) -> dict[str, str]:
    """What each cached file was last fetched from, per the previous manifest.

    `fetch_to` judges freshness by the destination's mtime, which is blind to
    the URL having changed underneath it. Adding a field to SMARTAPI_QUERY
    would otherwise leave a perfectly fresh smartapi.json that was fetched to
    answer a different question, and the new field would appear to be missing
    upstream until someone thought to run --force.
    """
    return {
        path: fetch["url"]
        for path, fetch in manifest_fetches(read_json(manifest_path(root))).items()
        if fetch.get("url")
    }


def _read_derived(root: Path) -> dict[str, Any]:
    """The previous run's derived.json, tolerating absence or an older shape."""
    loaded = read_json(derived_path(root))
    return loaded if isinstance(loaded, dict) else {}


def _still_fresh(record: dict[str, Any] | None, max_age: int) -> bool:
    """True if a recorded check is recent enough to reuse."""
    if not record or max_age <= 0:
        return False
    try:
        checked = datetime.fromisoformat(record["checked_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return datetime.now(UTC) - checked < timedelta(seconds=max_age)


def _confirmation_url(component: ComponentFile, candidate: Deployment) -> str | None:
    """The document that can confirm a candidate, or None if only a root probe can.

    Checking an answer needs an infores to check it against and an OpenAPI
    document to read one from; without both, the address can only be probed.
    """
    return endpoint_url_in(component, candidate, "openapi") if component.infores else None


def _confirm_derived(
    component: ComponentFile,
    candidate: Deployment,
    fetcher: Fetcher,
    root: Path,
    max_age: int,
    *,
    age_for: Callable[[str, Path], int] | None = None,
) -> tuple[FetchResult | None, bool, str | None]:
    """Contact a derived host, and keep it only if it is really this component.

    Returns what the request was, whether it confirmed the candidate, and the
    infores the answer reported: None where it reported none, or was never
    asked for one. The first two are separate because they answer different
    questions: the manifest records every request this run made, and a probe
    that reached a host and was turned away is still a request. Returning only
    the accepted ones is how the manifest came to under-report its own
    attempts.

    A 200 alone is not enough. Hostnames in one namespace can and do resolve to
    something adjacent, so where the component records an infores the document
    has to report the same one. That check is the difference between
    discovering a deployment and guessing at one, and it is why these URLs can
    be believed without a human confirming each.

    Where there is no recorded infores there is nothing to check against, and
    the candidate is dropped: an unverifiable guess is worth less than a gap.
    The address is still contacted, with a root probe rather than a document
    fetch, and the outcome recorded on the rejection — because "there is no
    such host" and "we never looked" are different gaps and only the first is
    a finding. Six of the ten candidates this repository derives fall in here,
    and they were the six the page could say nothing about.

    `age_for` is `sync`'s cache rule: a cached file counts only if the
    previous run fetched it from this same URL. A candidate whose derived
    hostname changed would otherwise be judged on the document its old
    hostname served, and accepted or rejected on someone else's evidence.
    """
    def age(url: str, destination: Path) -> int:
        return age_for(url, destination) if age_for else max_age

    url = _confirmation_url(component, candidate)
    if not url:
        # Nothing to check an answer against — no infores, or no OpenAPI
        # document to ask for one. Probe the root so the rejection carries a
        # verdict, and reject it whatever comes back: an unverifiable 200 is
        # exactly the guess this function exists not to make.
        probed = endpoint_path(root, "root", component.id, candidate.env)
        return (
            probe_to(
                candidate.url, probed, fetcher,
                max_age=age(candidate.url, probed), root=root,
            ),
            False,
            None,
        )
    destination = endpoint_path(root, "openapi", component.id, candidate.env)
    result = fetch_to(
        url, destination, fetcher, max_age=age(url, destination), root=root)
    if not result.ok:
        return result, False, None
    # A guessed hostname answers with whatever it likes — a JSON array, or
    # `{"info": null}` — and `record_infores` checks every level, so one
    # unlucky candidate cannot end the whole sync.
    reported = record_infores(read_json(destination))
    if reported != component.infores:
        # Answered, but not as this component. Drop the body so a later run
        # does not read it as though it were.
        destination.unlink(missing_ok=True)
        return result, False, reported
    return result, True, reported


def _plan_derived_probes(
    components: list[ComponentFile],
    by_smartapi: dict[str, dict[str, Any]],
    previous: dict[str, Any],
    max_age: int,
) -> tuple[list[tuple[ComponentFile, str, Deployment]], dict[str, dict[str, Any]]]:
    """The environments nobody registered, as candidates to probe.

    ITRB's hostnames follow a convention, so knowing one tells us where to look
    for the others — answer-appraiser registers only production but is deployed
    to ci and test as well. The candidates are derived from wave one's registry
    answer and nothing later, which is why they can go out in wave two's pool.

    Returns the candidates to probe as (component, env, candidate), and the
    fresh rejections carried forward instead of being probed again.
    """
    rejected_before = rejected_hosts(previous)
    rejected: dict[str, dict[str, Any]] = {}
    pending = []
    for component in components:
        known = merge_deployments(
            component, deployments_from_smartapi(_record_for(component, by_smartapi))
        )
        for env, candidate in derive_deployments(known).items():
            stale = rejected_before.get(component.id, {}).get(env)
            if (
                _still_fresh(stale, max_age)
                and stale.get("url") == candidate.url
                and not _predates_infores(stale)
            ):
                # Most candidates are hostnames that do not resolve, and there
                # are nine of those for every one that does. Re-probing them
                # every run buys nothing: carry the answer forward until it is
                # as stale as anything else we cache.
                rejected.setdefault(component.id, {})[env] = stale
                continue
            pending.append((component, env, candidate))
    return pending, rejected


def _predates_infores(rejection: dict[str, Any]) -> bool:
    """A document that answered, rejected before the verdict recorded its infores.

    Without `infores` the page cannot tell a host serving another component
    from one serving a document that names nobody, and reads it as the weaker
    "unconfirmed". One more request settles it, so it is re-probed rather than
    carried forward until it goes stale.
    """
    return (
        rejection.get("checked") == "document"
        and rejection.get("status") == 200
        and "infores" not in rejection
    )


def _root_probed_candidates(
    pending: list[tuple[ComponentFile, str, Deployment]], root: Path
) -> set[Path]:
    """Where the candidates that can only be root-probed save their probe.

    The same path wave two's root probe uses for a host confirmed on an earlier
    run, which a candidate can also be — a component that has since lost its
    infores, or recorded `openapi: null`, is re-derived and root-probed. One request answers both questions,
    and two in one pool would race to write one file.
    """
    return {
        endpoint_path(root, "root", component.id, env)
        for component, env, candidate in pending
        if _confirmation_url(component, candidate) is None
    }


def _record_derived(
    confirmed: list[
        tuple[ComponentFile, str, Deployment, tuple[FetchResult | None, bool, str | None]]
    ],
    rejected: dict[str, dict[str, Any]],
    previous: dict[str, Any],
    root: Path,
    echo: Callable[[str], None],
) -> list[FetchResult]:
    """Record what the candidate probes found, and write `derived.json`.

    Each candidate is believed only if it reported the component's own infores
    (`_confirm_derived`). Returns every request the probes made, for the
    manifest.
    """
    confirmed_before = confirmed_hosts(previous)
    results: list[FetchResult] = []
    derived: dict[str, dict[str, Any]] = {}
    for component, env, candidate, (result, accepted, reported) in confirmed:
        url = _confirmation_url(component, candidate)
        # Every request, not every success: nine of these hostnames do not
        # resolve, and a manifest that leaves them out is one that cannot
        # be used to ask what this run actually did.
        if result is not None:
            results.append(result)
        if not accepted:
            # How it was turned away, not just that it was. A hostname that
            # does not resolve and a host that answers as something else
            # are both "not confirmed" and they are not the same finding —
            # the first says there is nothing there, the second says there
            # is, and it belongs to somebody else. Recorded here rather
            # than left to be read out of the manifest, because a rejection
            # is carried forward for as long as it is fresh and the
            # manifest entry that explained it is not.
            rejected.setdefault(component.id, {})[env] = {
                "url": candidate.url,
                "checked_at": now(),
                "status": result.status if result else None,
                "error": result.error if result else None,
                # Which question was asked, because a 200 means two
                # different things depending on it. To a document check, a
                # 200 reporting somebody else's infores is evidence the
                # host belongs to another service. To a root probe -- all
                # this component had, having no infores to check against --
                # a 200 is only "something answers here", and calling that
                # another service would be inventing the finding the check
                # exists to make.
                "checked": "document" if url else "root",
                # And what the document said it was. Only a document that
                # names somebody else's infores is evidence of another
                # service: NameRes serves an OpenAPI document with no
                # infores in it at all, and that settles nothing.
                "infores": reported,
            }
            continue
        derived.setdefault(component.id, {})[env] = {
            "url": candidate.url, "location": candidate.location,
        }
    if confirmed:
        found = sum(len(envs) for envs in derived.values())
        echo(f"  {found} confirmed by the infores they report")
    # Carry forward anything confirmed earlier whose candidate was not re-derived
    # this run — a URL recorded in a component file stops being derived, and
    # dropping it here would look like the deployment had disappeared.
    #
    # Not the ones this run probed and rejected, though: those were asked and
    # answered, and reinstating them would publish a derived deployment forever
    # on the strength of one confirmation, however long ago it stopped being
    # true. A rejection is the newer fact.
    for cid, envs in confirmed_before.items():
        for env, spec in envs.items():
            if env in rejected.get(cid, {}):
                continue
            derived.setdefault(cid, {}).setdefault(env, spec)
    derived_path(root).write_text(
        json.dumps({"confirmed": derived, "rejected": rejected}, indent=2) + "\n",
        encoding="utf-8",
    )
    return results


# The one `unknown.yaml` status that means nobody has looked at a chart yet.
# Every other status (catalog/README.md lists them) records a decision, and
# `retired` is the one that says the chart is confirmed out of use.
UNREVIEWED = "unattributed"
# Reviewed, and waiting on a maintainer's decision; named in the summary.
NEEDS_DECISION = "needs-decision"


def chart_reviews(path: Path) -> dict[str, str] | None:
    """The `helm_charts:` section of catalog/unknown.yaml, as chart → status.

    None when the file is missing or is not YAML, so the command can say so
    rather than call every chart unreviewed. Entries without a name are
    skipped: the schema test in tests/test_component_files.py is what catches
    those, and a summary line is the wrong place to fail on them.
    """
    loaded = read_yaml(path)
    if loaded is None:
        return None
    return {
        entry["name"]: str(entry.get("status") or UNREVIEWED)
        for entry in loaded.get("helm_charts") or []
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
    }


def _echo_matching_summary(
    components: list[ComponentFile],
    root: Path,
    by_smartapi: dict[str, dict[str, Any]],
    echo: Callable[[str], None],
    reviews: dict[str, str] | None = None,
) -> None:
    """The lines that say what this sync could not attribute.

    Printed even at zero, unlike the throttling warning: "no chart is
    unaccounted for" is a finding, and a line that appears only on bad news
    reads as a missing check on the good day.

    translator-devops holds dozens of charts no component claims, most of
    them old, so listing them all every run buried the one that mattered.
    `unknown.yaml` records what has been decided about each (`reviews`),
    and only the charts nobody has looked at are named: a new one upstream,
    or one still `unattributed`. The page never lists them; this is a
    maintainer's warning, not a finding to publish.

    `reviews` of None means nobody passed the file, and the three chart lines
    say "not checked" rather than reading it as empty: an empty file would
    name every unclaimed chart as unreviewed and none as gone, a summary
    `sync-components` never prints. `sync-components` refuses to run without
    the file, and `tools/replay_sync.py` passes it.
    """
    if reviews is None:
        for prefix in ("Helm charts not yet reviewed",
                       "Helm charts reviewed in catalog/unknown.yaml",
                       "catalog/unknown.yaml charts no longer in translator-devops"):
            echo(f"{prefix}: not checked, no unknown.yaml given")
    else:
        _echo_chart_reviews(components, root, reviews, echo)

    hits = list(by_smartapi.values())
    suggestions = []
    for component in components:
        # `smartapi_record_for` matches by infores only where the file records
        # no id: a component that records one has already been matched by it,
        # and a recorded id missing from the registry is a different finding —
        # that one belongs in the record, not in a list of pointers to add.
        record, matched_by, _ = smartapi_record_for(component, hits)
        if matched_by == "infores" and record:
            title = (record.get("info") or {}).get("title") or record.get("_id")
            suggestions.append(f"{component.id} ← {title}")
    echo(
        "SmartAPI records matching a component by infores that records no id: "
        f"{len(suggestions)}"
        + (f" ({', '.join(suggestions)})" if suggestions else "")
    )


def _echo_app_summary(
    components: list[ComponentFile], root: Path, echo: Callable[[str], None]
) -> None:
    """The lines about NCATSTranslator/translator-deployments.

    Three, printed even at zero. The middle one is the reason the listing is
    fetched at all: an app no component file records, beside the component it
    looks like and why, is a component that has just moved, and recording it
    is one `identifiers.deployment_app` line in that file. Nothing but that
    line puts an app on the page (`deployment_records.app_matches` says why),
    and an unrecorded app fails nothing: the repository is not yet what ITRB
    deploys from, and a new directory there must not be able to stop a build.

    One line instead when there is no listing to read, since "not checked"
    is all that can be said.
    """
    if _apps_index(root) is None:
        echo("Apps in translator-deployments: not checked, no apps listing was read")
        return
    names = _app_names(root)
    recorded = _claimed_apps(components)
    echo(
        f"Apps in translator-deployments: {len(names)}; "
        f"recorded by component files: {len(recorded)}"
    )

    matched = app_matches(names, _cached_app_meta(root, names), components)
    suggestions = [
        f"{app} → {', '.join(match['components'])} "
        f"({match['confidence']}: {match['evidence']})"
        if match["components"] else f"{app} → no component suggested"
        for app, match in matched.items()
        if match["confidence"] != "recorded"
    ]
    echo(
        f"translator-deployments apps no component file records: {len(suggestions)}"
        + (f" ({'; '.join(suggestions)})" if suggestions else "")
    )

    missing = [app for app in recorded if app not in names]
    echo(
        "Apps recorded in component files but not in translator-deployments: "
        f"{len(missing)}" + (f" ({', '.join(missing)})" if missing else "")
    )


def _echo_chart_reviews(
    components: list[ComponentFile],
    root: Path,
    reviews: dict[str, str],
    echo: Callable[[str], None],
) -> None:
    """The summary's three chart lines, read against `unknown.yaml`."""
    names = _chart_names(root)
    unclaimed = unclaimed_charts(names, _cached_chart_meta(root, names), components)
    new = [name for name in unclaimed if name not in reviews]
    unattributed = [name for name in unclaimed if reviews.get(name) == UNREVIEWED]
    parts = []
    if new:
        parts.append(f"not in catalog/unknown.yaml: {', '.join(new)}")
    if unattributed:
        parts.append(f"{UNREVIEWED} in catalog/unknown.yaml: {', '.join(unattributed)}")
    echo(
        f"Helm charts not yet reviewed: {len(new) + len(unattributed)}"
        + (f" ({'; '.join(parts)})" if parts else "")
    )

    # Counted by status. `needs-decision` is reviewed — someone knows what the
    # chart is — but is waiting on a maintainer, so its charts are named as
    # well: counted alone, a decision nobody takes drops out of sight.
    reviewed = Counter(
        reviews[name] for name in unclaimed
        if name in reviews and reviews[name] != UNREVIEWED
    )
    waiting = [name for name in unclaimed if reviews.get(name) == NEEDS_DECISION]

    tallies = [
        f"{n} {status}" + (f": {', '.join(waiting)}" if status == NEEDS_DECISION else "")
        for status, n in sorted(reviewed.items())
    ]
    echo(
        f"Helm charts reviewed in catalog/unknown.yaml: {sum(reviewed.values())}"
        + (f" ({'; '.join(tallies)})" if tallies else "")
    )

    # An entry whose chart has left the index: retire it, or delete it if
    # it never existed. Not judged without an index, since a throttled or
    # failed fetch would make every entry look gone.
    if names:
        gone = sorted(
            name for name, status in reviews.items()
            if name not in names and status != "retired"
        )
        echo(
            f"catalog/unknown.yaml charts no longer in translator-devops: {len(gone)}"
            + (f" ({', '.join(gone)})" if gone else "")
        )
    else:
        echo("catalog/unknown.yaml charts no longer in translator-devops: "
             "not checked, no chart index this run")


def sync(
    components: list[ComponentFile],
    root: Path,
    *,
    fetcher: Fetcher = http_fetch,
    max_age: int = DEFAULT_MAX_AGE,
    workers: int = DEFAULT_WORKERS,
    echo: Callable[[str], None] = lambda _: None,
    reviews: dict[str, str] | None = None,
) -> SyncReport:
    """Fetch everything the component files point at, into `root`.

    Runs in two waves because the second depends on the first: SmartAPI is
    what tells us which environments most components have and the chart index
    is what tells us which charts exist, so neither the per-endpoint fetches
    nor the per-chart ones can be planned until wave one has landed.

    1. Wave one waits on nothing: the SmartAPI registry, the OpenTelemetry
       collectors, the infores catalog, the chart index, the claimed charts'
       files and last commits, each source repository's releases and
       description, and the translator-deployments apps listing with the
       recorded apps' files.
    2. Wave two waits on wave one and nothing else, so it all goes out in one
       pool: the OpenAPI and `/status` endpoints the registry and the
       component files point at, a `Chart.yaml` for every chart the index
       names, an `app.yaml` for every app the listing names, a root probe of
       every known deployment, and the conventional
       `transltr.io` hosts nobody registered — each believed only if it
       reports the component's own infores. What it confirms is probed by the
       next run (`_confirmed_deployments`).

    Then the run writes `derived.json`, prints the chart, app and matching
    summaries, and writes the manifest.
    """
    report = SyncReport(started_at=now())
    root.mkdir(parents=True, exist_ok=True)

    previous_urls = _previous_urls(root)

    def age_for(url: str, destination: Path) -> int:
        recorded = previous_urls.get(str(destination.relative_to(root)))
        # Cached, but fetched from somewhere else: not an answer to this run's
        # question, however recent it is.
        return 0 if recorded is not None and recorded != url else max_age

    def run_all(
        *groups: tuple[list[tuple[str, Path]], Callable[..., FetchResult]],
        pool: ThreadPoolExecutor | None = None,
    ) -> list[FetchResult]:
        """Several groups of jobs in one pool, each with its own writer.

        The writer is `fetch_to` or `probe_to` — the same pool, the same
        freshness rule and the same manifest, differing only in what lands on
        disk. Grouped rather than run one list after another so a wave stays
        one wave: the root probes and the endpoint fetches wait on the same
        registry answer and on nothing else, and two sequential pools would
        pay the slowest host's latency twice for no reason. Pass `pool` to share
        one with other work, as wave two does with the candidate probes.
        """
        planned = [(url, dest, do) for jobs, do in groups for url, dest in jobs]
        if not planned:
            return []
        if pool is None:
            with ThreadPoolExecutor(max_workers=workers) as own:
                return run_all(*groups, pool=own)
        results = list(
            pool.map(
                lambda job: job[2](
                    job[0], job[1], fetcher,
                    max_age=age_for(job[0], job[1]), root=root,
                ),
                planned,
            )
        )
        report.fetches.extend(results)
        return results

    def run(jobs: list[tuple[str, Path]]) -> list[FetchResult]:
        return run_all((jobs, fetch_to))

    # Wave one: the registries, the catalogue, the charts, the chart index, the
    # release lists and the repository descriptions. None of these depends on
    # any of the others, so they go out together.
    release_jobs = _plan_release_fetches(components, root)
    repo_jobs = _plan_repo_meta(components, root)
    chart_jobs = _plan_chart_fetches(components, root)
    commit_jobs = _plan_chart_commits(components, root)
    app_jobs = _plan_app_fetches(components, root)
    echo(
        "Fetching the SmartAPI registry, the OpenTelemetry collectors, the "
        "infores catalog, the chart index, the translator-deployments apps "
        f"listing, {len(release_jobs)} GitHub release lists and "
        f"{len(repo_jobs)} repository descriptions ..."
    )
    registry_jobs = [(SMARTAPI_QUERY, smartapi_path(root))]
    registry_jobs += [
        (url, otel_path(root, env)) for env, url in OTEL_COLLECTORS.items()
    ]
    registry_results = run(
        registry_jobs
        + [
            (INFORES_CATALOG, infores_catalog_path(root)),
            (DEVOPS_HELM_INDEX, helm_index_path(root)),
        ]
        + chart_jobs
        + commit_jobs
        + repo_jobs
        + release_jobs
        # Last, so a manifest from before this source existed and one from
        # after differ only by entries added at the end.
        + [(DEPLOYMENTS_APPS_INDEX, deployment_apps_index_path(root))]
        + app_jobs
    )
    throttled = sum(
        1
        for result in registry_results
        if result.url.startswith(GITHUB_API_PREFIX) and result.status in (403, 429)
    )
    if throttled:
        # Silence here would look like "these repositories have no releases",
        # "this chart has never been committed to" and "there is no such
        # repository" — three findings, none of them true.
        echo(
            f"  {throttled} GitHub API calls were rate-limited — set "
            f"GITHUB_TOKEN to raise the hourly limit. This run shows fewer "
            f"facts; the next one picks them up"
        )

    by_smartapi = {}
    registry = smartapi_path(root)
    if registry.exists():
        # Several Translator hosts answer 200 with an HTML error page, and this
        # file is whatever came back. Parsing it in the open would end the run
        # after the registries, the charts and the release lists had all
        # succeeded — the opposite of "a service being down is data".
        payload = read_json(registry)
        if not isinstance(payload, dict):
            echo("  smartapi.json is not a registry response — continuing without it")
        by_smartapi = smartapi_hits(payload)
        echo(f"  {len(by_smartapi)} SmartAPI records")

    # Wave two: the endpoints those registries point at, a Chart.yaml for
    # every chart the index just named, the deployment roots, and the
    # conventional hostnames nobody registered. None could be planned before
    # wave one landed and none waits on another, so they go out in one pool.
    previous = _read_derived(root)
    confirmed_earlier = _confirmed_deployments(previous)
    endpoint_jobs = _plan_endpoint_fetches(
        components, by_smartapi, confirmed_earlier, root
    )
    index_chart_jobs = _plan_index_chart_fetches(
        root, [destination for _, destination in chart_jobs]
    )
    index_app_jobs = _plan_index_app_fetches(
        root, [destination for _, destination in app_jobs]
    )
    pending, rejected = _plan_derived_probes(components, by_smartapi, previous, max_age)
    candidate_roots = _root_probed_candidates(pending, root)
    root_jobs = [
        job
        for job in _plan_root_probes(components, by_smartapi, confirmed_earlier, root)
        if job[1] not in candidate_roots
    ]
    echo(
        f"Fetching {len(endpoint_jobs)} component endpoints, "
        f"{len(index_chart_jobs)} unclaimed charts and "
        f"{len(index_app_jobs)} unrecorded apps, and probing "
        f"{len(root_jobs)} deployment roots ..."
    )
    if rejected:
        skipped = sum(len(envs) for envs in rejected.values())
        echo(f"  {skipped} hostnames already known not to resolve")
    if pending:
        echo(f"Probing {len(pending)} conventional hostnames ...")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        probing = [
            pool.submit(
                _confirm_derived, component, candidate, fetcher, root, max_age,
                age_for=age_for,
            )
            for component, _, candidate in pending
        ]
        run_all(
            (endpoint_jobs + index_chart_jobs + index_app_jobs, fetch_to),
            (root_jobs, probe_to),
            pool=pool,
        )
        confirmed = [
            (component, env, candidate, future.result())
            for (component, env, candidate), future in zip(pending, probing)
        ]
    report.fetches.extend(_record_derived(confirmed, rejected, previous, root, echo))

    # How much of the chart repository the component files account for. Two
    # numbers rather than a list of names: naming the unclaimed charts is a
    # matching problem, and a guess at it printed here would be read as a
    # finding.
    charted, claimed = _chart_totals(components, root)
    echo(
        f"Helm charts in translator-devops: {charted}; "
        f"claimed by component files: {claimed}"
    )
    # The other direction: a chart a component file records that the index
    # does not list, a typo or a chart removed upstream. The page says the
    # chart could not be read; this says which, for the data PR. Not judged
    # without an index, for the same reason as the unknown.yaml line.
    names = _chart_names(root)
    if names:
        missing = [chart for chart in _claimed_charts(components) if chart not in names]
        echo(
            f"Helm charts recorded in component files but not in translator-devops: "
            f"{len(missing)}" + (f" ({', '.join(missing)})" if missing else "")
        )
    _echo_app_summary(components, root, echo)
    # And now the matching problem itself, answered with evidence rather than
    # guessed at. Both lines are the sync's half of the data PR they ask for:
    # a chart nothing accounts for wants an entry in unknown.yaml, and a
    # registry record found by infores wants its id recorded in the component
    # file. Neither is written anywhere by this command — catalog/components/*.yaml and
    # unknown.yaml are hand-edited and test-enforced, and a fetcher that edited
    # them would be deciding what the maintainers decide.
    _echo_matching_summary(components, root, by_smartapi, echo, reviews)

    report.finished_at = now()
    manifest_path(root).write_text(
        json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    return report
