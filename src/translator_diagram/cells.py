"""One cell of the overview: which version, from which source, or why not.

The version-source chain is the point of the whole exercise: the question this
dashboard exists to answer is whether the OpenAPI `info` block is a good
enough source of version information, so the answer must be visible per cell
rather than assumed. `SOURCE_LABELS` is written in the order `build_cell`
actually asks in.

`CELL_REASONS` is the other half of that promise. A cell with no version says
why it has none, because "we never asked" and "we asked and there is nothing
there" are different answers, and an empty cell gives neither.
"""

from typing import Any

from .charts import CHART_META_FILES
from .components import (
    COMMIT_HASH,
    DATA_AXIS_REPOS,
    ComponentFile,
    Deployment,
    endpoint_url_in,
)
from .deployments import deployments_from_smartapi
from .files import PROBE_KINDS, endpoint_key
from .payload_details import (
    mapping,
    number,
    same_version,
    strings,
    text,
    translator_info,
)
from .synced_data import SyncedData

# Ordered best to worst, and the order `build_cell` actually asks in: two live
# endpoints, then a registration someone filed by hand, then a chart that
# describes what should have been deployed. This dict is only the badge
# vocabulary, but writing it in a different order from the chain is how the
# README came to document the precedence backwards.
SOURCE_LABELS = {
    "openapi": "OpenAPI",
    "status": "status",
    "smartapi": "SmartAPI",
    "helm": "Helm",
}


# The *data* a deployment runs on, as against the software it runs: a second
# set of versions, each a release of something upstream that moves through
# dev, ci, test and prod on its own schedule. A cell carries each axis as the
# flat trio `<axis>`, `<axis>_source`, `<axis>_url`, the way `trapi` and
# `trapi_source` are done, so `rows._mark_drift` compares an axis across the
# row with no special case, and the page draws a pill per axis it finds.
#
# In page order. `graph` is the Translator Graph release that DINGO will
# stamp on what it builds, KGX Storage will store, Retriever will serve and
# every query response will eventually carry: nothing reports it yet, so no
# cell carries the key. When a `/status` (or other) key for it is agreed,
# the reader is one line in `_status_facts` and the page needs no change.
DATA_AXES = {
    "babel": "Babel",
    "biolink": "Biolink",
    "graph": "Translator Graph",
}


# Why a cell has no version in it. One vocabulary, in one place, because three
# readers need to agree on it: this module writes the string, the page renders
# it in the cell, and a person reading the page has to be able to tell "we
# never asked" from "we asked and there is nothing there". An empty cell says
# neither, which is what these replace.
#
# Every label is lowercase, in a reader's words rather than the pipeline's,
# and short enough to sit in a version column. Two carry a placeholder — the
# environment and an HTTP code — and are formatted by `_reason`; the rest are
# used as they are. A cell that *has* a version has no reason at all: `reason`
# is null there, never "ok". The cell also carries the key, as `reason_key`,
# so the page can style a kind of absence without matching its English.
#
# None of the "deployed, no version" labels says "running": the cell's
# `reachable` says that, and the page draws it as the dot and the tint.
CELL_REASONS = {
    # Not deployed here, for five different reasons.
    "not-registered": "SmartAPI lists no {env} server",
    "no-such-host": "no such host",
    "another-service": "the address serves another component",
    "unverified-host": "a host answers, unconfirmed",
    "not-confirmed": "guessed address, unconfirmed",
    "no-host": "no address on file",
    "not-hosted": "not a hosted service",
    # Deployed, and still no version to show.
    "unreachable": "not answering",
    "html-document": "serves a web page, not an API document",
    "no-version-in-document": "API document has no version",
    "numeric-version-in-document": "API document's version is a number, not text",
    "http-error": "API document answered HTTP {code}",
    "no-endpoint": "no version endpoint to read",
    "no-document": "no API document found",
    # And the one that is a gap in our own data rather than in the platform's:
    # this build's sync recorded no request for this deployment at all, which
    # is what a cache written before root probes existed looks like.
    "not-probed": "not checked this run",
}


def _reason(key: str, **fmt: Any) -> dict[str, Any]:
    """The two keys a cell with no version carries: the words, and the key
    they were formatted from."""
    return {"reason": CELL_REASONS[key].format(**fmt), "reason_key": key}


