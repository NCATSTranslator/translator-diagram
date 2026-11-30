"""Assembling the payload and rendering the page, from a fixture directory."""

import base64
import hashlib
import inspect
import json
import re
from html import unescape
from html.parser import HTMLParser
from importlib import resources
from pathlib import Path

import pytest

from tests.dashboard_helpers import _comp, _Probes, _row
from translator_diagram import dashboard
from translator_diagram.dashboard import (
    build_catalog_edges,
    build_edges,
    build_externals,
    build_payload,
    render_html,
    source_tally,
    write_dashboard,
)
from translator_diagram.rows import build_rows


class TestPayload:
    def test_the_tally_counts_every_deployment(self, component, synced):
        rows = build_rows([component], synced)
        tally = source_tally(rows)
        assert sum(tally.values()) == 3  # ci, test, prod
        assert tally["openapi"] == 3

    def test_uptime_comes_from_the_registry(self, component, synced):
        assert build_rows([component], synced)[0]["uptime"] == "pass"

    def test_payload_carries_the_sync_timestamp(self, component, synced):
        payload = build_payload([component], synced)
        assert payload["generated_at"] == "2026-08-31T00:01:00+00:00"
        assert payload["sync_counts"]["failed"] == 1

    def test_both_badge_vocabularies_reach_the_page(self, component, synced):
        # The page renders a badge by looking its key up in these; a key the
        # payload does not carry renders as the raw key, which is how "openapi"
        # or "registry" would end up in the table in lower case.
        payload = build_payload([component], synced)
        assert payload["source_labels"]["openapi"] == "OpenAPI"
        assert set(payload["updated_labels"]) == {"release", "registry"}

    def test_owner_styles_reach_the_payload(self, component, synced):
        # Derived once here rather than in each renderer: a page and a legend
        # working out the same gradient separately is how the two come to
        # disagree about what colour a team is.
        styles = build_payload([component], synced)["owner_styles"]
        assert set(styles) == set(build_payload([component], synced)["owner_colors"])
        one = styles["DOGSLED"]
        assert one["text"] in ("black", "white")
        assert len(one["metal"]) == 4
        assert one["base"].startswith("#")

    def test_unclaimed_charts_and_suggestions_reach_the_payload(self, tmp_path):
        # The two lists a data PR is written from: charts nothing accounts for,
        # and registry records we attached ourselves that want an id recording.
        probes = _Probes(tmp_path).chart_index(entries=[
            {"name": "my-chart", "type": "dir"},
            {"name": "robokop", "type": "dir"},
            {"name": "README.md", "type": "file"},
        ])
        for chart, description in (
            ("my-chart", "A Helm chart for Kubernetes"),
            ("robokop", "The ROBOKOP user interface"),
        ):
            probes.chart(chart, chart=f"name: {chart}\ndescription: {description}\n")
        probes.registry([{
            "_id": "xyz",
            "info": {"title": "Service API",
                     "x-translator": {"infores": "infores:svc"}},
            "servers": [{"url": "https://svc.ci/", "x-maturity": "staging"}],
        }])
        component = _comp("svc", identifiers={
            "infores": "infores:svc", "helm_chart": "my-chart"})
        payload = build_payload([component], probes.build())
        assert payload["unclaimed_charts"] == [
            {"name": "robokop", "description": "The ROBOKOP user interface"}]
        assert payload["smartapi_suggestions"] == [{
            "component": "svc", "smartapi_id": "xyz", "title": "Service API"}]

    def test_a_chart_a_withheld_component_claims_is_not_unclaimed(self, tmp_path):
        # `unclaimed_charts` is matched against every component rather than the
        # kept rows, and this is why: asking the rows would publish `jaeger` by
        # name on the one build that must not say it.
        from translator_diagram.privacy import Policy, Redaction

        synced = (
            _Probes(tmp_path)
            .chart_index(["jaeger"])
            .chart("jaeger", chart="name: jaeger\n")
            .build()
        )
        components = [
            _comp("svc", identifiers={"smartapi": "abc"}),
            _comp("jaeger", identifiers={"helm_chart": "jaeger"}),
        ]
        payload = build_payload(
            components, synced, Policy(components=(Redaction("jaeger"),))
        )
        assert payload["unclaimed_charts"] == []

    def test_every_row_carries_what_a_band_needs(self, component, synced):
        # Adding a key to the payload is safe and renaming one is not: the JS
        # reads these three by name to draw a band, and a row missing any of
        # them silently loses its heading.
        row = build_payload([component], synced)["rows"][0]
        for key in ("step", "step_label", "step_title", "step_description"):
            assert key in row


