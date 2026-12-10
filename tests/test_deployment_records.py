"""Tests for translator_diagram.deployment_records."""

from pathlib import Path

import pytest

from translator_diagram.dashboard_cli import DEFAULT_SYNC_DIR
from translator_diagram.deployment_records import (
    APP_FILES,
    DEFAULT_TAG_PATH,
    LEVELS,
    app_dirs,
    app_images,
    app_meta,
    app_record,
    app_url,
    level_pins,
    safe_app_name,
)
from translator_diagram.files import (
    deployment_apps_index_path,
    deployment_file_path,
    read_json,
    read_yaml,
)

SYNC_DIR = Path(__file__).resolve().parent.parent / DEFAULT_SYNC_DIR

RECORD_KEYS = {"app", "chart", "release", "source_url"}
PIN_KEYS = {"chart_version", "chart_version_problem", "images"}
IMAGE_PIN_KEYS = {"image", "tag", "problem"}

GANDALF_APP = {
    "chart": "oci://ghcr.io/ranking-agent/charts/gandalf",
    "namespace": "sri",
    "images": [
        {
            "repo": "ranking-agent/gandalf",
            "image": "ghcr.io/ranking-agent/gandalf",
            "tagPath": ".image.gandalf.tag",
        }
    ],
}


def _cached_apps() -> list[str | None]:
    """Every app `sync-components` left an app.yaml for, or `[None]`.

    `data/` is gitignored scratch space, so a fresh checkout has none and this
    becomes one skipped case with a reason rather than a silent pass.
    """
    found = [
        app
        for app in app_dirs(read_json(deployment_apps_index_path(SYNC_DIR)))
        if deployment_file_path(SYNC_DIR, app, APP_FILES["app"]).is_file()
    ]
    return found or [None]


def _strings(node):
    """Every string anywhere in a nested value."""
    if isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)
    elif isinstance(node, str):
        yield node


class TestTheLayout:
    def test_an_app_has_one_file_and_one_per_level(self):
        assert LEVELS == ("ci", "test", "prod")
        assert APP_FILES == {
            "app": "app.yaml",
            "ci": "values-ci.yaml",
            "test": "values-test.yaml",
            "prod": "values-prod.yaml",
        }

    def test_app_meta_reads_each_file_under_its_key(self):
        asked = []

        def read_file(app, name):
            asked.append((app, name))
            return {"from": name}

        meta = app_meta(read_file, "gandalf")
        assert meta["app"] == {"from": "app.yaml"}
        assert meta["prod"] == {"from": "values-prod.yaml"}
        assert asked == [("gandalf", name) for name in APP_FILES.values()]

    def test_a_record_links_the_apps_directory_on_main(self):
        assert app_url("gandalf") == (
            "https://github.com/NCATSTranslator/translator-deployments"
            "/tree/main/apps/gandalf"
        )

    @pytest.mark.parametrize("name", ["gandalf", "jaeger_v2", "a.b-c", "0x"])
    def test_names_that_are_safe_in_a_path(self, name):
        assert safe_app_name(name)

    @pytest.mark.parametrize(
        "name", ["", "..", "../x", "a/b", ".hidden", "-x", "a b", None, 7, ["a"]]
    )
    def test_names_that_are_not(self, name):
        assert not safe_app_name(name)


class TestAppDirs:
    def test_directories_only_and_sorted(self):
        index = [
            {"name": "jaeger", "type": "dir"},
            {"name": "README.md", "type": "file"},
            {"name": "gandalf", "type": "dir"},
        ]
        assert app_dirs(index) == ["gandalf", "jaeger"]

    @pytest.mark.parametrize(
        "index", [None, {"message": "API rate limit exceeded"}, "<html>", 3]
    )
    def test_a_listing_it_cannot_read_names_no_apps(self, index):
        # The caller has to tell this from "the repository has no apps" by
        # whether the listing was a list at all; this only promises not to raise.
        assert app_dirs(index) == []

    def test_entries_of_the_wrong_shape_are_dropped(self):
        index = ["junk", {"type": "dir"}, {"name": 3, "type": "dir"},
                 {"name": "ok", "type": "dir"}]
        assert app_dirs(index) == ["ok"]

    def test_a_name_that_would_leave_the_cache_directory_is_dropped(self):
        index = [{"name": "../../etc", "type": "dir"}, {"name": "..", "type": "dir"},
                 {"name": "ok", "type": "dir"}]
        assert app_dirs(index) == ["ok"]


