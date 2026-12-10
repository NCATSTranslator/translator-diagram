"""What NCATSTranslator/translator-deployments records about each app.

Translator is moving its deployment configuration out of
helxplatform/translator-devops and into that repository. It holds no chart per
component. It holds a *deployment record* per app:

    apps/<app>/app.yaml            the published chart, the release, the images
    apps/<app>/values-ci.yaml      chartVersion, image tags, ci's configuration
    apps/<app>/values-test.yaml    the same for test
    apps/<app>/values-prod.yaml    the same for prod

and the chart itself stays in the component's own repository, published as an
OCI artifact that `app.yaml` names. This module knows that layout and nothing
else: which files an app has, what may be read out of them, and which
component an app belongs to. `sync` fetches the files and `synced_data` reads
them back, and both ask here, as they ask `charts.py` about translator-devops.

Not `deployments.py`, which answers a different question (which hosts a
component runs on, per environment).

**A record says what is proposed, not what is deployed.** ITRB has not adopted
the repository, so a pinned chart version or image tag is somebody's pull
request, not a fact about a cluster. Nothing here is a version source for a
cell (`cells.build_cell`), and the page says "not yet in use" beside every
record.

**The values files are read through an allowlist of two things.** A level's
values file carries that level's whole environment configuration: security
group names, node placement, storage classes, resource sizes, the names of
Kubernetes Secrets. The repository is public, but this dashboard is not the
place those are republished, so `level_pins` returns `chartVersion` and the
value at each path `app.yaml` declares as an image tag (`images[].tagPath`),
and nothing else in the document is ever looked at.
`tests/test_deployment_records.py` checks that against every cached file
rather than trusting this paragraph.
"""

import re
from collections.abc import Callable
from typing import Any

from .components import ComponentFile, github_repo
from .payload_details import items, mapping, text

REPOSITORY = "NCATSTranslator/translator-deployments"
BRANCH = "main"
"""Maturity levels are files there, not branches, so `main` is all of them."""

LEVELS = ("ci", "test", "prod")
"""The maturity levels the repository has a values file for. No `dev`: an
application's dev deployment stays in its own repository."""

APP_FILES = {
    "app": "app.yaml",
    **{level: f"values-{level}.yaml" for level in LEVELS},
}
"""What one cached app looks like, key by cached file: `app` and one key per
level. Written down once for the same reason as `charts.CHART_META_FILES`: the
sync summary reads these off disk and the build reads them through
`SyncedData`, and the two must name them the same way."""

DEFAULT_TAG_PATH = ".image.tag"
"""Where an image's tag is when `app.yaml` gives no `tagPath`."""

_APP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PATH_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")


def app_meta(
    read_file: Callable[[str, str], dict[str, Any] | None], app: str
) -> dict[str, dict[str, Any] | None]:
    """One app's cached files, keyed as `APP_FILES` names them.

    `read_file(app, name)` is however the caller reaches a cached file. The
    values files are fetched only for apps a component records, so those three
    are None for any other app.
    """
    return {key: read_file(app, name) for key, name in APP_FILES.items()}


def app_url(app: str) -> str:
    """The app's directory on GitHub, which is what a record links to."""
    return f"https://github.com/{REPOSITORY}/tree/{BRANCH}/apps/{app}"


def safe_app_name(name: Any) -> bool:
    """Whether a name may be used in a cache path and a URL.

    An app's name comes from a directory listing or from a component file and
    goes into both, so `..`, a slash or an empty string must stop here. The
    schema holds `identifiers.deployment_app` to the same pattern.
    """
    return isinstance(name, str) and _APP_NAME.fullmatch(name) is not None