class TestCatalogEdges:
    """The catalog's own dataflow graph, between components the page shows."""

    def _catalog_row(self, cid, infores, **catalog):
        return _row(
            cid,
            infores=infores,
            catalog={"consumes": [], "consumed_by": [], **catalog},
        )

    def test_consumes_points_from_the_consumed_to_the_consumer(self):
        rows = [
            self._catalog_row("ars", "infores:ars", consumes=["infores:arax"]),
            self._catalog_row("arax", "infores:arax"),
        ]
        assert build_catalog_edges(rows) == [
            {"from": "arax", "to": "ars", "kind": "catalog"}]

    def test_consumed_by_gives_the_mirror(self):
        rows = [
            self._catalog_row("arax", "infores:arax", consumed_by=["infores:ars"]),
            self._catalog_row("ars", "infores:ars"),
        ]
        assert build_catalog_edges(rows) == [
            {"from": "arax", "to": "ars", "kind": "catalog"}]

    def test_the_two_statements_are_deduped(self):
        # The catalog records most of these from both ends.
        rows = [
            self._catalog_row("ars", "infores:ars", consumes=["infores:arax"]),
            self._catalog_row("arax", "infores:arax", consumed_by=["infores:ars"]),
        ]
        assert build_catalog_edges(rows) == [
            {"from": "arax", "to": "ars", "kind": "catalog"}]

    def test_an_infores_with_no_row_is_dropped(self):
        # arax consumes forty-odd knowledge sources, and none of them is a
        # component here. A withheld component has no row either, which is what
        # keeps a published build's catalog graph honest without a second pass.
        rows = [self._catalog_row(
            "arax", "infores:arax", consumes=["infores:automat-cohd"])]
        assert build_catalog_edges(rows) == []

    def test_a_row_with_no_catalog_entry_contributes_nothing(self):
        assert build_catalog_edges([_row("svc")]) == []


class TestOtelTile:
    def _synced(self, tmp_path, bodies):
        probes = _Probes(tmp_path)
        for env, body in bodies.items():
            probes.otel(env, body=body)
        return probes.build()

    def test_the_total_is_distinct_across_collectors(self, tmp_path, component):
        # Only a couple of services report to all three, so summing the three
        # counts would count most of them twice over.
        synced = self._synced(tmp_path, {
            "ci": {"data": ["a", "b"]},
            "test": {"data": ["b", "c"]},
            "prod": {"data": ["c"]},
        })
        payload = build_payload([component], synced)
        assert payload["otel_service_counts"] == {"ci": 2, "test": 2, "prod": 1}
        assert payload["otel_service_total"] == 3

    def test_a_collector_answering_with_objects_costs_the_tile_not_the_build(
        self, tmp_path, component
    ):
        # `data` is an array of service names today. An array of objects would
        # be unhashable, and taking the whole build down over a footnote tile
        # is not a trade worth making.
        synced = self._synced(tmp_path, {
            "ci": {"data": [{"name": "a"}, "b"]},
            "test": {"data": "not-a-list"},
            "prod": {},
        })
        payload = build_payload([component], synced)
        assert payload["otel_service_counts"] == {"ci": 1, "test": 0, "prod": 0}
        assert payload["otel_service_total"] == 1


def _squash(text):
    """Runs of whitespace as one space, as a browser shows them."""
    return " ".join(text.split())


def _plain(markdown_line):
    """A line of Markdown as the text it renders to, near enough to find it
    on a page: no list, heading or quote marker, no code ticks or bold, and a
    link reduced to its text. Single-star emphasis is left alone, since
    `web/*.css` is as common in these notes as *emphasis*; a line it trips
    up is one line, and a whole file leaking has plenty of others."""
    line = re.sub(r"^(?:[-*+>]|#+|\d+\.)\s+", "", markdown_line)
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    return _squash(line.replace("`", "").replace("**", ""))