class TestAppRecord:
    def test_the_keys_it_returns_and_nothing_else(self):
        record = app_record("gandalf", GANDALF_APP)
        assert set(record) == RECORD_KEYS
        assert record == {
            "app": "gandalf",
            "chart": "oci://ghcr.io/ranking-agent/charts/gandalf",
            "release": None,
            "source_url": app_url("gandalf"),
        }

    def test_the_namespace_is_never_read(self):
        record = app_record("gandalf", {**GANDALF_APP, "namespace": "zz-namespace"})
        assert "zz-namespace" not in list(_strings(record))

    def test_a_release_is_kept_only_when_it_is_not_the_apps_name(self):
        assert app_record("a", {"chart": "oci://x/a", "release": "a"})["release"] is None
        assert app_record("a", {"chart": "oci://x/a", "release": "b"})["release"] == "b"

    @pytest.mark.parametrize(
        "app_yaml", [None, [], "chart: x", {}, {"chart": 3}, {"chart": "  "},
                     {"chart": ["oci://x"]}]
    )
    def test_without_a_chart_in_text_there_is_no_record(self, app_yaml):
        assert app_record("a", app_yaml) is None


class TestAppImages:
    def test_an_image_names_its_repository_and_where_its_tag_is(self):
        assert app_images(GANDALF_APP) == [
            {
                "repo": "ranking-agent/gandalf",
                "image": "ghcr.io/ranking-agent/gandalf",
                "tag_path": ".image.gandalf.tag",
            }
        ]

    def test_a_missing_tag_path_is_the_default(self):
        images = app_images({"images": [{"repo": "o/r", "image": "ghcr.io/o/r"}]})
        assert images[0]["tag_path"] == DEFAULT_TAG_PATH == ".image.tag"

    def test_a_tag_path_that_is_not_text_is_not_the_default(self):
        # Falling back would read `.image.tag`, which may be another image's.
        images = app_images({"images": [{"image": "ghcr.io/o/r", "tagPath": 3}]})
        assert images[0]["tag_path"] is None

    @pytest.mark.parametrize("app_yaml", [None, {}, {"images": None},
                                          {"images": "x"}, {"images": [3, {}]}])
    def test_an_app_of_third_party_images_lists_none(self, app_yaml):
        assert app_images(app_yaml) == []


