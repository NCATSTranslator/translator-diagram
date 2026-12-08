/*
  core.js's clock-dependent formatting, the theme cycle, and the page's own
  summary of the payload: pure once the clock and the system preference are
  arguments, which is what makes "a future timestamp says today" and "the
  first click moves away from the system" testable at all.
*/

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const CORE = path.join(__dirname, "..", "..", "src", "translator_diagram", "web", "core.js");

globalThis.TD = {};
vm.runInThisContext(fs.readFileSync(CORE, "utf8"), { filename: "core.js" });
const { fmt, theme, summary } = globalThis.TD;

const NOW = Date.parse("2026-10-15T12:00:00Z");
const ago = (ms) => new Date(NOW - ms).toISOString();
const DAY = 86400000;

test("relativeAge clamps the first day, and a clock ahead of GitHub's, to today", () => {
  assert.equal(fmt.relativeAge(ago(3 * 3600000), NOW), "today");
  assert.equal(fmt.relativeAge(ago(-3 * 3600000), NOW), "today");
});

test("relativeAge counts days, then weeks, then months, then years", () => {
  assert.match(fmt.relativeAge(ago(10 * DAY), NOW), /10.*day/);
  assert.match(fmt.relativeAge(ago(21 * DAY), NOW), /3.*week/);
  assert.match(fmt.relativeAge(ago(200 * DAY), NOW), /month/);
  assert.match(fmt.relativeAge(ago(800 * DAY), NOW), /2.*year/);
  assert.equal(fmt.relativeAge("not a date", NOW), "");
});

test("since has a finer bottom end than relativeAge, and hands off to it", () => {
  assert.equal(fmt.since(ago(60000), NOW), "just now");
  assert.match(fmt.since(ago(30 * 60000), NOW), /30.*minute/);
  assert.match(fmt.since(ago(3 * 3600000), NOW), /3.*hour/);
  assert.match(fmt.since(ago(5 * DAY), NOW), /5.*day/);
});

test("the theme cycle starts by moving away from the system", () => {
  // On a light machine: auto → dark → light → auto. On a dark one: auto →
  // light → dark → auto. The one click that changes nothing visible is the
  // trip back to auto.
  assert.equal(theme.next("auto", false), "dark");
  assert.equal(theme.next("dark", false), "light");
  assert.equal(theme.next("light", false), "auto");
  assert.equal(theme.next("auto", true), "light");
  assert.equal(theme.next("light", true), "dark");
  assert.equal(theme.next("dark", true), "auto");
});

test("the figures are shares with honest denominators, each naming a view", () => {
  const live = (version, extra) => ({ deployed: true, version, version_source: "openapi", reachable: true, ...extra });
  const data = {
    environments: ["ci", "prod"],
    synced_at: "2026-10-15T10:00:00Z",
    sync_counts: { attempted: 10, succeeded: 8, failed: 2 },
    source_tally: { openapi: 3, none: 1 },
    otel_service_total: 5, otel_service_counts: { ci: 3, prod: 2 },
    rows: [
      // Registered, reachable everywhere, agreeing.
      { id: "a", smartapi: "x", smartapi_record: { id: "x" }, helm_status: "recorded",
        environments: { ci: live("1.0"), prod: live("1.0") } },
      // Unregistered in prod, prod down, versions differ; nothing probed in ci.
      { id: "b", smartapi: "y", smartapi_record: { id: "y" }, helm_status: "none-in-devops",
        environments: { ci: { deployed: true, version: "2.0", version_source: "openapi", reachable: null, drift: ["version"] },
                        prod: { deployed: true, reachable: false, unregistered: true, drift: ["version"] } } },
      // No record at all, no version anywhere.
      { id: "c", helm_status: "none-expected",
        environments: { ci: { deployed: false, reason: "no address on file" } } },
    ],
  };
  const f = summary.figures(data);
  assert.equal(f.syncedAt, data.synced_at);
  assert.deepEqual(f.checks, { attempted: 10, succeeded: 8, failed: 2 });
  const byView = Object.fromEntries(f.shares.map((s) => [s.view, [s.n, s.of]]));
  // 3 probed (b.ci was not), 2 up.
  assert.deepEqual(byView.unreachable, [2, 3]);
  // 4 deployed, 3 with a version.
  assert.deepEqual(byView.none, [3, 4]);
  // 4 deployed cells on rows with a recorded id, one of them unregistered.
  assert.deepEqual(byView.unregistered, [3, 4]);
  assert.deepEqual(byView["no-smartapi"], [2, 3]);
  // Over the rows that want a chart: c needs none, so it is in neither count.
  assert.deepEqual(byView["no-helm"], [1, 2]);
  assert.deepEqual(byView.differ, [2, 3]);
  assert.deepEqual(f.otel, { total: 5, perEnv: [["ci", 3], ["prod", 2]] });
  assert.deepEqual(f.sources, ["3 from its API document", "1 from nowhere"]);
});