# Things a reader should know about a deployment or a component that are not
# its version and not why it has none: inconsistencies between two sources
# that each claim to describe it. They are one table, drawn one way
# everywhere, so a reader looks in one place for all of them rather than
# having to know which caption, expansion line or Component view section
# holds which.
#
# Three fields per key. The severity is one of SEVERITIES, which the page
# draws as three shapes (not three colours: a reader who cannot tell red
# from amber still sees the difference), worst first. `about` is the piece
# of information the glyph sits beside: `version` (the software pill), a key
# of DATA_AXES (that pill), `reach` (the dot, or the reason where there is no
# version), or `row` (after the component's name: a finding about the
# component rather than one environment). The text is a sentence fragment
# in a reader's words, formatted by `_finding`.
#
# The severities are a first cut and are meant to be argued with here, in
# one table, rather than in the renderers.
SEVERITIES = ("severe", "moderate", "warning")

FINDINGS = {
    # In an environment cell.
    "biolink-mismatch": (
        "moderate", "biolink",
        "loads Biolink {loaded} but its API document declares {declared}",
    ),
    "document-error": (
        "severe", "reach", "the host is up but its API document answers HTTP {code}",
    ),
    "html-document": (
        "moderate", "reach", "serves a web page where its API document should be",
    ),
    "inferred": (
        "warning", "version",
        ("this environment was not declared in the registry; it was inferred "
         "from a server's description there, which is the weaker claim"),
    ),
    "unregistered": (
        "warning", "version",
        ("deployed, but absent from this component's SmartAPI record, which "
         "lists other environments"),
    ),
    "unreleased": (
        "warning", "version", "{version} matches no release of {repo}",
    ),
    "another-service": (
        "severe", "reach", "the conventional address serves another component",
    ),
    # A reported data version checked against the repository it is released
    # from (components.DATA_AXIS_REPOS). A branch name says which line of
    # development, never which release; a value that is no tag, branch or
    # commit says nothing at all. `biolink` is the anchor only for the
    # table's sake: `_release_findings` anchors each to the axis it checked.
    "release-is-branch": (
        "moderate", "biolink",
        "{claim} {label} {value}, a branch of {repo} rather than a release",
    ),
    "release-unresolved": (
        "severe", "biolink",
        "{claim} {label} {value}, which is no tag, branch or commit of {repo}",
    ),
    "unverified-host": (
        "warning", "reach",
        ("a host answers at the conventional address, and nothing on file "
         "can confirm it is this component"),
    ),
    # On the row.
    "ambiguous-record": (
        "moderate", "row", "{count} SmartAPI records claim {infores}; none is used",
    ),
    "otel-missing": (
        "warning", "row", "telemetry name {service} has been seen by no collector",
    ),
    "no-chart": (
        "warning", "row", "hosted at ITRB with no chart in translator-devops",
    ),
}


def resolve_release(value: str | None, refs: dict[str, Any] | None) -> str | None:
    """What a reported version is to its repository: "tag", "branch",
    "commit" or "unresolved" — or None when the refs cannot say.

    A tag wins over a branch of the same name (biolink-model has both a tag
    `v4.4.3` and a branch `4.4.3`), and the `v` prefix is ignored on either
    side, the way release tags are matched to versions everywhere here. A
    commit is a hash that is a prefix of some tag's or branch's commit, or
    of one `sync` looked up because nothing else carried it.

    "branch" and "unresolved" are said only on the evidence for them. A list
    `SyncedData.refs` gives as None was not fetched (a throttled call), and
    the value may be in it — or, for a branch, also be a tag there — so with
    either list missing only a tag is said. A hash is unresolved only when
    GitHub answered its lookup this run with no such commit (`absent`): a
    lookup throttled or never made is no answer.
    """
    if refs is None or not value or not value.strip():
        return None
    value = value.strip()
    tags, heads = refs.get("tags"), refs.get("heads")
    if any(same_version(tag, value) for tag in tags or {}):
        return "tag"
    if tags is None or heads is None:
        return None
    if value in heads:
        return "branch"
    if COMMIT_HASH.match(value):
        prefix = value.lower()
        known = set(tags.values()) | set(heads.values()) | set(refs.get("commits", ()))
        if any(full.lower().startswith(prefix) for full in known):
            return "commit"
        if prefix not in refs.get("absent", ()):
            return None
    return "unresolved"