def app_dirs(index: Any) -> list[str]:
    """Every app directory in a cached `apps/` listing, sorted.

    Read as `charts.chart_dirs` reads the translator-devops listing:
    directories only, and a listing that cannot be read (a throttled call
    answers with an object, not an array) means "not checked", never "the
    repository has no apps". Names that are not safe in a path are dropped.
    """
    return sorted(
        entry["name"]
        for entry in (index if isinstance(index, list) else [])
        if isinstance(entry, dict)
        and entry.get("type") == "dir"
        and safe_app_name(entry.get("name"))
    )


def app_record(app: str, app_yaml: Any) -> dict[str, Any] | None:
    """What the page may say about one app, or None when `app.yaml` is unreadable.

    Built key by key rather than copied, so a key added upstream does not
    arrive on the page by itself. `release` is set only where it differs from
    the app's name, which is the default. `namespace` is not read: it is
    cluster layout, and nothing here needs it.
    """
    chart = text(mapping(app_yaml).get("chart"))
    if not chart:
        return None
    release = text(mapping(app_yaml).get("release"))
    return {
        "app": app,
        "chart": chart,
        "release": release if release and release != app else None,
        "source_url": app_url(app),
    }


def app_images(app_yaml: Any) -> list[dict[str, Any]]:
    """The images an app releases, as `app.yaml` lists them.

    `repo` is the GitHub repository whose releases produce the image, `image`
    is where it is published, and `tag_path` is the key in a values file that
    holds its tag: `DEFAULT_TAG_PATH` when `tagPath` is absent, and None when
    it is present but is not text, which `level_pins` reports rather than
    falling back to the default and reading some other image's tag.
    Third-party images are not listed upstream, so an app made only of those
    (jaeger) has none.
    """
    found = []
    for entry in items(mapping(app_yaml).get("images")):
        repo, image = text(entry.get("repo")), text(entry.get("image"))
        if not (repo or image):
            continue
        tag_path: str | None = DEFAULT_TAG_PATH
        if "tagPath" in entry:
            tag_path = text(entry["tagPath"])
        found.append({"repo": repo, "image": image, "tag_path": tag_path})
    return found


def level_pins(app_yaml: Any, values: Any) -> dict[str, Any] | None:
    """What one level's values file pins, or None when the file is unreadable.

    The whole of what is read from a values file: `chartVersion`, and the
    value at each image's `tagPath`. Each comes with a `problem` beside it
    (`missing`, `not-text` or `bad-path`) so the page can tell "nothing is
    pinned" from "something is, and we will not guess at it".
    """
    if not isinstance(values, dict):
        return None
    chart_version, chart_problem = _pinned(values.get("chartVersion"))
    images = []
    for image in app_images(app_yaml):
        tag, problem = _at_path(values, image["tag_path"])
        images.append(
            {"image": image["image"] or image["repo"], "tag": tag, "problem": problem}
        )
    return {
        "chart_version": chart_version,
        "chart_version_problem": chart_problem,
        "images": images,
    }


def _at_path(values: dict[str, Any], path: Any) -> tuple[str | None, str | None]:
    """The pinned text at a `tagPath` such as `.image.gandalf.tag`.

    Upstream writes these for yq. This reads the one shape they use, a dot
    followed by plain keys, and calls anything else (brackets, quotes, pipes,
    wildcards, an empty segment) `bad-path` rather than implementing yq: a
    path we half-understand could resolve to a value nobody declared as a
    tag. A key that is absent, or an intermediate that is not a mapping,
    is `missing`.
    """
    if not isinstance(path, str) or not path.startswith("."):
        return None, "bad-path"
    segments = path[1:].split(".")
    if not all(_PATH_SEGMENT.fullmatch(segment) for segment in segments):
        return None, "bad-path"
    node: Any = values
    for segment in segments:
        node = mapping(node).get(segment)
    return _pinned(node)


def _pinned(value: Any) -> tuple[str | None, str | None]:
    """A pinned version or tag as text, or the reason there is none.

    Strings only, by the rule every version reader here follows: YAML reads an
    unquoted `1.10` as the number 1.1, so `str` of a number can name a release
    that was never made. Helmfile quotes `chartVersion` on its way to Helm, so
    an unquoted one works upstream and would be wrong here.
    """
    if value is None:
        return None, "missing"
    pinned = text(value)
    if pinned:
        return pinned, None
    return None, "missing" if isinstance(value, str) else "not-text"