test("the axes strip lists each release seen, in version order, with where it is", () => {
  const on = (babel, extra) => ({ deployed: true, version: "1", babel, babel_source: "status", ...extra });
  const data = {
    environments: ["dev", "ci", "test", "prod"],
    data_axes: { babel: "Babel", biolink: "Biolink", graph: "Translator Graph" },
    rows: [
      // A value left on a cell that is not deployed is not a release in prod.
      { id: "nn", environments: { ci: on("2025sep1"), test: on("2025sep1"), prod: { deployed: false, babel: "2025sep1" } } },
      { id: "nr", environments: { ci: on("2025sep1", { biolink: "master" }), prod: on("2025sep1", { biolink: "master" }) } },
      { id: "redis", environments: { dev: on("2026jul22", { biolink: "v4.4.3" }) } },
      { id: "gandalf", environments: { dev: { deployed: true, version: "1", biolink: "4.4.2", biolink_source: "openapi" } } },
    ],
  };
  const strip = summary.axes(data);
  // No cell carries a graph release, so the axis is not a line.
  assert.deepEqual(strip.map((a) => a.label), ["Babel", "Biolink"]);
  assert.deepEqual(strip[0].versions.map(({ version, envs }) => ({ version, envs })), [
    { version: "2025sep1", envs: [{ env: "ci", ids: ["nn", "nr"] }, { env: "test", ids: ["nn"] }, { env: "prod", ids: ["nr"] }] },
    { version: "2026jul22", envs: [{ env: "dev", ids: ["redis"] }] },
  ]);
  // The same components as bars: nn across ci and test, and nr in ci and in
  // prod with test between them, which overlaps nn and so takes a second lane.
  assert.deepEqual(strip[0].versions[0].lanes, [
    [{ ids: ["nn"], runs: [{ start: 1, span: 2, loaded: true }] }],
    [{ ids: ["nr"], runs: [{ start: 1, span: 1, loaded: true }, { start: 3, span: 1, loaded: true }] }],
  ]);
  assert.deepEqual(strip[1].versions.map((v) => v.version), ["4.4.2", "master", "v4.4.3"]);
  assert.deepEqual(summary.axes({ rows: [] }), []);
});

test("the axes strip reads the axes of the payload it is given, not the page's", () => {
  // No TD.boot here: an axis the page's own payload lacks is still counted.
  const strip = summary.axes({
    environments: ["ci"], data_axes: { newaxis: "New" },
    rows: [{ id: "x", environments: { ci: { deployed: true, newaxis: "r1" } } }],
  });
  assert.deepEqual(strip, [{ axis: "newaxis", label: "New", versions: [{ version: "r1", envs: [{ env: "ci", ids: ["x"] }],
    lanes: [[{ ids: ["x"], runs: [{ start: 0, span: 1, loaded: false }] }]] }] }]);
});