def _release_findings(
    axis: str, claims: list[tuple[str, str | None]], synced: SyncedData
) -> list[dict[str, Any]]:
    """The findings for one axis's reported versions: each distinct value
    once, with the words of the first claim that made it."""
    repo = DATA_AXIS_REPOS.get(axis)
    refs = synced.refs(repo)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for claim, value in claims:
        if not value or value in seen:
            continue
        seen.add(value)
        kind = resolve_release(value, refs)
        key = {"branch": "release-is-branch", "unresolved": "release-unresolved"}.get(kind or "")
        if key:
            found.append(_finding(
                key, about=axis, claim=claim, label=DATA_AXES[axis], value=value, repo=repo,
            ))
    return found


def _finding(key: str, about: str | None = None, **fmt: Any) -> dict[str, Any]:
    """One finding as the page receives it: key, severity, anchor and words.

    `about` overrides the table's anchor, for a finding that can be about
    any data axis."""
    severity, anchor, words = FINDINGS[key]
    return {
        "key": key, "severity": severity, "about": about or anchor,
        "text": words.format(**fmt),
    }


def _note(target: dict[str, Any], finding: dict[str, Any]) -> None:
    """Append a finding to a cell or a row. The list is absent until there is
    one, like `drift`: a key that is always there is a key the page has to
    render an answer for."""
    target.setdefault("findings", []).append(finding)


# A status the host itself answered with, however unhappily, still means
# something is there. `reachable` counts 2xx and 3xx and nothing else, so a
# redirect to a login page reads as up — which it is — while a 500 does not.
REACHABLE_STATUSES = range(200, 400)


# Document statuses that are the document's problem rather than the host's: the
# host answered, and answered this way. Anything else with a live root is
# "no API document", which is the 404 case and by far the commonest.
DOCUMENT_ERROR_STATUSES = frozenset({403}) | frozenset(range(500, 600))


# `*_version` keys in a /status body that name something other than the
# software's own version. Babel and Biolink are *data* releases and TRAPI is a
# spec, and a body with no plain `version` is free to report any of them
# before it reports its own — at which point the first `*_version` key would
# become the component's version, badged `status`, tinted for drift against
# its neighbours, and matched against the repository's releases.
NOT_SOFTWARE_VERSIONS = frozenset({
    "babel_version",
    "biolink_version",
    "biolink_model_version",
    # NodeNorm ES and NameRes ES report the Biolink Model Toolkit they load,
    # a library pinned to a model release, not the service's own version.
    "biolink_model_toolkit_version",
    "trapi_version",
})


# --- What one fetched document says ----------------------------------------

def _openapi_facts(document: dict[str, Any] | None) -> dict[str, Any]:
    """The fields worth a column, out of an OpenAPI `info` block.

    Strings only, through `text`, because a version given as a number
    (`1.5`) cannot be turned back into the string meant: `1.10` has already
    been read as 1.1, and showing "1.1" names a release that was never made.
    `_helm_facts` reads a chart's `appVersion` the same way, and
    `SyncedData.openapi_outcome` says "numeric-version" so the empty cell
    explains itself.

    ponytail: so an unquoted numeric version shows no version at all;
    reading the raw scalar out of the YAML would recover it. How many charts
    this costs is in `AGENTS.md`, *A version it read as a number*.
    """
    if not document:
        return {}
    info = _blocks(document, "info")
    translator = translator_info(document)
    trapi = _blocks(info, "x-trapi")
    return {
        "version": text(info.get("version")),
        "trapi": text(trapi.get("version")),
        # Also read by `resolve_release`, which strips it as `same_version` does.
        "biolink": text(translator.get("biolink-version")),
        "component_type": text(translator.get("component")),
    }


