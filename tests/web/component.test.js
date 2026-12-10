/*
  The Component view's pure parts: the one-line blurb under a component's
  name, the third-party text, the catalog edges, the picker's groups, the
  catalog file's address, and the whole page rendered as a string over a
  fixture.

  Rendering the page needs table.js, whose environment cell is the matrix's
  first row, and so core.js before both; TD.ui's glyphs and tooltip are
  stubbed because only the DOM half uses them. What still has no test is the
  DOM itself (#22): the picker's change, the click handler, focus.
*/

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const WEB = path.join(__dirname, "..", "..", "src", "translator_diagram", "web");

globalThis.TD = {};
vm.runInThisContext(fs.readFileSync(path.join(WEB, "core.js"), "utf8"), { filename: "core.js" });
globalThis.TD.ui = { CHEVRON: "", CARET_UP: "", CARET_DOWN: "", OPEN: "", tooltip: { bind() {}, hide() {} } };
for (const file of ["table.js", "component.js"]) {
  vm.runInThisContext(fs.readFileSync(path.join(WEB, file), "utf8"), { filename: file });
}
const { blurbFor, thirdPartyText } = globalThis.TD.component;

const repo = { repository_meta: { description: "Code from a previous collaborator" } };

test("the catalog's summary wins over the repository's GitHub description", () => {
  assert.equal(blurbFor({ ...repo, summary: "Looks up PubMed metadata." }), "Looks up PubMed metadata.");
});

test("without a summary, the repository's description is the blurb", () => {
  assert.equal(blurbFor(repo), "Code from a previous collaborator");
  // An empty summary is no summary, not a reason to show nothing.
  assert.equal(blurbFor({ ...repo, summary: "" }), "Code from a previous collaborator");
  assert.equal(blurbFor({ ...repo, summary: null }), "Code from a previous collaborator");
});

test("with neither there is no blurb, and a missing block is not an error", () => {
  assert.equal(blurbFor({}), "");
  assert.equal(blurbFor({ repository_meta: null }), "");
  assert.equal(blurbFor(undefined), "");
});

test("third-party software is named from its block, and only then", () => {
  assert.equal(thirdPartyText({ third_party: { software: "Jaeger", url: "https://x/" } }), "Jaeger");
  // The url is optional; the name is what the header and the map show.
  assert.equal(thirdPartyText({ third_party: { software: "MongoDB" } }), "MongoDB");
});

test("our own code has no third-party text", () => {
  assert.equal(thirdPartyText({ third_party: null }), "");
  assert.equal(thirdPartyText({}), "");
  assert.equal(thirdPartyText({ third_party: { software: "" } }), "");
  assert.equal(thirdPartyText(undefined), "");
});

// The TD component.js captured, taken at load (see index.js): deployedIn reads
// its ENVS, and a test body runs after a later suite has replaced the global.
const VIEW_TD = globalThis.TD;
const {
  catalogNeighbours, catalogUrls, deployedIn, docLabel, fieldState, pageHtml, pickerGroups,
  panelConnections, panelHelm, recordedSection, schemaFields, updatedHtml,
  deploymentPanel, helmSection,
} = VIEW_TD.component;
const SCHEMA = JSON.parse(fs.readFileSync(
  path.join(__dirname, "..", "..", "catalog", "schema", "component.schema.json"), "utf8"));

test("catalog edges run with the data: into a consumer, out of what it consumes", () => {
  // Backwards once, and each list showed the other's components.
  const edges = [
    { from: "kp", to: "ars" }, { from: "ars", to: "ui" }, null, { from: "x", to: "y" },
  ];
  assert.deepEqual(catalogNeighbours(edges, "ars"), { consumes: ["kp"], consumedBy: ["ui"] });
  assert.deepEqual(catalogNeighbours(edges, "nobody"), { consumes: [], consumedBy: [] });
});

test("deployedIn names the environments running a release, from the cells", () => {
  VIEW_TD.ENVS = ["ci", "test", "prod"];
  const row = { environments: {
    ci: { deployed: true, release_tag: "v2" },
    test: { deployed: true, release_tag: "v1" },
    prod: { deployed: false, release_tag: "v2" },
  } };
  assert.deepEqual(deployedIn(row, { tag: "v2" }), ["ci"]);
  // The Python side's flag with no cell naming the tag: deployed, but where
  // is unknown. Neither flag nor cell: not deployed.
  assert.deepEqual(deployedIn(row, { tag: "v3", deployed: true }), []);
  assert.equal(deployedIn(row, { tag: "v3" }), null);
});