class TestRendering:
    def test_every_component_appears(self, component, synced):
        html = render_html(build_payload([component], synced))
        assert "svc" in html

    def test_the_inlined_payload_matches_the_written_json(self, component, synced, tmp_path):
        payload = build_payload([component], synced)
        html_path, json_path = write_dashboard(payload, tmp_path / "out")
        html = html_path.read_text()
        start = html.index('id="payload">') + len('id="payload">')
        inline = html[start:html.index("</script>", start)].replace("<\\/", "</")
        assert json.loads(inline) == json.loads(json_path.read_text())

    def test_writing_the_page_writes_it_and_its_payload_and_nothing_else(
        self, component, synced, tmp_path
    ):
        """Whatever lands in the output directory is published: Pages and the
        branch-build artifact upload all of it, and a local preview serves
        it. In particular the agent notes in web/ (web/AGENTS.md) must never
        be copied out beside the page."""
        out = tmp_path / "out"
        write_dashboard(build_payload([component], synced), out)
        written = {p.relative_to(out).as_posix() for p in out.rglob("*")}
        assert written == {"index.html", "overview.json"}

    def test_a_closing_script_tag_in_the_data_cannot_escape(self, tmp_path, synced):
        # Notes come from a spreadsheet. An unescaped </script> there would end
        # the block early and break the page for everyone.
        component = _comp("svc", identifiers={"smartapi": "abc"}, notes="</script><b>x")
        html = render_html(build_payload([component], synced))
        body = html[html.index('id="payload">'):]
        assert "</script><b>" not in body[: body.index("</script>")]

    def test_the_page_is_self_contained(self, component, synced):
        """No external resources: it must open from file://, with no network.

        The rule is what a `<link>` points *at*, not whether there is one. It
        used to be "no <link at all", which was the same thing while the page
        had none — and stopped being the same thing the moment the favicon
        arrived, because an icon inlined as a data URI is not a resource and
        fetches nothing. So every link is checked for a data: href, and a
        stylesheet from a CDN fails here exactly as it did before.
        """
        html = render_html(build_payload([component], synced))
        links = re.findall(r"<link[^>]*>", html)
        assert links, "the favicon link is gone: this test now checks nothing"
        for tag in links:
            assert 'href="data:' in tag, tag
        assert "script src=" not in html

    def test_the_page_carries_the_icon_it_ships(self, component, synced):
        # The bytes in web/favicon.ico, not a placeholder and not a re-encode:
        # what goes into the page has to be the file the repository holds.
        raw = (
            Path(dashboard.__file__).parent / "web" / dashboard.FAVICON_FILE
        ).read_bytes()
        html = render_html(build_payload([component], synced))
        expected = base64.b64encode(raw).decode("ascii")
        assert f'href="data:image/x-icon;base64,{expected}"' in html

    def test_the_page_asks_not_to_be_indexed(self, component, synced):
        """Reachable by link, not by search. A deliberate decision that should
        be removed on purpose rather than lost in a template edit — see the
        public/private split in issue #7."""
        html = render_html(build_payload([component], synced))
        assert '<meta name="robots" content="noindex, nofollow">' in html

    def test_nothing_else_in_web_reaches_the_page(self, component, synced):
        """web/ holds the agent notes for the browser half (web/AGENTS.md)
        beside the files the page inlines. Those notes describe screenshot
        recipes and internal decisions, and the page is published, so they
        must never be inlined. Only the files named in CSS_FILES, JS_FILES
        and FAVICON_FILE reach the page today; this keeps it that way if
        someone switches to globbing the directory.

        It checks every reasonably long line of each unshipped file, not the
        file name, because a page that inlined the file would not name it:
        raw, and as the text it would render to, so escaping it or rendering
        it from Markdown does not slip past. A line that also appears in the
        code the page ships is skipped, since quoting code is what the notes
        are for."""
        # The same lookup the page's own loader uses, so this lists the files
        # a build reads even when the package is installed rather than checked
        # out.
        web = resources.files(dashboard.ASSET_PACKAGE)
        shipped = {*dashboard.CSS_FILES, *dashboard.JS_FILES, dashboard.FAVICON_FILE}
        # Dotfiles are Finder's or an editor's (.DS_Store, .swp), not the
        # package's.
        unshipped = sorted(
            (
                p
                for p in web.iterdir()
                if p.is_file() and p.name not in shipped and not p.name.startswith(".")
            ),
            key=lambda p: p.name,
        )
        assert "AGENTS.md" in {p.name for p in unshipped}, (
            "web/AGENTS.md is gone or is now inlined: this test checks nothing"
        )
        html = render_html(build_payload([component], synced))
        # Notes rendered from Markdown, or escaped, would not match their own
        # source, so each line is also looked for as the text a reader sees.
        page_text = _squash(unescape(re.sub(r"<[^>]*>", "", html)))
        # The notes may quote the code they describe, and a line of that code
        # reaching the page is no leak.
        source = "\n".join(
            [inspect.getsource(dashboard)]
            + [(web / name).read_text(encoding="utf-8")
               for name in (*dashboard.CSS_FILES, *dashboard.JS_FILES)]
        )
        source_text = _squash(source)
        compared = 0
        for path in unshipped:
            # Bytes, not text: an unshipped binary must not crash the check.
            text = path.read_bytes().decode("utf-8", errors="replace")
            for line in text.splitlines():
                line = line.strip()
                plain = _plain(line)
                if len(plain) < 40 or line in source or plain in source_text:
                    continue
                compared += 1
                assert line not in html, f"{path.name} reached the page: {line!r}"
                assert plain not in page_text, (
                    f"{path.name} reached the page as text: {plain!r}"
                )
        # AGENTS.md being listed is not enough: cut to a stub, or rewrapped
        # into short lines, it would leave the loop above nothing to compare.
        assert compared, "no line of web/AGENTS.md is long enough to check"