def _live_openapi_facts(document: dict[str, Any] | None) -> dict[str, Any]:
    """What a *served* OpenAPI document says about the endpoint serving it.

    Separate from `_openapi_facts`, and the separation is the point.
    `_openapi_facts` is asked the same questions about a SmartAPI registration,
    which is a document somebody filed by hand and which carries no `paths` at
    all — so reading these fields off a registration would report the
    operations a team registered as the operations this environment serves.
    Those are different claims, and the gap between them is exactly what this
    dashboard is for.

    Every field is therefore only ever read from a live body, and the caller
    gets it through `synced.openapi`, which returns nothing unless this run's
    fetch of that endpoint was a 200. A 404 this run reports no operations
    rather than last run's.
    """
    info = _blocks(document, "info")
    trapi = _blocks(info, "x-trapi")
    paths = (document or {}).get("paths")
    asyncquery = trapi.get("asyncquery")
    return {
        "operations": strings(trapi.get("operations")),
        "asyncquery": asyncquery if isinstance(asyncquery, bool) else None,
        "paths_count": len(paths) if isinstance(paths, dict) else None,
        "title": info.get("title") if isinstance(info.get("title"), str) else None,
    }


def _blocks(document: dict[str, Any] | None, key: str) -> dict[str, Any]:
    """One nested mapping out of a document, or an empty one.

    These files are written by other teams. A key that is present and null is
    how a hand-edited document spells "not set", and chaining `.get` through
    one is the usual way a reader raises instead of losing a field.
    """
    return mapping(mapping(document).get(key))


def _recent_queries(value: Any) -> dict[str, Any] | None:
    """The query-latency summary a /status body reports, cut to three numbers.

    Name Lookup's block also carries buckets, rates and inter-arrival times —
    a monitoring console's worth of detail, on a page that is not one. A count
    and two percentiles say whether this deployment is being used and how it
    feels; the rest belongs where it is served.

    The keys keep their unit, because `p50` alone is a number whose scale a
    reader has to guess, and the body's own name for it is milliseconds.
    Rounded to a tenth: 14.009746 ms is six digits of precision about a figure
    that changes between one request and the next.

    A block with no numeric `count` is not a summary we can show — a body that
    has grown a different shape here is a gap, not a zero.
    """
    if not isinstance(value, dict):
        return None
    count = number(value.get("count"))
    if count is None:
        return None
    return {
        "count": count,
        "p50_ms": _tenth(value.get("p50_ms")),
        "p95_ms": _tenth(value.get("p95_ms")),
    }


def _http_url(value: Any) -> str | None:
    """A web address out of a status body, or nothing: these documents are
    other teams' and a field named `_url` has held a path before now."""
    return value if isinstance(value, str) and value.startswith("http") else None


def _tenth(value: Any) -> float | None:
    quantity = number(value)
    return None if quantity is None else round(float(quantity), 1)


def _status_facts(document: dict[str, Any] | None) -> dict[str, Any]:
    """Version and data-release fields out of a /status body.

    There is no Translator-wide /status schema — NameRes's shape is its own,
    and its OpenAPI declares the response `additionalProperties: true`. So this
    looks for conventions rather than parsing a schema: a plain `version`, else
    any `*_version` key that is not one of the known data or spec releases,
    plus the Babel and Biolink fields that carry the *data* release, which is
    a genuinely separate axis from the software version and which nothing else
    exposes at runtime.

    A plain `version` comes first because it is the most literal spelling,
    and NodeNorm's bodies use it. Among the `*_version` keys, order is the
    tie-break when a body reports several, which is why the exclusions
    matter: a document that lists its Biolink version before its own would
    otherwise have that reported as the software it is running. Either way an
    empty string is no answer, so the next candidate gets its turn.

    ponytail: a plain `version` is taken on trust, because its name says
    nothing about *what* it versions. Every body surveyed so far that has one
    means the software (docs/metadata-sources.md, *Status endpoints*), and
    recording `status` in a component file is what vouches for that
    (catalog/README.md). The first body whose bare `version` is a spec or data
    release needs a per-component override naming the key to read.
    """
    if not document:
        return {}
    candidates = [("version", document.get("version"))] + [
        (key, value) for key, value in document.items() if key.endswith("_version")
    ]
    biolink = mapping(document.get("biolink_model"))
    babel = document.get("babel_version")
    release = []
    if babel:
        release.append(f"babel {babel}")
    if biolink.get("tag"):
        release.append(f"biolink {biolink['tag']}")
    message = document.get("message")
    return {
        # The data axes, one at a time, for the cells; `data_release` below
        # is the same two joined, kept because it is a payload key.
        "babel": babel if isinstance(babel, str) and babel.strip() else None,
        "babel_url": _http_url(document.get("babel_version_url")),
        "biolink_tag": text(biolink.get("tag")),
        "biolink_url": _http_url(biolink.get("url")),
        "version": next(
            (
                value
                for key, value in candidates
                if isinstance(value, str) and value.strip()
                and key not in NOT_SOFTWARE_VERSIONS
            ),
            None,
        ),
        "data_release": " · ".join(release) or None,
        # A sentence the service wrote about itself — "Reporting results from
        # primary core." Strings only: a structured `message` is a shape the
        # page has not seen, and rendering a mapping at a reader is worse than
        # rendering nothing.
        "message": message if isinstance(message, str) else None,
        "recent_queries": _recent_queries(document.get("recent_queries")),
    }


