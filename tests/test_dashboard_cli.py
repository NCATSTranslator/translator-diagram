"""Tests for translator_diagram.dashboard_cli.

Mostly one question: which way round the privacy flag defaults. That is the
safety property of the whole filter — a forgotten flag must cost information
rather than publish it — and it lives in the CLI rather than in privacy.py, so
nothing in test_privacy.py can hold it in place.
"""

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from translator_diagram import dashboard_cli
from translator_diagram.dashboard_cli import DEFAULT_COMPONENTS, build_main, sync_main
from translator_diagram.files import manifest_path

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def workspace(tmp_path):
    """A catalog, a sync cache and a policy, under tmp."""
    catalog = tmp_path / "catalog"
    components = catalog / "components"
    components.mkdir(parents=True)
    for cid in ("keeper", "secret"):
        (components / f"{cid}.yaml").write_text(
            f"id: {cid}\n"
            f"name: {cid}\n"
            "owner: DOGSLED\n"
            "environments:\n"
            "  ci:\n"
            "    url: https://example.invalid/\n"
            "refactor_status: New in Refactor\n"
        )
    sync = tmp_path / "sync"
    sync.mkdir()
    manifest_path(sync).write_text(
        json.dumps({"finished_at": "2026-09-01T00:00:00+00:00", "counts": {}})
    )
    # owner-colors.csv lives only in catalog/, so a workspace without one
    # has no colours to find -- the same as any other checkout.
    (catalog / "owner-colors.csv").write_text("owner,color\nDOGSLED,#42A5F5\n")
    # sync-components reads which devops charts were reviewed from here.
    (catalog / "unknown.yaml").write_text(
        "helm_charts:\n  - name: old-chart\n    status: retired\n")
    # A checkout has one of these too, and build-dashboard now refuses to
    # guess at the row order without it.
    (catalog / "flow-steps.yaml").write_text(
        "stages:\n"
        "  - title: Serving\n"
        "    description: Answers questions.\n"
        "    components: [keeper, secret]\n"
        "unplaced:\n"
        "  description: Nothing is unplaced.\n"
        "  components: []\n"
    )
    # The schema the Component view lists every field from; the real one,
    # since a build without it stops.
    (catalog / "schema").mkdir()
    (catalog / "schema" / "component.schema.json").write_text(
        (REPO / "catalog" / "schema" / "component.schema.json").read_text()
    )
    config = tmp_path / "config"
    config.mkdir()
    (config / "privacy.yaml").write_text(
        "components:\n"
        "  - id: secret\n"
        "    reason: Not for publication.\n"
        "fields:\n"
        "  - name: notes\n"
        "    reason: Free text.\n"
    )
    return tmp_path


def _run(workspace, *args):
    """Run build-dashboard from inside the workspace, so the policy is found
    by the same upward walk the real command uses."""
    runner = CliRunner()
    # Runs from a scratch directory inside the workspace, so load_policy's
    # upward walk finds workspace/config/privacy.yaml and nothing above it.
    with runner.isolated_filesystem(temp_dir=workspace):
        result = runner.invoke(
            build_main,
            [
                "--components", str(workspace / "catalog" / "components"),
                "--sync-dir", str(workspace / "sync"),
                "--output-dir", str(workspace / "out"),
                *args,
            ],
        )
    payload_path = workspace / "out" / "overview.json"
    payload = json.loads(payload_path.read_text()) if payload_path.exists() else None
    return result, payload


class TestTheFlagDefaultsToWithholding:
    def test_a_plain_build_applies_the_policy(self, workspace):
        result, payload = _run(workspace)
        assert result.exit_code == 0, result.output
        assert [row["id"] for row in payload["rows"]] == ["keeper"]
        assert payload["redacted"]["components"] == 1
        assert "secret" not in json.dumps(payload)

    def test_the_isolated_line_names_what_the_page_shows(self, workspace):
        # Neither workspace component records an edge. The line is read off
        # the published rows, so a withheld component is not listed there.
        result, _ = _run(workspace)
        assert "No recorded dependencies for: keeper\n" in result.output
        result, _ = _run(workspace, "--include-private")
        assert "No recorded dependencies for: keeper, secret\n" in result.output

    def test_include_private_builds_everything(self, workspace):
        result, payload = _run(workspace, "--include-private")
        assert result.exit_code == 0, result.output
        assert [row["id"] for row in payload["rows"]] == ["keeper", "secret"]
        assert "redacted" not in payload

    def test_a_full_build_says_it_must_not_be_published(self, workspace):
        """The only warning a local operator gets before emailing the file on."""
        result, _ = _run(workspace, "--include-private")
        assert "Do not publish" in result.output

    def test_a_withholding_build_names_what_it_withheld(self, workspace):
        result, _ = _run(workspace)
        assert "Withheld 1 components (secret)" in result.output