test("a documentation label is the host and the page, not just github.com", () => {
  assert.equal(docLabel("https://github.com/NCATSTranslator/ARS/wiki/Home"), "github.com / Home");
  assert.equal(docLabel("https://example.org/docs/a%20b"), "example.org / a b");
  assert.equal(docLabel("https://example.org/"), "example.org");
});

test("the last-updated note escapes its date, label and tag once", (t) => {
  // Escaped twice, an `&` showed as `&amp;` on the page (#87).
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  VIEW_TD.DATA = { updated_labels: { release: "Release & tag" } };
  const html = updatedHtml({ last_updated: { source: "release", tag: "v1<2", date: "2026<01" } });
  assert.match(html, /^2026&lt;01 <span class="cv-note">Release &amp; tag · v1&lt;2<\/span>$/);
  // A source with no label falls back to itself, and is escaped the same way.
  const fallback = updatedHtml({ last_updated: { source: "a&b" } });
  assert.match(fallback, /<span class="cv-note">a&amp;b<\/span>/);
  assert.doesNotMatch(html + fallback, /&amp;(amp|lt);/);
});

test("a component's catalog file is named by its id", () => {
  const urls = catalogUrls("arax");
  assert.equal(urls.view,
    "https://github.com/NCATSTranslator/translator-diagram/blob/main/catalog/components/arax.yaml");
  assert.equal(urls.edit,
    "https://github.com/NCATSTranslator/translator-diagram/edit/main/catalog/components/arax.yaml");
});

test("the picker groups components by stage, in the payload's order", () => {
  const groups = pickerGroups([
    { id: "a", step_label: "Step 1", step_title: "Front door" },
    { id: "b", step_label: "Step 1", step_title: "Front door" },
    { id: "c", step_label: "Step 2", step_title: "ARAs" },
    // The unplaced band's label is its title; it is said once.
    { id: "d", step_label: "Not yet placed", step_title: "Not yet placed" },
    { id: "e" },
  ]);
  assert.deepEqual(groups.map((g) => [g.label, g.rows.map((r) => r.id)]), [
    ["Step 1: Front door", ["a", "b"]],
    ["Step 2: ARAs", ["c"]],
    ["Not yet placed", ["d"]],
    ["", ["e"]],
  ]);
});

/* Every section of the page, over a row that fills most of them, renders
   without falling back to its "could not be rendered" line, and the matrix
   carries every document a fact was read from. */
const FULL = {
  id: "arax", name: "ARAX", owner: "CATRAX", step_label: "Step 2", step_title: "ARAs",
  summary: "An autonomous relay agent.", repository: "https://github.com/RTXteam/RTX",
  infores: "infores:arax", smartapi: "abc",
  smartapi_record: {
    registry_url: "https://smart-api.info/ui/abc", title: "ARAX", trapi: { version: "1.5" },
    servers: [{ maturity: "production", url: "https://arax.transltr.io/api/arax/v1.4" }],
    status: { uptime_status: "pass" }, meta: { source_url: "https://example.org/arax.yaml" },
  },
  releases_detail: [{ tag: "v1.6.2", url: "https://github.com/RTXteam/RTX/releases/tag/v1.6.2" }],
  helm_charts: [{ chart: "arax", source_url: "https://github.com/helxplatform/translator-devops" }],
  connections: { calls: ["ars"] },
  environments: {
    ci: { deployed: true, version: "1.6.2", version_source: "openapi",
      url: "https://arax.ci.transltr.io", openapi_url: "https://arax.ci.transltr.io/openapi.json",
      status_url: "https://arax.ci.transltr.io/status", trapi: "1.5", reachable: true,
      trapi_operations: ["lookup"] },
    prod: { deployed: false, reason: "no such host", reason_key: "no-such-host" },
  },
};