def _helm_facts(synced: SyncedData, charts: list[str]) -> dict[str, Any]:
    """The version chain's view of a component's charts: one number and a list.

    Takes every chart the component records, because a component can be
    deployed from more than one, and the image list is the union across them.

    ponytail: `version` comes from the *first* chart. Where a component has
    two they are two halves of one deployment, and the table has room for one
    number — showing "1.2.0 / 0.9.1" in a cell sized for a version buys
    nothing. If two charts ever disagree that disagreement is itself a finding,
    and the upgrade is a per-chart version in the detail block, which the
    `helm_charts` row field already carries, rather than a longer string here.
    """
    if not charts:
        return {}
    tags: list[str] = []
    for chart in charts:
        images = synced.helm(chart, CHART_META_FILES["images"]) or {}
        tags.extend(
            f"{spec['image'].split('/')[-1]}:{spec['version']}"
            for spec in images.values()
            if isinstance(spec, dict) and spec.get("image") and spec.get("version")
        )
    first = synced.helm(charts[0], CHART_META_FILES["chart"]) or {}
    return {"version": text(first.get("appVersion")), "images": tags}


# --- Why a cell has no version ---------------------------------------------

def _first(*candidates: tuple[str, Any]) -> tuple[Any, str | None]:
    """The first non-empty candidate, with the name of where it came from."""
    for source, value in candidates:
        if value:
            return value, source
    return None, None


def _undeployed_reason(
    component: ComponentFile,
    env: str,
    smartapi_record: dict[str, Any],
    synced: SyncedData,
) -> dict[str, Any]:
    """Why this component has no deployment in this environment.

    Ordered by how much each answer knows, most to least. A component that
    does not run on a server at all is the strongest statement and comes
    first; a candidate host we contacted and were turned away from is the next
    strongest, because something was actually asked; a registration that lists
    other environments and not this one is a fact about a document somebody
    filed; and "no address on file" is what is left, which is a gap in this
    repository rather than a finding about the platform.
    """
    if (component.hosted_at or "") == "Local":
        return _reason("not-hosted")
    verdict = synced.rejected.get(component.id, {}).get(env)
    if verdict is not None:
        key = _rejection_reason(verdict)
        reason = _reason(key)
        # A live host under the conventional name is worth a glyph, not just a
        # sentence: either it is somebody else's service at this component's
        # address, or it is unconfirmed and a person should look.
        if key in FINDINGS:
            _note(reason, _finding(key))
        return reason
    if deployments_from_smartapi(smartapi_record):
        return _reason("not-registered", env=env)
    return _reason("no-host")


def _rejection_reason(verdict: dict[str, Any]) -> str:
    """What a conventional hostname's probe found, in three words.

    A rejection is never "down": nothing here established that a deployment
    exists at all, so the strongest thing that can be said is what the probe
    saw. An error is the DNS failure nine of these are — `curl` exits 6 and
    the manifest records a URLError.

    A 200 says two different things depending on what was asked and what came
    back, which is why the verdict records both. A document reporting
    somebody else's infores is the dangerous case: something is serving at
    the predicted address and says it is another component, which is the
    whole reason the confirmation step exists. Anything else that answered —
    a root probe, all a component with no infores can be given, or a
    document that names no infores (NameRes's has none) or is not JSON — is
    only "something answers here", and calling that another service would be
    inventing the finding rather than making it. That one is worth a person
    looking at: a live host under the conventional name and nothing in this
    repository able to confirm it. A rejection recorded before the verdict
    carried `infores` reads as the weaker one; the next sync re-probes it
    (`sync._predates_infores`).

    Anything else was asked and did not settle it.
    """
    if verdict.get("error"):
        return "no-such-host"
    if verdict.get("status") == 200:
        names_another = verdict.get("checked") == "document" and verdict.get("infores")
        return "another-service" if names_another else "unverified-host"
    return "not-confirmed"


