"""The catalog/components/*.yaml data files, and the schema they must satisfy.

Named for the files rather than for a module: `tests/test_components.py` tests
`components.py`, which parses them. This one asserts the data is well formed
before anything tries to parse it.

These files do not feed the generator yet — loading.py still reads the sheet
CSV. The checks here are what stops them drifting into a second, wrong source
of truth in the meantime.
"""

import csv
import json
import re
from pathlib import Path

import jsonschema
import pytest
import yaml

from translator_diagram.deployment_records import REPOSITORY, app_url

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog"
COMPONENTS_DIR = CATALOG / "components"
SCHEMA_PATH = CATALOG / "schema" / "component.schema.json"
UNKNOWN_PATH = CATALOG / "unknown.yaml"
UNKNOWN_SCHEMA_PATH = CATALOG / "schema" / "unknown.schema.json"

# The `diagram:` flags and the values the schema already gives them.
DIAGRAM_FLAG_DEFAULTS = {"ubiquitous": False, "hide": False}
ENRICHED_EXAMPLE_PATH = ROOT / "docs" / "examples" / "name-lookup-enriched.yaml"

COMPONENT_FILES = sorted(COMPONENTS_DIR.glob("*.yaml"))


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _validator_for(schema: dict) -> type:
    """The validator class the schema's own `$schema` asks for.

    `validator_for` falls back to the latest supported draft both when
    `$schema` is missing and when it is present but unrecognised, which would
    let a typo'd URI silently change the validation semantics. `default=None`
    turns both into a failure here instead.
    """
    validator = jsonschema.validators.validator_for(schema, default=None)
    assert validator is not None, (
        f"schema does not declare a recognised $schema: {schema.get('$schema')!r}"
    )
    return validator


@pytest.fixture(scope="module")
def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def unknown() -> dict:
    return _load(UNKNOWN_PATH)


@pytest.fixture(scope="module")
def components() -> dict[str, dict]:
    return {path.stem: _load(path) for path in COMPONENT_FILES}


@pytest.fixture(scope="module")
def claimed_charts(components) -> dict[str, list[str]]:
    """Chart name -> the component ids recording it.

    A list, not a single id: `identifiers.helm_chart` is one name or several,
    and three shepherd components legitimately share one chart.
    """
    claimed: dict[str, list[str]] = {}
    for cid, data in components.items():
        recorded = (data.get("identifiers") or {}).get("helm_chart")
        if isinstance(recorded, str):
            recorded = [recorded]
        for name in recorded or []:
            claimed.setdefault(name, []).append(cid)
    return claimed


def test_there_are_components():
    # A glob that quietly matches nothing would make every test below pass.
    assert COMPONENT_FILES, f"no *.yaml under {COMPONENTS_DIR}"