class TestTheOutputIsOnlyThePage:
    def test_a_build_writes_the_page_and_its_payload_and_nothing_else(self, workspace):
        """What write_dashboard writes is pinned in test_dashboard.py. This
        pins that the command adds nothing of its own beside it, since the
        command is what the Pages workflow runs before uploading the whole
        directory."""
        result, _ = _run(workspace)
        assert result.exit_code == 0, result.output
        written = {p.relative_to(workspace / "out").as_posix()
                   for p in (workspace / "out").rglob("*")}
        assert written == {"index.html", "overview.json"}
        assert "not written by this build" not in result.output

    def test_a_build_names_what_it_found_there_and_did_not_write(self, workspace):
        """A leftover is served beside the page by a preview, so the build
        says so — and leaves it, since --output-dir can name any directory."""
        (workspace / "out" / "notes").mkdir(parents=True)
        (workspace / "out" / "notes" / "AGENTS.md").write_text("stale")
        result, _ = _run(workspace)
        assert result.exit_code == 0, result.output
        assert "not written by this build: notes/AGENTS.md." in result.output
        assert (workspace / "out" / "notes" / "AGENTS.md").exists()


class TestAFullBuildHasItsOwnDirectory:
    """So it cannot overwrite the publishable build and be shared from there."""

    def _outputs(self, workspace, *args):
        with CliRunner().isolated_filesystem(temp_dir=workspace) as cwd:
            result = CliRunner().invoke(build_main, [
                "--components", str(workspace / "catalog" / "components"),
                "--sync-dir", str(workspace / "sync"),
                *args,
            ])
            assert result.exit_code == 0, result.output
            return sorted(
                str(path.relative_to(cwd)) for path in Path(cwd).rglob("overview.json")
            )

    def test_a_plain_build_writes_the_public_directory(self, workspace):
        assert self._outputs(workspace) == ["data/dashboard/overview.json"]

    def test_a_full_build_writes_somewhere_else(self, workspace):
        assert self._outputs(workspace, "--include-private") == [
            "data/dashboard-private/overview.json"
        ]

    def test_an_explicit_directory_wins_over_either_default(self, workspace):
        """The private default is a default: someone who names a directory
        gets that directory, with or without the flag."""
        for args in ([], ["--include-private"]):
            assert self._outputs(workspace, "--output-dir", "chosen", *args) == [
                "chosen/overview.json"
            ], args


class TestAFullBuildLeftInThePublicDirectoryIsNamed:
    """Before full builds had their own directory, --include-private wrote
    over data/dashboard/, with no banner. A build elsewhere leaves that page
    in place, so it says what is there."""

    def _build_beside(self, workspace, payload, *args):
        with CliRunner().isolated_filesystem(temp_dir=workspace) as cwd:
            public = Path(cwd) / "data" / "dashboard"
            public.mkdir(parents=True)
            (public / "overview.json").write_text(json.dumps(payload))
            result = CliRunner().invoke(build_main, [
                "--components", str(workspace / "catalog" / "components"),
                "--sync-dir", str(workspace / "sync"),
                *args,
            ])
            assert result.exit_code == 0, result.output
            return result.output

    def test_an_unlabelled_full_build_is_named(self, workspace):
        output = self._build_beside(workspace, {"rows": []}, "--include-private")
        assert "data/dashboard holds a full build, from before" in output

    def test_a_labelled_full_build_is_named(self, workspace):
        output = self._build_beside(workspace, {"full_build": True},
                                    "--include-private")
        assert "data/dashboard holds a full build." in output

    @pytest.mark.parametrize("payload", [
        {"full_build": False},
        {"redacted": {"components": 2}},  # a plain build from before the key
    ])
    def test_a_publishable_build_is_not(self, workspace, payload):
        output = self._build_beside(workspace, payload, "--include-private")
        assert "holds a full build" not in output

    def test_a_build_into_the_public_directory_does_not_check_it(self, workspace):
        """It has just replaced whatever was there."""
        output = self._build_beside(workspace, {"rows": []})
        assert "holds a full build" not in output


class TestAMissingPolicyStopsTheBuild:
    def test_no_policy_and_no_flag_is_an_error(self, workspace):
        """Not an empty policy. "Cannot find the file" must never be the path
        that produces a publishable-looking full build."""
        (workspace / "config" / "privacy.yaml").unlink()
        result, _ = _run(workspace)
        assert result.exit_code != 0
        assert "No privacy policy" in result.output

    def test_no_policy_is_fine_with_the_flag(self, workspace):
        (workspace / "config" / "privacy.yaml").unlink()
        result, payload = _run(workspace, "--include-private")
        assert result.exit_code == 0, result.output
        assert len(payload["rows"]) == 2