def _missing_version_reason(
    *,
    reachable: bool | None,
    document: str | None,
    status_answered: bool,
    http_status: int | None,
    openapi_url: str | None,
) -> dict[str, Any]:
    """Why a deployment we can see is showing no version.

    Reads off `reachable` rather than recomputing the same three states beside
    it: a cell that says "no API document found" next to a red dot is the
    contradiction this page exists not to print, and the only way to be sure
    of that is for one of them to be derived from the other.

    Then the documents, in the order they would have supplied a version: a 200
    that was not JSON at all, a document with no version in it, an API
    document the host refused or failed on, a status body with no version in
    it. The error comes before the status body because it is a fault worth
    seeing, and NodeNorm ES and NameRes ES record a /status that never carries
    a version: putting the status body first would hide a broken API document
    behind a sentence that is true of every day it works. Only after those
    does the absence of a document become the answer, and the two kinds of
    absence are kept apart — an endpoint that was never recorded, and one that
    was recorded and 404s.
    """
    if reachable is None:
        return _reason("not-probed")
    if reachable is False:
        return _reason("unreachable")
    if document == "not-json":
        return _reason("html-document")
    if document == "no-version":
        return _reason("no-version-in-document")
    if document == "numeric-version":
        return _reason("numeric-version-in-document")
    if http_status in DOCUMENT_ERROR_STATUSES:
        return _reason("http-error", code=http_status)
    if status_answered:
        return _reason("no-version-in-document")
    if openapi_url is None:
        return _reason("no-endpoint")
    return _reason("no-document")


def _probe_statuses(
    synced: SyncedData, component_id: str, env: str
) -> list[int | None]:
    """Every status this run recorded for one deployment, root probe included.

    From the manifest rather than from the bodies, because a probe that failed
    wrote no body and is exactly the one worth counting. An empty list means
    nothing was asked, which is the third state `reachable` needs and the one
    a boolean cannot hold.
    """
    return [
        fetch.get("status")
        for kind in PROBE_KINDS
        if (fetch := synced.statuses.get(endpoint_key(kind, component_id, env)))
    ]


def _reachable(statuses: list[int | None]) -> bool | None:
    """Whether anything answered, out of every probe this run made.

    Three states, and each says something different. True: something at this
    address answered 2xx or 3xx — the root, or a document, and either is
    enough. False: everything we asked failed, whether that was DNS, a
    timeout or a 500. None: nothing was asked, which is not a finding about
    the deployment and must not be drawn as one.

    The root probe is what makes this honest. Before it, `reachable` meant
    "did an API document parse", so the four UI environments — which record no
    OpenAPI endpoint, so nothing was ever fetched — were drawn with a red dot
    and no HTTP status, reporting four live hosts as down on the strength of a
    request that was never made.
    """
    if not statuses:
        return None
    return any(
        isinstance(status, int) and status in REACHABLE_STATUSES
        for status in statuses
    )


# --- The chain itself ------------------------------------------------------