class TestSchema:
    def test_schema_is_itself_valid(self, schema):
        _validator_for(schema).check_schema(schema)

    def test_an_unresolvable_schema_is_refused(self):
        # The point of reading $schema from the file is that a missing or
        # typo'd URI stops the suite rather than silently validating against
        # whatever draft jsonschema considers newest that week.
        for bad in ({"type": "object"}, {"$schema": "https://example.invalid/no"}):
            with pytest.raises(AssertionError):
                _validator_for(bad)

    def test_helm_chart_takes_one_name_or_several(self, schema):
        # One component can be deployed by two charts -- a web server and its
        # loader -- and the alternative to widening this key was inventing a
        # second one that means the same thing.
        validator = _validator_for(schema)(schema)
        document = _load(COMPONENTS_DIR / "name-lookup.yaml")
        for value in ("name-lookup", ["web-server", "loader"], None):
            document["identifiers"]["helm_chart"] = value
            assert not list(validator.iter_errors(document)), value
        # ...but not the same chart twice, which would fetch it twice and read
        # as two deployments.
        document["identifiers"]["helm_chart"] = ["shepherd", "shepherd"]
        assert list(validator.iter_errors(document))

    def test_deployment_app_takes_one_directory_name_or_several(self, schema):
        validator = _validator_for(schema)(schema)
        document = _load(COMPONENTS_DIR / "name-lookup.yaml")
        for value in ("name-lookup", ["web-server", "loader"], "jaeger_v2"):
            document["identifiers"]["deployment_app"] = value
            assert not list(validator.iter_errors(document)), value
        # No null: "not moved yet" is the absent key, and nothing needs to say
        # "checked, and it will never have one" while the move is under way.
        # And no name that is not a single directory: it goes into a cache
        # path and a URL.
        for bad in (None, "", [], ["a", "a"], "../x", "apps/x", "a b", 3):
            document["identifiers"]["deployment_app"] = bad
            assert list(validator.iter_errors(document)), bad

    def test_third_party_names_its_software(self, schema):
        # The block exists to say *what* we deploy, so a bare `third_party: {}`
        # would mark a component third-party without saying of what; and its
        # url is a link the Component view renders, so it takes the same http(s) rule
        # as a repository's.
        validator = _validator_for(schema)(schema)
        document = _load(COMPONENTS_DIR / "jaeger.yaml")
        for value in (
            {"software": "Jaeger"},
            {"software": "Jaeger", "url": "https://www.jaegertracing.io/"},
            None,
        ):
            document["third_party"] = value
            assert not list(validator.iter_errors(document)), value
        for bad in (
            {},
            {"url": "https://www.jaegertracing.io/"},
            {"software": ""},
            {"software": "Jaeger", "url": "ftp://x"},
            {"software": "Jaeger", "version": "1.60"},
        ):
            document["third_party"] = bad
            assert list(validator.iter_errors(document)), bad

    @pytest.mark.parametrize(
        "path",
        [("hosted_at",), ("environments", "ci", "location"), ("layer",)],
        ids=lambda p: p[-1],
    )
    def test_a_misspelt_host_or_layer_is_refused(self, schema, path):
        # The code compares these by exact text (`hosted_at == "Local"`, a
        # row per layer), so a typo would pass silently as a new host or a new
        # band. test_file_validates only sees files that already comply, so it
        # would not notice the enum going missing; this does.
        validator = _validator_for(schema)(schema)
        document = _load(COMPONENTS_DIR / "docmetadata-api.yaml")
        *parents, key = path
        target = document
        for step in parents:
            target = target[step]
        target[key] = "itrb"
        assert list(validator.iter_errors(document))

    def test_examples_stop_at_three(self, schema):
        # Examples document a component and smoke-check it. A fourth is the
        # start of a test suite, which belongs in the Test Harness instead.
        validator = _validator_for(schema)(schema)
        document = _load(COMPONENTS_DIR / "docmetadata-api.yaml")
        example = {"description": "One PMID", "path": "publications?pubids=PMID:1"}
        for count, allowed in ((0, False), (1, True), (3, True), (4, False)):
            document["examples"] = [example] * count
            assert bool(list(validator.iter_errors(document))) is not allowed, count

    def test_a_summary_is_one_short_line(self, schema):
        # It is the Component view's subtitle and, once #19 lands, the
        # diagram's tooltip. Anything longer belongs in `description`.
        validator = _validator_for(schema)(schema)
        document = _load(COMPONENTS_DIR / "docmetadata-api.yaml")
        for summary, allowed in (
            ("x" * 160, True),
            ("x" * 161, False),
            ("One line.\nAnd another.", False),
            ("", False),
        ):
            document["summary"] = summary
            assert bool(list(validator.iter_errors(document))) is not allowed, summary

    @pytest.mark.parametrize("path", COMPONENT_FILES, ids=lambda p: p.stem)
    def test_file_validates(self, path, schema):
        errors = sorted(
            _validator_for(schema)(schema).iter_errors(_load(path)),
            key=lambda e: list(e.path),
        )
        assert not errors, "\n".join(
            f"{path.name}: {'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}"
            for e in errors
        )

    @pytest.mark.parametrize("path", COMPONENT_FILES, ids=lambda p: p.stem)
    def test_a_description_keeps_its_line_breaks(self, path):
        # `>` folds a single line break into a space and a blank line into one
        # break, so a Markdown list collapses into its first item and two
        # paragraphs into one, and nothing errors. TD.fmt.prose needs the
        # breaks as written, which only a `|` block keeps.
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^description:\s*>", text, re.MULTILINE), (
            f"{path.name}: write `description:` as a `|` block, not `>`"
        )


class TestIdentity:
    @pytest.mark.parametrize("path", COMPONENT_FILES, ids=lambda p: p.stem)
    def test_id_matches_filename(self, path):
        # The filename is how a human finds the file and how every reference
        # resolves; letting the two drift would give one component two names.
        assert _load(path)["id"] == path.stem

    def test_ids_are_unique_case_insensitively(self, components):
        # validation.validate matches references case-insensitively, and a
        # case-insensitive filesystem cannot hold both spellings anyway.
        seen: dict[str, str] = {}
        for cid in components:
            clash = seen.setdefault(cid.lower(), cid)
            assert clash == cid, f"{cid} and {clash} differ only by case"