class TestAMissingStageFileStopsTheBuild:
    def test_no_stages_and_no_walk_is_an_error(self, workspace):
        """The row order is a decision, not something to be derived. Without
        the file the page would silently show data-flow order instead."""
        (workspace / "catalog" / "flow-steps.yaml").unlink()
        result, _ = _run(workspace)
        assert result.exit_code != 0
        assert "No stage file" in result.output


class TestAMissingSchemaStopsTheBuild:
    def test_no_schema_is_an_error(self, workspace):
        """The Component view's Recorded section lists every field the schema
        allows; without it a file would show no gaps at all."""
        (workspace / "catalog" / "schema" / "component.schema.json").unlink()
        result, _ = _run(workspace)
        assert result.exit_code != 0
        assert "No component schema" in result.output


class TestSyncReadsTheTokenFromDotEnv:
    """sync-components takes GITHUB_TOKEN from a .env, as generate-diagram
    takes GOOGLE_SHEET_ID. Without this, the GITHUB_TOKEN= line env.default
    offers would do nothing for the one command that sends it."""

    @pytest.fixture
    def token_seen(self, monkeypatch, workspace):
        # A copy of the environment, so whatever load_dotenv writes is gone
        # after the test rather than leaking a token into the next one.
        monkeypatch.setattr(os, "environ", dict(os.environ))
        os.environ.pop("GITHUB_TOKEN", None)
        seen = {}

        class Report:
            def to_dict(self):
                return {"counts": {"succeeded": 1, "attempted": 1, "cached": 0, "failed": 0}}

        def fake_sync(*args, **kwargs):
            seen["token"] = os.environ.get("GITHUB_TOKEN")
            return Report()

        monkeypatch.setattr(dashboard_cli, "sync", fake_sync)

        def run(dotenv):
            (workspace / ".env").write_text(dotenv)
            runner = CliRunner()
            with runner.isolated_filesystem(temp_dir=workspace):
                result = runner.invoke(sync_main, [
                    "--components", str(workspace / "catalog" / "components"),
                    "--unknown", str(workspace / "catalog" / "unknown.yaml"),
                    "--output-dir", str(workspace / "sync"),
                ])
            assert result.exit_code == 0, result.output
            return seen["token"]

        return run

    def test_a_token_in_dotenv_reaches_the_fetches(self, token_seen):
        assert token_seen("GITHUB_TOKEN=from-the-file\n") == "from-the-file"

    def test_the_environment_wins_over_the_file(self, token_seen):
        # What keeps a CI runner's token in charge of a checkout that has a
        # .env lying about.
        os.environ["GITHUB_TOKEN"] = "from-the-environment"
        assert token_seen("GITHUB_TOKEN=from-the-file\n") == "from-the-environment"

    def test_the_empty_template_line_sends_no_token(self, token_seen):
        # env.default's `GITHUB_TOKEN=` copied as it is: an empty value, which
        # _headers treats as no token at all.
        assert not token_seen("GITHUB_TOKEN=\n")


def test_sync_reads_the_reviewed_charts_from_unknown_yaml(workspace, monkeypatch):
    seen = {}

    class Report:
        def to_dict(self):
            return {"counts": {"succeeded": 1, "attempted": 1, "cached": 0, "failed": 0}}

    def fake_sync(*args, **kwargs):
        seen["reviews"] = kwargs.get("reviews")
        return Report()

    monkeypatch.setattr(dashboard_cli, "sync", fake_sync)
    args = ["--components", str(workspace / "catalog" / "components"),
            "--unknown", str(workspace / "catalog" / "unknown.yaml"),
            "--output-dir", str(workspace / "sync")]
    result = CliRunner().invoke(sync_main, args)
    assert result.exit_code == 0, result.output
    assert seen["reviews"] == {"old-chart": "retired"}

    # A directory of a few component files, with no unknown.yaml beside it,
    # syncs: the reviews come from --unknown, not from the directory's parent.
    subset = workspace / "subset"
    subset.mkdir()
    for path in (workspace / "catalog" / "components").glob("*.yaml"):
        (subset / path.name).write_text(path.read_text())
    seen.clear()
    result = CliRunner().invoke(
        sync_main, ["--components", str(subset), *args[2:]])
    assert result.exit_code == 0, result.output
    assert seen["reviews"] == {"old-chart": "retired"}

    # Without the file every unclaimed chart would read as unreviewed, so the
    # command stops before fetching anything instead.
    (workspace / "catalog" / "unknown.yaml").unlink()
    seen.clear()
    result = CliRunner().invoke(sync_main, args)
    assert result.exit_code != 0
    assert "unknown.yaml is missing" in result.output
    assert not seen