test("the page renders every section of a full row", (t) => {
  const saved = { DATA: VIEW_TD.DATA, state: VIEW_TD.state };
  t.after(() => { VIEW_TD.DATA = saved.DATA; VIEW_TD.state = saved.state; });
  VIEW_TD.boot({ rows: [FULL, { id: "ars", name: "ARS" }], environments: ["ci", "prod"] });
  VIEW_TD.state = { ...VIEW_TD.url.defaults(), view: "component", sel: "arax" };
  VIEW_TD.table.ensureColumns();
  const html = pageHtml("arax");
  assert.doesNotMatch(html, /could not be rendered/);
  for (const id of ["environments", "overview", "smartapi", "releases", "helm", "connections", "recorded"]) {
    assert.match(html, new RegExp(`id="cv-${id}"`), `no ${id} section`);
  }
  assert.match(html, /<th scope="col">ci<\/th><th scope="col">prod<\/th>/);
  for (const url of ["https://arax.ci.transltr.io/openapi.json", "https://arax.ci.transltr.io/status",
    "https://smart-api.info/ui/abc", "catalog/components/arax.yaml"]) {
    assert.ok(html.includes(url), `no link to ${url}`);
  }
  assert.match(html, /<option value="arax" selected>ARAX<\/option>/);
});

test("a section that throws costs that section, wherever it is on the page", (t) => {
  const saved = { DATA: VIEW_TD.DATA, state: VIEW_TD.state };
  const savedError = console.error;
  t.after(() => { VIEW_TD.DATA = saved.DATA; VIEW_TD.state = saved.state; console.error = savedError; });
  console.error = () => {};
  const throwing = (key) => Object.defineProperty({ ...FULL }, key, { get() { throw new Error(key); } });
  for (const [key, section] of [["summary", /<header class="cv-head"><p class="cv-muted">/],
    ["environments", /id="cv-environments-h">Environments<\/h2><p class="cv-muted">/]]) {
    VIEW_TD.boot({ rows: [throwing(key)], environments: ["ci", "prod"], component_schema: SCHEMA });
    VIEW_TD.state = { ...VIEW_TD.url.defaults(), view: "component", sel: "arax" };
    VIEW_TD.table.ensureColumns();
    const html = pageHtml("arax");
    assert.match(html, section, key);
    assert.match(html, /id="cv-recorded"/, key);
    assert.match(html, /<option value="arax" selected>/, key);
  }
});

test("a null in otel_presence does not stop an environment being drawn", (t) => {
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  const row = { ...FULL, otel_presence: [null, { service: "svc", seen_in: ["ci"] }] };
  VIEW_TD.boot({ rows: [row], environments: ["ci", "prod"] });
  assert.equal(VIEW_TD.cell(row, "ci").facts.find((f) => f.label === "Telemetry").value, "svc");
  assert.doesNotMatch(pageHtml("arax"), /could not be rendered/);
});

test("the picker and the page's body are separate, so the body can be redrawn alone", (t) => {
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  VIEW_TD.boot({ rows: [FULL], environments: ["ci", "prod"] });
  const html = pageHtml("arax");
  assert.ok(html.indexOf('id="cv-select"') < html.indexOf('id="cv-actions"'));
  assert.ok(html.indexOf('id="cv-actions"') < html.indexOf('id="cv-body"'));
  assert.ok(html.indexOf('id="cv-body"') < html.indexOf('class="cv-head"'));
  assert.doesNotMatch(pageHtml("nope"), /id="cv-copy"/);
});

test("an unknown or empty selection shows the picker and says why", (t) => {
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  VIEW_TD.boot({ rows: [FULL], environments: ["ci", "prod"] });
  assert.match(pageHtml("nope"), /No component has the id nope/);
  assert.match(pageHtml(""), /Choose a component above/);
  assert.match(pageHtml(""), /<option value="" selected disabled>/);
});

/* --- Recorded (from #51, 811826b) ------------------------------------------ */

const RECORDED = {
  id: "svc", name: "Service", owner: "Team", refactor_status: "Continues into Refactor",
  identifiers: { infores: "infores:svc", smartapi: "abc" },
  connections: { gets_results_from: ["other"], calls: ["third"], externals: [] },
  endpoints: { openapi: "openapi.json", status: null, extra: "x" },
  repositories: [{ url: "https://github.com/org/svc", role: "source", visibility: "public" }],
  environments: { ci: { url: "https://svc.ci.transltr.io/", location: "ITRB" } },
};