def app_matches(
    app_names: list[str],
    apps_meta: dict[str, dict[str, Any]],
    components: list[ComponentFile],
) -> dict[str, dict[str, Any]]:
    """Which component each app in translator-deployments belongs to.

    The rules are tried in order and the first that matches wins, as in
    `charts.chart_matches`, and the answer has the same four keys:

    | Rule | Confidence | What it reads |
    |---|---|---|
    | `identifiers.deployment_app` names the app | `recorded` | the component file |
    | an `images[].repo` is the component's source repository | `strong` | `app.yaml` |
    | the app is named for a chart the component records | `suggested` | the component file |
    | the app is named for the component's id | `suggested` | the component file |

    Only `recorded` changes anything on the page: a row shows a record for
    the apps its file names, and for no others. The other rules exist for the
    sync summary, which prints each app no component records beside the
    component it looks like, so that recording a newly moved component is one
    line somebody adds on purpose rather than something a new directory
    upstream does to the page by itself.

    The image rule is `strong` where the chart matcher's is `plausible`,
    because `repo` is a field `app.yaml` declares as the repository whose
    releases produce the image, not a repository guessed from an image name.
    The name rules are `suggested`: the developer guide tells a team to name
    its directory for the release ITRB already runs, which is usually the
    translator-devops chart's name, but a name is still only a name
    (`charts.py` matched `aragorn` to the wrong component that way).
    """
    matched: dict[str, dict[str, Any]] = {}
    for app in app_names:
        meta = apps_meta.get(app) or {}
        matched[app] = _match_one_app(app, meta, components)
    return matched


def _match_one_app(
    app: str, meta: dict[str, Any], components: list[ComponentFile]
) -> dict[str, Any]:
    for confidence, rule in _APP_RULES:
        found = [
            (component, evidence)
            for component in components
            if (evidence := rule(app, meta, component))
        ]
        if found:
            return {
                "component": found[0][0].id,
                "components": [component.id for component, _ in found],
                "confidence": confidence,
                "evidence": found[0][1],
            }
    return {"component": None, "components": [], "confidence": "none", "evidence": ""}


def _recorded_app(app: str, meta: dict[str, Any], c: ComponentFile) -> str | None:
    # Exactly, unlike a chart name: the name is a path on GitHub, where
    # `Gandalf` and `gandalf` are two directories.
    if app in c.deployment_apps:
        return f"recorded: {c.id} lists identifiers.deployment_app {app}"
    return None


def _app_releases_the_repository(
    app: str, meta: dict[str, Any], c: ComponentFile
) -> str | None:
    repo = github_repo(c.repository("source"))
    if not repo:
        return None
    for image in app_images(meta.get("app")):
        if image["repo"] and image["repo"].lower() == repo.lower():
            return f"image repository: {repo}, {c.id}'s source repository"
    return None


def _app_named_for_a_chart(app: str, meta: dict[str, Any], c: ComponentFile) -> str | None:
    for chart in c.helm_charts:
        if chart.lower() == app.lower():
            return f"chart name: {c.id} records the translator-devops chart {chart}"
    return None


def _app_named_for_id(app: str, meta: dict[str, Any], c: ComponentFile) -> str | None:
    if app.lower() == c.id.lower():
        return f"app name: equals the component id {c.id}"
    return None


_AppRule = Callable[[str, dict[str, Any], ComponentFile], str | None]

_APP_RULES: tuple[tuple[str, _AppRule], ...] = (
    ("recorded", _recorded_app),
    ("strong", _app_releases_the_repository),
    ("suggested", _app_named_for_a_chart),
    ("suggested", _app_named_for_id),
)