test("a release's components are bars across the environments they share", () => {
  const envs = ["dev", "ci", "test", "prod"];
  const on = (source) => ({ deployed: true, biolink: "4.1.6", biolink_source: source });
  const rows = [
    // Three in test and prod alike are one bar holding all three.
    { id: "aragorn", environments: { test: on("openapi"), prod: on("openapi") } },
    { id: "arax", environments: { test: on("openapi"), prod: on("openapi") } },
    { id: "bte", environments: { test: on("openapi"), prod: on("openapi") } },
    // Only in dev, so it fits beside them in the first lane.
    { id: "redis", environments: { dev: on("status") } },
    // Loaded in ci and only declared in test: two bars, since a bar is one or the other.
    { id: "mixed", environments: { ci: on("status"), test: on("smartapi") } },
    // Another release, and a cell that is not deployed: neither is here.
    { id: "other", environments: { ci: { deployed: true, biolink: "4.2.0" }, prod: { deployed: false, biolink: "4.1.6" } } },
  ];
  assert.deepEqual(summary.lanes(rows, envs, "biolink", "4.1.6"), [
    [{ ids: ["redis"], runs: [{ start: 0, span: 1, loaded: true }] },
      { ids: ["aragorn", "arax", "bte"], runs: [{ start: 2, span: 2, loaded: false }] }],
    [{ ids: ["mixed"], runs: [{ start: 1, span: 1, loaded: true }, { start: 2, span: 1, loaded: false }] }],
  ]);
  assert.deepEqual(summary.lanes(rows, envs, "biolink", "9"), []);
});

test("an environment's split is its releases in the axis's order, with a count each", () => {
  const a = { axis: "biolink", label: "Biolink", versions: [
    { version: "4.1.6", envs: [{ env: "test", ids: ["a", "b", "c"] }, { env: "prod", ids: ["a"] }] },
    { version: "4.2.0", envs: [{ env: "test", ids: ["d"] }] },
  ] };
  assert.deepEqual(summary.split(a, ["dev", "test", "prod"]), [
    { env: "dev", total: 0, parts: [] },
    { env: "test", total: 4, parts: [{ version: "4.1.6", n: 3 }, { version: "4.2.0", n: 1 }] },
    { env: "prod", total: 1, parts: [{ version: "4.1.6", n: 1 }] },
  ]);
});

test("a release search is <axis>:<release> on an axis the payload has", () => {
  const axes = { babel: "Babel", biolink: "Biolink" };
  assert.deepEqual(summary.releaseQuery("babel:2025sep1", axes), [{ axis: "babel", version: "2025sep1" }]);
  assert.deepEqual(summary.releaseQuery(" Biolink: v4.4.3 ", axes), [{ axis: "biolink", version: "v4.4.3" }]);
  // Several releases, as the Filter boxes write them, on one axis or two.
  assert.deepEqual(summary.releaseQuery("biolink:4.1.6 biolink:4.2.0  babel:2025sep1", axes), [
    { axis: "biolink", version: "4.1.6" }, { axis: "biolink", version: "4.2.0" }, { axis: "babel", version: "2025sep1" },
  ]);
  assert.equal(summary.releaseQuery(summary.releaseTerm("babel", "2025sep1"), axes)[0].version, "2025sep1");
  // A term runs to the next `<word>:`, so a release with a space in it is one.
  assert.deepEqual(summary.releaseQuery("babel:2025 sep1", axes), [{ axis: "babel", version: "2025 sep1" }]);
  // One term on no axis makes the whole thing an ordinary search.
  assert.equal(summary.releaseQuery("biolink:4.1.6 infores:arax", axes), null);
  assert.equal(summary.releaseQuery("", axes), null);
  // An infores id is an ordinary search, and so is an axis with no release yet.
  assert.equal(summary.releaseQuery("infores:arax", axes), null);
  assert.equal(summary.releaseQuery("babel:", axes), null);
  assert.equal(summary.releaseQuery("2025sep1", axes), null);
});

test("the Helm share counts the rows its no-helm view lists", () => {
  // An absent or unknown helm_status is in the view, so it is in the count;
  // a withheld one (null) is in neither.
  const rows = [{ helm_status: "recorded" }, {}, { helm_status: "somewhere-new" },
    { helm_status: null }, { helm_status: "none-expected" }];
  const helm = summary.figures({ rows }).shares.find((s) => s.view === "no-helm");
  assert.deepEqual([helm.n, helm.of], [1, 3]);
});

test("the figures leave out a share with nothing to count", () => {
  const f = summary.figures({ rows: [] });
  assert.deepEqual(f.shares, []);
  assert.deepEqual(f.checks, { attempted: 0, succeeded: 0, failed: 0 });
});