test("the schema flattens to one row per field, nested blocks one level deep", (t) => {
  const saved = VIEW_TD.ENVS;
  t.after(() => { VIEW_TD.ENVS = saved; });
  VIEW_TD.ENVS = ["dev", "ci", "test", "prod"];
  const fields = schemaFields(SCHEMA, RECORDED);
  const labels = fields.map((f) => f.label);
  for (const expected of ["id", "identifiers.infores", "itrb.app", "connections.calls",
    "endpoints.openapi", "environments.prod", "diagram.hide", "notes", "repositories"]) {
    assert.ok(labels.includes(expected), expected);
  }
  // A key the file has under a block the schema leaves open (endpoints).
  assert.ok(labels.includes("endpoints.extra"));
  // No block appears as a row of its own beside its keys.
  assert.ok(!labels.includes("identifiers"));
  assert.ok(!labels.includes("environments"));
  assert.equal(fields.find((f) => f.label === "id").required, true);
  assert.equal(fields.find((f) => f.label === "notes").required, false);
  // Schema order, so the page reads like the file.
  assert.ok(labels.indexOf("id") < labels.indexOf("identifiers.infores"));
  assert.ok(labels.indexOf("identifiers.infores") < labels.indexOf("notes"));
});

test("absent, null and empty are three different states", () => {
  assert.equal(fieldState(RECORDED, ["id"]).state, "recorded");
  assert.equal(fieldState(RECORDED, ["endpoints", "status"]).state, "none");
  assert.equal(fieldState(RECORDED, ["connections", "externals"]).state, "none");
  assert.equal(fieldState(RECORDED, ["description"]).state, "absent");
  assert.equal(fieldState(RECORDED, ["environments", "prod"]).state, "absent");
  assert.equal(fieldState(RECORDED, ["environments", "ci"]).state, "recorded");
});

test("a list the policy emptied is withheld, not checked: none", () => {
  // `calls: [jaeger]`, pruned to [] by privacy.apply.
  const file = { connections: { calls: [], externals: [] }, notes: null };
  const withheld = ["connections.calls", "notes"];
  assert.equal(fieldState(file, ["connections", "calls"], withheld).state, "withheld");
  assert.equal(fieldState(file, ["notes"], withheld).state, "withheld");
  // Written empty by the file, and not in the list.
  assert.equal(fieldState(file, ["connections", "externals"], withheld).state, "none");
  // A local build has no list at all.
  assert.equal(fieldState(file, ["connections", "calls"]).state, "none");
});

test("the Recorded headline counts each state apart", (t) => {
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  const schema = { properties: { a: {}, b: {}, c: {}, d: {}, e: {} } };
  VIEW_TD.boot({ rows: [], environments: ["ci"], component_schema: schema });
  const html = recordedSection({ id: "svc", recorded: { a: "x", b: null, c: [] },
    recorded_withheld: ["c"] });
  assert.match(html, /1 of 5 fields recorded · <strong>2<\/strong> not recorded · 1 checked: none · 1 withheld ·/);
  assert.match(html, /cv-f-withheld/);
  assert.match(html, /this published page does not show it/);
  // Nothing withheld: the sentence and the count are not there to explain.
  const local = recordedSection({ id: "svc", recorded: { a: "x" } });
  assert.match(local, /1 of 5 fields recorded · <strong>4<\/strong> not recorded ·/);
  assert.doesNotMatch(local, /withheld/);
});

test("the part of a block that was withheld is named beside what is left", (t) => {
  const saved = { DATA: VIEW_TD.DATA, ENVS: VIEW_TD.ENVS };
  t.after(() => { VIEW_TD.DATA = saved.DATA; VIEW_TD.ENVS = saved.ENVS; });
  VIEW_TD.boot({ rows: [], environments: ["ci"], component_schema: SCHEMA });
  const html = recordedSection({ id: "svc",
    recorded: { environments: { ci: { url: null, location: "ITRB" } } },
    recorded_withheld: ["environments.ci.url"] });
  assert.match(html, /<span class="cv-note">url withheld<\/span>/);
});

test("connections the policy took out read as withheld, not as none recorded", (t) => {
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  VIEW_TD.boot({ rows: [], environments: ["ci"] });
  const row = { id: "svc", connections: { calls: [], gets_results_from: [] },
    recorded_withheld: ["connections.calls"] };
  const html = panelConnections(row);
  assert.match(html, />Calls<\/h3><p class="cv-muted">Withheld from this page\.<\/p>/);
  assert.match(html, />Gets results from<\/h3><p class="cv-muted">None recorded\.<\/p>/);
});

test("the Recorded section counts, marks and links", (t) => {
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  VIEW_TD.boot({ rows: [], environments: ["ci", "prod"], component_schema: SCHEMA });
  const html = recordedSection({ id: "svc", recorded: RECORDED });
  for (const cls of ["cv-f-absent", "cv-f-none", "cv-f-recorded"]) assert.match(html, new RegExp(cls));
  assert.match(html, /\d+ of \d+ fields recorded/);
  assert.match(html, /not recorded/);
  assert.match(html, /checked: none/);
  assert.match(html, /catalog\/components\/svc\.yaml/);
  // Values render, URLs as links.
  assert.match(html, /href="https:\/\/github\.com\/org\/svc"/);
  assert.match(recordedSection({ id: "svc" }), /did not carry the component file/);
});