def build_cell(
    component: ComponentFile,
    env: str,
    deployment: Deployment | None,
    synced: SyncedData,
    smartapi_record: dict[str, Any],
    helm: dict[str, Any],
) -> dict[str, Any]:
    """One component in one environment."""
    if deployment is None:
        return {"deployed": False, **_undeployed_reason(component, env, smartapi_record, synced)}

    # One read, then two readings of it: the fields the version chain compares
    # across sources, and the fields only a served document can answer for.
    document = synced.openapi(component.id, env)
    openapi = _openapi_facts(document)
    live = _live_openapi_facts(document)
    status_document = synced.status(component.id, env)
    status = _status_facts(status_document)
    registered = _openapi_facts(smartapi_record)

    version, source = _first(
        ("openapi", openapi.get("version")),
        ("status", status.get("version")),
        ("smartapi", registered.get("version")),
        ("helm", helm.get("version")),
    )
    trapi, trapi_source = _first(
        ("openapi", openapi.get("trapi")), ("smartapi", registered.get("trapi"))
    )
    # What the deployment has *loaded* beats what its API *declares*: the
    # tag in /status is the model the data was built against, and the
    # OpenAPI field is what the API says it speaks. Usually the same thing;
    # where they differ, that is a finding rather than a choice.
    declared, declared_source = _first(
        ("openapi", openapi.get("biolink")), ("smartapi", registered.get("biolink"))
    )
    biolink, biolink_source = _first(
        ("status", status.get("biolink_tag")),
        ("openapi", openapi.get("biolink")),
        ("smartapi", registered.get("biolink")),
    )

    openapi_url = endpoint_url_in(component, deployment, "openapi")
    http_status = (
        synced.http_status("openapi", component.id, env) if openapi_url else None
    )
    probe = synced.root_probe(component.id, env) or {}
    reachable = _reachable(_probe_statuses(synced, component.id, env))
    cell = {
        "deployed": True,
        "url": deployment.url,
        "location": deployment.location,
        "openapi_url": openapi_url,
        "status_url": endpoint_url_in(component, deployment, "status"),
        "version": version,
        "version_source": source,
        "trapi": trapi,
        "trapi_source": trapi_source,
        # The data axes (DATA_AXES), each as value, source and the document
        # that names it. `graph` has no reader yet, so no key.
        "babel": status.get("babel"),
        "babel_source": "status" if status.get("babel") else None,
        "babel_url": status.get("babel_url"),
        "biolink": biolink,
        "biolink_source": biolink_source,
        "biolink_url": status.get("biolink_url") if biolink_source == "status" else None,
        # The API's own claim, kept beside the loaded tag so the finding
        # below can be checked by a reader and not only by this code.
        "biolink_declared": declared,
        "data_release": status.get("data_release"),
        "http_status": http_status,
        # The document's status and the host's, kept apart. They answer two
        # questions that used to share one number, and every cell where they
        # disagree — a host serving its app at `/` and nothing at
        # `openapi.json` — is one the page was previously getting wrong.
        "root_status": probe.get("status"),
        "reachable": reachable,
        # What this environment actually serves, as opposed to what its record
        # says it should. Everything below inherits the manifest-200 gate from
        # `synced.openapi` and `synced.status`, so a 404 this run reports no
        # operations rather than the ones cached from the last one.
        "openapi_title": live["title"],
        "trapi_operations": live["operations"],
        "asyncquery": live["asyncquery"],
        "paths_count": live["paths_count"],
        "status_message": status.get("message"),
        "recent_queries": status.get("recent_queries"),
        # What the OpenAPI fetch got back, as a word rather than as an absence:
        # "version", "no-version", "numeric-version", "not-json", or null
        # where nothing was fetched at all. `version` above says what we found;
        # this says what we were looking at when we did or did not find it.
        "document": synced.openapi_outcome(component.id, env),
        # Null while there is a version to show, filled in below when there is
        # not. Always present, unlike `inferred`: an empty version cell is the
        # thing this key exists to explain, and a renderer that has to ask
        # whether the key is there before asking what it says will one day
        # forget.
        "reason": None,
        # An environment nobody declared, read off the server's own description
        # in the registry. Absent rather than false where the maturity was
        # declared, the way `unregistered` and `drift` are: a key that is
        # always there is a key the page has to render an answer for.
        **({"inferred": True} if deployment.inferred else {}),
    }
    if version is None:
        # Only where there is nothing to show. A reason beside a version would
        # be a caption on a fact, and the two would drift apart the first time
        # a fallback source filled the cell in.
        cell.update(_missing_version_reason(
            reachable=reachable,
            document=cell["document"],
            status_answered=status_document is not None,
            http_status=http_status,
            openapi_url=openapi_url,
        ))
    else:
        # A broken API document behind a version read from somewhere else.
        # With no version the reason already says this, so it is said once.
        if reachable and http_status in DOCUMENT_ERROR_STATUSES:
            _note(cell, _finding("document-error", code=http_status))
        elif cell["document"] == "not-json":
            _note(cell, _finding("html-document"))
    if deployment.inferred:
        _note(cell, _finding("inferred"))
    if (
        biolink_source == "status" and declared
        and not same_version(biolink, declared)
    ):
        _note(cell, _finding("biolink-mismatch", loaded=biolink, declared=declared))
    for finding in _release_findings("biolink", [
        ("loads", status.get("biolink_tag")),
        ("its API document declares" if declared_source == "openapi"
         else "its registration declares", declared),
    ], synced):
        _note(cell, finding)
    return cell
