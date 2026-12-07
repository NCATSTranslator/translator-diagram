"""Reading catalog/components/*.yaml — the per-component metadata files.

Deliberately separate from `model.Component`, which is one row of the sheet
CSV. These files carry what the sheet cannot: a component's name in each of
the other naming spaces, its repositories and documentation, and its
per-environment deployments. The two will merge if and when `loading.py`
switches over; until then, conflating them would mean one of the two loses
fields it needs.

Nothing here imports anything else in the package, and nothing here reaches
the network. `sync` fetches, this parses, `dashboard` renders.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Our environment ladder, in the order a change travels along it. Also the
# column order in the dashboard, so it is defined once, here.
ENVIRONMENTS = ("dev", "ci", "test", "prod")
# The environments with an OpenTelemetry collector: `sync.OTEL_COLLECTORS`
# names one per entry, and `SyncedData.otel` reads one file per entry.
OTEL_ENVIRONMENTS = ("ci", "test", "prod")

# Where a data axis (`cells.DATA_AXES`) is released from, for the axes whose
# reported "version" can be checked against a repository: `sync` fetches the
# repository's tags and branches, and `cells.resolve_release` says whether a
# value is a tag, a branch, a commit or nothing. Here rather than in `cells`
# because `sync` may not import `cells`. Babel joins when its releases are
# worth checking the same way.
DATA_AXIS_REPOS = {"biolink": "biolink/biolink-model"}

# A bare commit hash reported where a version was expected: seven to forty
# hex digits and nothing else.
COMMIT_HASH = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)


def reported_biolink(document: Any) -> list[str]:
    """Every Biolink Model version one fetched document claims: the tag a
    /status body says it loaded, and the version an OpenAPI document or a
    registry record declares. What `sync` scans for bare hashes to look up,
    and the same two fields `cells` reads for the axis."""
    if not isinstance(document, dict):
        return []
    found = []
    model = document.get("biolink_model")
    if isinstance(model, dict) and isinstance(model.get("tag"), str):
        found.append(model["tag"])
    info = document.get("info")
    translator = info.get("x-translator") if isinstance(info, dict) else None
    if isinstance(translator, dict):
        # Both spellings, as `payload_details.translator_info` reads them:
        # Retriever registers the underscore. This module cannot import that
        # one, and tests/test_payload_details.py keeps the two in step.
        value = translator.get("biolink-version") or translator.get("biolink_version")
        if isinstance(value, str):
            found.append(value)
    return found

# Where an endpoint lives when the component file does not say. Only applied
# when the key is *absent*: an explicit null means someone checked and this
# component has no endpoint of that kind, and defaulting over that would send
# a fetcher back to the same dead end on every run.
#
# Only `openapi` gets a default. A SmartAPI server URL is a TRAPI base and
# `openapi.json` sits at its root often enough to be worth trying, and a 404 is
# itself a finding. `status` has no such convention — defaulting it would
# manufacture a hundred 404s and call them data.
DEFAULT_ENDPOINT_PATHS = {"openapi": "openapi.json"}

# A URL naming a whole GitHub repository, and nothing inside it. The capture
# groups are the two halves of the `owner/name` slug the API is addressed by.
GITHUB_REPO = re.compile(
    r"^https?://github\.com/(?P<owner>[^/]+)/(?P<name>[^/#?]+?)(?:\.git)?/?$"
)


@dataclass(frozen=True)
class Deployment:
    """One environment a component is deployed to."""

    env: str
    url: str
    location: str | None = None
    # Overrides the component's shared `endpoints` for this environment only.
    endpoints: dict[str, str | None] = field(default_factory=dict)
    # True when nothing declared this environment and it was read off the
    # server's own description. A weaker claim than a declared `x-maturity`,
    # and the page says so rather than showing the two as one kind of fact.
    inferred: bool = False


@dataclass
class ComponentFile:
    """One catalog/components/<id>.yaml, parsed."""

    id: str
    name: str
    owner: str
    component_type: str | None = None
    # `{software, url}` when the code is not ours -- we deploy upstream Jaeger,
    # a MongoDB -- and None when it is, or when nobody has said.
    third_party: dict[str, Any] | None = None
    # One line, plain text; the long account in a Markdown subset; and notes
    # about this record rather than the component. catalog/README.md says
    # which question each answers.
    summary: str | None = None
    description: str | None = None
    refactor_status: str = ""
    layer: str | None = None
    part_of: str | None = None
    hosted_at: str | None = None
    # What kind of thing it is (`service`, `library`, ...), from the schema's
    # enum; None where nobody has said.
    kind: str | None = None
    identifiers: dict[str, Any] = field(default_factory=dict)
    itrb: dict[str, Any] = field(default_factory=dict)
    connections: dict[str, Any] = field(default_factory=dict)
    repositories: list[dict[str, str]] = field(default_factory=list)
    documentation: list[dict[str, str]] = field(default_factory=list)
    endpoints: dict[str, str | None] = field(default_factory=dict)
    environments: dict[str, Deployment] = field(default_factory=dict)
    # Rendering flags only, and absent from every file today. What used to
    # live here -- the status, the layer, the edges -- are fields above.
    diagram: dict[str, Any] = field(default_factory=dict)
    notes: str | None = None
    # The file as parsed, before any of the defaults above were applied. The
    # Component view shows it field by field against the schema, so a reader
    # can tell "nobody wrote this down" from "checked, there is none": the
    # absent-versus-null distinction the format is built on, which the typed
    # fields above flatten. None for a ComponentFile built in code.
    raw: dict[str, Any] | None = None

    # -- identifiers ------------------------------------------------------

    @property
    def infores(self) -> str | None:
        return self.identifiers.get("infores")

    @property
    def smartapi_id(self) -> str | None:
        return self.identifiers.get("smartapi")

    @property
    def helm_charts(self) -> list[str]:
        """Every chart this component is deployed from, in the order recorded.

        `identifiers.helm_chart` is a string or a list of strings, because one
        component can be deployed from several charts — a web server and its
        loader are two charts and one thing — and recording both is more honest
        than picking one and losing the other. A string is the one-chart case
        spelled the short way, and an absent key is the empty list rather than
        `[None]`.
        """
        recorded = self.identifiers.get("helm_chart")
        if isinstance(recorded, str):
            recorded = [recorded]
        elif not isinstance(recorded, list):
            recorded = []

        names: list[str] = []
        seen: set[str] = set()
        for name in recorded:
            if not isinstance(name, str):
                continue
            cleaned = name.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                names.append(cleaned)
        return names

    @property
    def helm_chart_none(self) -> bool:
        """True when the file says `helm_chart: null`: checked, and there is none.

        Distinct from an absent key, which only means nobody has looked. The
        typed `helm_charts` flattens both to `[]`, so this is the one place
        the difference survives.
        """
        return "helm_chart" in self.identifiers and self.identifiers["helm_chart"] is None

    @property
    def helm_chart(self) -> str | None:
        """The first chart, or None.

        Kept alongside `helm_charts` because `overview.json` has carried this
        key since before a component could have two, and a payload key is a
        contract: a consumer reading `helm_chart` must keep getting a string.
        """
        charts = self.helm_charts
        return charts[0] if charts else None

    @property
    def otel_services(self) -> list[str]:
        return list(self.identifiers.get("otel_services") or [])

    @property
    def translator_all_wiki(self) -> str | None:
        """The page name in the Translator-All wiki, not a URL.

        The wiki is one identifier space among several, so the file records the
        page name the way it records an infores or a chart name; whoever renders
        it builds the link.
        """
        return self.identifiers.get("translator_all_wiki")

    # -- itrb -------------------------------------------------------------

    @property
    def itrb_app(self) -> str | None:
        return self.itrb.get("app")

    @property
    def itrb_group(self) -> str | None:
        return self.itrb.get("group")

    # -- connections and rendering ----------------------------------------

    @property
    def hidden(self) -> bool:
        return bool(self.diagram.get("hide"))

    @property
    def ubiquitous(self) -> bool:
        """Drawn beside each caller rather than once in the middle."""
        return bool(self.diagram.get("ubiquitous"))

    def connection_ids(self) -> dict[str, list[str]]:
        """The four recorded edge lists, planned ones separated out.

        `gets_results_from` and `calls` are two different relationships and the
        page draws them differently, so unlike `upstream` — which flattens both
        because a data-flow ordering does not care how a call was made — this
        keeps them apart. A leading `~` means planned rather than implemented,
        and it is a marker on the reference, not part of the id: it is stripped
        here so every list holds ids that resolve, and the tilde survives as the
        list the reference landed in.

        Every key is always present, empty where the file records nothing, so a
        consumer can index all four without asking whether the component
        happens to have any.
        """
        found: dict[str, list[str]] = {
            "gets_results_from": [],
            "calls": [],
            "planned_gets_results_from": [],
            "planned_calls": [],
        }
        for kind in ("gets_results_from", "calls"):
            for ref in self.connections.get(kind) or []:
                if not isinstance(ref, str) or not ref.strip():
                    continue
                text = ref.strip()
                planned = text.startswith("~")
                found[f"planned_{kind}" if planned else kind].append(text.lstrip("~"))
        return found

    @property
    def upstream(self) -> list[str]:
        """Component ids that supply this one, '~' stripped.

        Both edge kinds count: a component you get results from and a
        component you call both hand you data back, and for a data-flow
        ordering that is the same relationship. The diagram draws them
        differently because *how* they are called differs, which is a
        rendering concern, not a flow one.

        Built from `connection_ids`, so the two cannot disagree about what a
        reference is. That puts planned references after implemented ones,
        which no reader notices: `flow._upstream_within` makes a set of these
        and `flow_depths` walks it sorted.
        """
        return [cid for ids in self.connection_ids().values() for cid in ids]

    @property
    def externals(self) -> list[tuple[str, str]]:
        return [
            (e["direction"], e["name"])
            for e in (self.connections.get("externals") or [])
        ]

    @property
    def fed_by_external(self) -> bool:
        """True if something outside the diagram feeds data in."""
        return any(direction == "in" for direction, _ in self.externals)

    # -- links ------------------------------------------------------------

    def repositories_with_role(self, role: str) -> list[dict[str, str]]:
        """Every recorded repository with `role`, in the order recorded."""
        return [repo for repo in self.repositories if repo.get("role") == role]

    def repository(self, role: str = "source") -> str | None:
        """The first recorded repository URL with `role`, or None."""
        for repo in self.repositories_with_role(role):
            return repo.get("url")
        return None


def endpoint_url_in(
    component: ComponentFile, deployment: Deployment, kind: str
) -> str | None:
    """Join a component's relative endpoint path onto one deployment's base.

    Endpoint paths are recorded relative to the environment's base URL, so one
    line covers four environments. An environment that does not follow the
    shared pattern carries its own override — node-annotator's prod serves
    `openapi.json` where ci and test serve `webapp/openapi.json`.

    Returns None when there is no path, or the path is explicitly null:
    checked, and this component has no endpoint of that kind. An absent key
    falls through to DEFAULT_ENDPOINT_PATHS instead, which is the whole reason
    the format distinguishes absent from null.
    """
    if kind in deployment.endpoints:
        path = deployment.endpoints[kind]
    elif kind in component.endpoints:
        path = component.endpoints[kind]
    else:
        path = DEFAULT_ENDPOINT_PATHS.get(kind)
    if not path:
        return None
    # Not urljoin: a base of .../api/arax/v1.4 must keep its path, and urljoin
    # would discard everything after the last slash.
    return deployment.url.rstrip("/") + "/" + path.lstrip("/")


def github_repo(url: str | None) -> str | None:
    """`owner/name` for a URL that names a whole GitHub repository.

    A URL pointing *into* a repository is not one: the `helm-chart` entries are
    all `.../translator-devops/tree/develop/helm/<chart>`, and that repository's
    releases are the devops team's, not this component's. Labelling those as a
    component's releases would be worse than showing none, so they are rejected
    here rather than filtered downstream.
    """
    if not url:
        return None
    match = GITHUB_REPO.match(url.strip())
    return f"{match['owner']}/{match['name']}" if match else None


def _parse_environments(raw: dict[str, Any]) -> dict[str, Deployment]:
    out = {}
    for env, spec in (raw or {}).items():
        out[env] = Deployment(
            env=env,
            url=spec["url"],
            location=spec.get("location"),
            endpoints=dict(spec.get("endpoints") or {}),
        )
    return out


def parse_component(data: dict[str, Any]) -> ComponentFile:
    return ComponentFile(
        id=data["id"],
        name=data.get("name") or data["id"],
        owner=data.get("owner") or "None",
        component_type=data.get("component_type"),
        third_party=data.get("third_party"),
        summary=data.get("summary"),
        description=data.get("description"),
        refactor_status=data.get("refactor_status") or "",
        layer=data.get("layer"),
        part_of=data.get("part_of"),
        hosted_at=data.get("hosted_at"),
        kind=data.get("kind"),
        identifiers=dict(data.get("identifiers") or {}),
        itrb=dict(data.get("itrb") or {}),
        connections=dict(data.get("connections") or {}),
        repositories=list(data.get("repositories") or []),
        documentation=list(data.get("documentation") or []),
        endpoints=dict(data.get("endpoints") or {}),
        environments=_parse_environments(data.get("environments") or {}),
        diagram=dict(data.get("diagram") or {}),
        notes=data.get("notes"),
        raw=data,
    )


def load_components(directory: Path) -> list[ComponentFile]:
    """Every catalog/components/*.yaml, sorted by lowercased id.

    Sorted for the same reason `load_components` in loading.py sorts: so the
    generated output does not churn when a file is added.
    """
    components = [
        parse_component(yaml.safe_load(path.read_text(encoding="utf-8")))
        for path in sorted(directory.glob("*.yaml"))
    ]
    return sorted(components, key=lambda c: c.id.lower())


def index_by_id(components: list[ComponentFile]) -> dict[str, ComponentFile]:
    """Case-insensitive lookup, matching how references resolve."""
    return {c.id.lower(): c for c in components}