test("the Helm tab without a chart says why in the column's words, and claims no chart", (t) => {
  const saved = VIEW_TD.DATA;
  t.after(() => { VIEW_TD.DATA = saved; });
  VIEW_TD.boot({ rows: [], environments: ["ci"], redacted: { fields: ["helm_images"] } });
  const unknown = panelHelm({ id: "svc", helm_status: "none-in-devops" });
  assert.match(unknown, /no public Helm chart is known/);
  // Both captions describe a chart, so neither belongs on a row without one.
  assert.doesNotMatch(unknown, /From the chart in translator-devops/);
  assert.doesNotMatch(unknown, /image tags are withheld/);
  const library = panelHelm({ id: "sdk", helm_status: "none-expected", recorded: { kind: "library" } });
  assert.match(library, /needs no chart/);
  const charted = panelHelm({ id: "svc", helm_status: "recorded",
    helm_charts: [{ chart: "svc", source_url: "https://github.com/helxplatform/translator-devops" }] });
  assert.match(charted, /From the chart in translator-devops/);
  assert.match(charted, /image tags are withheld/);
  // A chart the file records and the sync could not read: the panel says
  // what the column's tooltip says, not that there is no chart.
  const unread = panelHelm({ id: "svc", helm_status: "recorded", chart_names: ["typo-chart"],
    helm_charts: [] });
  assert.match(unread, /the last sync could not read it/);
  assert.doesNotMatch(unread, /No chart recorded/);
  assert.doesNotMatch(unread, /From the chart in translator-devops/);
});

/* --- The deployment record, under the Helm section -------------------------- */

const APP_URL = "https://github.com/NCATSTranslator/translator-deployments/tree/main/apps/gandalf";
const GANDALF_RECORD = { app: "gandalf", chart: "oci://ghcr.io/ranking-agent/charts/gandalf",
  release: null, source_url: APP_URL };
const pinsAt = (chartVersion, tag, problem) => ({ chart_version: chartVersion,
  chart_version_problem: chartVersion ? null : "missing",
  images: [{ image: "ghcr.io/ranking-agent/gandalf", tag, problem: problem || null }] });
const MOVED = { id: "dogpark-tier-0", helm_status: "recorded", chart_names: ["gandalf"],
  helm_charts: [{ chart: "gandalf", source_url: "https://github.com/helxplatform/translator-devops" }],
  deployment_apps: ["gandalf"], deployment_records: [GANDALF_RECORD],
  deployment_pins: [{ ci: pinsAt("0.3.0", "2.3.1"), test: pinsAt("0.2.0", "2.3.1"),
    prod: pinsAt("0.2.0", null, "not-text") }] };

function bootWith(t, redactedFields) {
  const saved = VIEW_TD.DATA;
  const savedEnvs = VIEW_TD.ENVS;
  t.after(() => { VIEW_TD.DATA = saved; VIEW_TD.ENVS = savedEnvs; });
  VIEW_TD.boot({ rows: [], environments: ["dev", "ci", "test", "prod"],
    ...(redactedFields ? { redacted: { fields: redactedFields } } : {}) });
}

test("a component with no app has no deployment record block", (t) => {
  bootWith(t);
  assert.equal(deploymentPanel({ id: "svc", helm_status: "recorded" }), "");
  assert.equal(deploymentPanel({ id: "svc", deployment_apps: [] }), "");
  // And its Helm section is the Helm tab, unchanged.
  const row = { id: "svc", helm_status: "none-in-devops" };
  assert.equal(helmSection(row), panelHelm(row));
});