class TestReferences:
    def test_every_reference_has_a_file(self, components):
        # The file set must be closed: the generator hard-errors on an unknown
        # id, and a referenced-but-filtered component still needs a file so it
        # can be drawn as a ghost node.
        known = set(components)
        for cid, data in components.items():
            connections = data.get("connections") or {}
            refs = connections.get("gets_results_from", []) + connections.get(
                "calls", []
            )
            for ref in refs:
                target = ref.lstrip("~")
                assert target in known, f"{cid} references unknown id {target!r}"

    def test_no_component_references_itself(self, components):
        for cid, data in components.items():
            connections = data.get("connections") or {}
            refs = connections.get("gets_results_from", []) + connections.get(
                "calls", []
            )
            assert cid not in {r.lstrip("~") for r in refs}


class TestDiagram:
    # `connections:` keeps its empty lists, because `gets_results_from: []`
    # is a claim -- checked, there are none -- under the same absent-vs-null
    # convention as the rest of the format. A `diagram:` flag at its default
    # claims nothing the schema does not already say, so it should not be
    # written at all. All 26 files carried `ubiquitous: false` and
    # `hide: false` before that distinction was drawn.

    def test_no_file_writes_a_flag_at_its_default(self, components):
        for cid, data in components.items():
            diagram = data.get("diagram") or {}
            for flag, default in DIAGRAM_FLAG_DEFAULTS.items():
                if flag not in diagram:
                    continue
                assert diagram[flag] != default, (
                    f"{cid} writes diagram.{flag}: {default}, which is the "
                    f"schema default -- omit it, and omit diagram: entirely "
                    f"once it is empty"
                )

    def test_a_present_block_says_something(self, components):
        for cid, data in components.items():
            if "diagram" in data:
                assert data["diagram"], f"{cid} has an empty diagram: block"


class TestOwners:
    def test_every_owner_has_a_colour(self, components):
        # A new owner arriving without a colour would silently take a fallback
        # from the palette, and the legend would stop matching the sheet.
        with (CATALOG / "owner-colors.csv").open(encoding="utf-8-sig") as f:
            known = {row["owner"] for row in csv.DictReader(f)}
        for cid, data in components.items():
            assert data["owner"] in known, (
                f"{cid}: owner {data['owner']!r} is not in catalog/owner-colors.csv"
            )


class TestEndpoints:
    @pytest.mark.parametrize("path", COMPONENT_FILES, ids=lambda p: p.stem)
    def test_endpoint_paths_are_relative(self, path):
        # `endpoints` are joined onto an environment's base URL. An absolute
        # URL here would silently win over the base and pin every environment
        # to whichever one it happened to name.
        for kind, value in (_load(path).get("endpoints") or {}).items():
            if value is None:
                continue
            assert not value.startswith(("http://", "https://", "/")), (
                f"{path.name}: endpoints.{kind} must be relative, got {value!r}"
            )

    @pytest.mark.parametrize("path", COMPONENT_FILES, ids=lambda p: p.stem)
    def test_example_paths_are_relative(self, path):
        # Joined onto each environment's base URL for the same reason, so one
        # example covers every environment.
        for i, example in enumerate(_load(path).get("examples") or []):
            value = example["path"]
            assert not value.startswith(("http://", "https://", "/")), (
                f"{path.name}: examples[{i}].path must be relative, got {value!r}"
            )