class _Blocks(HTMLParser):
    """Every <script> and <style> with its exact text, and the page's policy,
    read the way a browser's tokenizer reads them rather than by regex."""

    def __init__(self, html):
        super().__init__(convert_charrefs=False)
        self.blocks, self.policies, self.order = [], [], []
        self._open = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and (attrs.get("http-equiv") or "").lower() == "content-security-policy":
            self.policies.append(attrs["content"])
            tag = "policy"
        self.order.append(tag)
        if tag in ("script", "style"):
            self._open = [tag, attrs, ""]

    def handle_data(self, data):
        if self._open is not None:
            self._open[2] += data

    def handle_endtag(self, tag):
        if self._open is not None and tag == self._open[0]:
            self.blocks.append(tuple(self._open))
            self._open = None


def _directives(policy):
    return {
        name: rest.split()
        for name, _, rest in (part.strip().partition(" ") for part in policy.split(";"))
    }


def _hash(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


class TestContentSecurityPolicy:
    """The policy is what stops an escaping mistake from running a script, so
    what it allows has to be exactly what the page ships. A hash that drifts
    from its block does not fail quietly here: the browser refuses the block
    and the page is blank, which is what these catch before a browser does."""

    @pytest.fixture
    def page(self, component, synced):
        return _Blocks(render_html(build_payload([component], synced)))

    def test_there_is_one_policy_and_it_comes_before_what_it_governs(self, page):
        """A <meta> policy governs only what follows it."""
        assert len(page.policies) == 1
        assert page.order.index("policy") < min(
            page.order.index(tag) for tag in ("link", "style", "script"))

    def test_every_executable_script_is_allowed_by_its_own_hash_and_nothing_else(self, page):
        allowed = _directives(page.policies[0])["script-src"]
        executable = [text for tag, attrs, text in page.blocks
                      if tag == "script" and attrs.get("type") != "application/json"]
        assert len(executable) == 2, "a script was added or removed: check it is hashed"
        assert sorted(allowed) == sorted(_hash(text) for text in executable)

    def test_the_payload_is_not_executable_and_so_needs_no_hash(self, page):
        scripts = [attrs for tag, attrs, _ in page.blocks if tag == "script"]
        assert {"type": "application/json", "id": "payload"} in scripts

    def test_the_stylesheet_is_allowed_by_its_own_hash(self, page):
        directives = _directives(page.policies[0])
        styles = [text for tag, _, text in page.blocks if tag == "style"]
        assert directives["style-src-elem"] == [_hash(text) for text in styles]

    def test_nothing_loads_from_anywhere(self, page):
        """No host, no 'self', no eval, no inline script: the page fetches
        nothing and runs only what it was built with. Adding a fetch should
        mean editing content_security_policy, on purpose."""
        directives = _directives(page.policies[0])
        assert directives["default-src"] == ["'none'"]
        assert directives["img-src"] == ["data:"]
        assert directives["base-uri"] == ["'none'"]
        assert directives["form-action"] == ["'none'"]
        sources = {source for values in directives.values() for source in values}
        for source in sources:
            assert source.startswith("'sha256-") or source in {
                "'none'", "data:", "'unsafe-inline'"
            }, source
        for name in ("default-src", "script-src", "style-src-elem", "img-src"):
            assert "'unsafe-inline'" not in directives[name], name

    def test_data_from_the_sheet_cannot_change_the_policy(self, synced):
        """The hashes cover code, not the payload, so the policy is the same
        whatever the data says, and a quote in a note cannot end the
        attribute it sits in."""
        policies = {
            _Blocks(render_html(build_payload([_comp(
                "svc", identifiers={"smartapi": "abc"}, notes=notes)], synced))).policies[0]
            for notes in ("plain", '"; script-src *; x="', "</script><script>alert(1)</script>")
        }
        assert len(policies) == 1


class TestEdges:
    def test_a_results_edge_points_the_way_data_moves(self):
        # `gets_results_from` is written from the caller's side. An arrow on a
        # map points where the data goes, so the recorded direction is
        # reversed: A gets results from B means the data leaves B.
        rows = [_row("a", connections={"gets_results_from": ["b"]}), _row("b")]
        assert build_edges(rows) == [
            {"from": "b", "to": "a", "kind": "results", "planned": False}]

    def test_a_calls_edge_is_not_reversed(self):
        # The request leaves the caller, so this one is already pointing the
        # way the arrow should. Reversing both would send half of them upstream.
        rows = [_row("a", connections={"calls": ["b"]}), _row("b")]
        assert build_edges(rows) == [
            {"from": "a", "to": "b", "kind": "calls", "planned": False}]

    def test_a_planned_edge_is_marked(self):
        # And coexists with the implemented one: they are different claims —
        # this is wired, and this is meant to be — and the map draws them apart.
        rows = [
            _row("a", connections={"calls": ["b"], "planned_calls": ["b"]}),
            _row("b"),
        ]
        assert build_edges(rows) == [
            {"from": "a", "to": "b", "kind": "calls", "planned": False},
            {"from": "a", "to": "b", "kind": "calls", "planned": True},
        ]

    def test_an_external_in_and_an_external_out(self):
        rows = [
            _row("a", externals=[{"direction": "in", "name": "External Data Sources"}]),
            _row("b", externals=[{"direction": "out", "name": "User"}]),
        ]
        assert build_edges(rows) == [
            {"from": "External Data Sources", "to": "a",
             "kind": "external_in", "planned": False},
            {"from": "b", "to": "User", "kind": "external_out", "planned": False},
        ]

    def test_an_edge_to_a_missing_row_is_dropped(self):
        # What makes a published build's graph smaller rather than holed: nine
        # component files call jaeger, and jaeger has no row.
        rows = [_row("a", connections={"calls": ["gone"], "gets_results_from": ["gone"]})]
        assert build_edges(rows) == []

    def test_a_reference_resolves_case_insensitively(self):
        # The same rule references follow everywhere else here; the edge
        # carries the id as the component file spells it.
        rows = [_row("a", connections={"calls": ["B"]}), _row("b")]
        assert build_edges(rows)[0]["to"] == "b"

    def test_externals_are_unique_and_first_seen(self):
        rows = [
            _row("a", externals=[{"direction": "in", "name": "Sources"}]),
            _row("b", externals=[
                {"direction": "out", "name": "User"},
                {"direction": "in", "name": "Sources"},
            ]),
        ]
        assert build_externals(rows) == [
            {"name": "Sources", "direction": "in"},
            {"name": "User", "direction": "out"},
        ]