def test_a_sync_from_a_subdirectory_refuses_rather_than_writing_there(
    workspace, monkeypatch
):
    # The output directory is relative to the working directory, and only
    # /data/ at the root is gitignored, so a sync that found the components by
    # walking up would leave its cache where git can see it.
    subdirectory = workspace / "catalog"
    monkeypatch.chdir(subdirectory)
    result = CliRunner().invoke(sync_main, [])
    assert result.exit_code != 0
    assert "No components directory" in result.output
    assert not (subdirectory / "data").exists()


def test_the_default_components_directory_is_the_catalogs():
    # Every other test here passes --components, so a default left pointing
    # at a directory that has moved would only surface when someone runs
    # sync-components or build-dashboard with no flags.
    root = Path(__file__).resolve().parent.parent
    assert list((root / DEFAULT_COMPONENTS).glob("*.yaml"))


class TestWatch:
    def test_a_snapshot_sees_an_edit_an_addition_and_a_deletion(self, tmp_path):
        (tmp_path / "a.yaml").write_text("a")
        (tmp_path / "__pycache__").mkdir()
        (tmp_path / "__pycache__" / "x.pyc").write_text("x")
        out = tmp_path.parent / "out"
        before = dashboard_cli._snapshot([tmp_path, tmp_path / "missing"], out)
        assert list(before) == [tmp_path.resolve() / "a.yaml"]

        os.utime(tmp_path / "a.yaml", ns=(0, 0))
        assert dashboard_cli._snapshot([tmp_path], out) != before
        (tmp_path / "b.yaml").write_text("b")
        added = dashboard_cli._snapshot([tmp_path], out)
        (tmp_path / "b.yaml").unlink()
        assert dashboard_cli._snapshot([tmp_path], out) != added

    def test_a_snapshot_skips_an_output_directory_inside_a_root(self, tmp_path):
        (tmp_path / "a.yaml").write_text("a")
        (tmp_path / "preview").mkdir()
        (tmp_path / "preview" / "index.html").write_text("built")
        assert list(dashboard_cli._snapshot([tmp_path], tmp_path / "preview")) == [
            tmp_path.resolve() / "a.yaml"
        ]
        # An output directory around a root hides nothing in it.
        assert set(dashboard_cli._snapshot([tmp_path], tmp_path.parent)) == {
            tmp_path.resolve() / "a.yaml",
            tmp_path.resolve() / "preview" / "index.html",
        }

    def test_it_rebuilds_on_a_change_and_only_then(self, monkeypatch, workspace):
        monkeypatch.chdir(workspace)
        builds = []
        monkeypatch.setattr(dashboard_cli.subprocess, "run",
                            lambda command, **_: builds.append(command))
        component = next((workspace / "catalog" / "components").glob("*.yaml"))
        ticks = [
            lambda: os.utime(component, ns=(0, 0)),  # a change: rebuild
            lambda: None,                            # none: no rebuild
        ]

        def sleep(_seconds):
            if not ticks:
                raise KeyboardInterrupt
            ticks.pop(0)()

        monkeypatch.setattr(dashboard_cli.time, "sleep", sleep)
        result = CliRunner().invoke(build_main, [
            "--components", "catalog/components", "--sync-dir", "sync",
            "--output-dir", "out", "--include-private", "--watch",
        ])
        assert result.exit_code == 0, result.output
        assert len(builds) == 2
        assert "--watch" not in builds[0]
        assert "--include-private" in builds[0]

    def test_with_no_output_dir_it_builds_into_the_default(self, monkeypatch,
                                                           workspace):
        """The default depends on --include-private, so it is settled before
        the watch starts: the watch needs it to skip its own output, and each
        rebuild is passed it rather than choosing again."""
        monkeypatch.chdir(workspace)

        def stop(_seconds):
            raise KeyboardInterrupt

        monkeypatch.setattr(dashboard_cli.time, "sleep", stop)
        builds = []
        monkeypatch.setattr(dashboard_cli.subprocess, "run",
                            lambda command, **_: builds.append(command))
        for args, expected in (([], "data/dashboard"),
                               (["--include-private"], "data/dashboard-private")):
            builds.clear()
            result = CliRunner().invoke(build_main, [
                "--components", "catalog/components", "--sync-dir", "sync",
                "--watch", *args,
            ])
            assert result.exit_code == 0, result.output
            command = builds[0]
            assert command[command.index("--output-dir") + 1] == expected, args