class TestUnknown:
    """unknown.yaml — the holding pen for identifiers no component claims."""

    def test_validates(self, unknown):
        schema = json.loads(UNKNOWN_SCHEMA_PATH.read_text(encoding="utf-8"))
        _validator_for(schema).check_schema(schema)
        errors = sorted(
            _validator_for(schema)(schema).iter_errors(unknown),
            key=lambda e: list(e.path),
        )
        assert not errors, "\n".join(
            f"unknown.yaml: {'/'.join(str(p) for p in e.path)}: {e.message}"
            for e in errors
        )

    @pytest.mark.parametrize(
        ("status", "field"),
        [
            ("not-recorded", "component"),
            ("operation", "component"),
            ("needs-decision", "note"),
            ("out-of-scope", "evidence"),
        ],
    )
    def test_status_requires_the_field_that_justifies_it(self, status, field):
        # test_validates only runs the schema over the real file, which
        # already complies, so it would not notice one of these `if`/`then`
        # rules going missing. catalog/README.md's table promises
        # them; this holds the schema to it.
        schema = json.loads(UNKNOWN_SCHEMA_PATH.read_text(encoding="utf-8"))
        validator = _validator_for(schema)(schema)
        entry = {"name": "x", "status": status, "first_seen": "2026-09-30"}
        assert not validator.is_valid({"helm_charts": [entry]}), (
            f"a `{status}` entry without `{field}` should fail the schema"
        )
        entry[field] = "x"
        assert validator.is_valid({"helm_charts": [entry]})

    def test_otel_names_are_claimed_once(self, components, unknown):
        # An identifier claimed in two places is worse than one claimed
        # nowhere: the second claim is invisible, and whichever consumer reads
        # first wins.
        owners: dict[str, str] = {}
        for cid, data in components.items():
            for name in (data.get("identifiers") or {}).get("otel_services") or []:
                assert name not in owners, (
                    f"OTel service {name!r} claimed by both {owners[name]} and {cid}"
                )
                owners[name] = cid
        for entry in unknown.get("otel_services") or []:
            name = entry["name"]
            assert name not in owners, (
                f"OTel service {name!r} is in unknown.yaml but is already "
                f"claimed by catalog/components/{owners[name]}.yaml — promote it by "
                f"deleting the unknown.yaml entry"
            )
            owners[name] = "unknown.yaml"

    def test_helm_charts_are_claimed_once(self, unknown, claimed_charts):
        # The mirror of the OTel rule, with one difference: a chart may be
        # claimed by several components -- the three shepherds share one -- so
        # what must not happen is a chart being claimed here *and* held in the
        # pen, which is how a chart ends up recorded and reported unattributed
        # at the same time.
        for entry in unknown.get("helm_charts") or []:
            name = entry["name"]
            assert name not in claimed_charts, (
                f"Helm chart {name!r} is in unknown.yaml but is already "
                f"claimed by {', '.join(claimed_charts[name])} — promote it by "
                f"deleting the unknown.yaml entry"
            )

    def test_a_recorded_app_links_its_directory(self, components):
        # The page links a record through `deployment_records.app_url`, and
        # the file's own `role: deployment` link is what a reader of the file
        # follows. One without the other, or two that disagree, is a typo in
        # one of them.
        for cid, data in components.items():
            recorded = (data.get("identifiers") or {}).get("deployment_app")
            apps = [recorded] if isinstance(recorded, str) else list(recorded or [])
            linked = {
                repository["url"]
                for repository in data.get("repositories") or []
                if repository.get("role") == "deployment"
                and f"github.com/{REPOSITORY}/" in repository["url"]
            }
            assert linked == {app_url(app) for app in apps}, (
                f"catalog/components/{cid}.yaml: identifiers.deployment_app and "
                f"its `role: deployment` links to {REPOSITORY} must name the "
                f"same apps"
            )

    def test_a_not_recorded_chart_is_not_already_recorded(self, unknown, claimed_charts):
        # `not-recorded` on a chart means "we know which component this
        # deploys, and that component's file does not say so yet". Once it
        # does, the entry is stale and this fails rather than letting it rot.
        for entry in unknown.get("helm_charts") or []:
            if entry["status"] != "not-recorded":
                continue
            assert entry["component"] not in claimed_charts.get(entry["name"], []), (
                f"unknown.yaml: chart {entry['name']!r} is marked not-recorded "
                f"but catalog/components/{entry['component']}.yaml now claims it — "
                f"delete the entry"
            )

    def test_not_recorded_entries_really_have_no_file(self, components, unknown):
        # `not-recorded` means "a component we know of that has no file yet".
        # Once the file exists the entry is stale and should have been
        # promoted, so this fails rather than letting it rot.
        for entry in unknown.get("otel_services") or []:
            if entry["status"] != "not-recorded":
                continue
            assert entry["component"] not in components, (
                f"unknown.yaml: {entry['name']!r} is marked not-recorded but "
                f"catalog/components/{entry['component']}.yaml exists — move the name "
                f"into that file's identifiers.otel_services"
            )


class TestEnrichedExample:
    def test_recorded_block_matches_the_component_file(self):
        # The example's whole argument is that `pulled:` comes from `recorded:`
        # and nothing else. If the two drift, it argues for a file that does
        # not exist — which is how it went wrong once already, when
        # name-lookup gained otel_services and the example did not.
        example = _load(ENRICHED_EXAMPLE_PATH)["recorded"]
        component = _load(COMPONENTS_DIR / "name-lookup.yaml")
        assert example == component, (
            "docs/examples/name-lookup-enriched.yaml's `recorded:` block is no "
            "longer catalog/components/name-lookup.yaml verbatim"
        )