class TestLevelPins:
    def _pins(self, values, app_yaml=GANDALF_APP):
        return level_pins(app_yaml, values)

    def test_the_chart_version_and_each_declared_tag(self):
        values = {"chartVersion": "0.3.0", "image": {"gandalf": {"tag": "2.3.1"}}}
        assert self._pins(values) == {
            "chart_version": "0.3.0",
            "chart_version_problem": None,
            "images": [
                {"image": "ghcr.io/ranking-agent/gandalf", "tag": "2.3.1",
                 "problem": None}
            ],
        }

    def test_the_default_path(self):
        app_yaml = {"images": [{"image": "ghcr.io/o/r"}]}
        pins = self._pins({"chartVersion": "1", "image": {"tag": "v9"}}, app_yaml)
        assert pins["images"] == [{"image": "ghcr.io/o/r", "tag": "v9", "problem": None}]

    def test_an_image_with_no_published_name_is_named_by_its_repository(self):
        app_yaml = {"images": [{"repo": "o/r"}]}
        pins = self._pins({"image": {"tag": "v9"}}, app_yaml)
        assert pins["images"][0]["image"] == "o/r"

    @pytest.mark.parametrize("values", [None, [], "chartVersion: 1", 3])
    def test_a_values_file_it_cannot_read_pins_nothing(self, values):
        assert self._pins(values) is None

    def test_a_missing_key_is_missing(self):
        pins = self._pins({})
        assert (pins["chart_version"], pins["chart_version_problem"]) == (
            None, "missing")
        assert pins["images"][0] == {
            "image": "ghcr.io/ranking-agent/gandalf", "tag": None,
            "problem": "missing",
        }

    @pytest.mark.parametrize(
        "image", [None, "ghcr.io/x:1", ["a"], {"gandalf": None},
                  {"gandalf": "2.3.1"}, {"gandalf": {"tag": None}},
                  {"gandalf": {"tag": "  "}}]
    )
    def test_an_intermediate_that_is_not_a_mapping_is_missing(self, image):
        pins = self._pins({"chartVersion": "1", "image": image})
        assert pins["images"][0]["tag"] is None
        assert pins["images"][0]["problem"] == "missing"

    @pytest.mark.parametrize("written", [1.36, 2, True, ["2.3.1"], {"a": "b"}])
    def test_a_tag_yaml_did_not_read_as_text_is_not_guessed_at(self, written):
        # `tag: 1.10` unquoted is the number 1.1: the string that was meant is
        # gone, and str() of it would name a release that was never made.
        pins = self._pins({"chartVersion": written,
                           "image": {"gandalf": {"tag": written}}})
        assert (pins["chart_version"], pins["chart_version_problem"]) == (
            None, "not-text")
        assert (pins["images"][0]["tag"], pins["images"][0]["problem"]) == (
            None, "not-text")

    def test_a_yaml_date_is_not_text_either(self):
        import datetime

        pins = self._pins({"chartVersion": datetime.date(2026, 12, 1)})
        assert pins["chart_version_problem"] == "not-text"

    @pytest.mark.parametrize(
        "path",
        ["image.tag", ".", "", "..image.tag", ".image..tag", ".image[0].tag",
         '.image."a.b".tag', ".image | .tag", ".image.*", ".image. tag", 3, None,
         [".image.tag"]],
    )
    def test_a_path_that_is_not_a_dot_and_plain_keys_is_not_followed(self, path):
        app_yaml = {"images": [{"image": "ghcr.io/o/r", "tagPath": path}]}
        pins = self._pins({"image": {"tag": "zz-other", "*": "zz-star"}}, app_yaml)
        assert pins["images"] == [
            {"image": "ghcr.io/o/r", "tag": None, "problem": "bad-path"}
        ]

    def test_space_around_a_path_is_not_part_of_it(self):
        app_yaml = {"images": [{"image": "ghcr.io/o/r", "tagPath": " .image.tag "}]}
        pins = self._pins({"image": {"tag": "v9"}}, app_yaml)
        assert pins["images"][0]["tag"] == "v9"

    def test_a_tag_nobody_declared_is_never_returned(self):
        # gandalf's ci file pins a third-party image's tag under another key.
        # The tree is never searched for `tag` keys.
        values = {
            "chartVersion": "0.3.0",
            "image": {"gandalf": {"tag": "2.3.1"}},
            "busybox": {"image": {"tag": "zz-1.36"}},
        }
        assert "zz-1.36" not in list(_strings(self._pins(values)))

    def test_nothing_else_in_the_file_comes_out(self):
        # Every other value carries a canary, in every position a values file
        # puts one: a sibling of the tag, a list, a nested mapping, a key name.
        values = {
            "chartVersion": "0.3.0",
            "image": {
                "gandalf": {"tag": "2.3.1", "repository": "zz01", "pullPolicy": "zz02"},
                "tag": "zz03",
            },
            "ingress": {
                "host": "zz04.example.org",
                "annotations": {"alb.ingress.kubernetes.io/security-groups": "zz05"},
            },
            "resources": {"requests": {"cpu": "zz06", "memory": "zz07"}},
            "replicaCount": "zz08",
            "affinity": [{"key": "zz09", "values": ["zz10"]}],
            "zz11": {"zz12": "zz13"},
            "secretName": "zz14",
        }
        pins = self._pins(values)
        assert set(pins) == PIN_KEYS
        assert [set(image) for image in pins["images"]] == [IMAGE_PIN_KEYS]
        assert not [found for found in _strings(pins) if "zz" in found]
        assert not [key for key in pins if "zz" in key]


@pytest.mark.parametrize("app", _cached_apps())
class TestTheCachedApps:
    """The allowlist, held against the real files `sync-components` cached."""

    def _meta(self, app):
        if app is None:
            pytest.skip("no translator-deployments apps cached; run sync-components")
        return app_meta(
            lambda name, file: read_yaml(deployment_file_path(SYNC_DIR, name, file)),
            app,
        )

    def test_a_record_has_exactly_the_published_keys(self, app):
        meta = self._meta(app)
        record = app_record(app, meta["app"])
        if record is not None:
            assert set(record) == RECORD_KEYS

    def test_the_pins_hold_only_what_app_yaml_declares(self, app):
        meta = self._meta(app)
        declared = {image["image"] or image["repo"] for image in app_images(meta["app"])}
        for level in LEVELS:
            pins = level_pins(meta["app"], meta[level])
            if pins is None:
                continue
            assert set(pins) == PIN_KEYS
            for image in pins["images"]:
                assert set(image) == IMAGE_PIN_KEYS
                assert image["image"] in declared
            # Every string in the pins is the chart version, a declared image
            # name, a tag at a declared path, or one of the three problems.
            allowed = {pins["chart_version"], *declared, "missing", "not-text",
                       "bad-path"}
            allowed |= {image["tag"] for image in pins["images"]}
            assert set(_strings(pins)) <= allowed
            assert len(pins["images"]) == len(app_images(meta["app"]))