test("a full build shows the record and what each level pins", (t) => {
  bootWith(t);
  const html = deploymentPanel(MOVED);
  assert.match(html, /Deployment record/);
  assert.match(html, /ITRB does not deploy from that repository yet/);
  assert.match(html, /oci:\/\/ghcr\.io\/ranking-agent\/charts\/gandalf/);
  assert.match(html, /href="https:\/\/github\.com\/NCATSTranslator\/translator-deployments\/tree\/main\/apps\/gandalf"/);
  assert.match(html, /Pinned at each level/);
  // The levels the record has, in the page's order; `dev` is not one of them.
  assert.match(html, /<th><\/th><th>ci<\/th><th>test<\/th><th>prod<\/th>/);
  assert.match(html, /Chart version<\/td><td><span class="cv-mono">0\.3\.0<\/span><\/td><td><span class="cv-mono">0\.2\.0<\/span>/);
  assert.match(html, /2\.3\.1/);
  // A tag YAML read as a number is named as that, not shown as a guess.
  assert.match(html, /a number, not text/);
  assert.doesNotMatch(html, /withheld from the published page/);
  // The release name is the app's by default, so it is not repeated.
  assert.doesNotMatch(html, /Release name/);
  assert.match(deploymentPanel({ ...MOVED,
    deployment_records: [{ ...GANDALF_RECORD, release: "gandalf-blue" }] }), /Release name.*gandalf-blue/s);
});

test("the published page shows the record, says the pins are withheld, and shows no version", (t) => {
  bootWith(t, ["helm_images", "deployment_pins"]);
  // As privacy.apply leaves the row: the pins emptied, the record whole.
  const html = deploymentPanel({ ...MOVED, deployment_pins: [] });
  assert.match(html, /oci:\/\/ghcr\.io\/ranking-agent\/charts\/gandalf/);
  assert.match(html, /The chart version and image tags pinned at each level are withheld/);
  assert.doesNotMatch(html, /Pinned at each level/);
  // Even if a pin did reach the page, a build that says it withholds them
  // does not draw them.
  const leaked = deploymentPanel(MOVED);
  assert.doesNotMatch(leaked, /0\.3\.0|2\.3\.1|Pinned at each level/);
});

test("a level whose values file was not read is a column that says so", (t) => {
  bootWith(t);
  const html = deploymentPanel({ ...MOVED,
    deployment_pins: [{ ci: pinsAt("0.3.0", "2.3.1"), test: null, prod: pinsAt(null, null, "missing") }] });
  assert.match(html, /<th>ci<\/th><th>test, not read<\/th><th>prod<\/th>/);
  assert.match(html, /not pinned/);
});

test("a level the page has no environment for still gets its column, after the ones it knows", (t) => {
  // The levels are the record's own. If translator-deployments adds one, it
  // shows up here without an edit, rather than being dropped unseen.
  bootWith(t);
  const html = deploymentPanel({ ...MOVED,
    deployment_pins: [{ staging: pinsAt("0.4.0", "2.4.0"), prod: pinsAt("0.2.0", "2.3.1"),
      ci: pinsAt("0.3.0", "2.3.1") }] });
  assert.match(html, /<th><\/th><th>ci<\/th><th>prod<\/th><th>staging<\/th>/);
  assert.match(html, /0\.4\.0/);
});

test("an app the sync could not read is named, with no block to vouch for it", (t) => {
  bootWith(t);
  const unread = deploymentPanel({ id: "svc", deployment_apps: ["typo"], deployment_records: [] });
  assert.match(unread, /the last sync could not read it/);
  assert.doesNotMatch(unread, /open in translator-deployments/);
  const partly = deploymentPanel({ ...MOVED, deployment_apps: ["gandalf", "typo"] });
  assert.match(partly, /could not read typo/);
  assert.match(partly, /open in translator-deployments/);
});

test("with a record and no chart, the section does not also say the chart is not known", (t) => {
  bootWith(t);
  const only = { id: "svc", helm_status: "none-in-devops",
    deployment_apps: ["gandalf"], deployment_records: [GANDALF_RECORD], deployment_pins: [] };
  const html = helmSection(only);
  assert.doesNotMatch(html, /no public Helm chart is known/);
  assert.match(html, /No chart for it is known in translator-devops/);
  assert.equal(html.match(/ITRB does not deploy from that repository yet/g).length, 1);
  // With both, the chart comes first and the record after it.
  const both = helmSection(MOVED);
  assert.ok(both.indexOf("From the chart in translator-devops") < both.indexOf("Deployment record"));
  assert.ok(both.indexOf("From the chart in translator-devops") >= 0);
});

test("an app name or chart from upstream is escaped on its way in", (t) => {
  bootWith(t);
  const html = deploymentPanel({ id: "svc", deployment_apps: ["<b>x</b>"],
    deployment_records: [{ app: "<b>x</b>", chart: "<script>alert(1)</script>",
      release: "\"><img>", source_url: "javascript:alert(1)" }] });
  assert.doesNotMatch(html, /<script>|<b>x<\/b>|<img>|href="javascript:/);
});
