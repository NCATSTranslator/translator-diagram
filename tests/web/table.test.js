/*
  table.js's judgement, driven without a document: which rows a filter
  keeps, what a header click does to the sort, which bands are drawn, which
  detail fields survive, and what an environment cell says. The file reads
  TD.fmt and TD.sort when it loads, so core.js comes first; TD.ui's two
  glyphs are stubbed because the cells inline them.
*/

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const WEB = path.join(__dirname, "..", "..", "src", "translator_diagram", "web");

globalThis.TD = {};
vm.runInThisContext(fs.readFileSync(path.join(WEB, "core.js"), "utf8"), { filename: "core.js" });
globalThis.TD.ui = { CHEVRON: "", CARET_UP: "", OPEN: "", tooltip: { bind() {}, hide() {} } };
vm.runInThisContext(fs.readFileSync(path.join(WEB, "table.js"), "utf8"), { filename: "table.js" });
const TD = globalThis.TD;
const { table } = TD;

const cell = (version, extra) => ({ deployed: true, version, ...extra });
const ROWS = [
  { id: "ars", name: "ARS", owner: "NCATS", step: 1, step_label: "Step 1", step_title: "Front door",
    smartapi_record: { id: "abc" }, repository: "https://github.com/x/ars", helm_status: "recorded",
    releases_detail: [{ tag: "v1.0", url: "https://github.com/x/ars/releases/tag/v1.0", deployed: true }],
    environments: { ci: cell("1.0"), prod: cell("1.0", { reachable: false }) } },
  { id: "arax", name: "ARAX", owner: "CATRAX", step: 2, step_label: "Step 2", step_title: "ARAs",
    smartapi_record: { id: "def" }, helm_status: "none-in-devops",
    environments: {
      ci: cell("2.1", { drift: ["version"], unregistered: true,
        findings: [{ key: "unregistered", severity: "warning", about: "version", text: "deployed, but absent" }] }),
      prod: cell("2.0", { trapi: "1.5" }) } },
  { id: "ui", name: "UI", owner: "UI", step: 3, step_label: "Step 3", step_title: "Front end",
    helm_status: "none-expected",
    environments: { prod: { deployed: true, reachable: true, reason: "no version endpoint to read", reason_key: "no-endpoint" } } },
];

function reset(patch) {
  TD.boot({ rows: ROWS, environments: ["ci", "prod"] });
  TD.state = { ...TD.url.defaults(), ...(patch || {}) };
  table.ensureColumns();
}

test("the search forgets a version when its environment leaves the payload", () => {
  reset({ q: "2.1" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["arax"]);
  // The same row objects, booted without ci: the cached search text must not
  // still carry ci's version.
  TD.boot({ rows: ROWS, environments: ["prod"] });
  assert.deepEqual(table.visibleRows(), []);
});

test("the search matches ids, names and versions, case-insensitively", () => {
  reset({ q: "ARA" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["arax"]);
  reset({ q: "2.0" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["arax"]);
  reset({ q: "" });
  assert.equal(table.visibleRows().length, 3);
});

test("the owner filter and the version views narrow the rows", () => {
  reset({ owner: ["UI", "NCATS"] });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["ars", "ui"]);
  reset({ versions: "differ" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["arax"]);
  reset({ versions: "none" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["ui"]);
  reset({ versions: "unreachable" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["ars"]);
  reset({ versions: "unregistered" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["arax"]);
  reset({ versions: "no-smartapi" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["ui"]);
  reset({ versions: "findings" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["arax"]);
  // Only the gap: a component that needs no chart is not one.
  reset({ versions: "no-helm" });
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["arax"]);
});

test("the environment columns follow every base column, the Helm one included", () => {
  reset();
  assert.deepEqual(table.COLUMNS.map((column) => column.key),
    ["name", "owner", "repo", "smartapi", "helm", "env-ci", "env-prod"]);
  // Built twice, the environments are replaced rather than appended again.
  table.ensureColumns();
  assert.equal(table.COLUMNS.filter((column) => column.env === "ci").length, 1);
});

test("the Helm column sorts the unknown first in both directions", () => {
  reset();
  const column = table.COLUMNS.find((entry) => entry.key === "helm");
  for (const dir of ["asc", "desc"]) {
    assert.equal(TD.sort.rows(ROWS, column, dir)[0].id, "arax", dir);
  }
});

test("the Helm cell links a public chart and mutes everything else", () => {
  reset();
  const url = "https://github.com/helxplatform/translator-devops/tree/develop/helm/shepherd";
  const charted = { ...ROWS[0], chart_names: ["shepherd"],
    helm_charts: [{ chart: "shepherd", source_url: url }] };
  assert.match(table.bodyHtml([charted]),
    /<td class="helm drop-lg" data-tip="helm" data-id="ars"><a href="https:\/\/github\.com\/helxplatform\/translator-devops\/tree\/develop\/helm\/shepherd"[^>]*>translator-devops<\/a><\/td>/);
  // Not known is a muted word, not a link or a warning.
  assert.match(table.bodyHtml([ROWS[1]]),
    /<td class="helm drop-lg" data-tip="helm" data-id="arax"><span class="why">not known<\/span><\/td>/);
});

test("the Helm tooltip names every chart and says what the word means", () => {
  TD.boot({ rows: [{ ...ROWS[0], chart_names: ["web", "loader"] }, ROWS[1]], environments: ["ci", "prod"] });
  const tip = (id) => table.tipHtml({ dataset: { tip: "helm", id } });
  assert.match(tip("ars"), /Public chart in translator-devops/);
  assert.match(tip("ars"), /<dt>charts<\/dt><dd>web, loader<\/dd>/);
  assert.match(tip("arax"), /No public Helm chart known/);
  assert.doesNotMatch(tip("arax"), /<dl>/);
  assert.equal(tip("nobody"), "");
});

test("a header click cycles preferred direction, the other, then home", () => {
  reset();
  const owner = table.COLUMNS.find((column) => column.key === "owner");
  assert.deepEqual(table.nextSort({ sort: "", dir: "asc" }, owner), { sort: "owner", dir: "asc" });
  assert.deepEqual(table.nextSort({ sort: "owner", dir: "asc" }, owner), { dir: "desc" });
  assert.deepEqual(table.nextSort({ sort: "owner", dir: "desc" }, owner), { sort: "", dir: "asc" });
  // A column that prefers descending starts there.
  const desc = { key: "x", prefer: "desc" };
  assert.deepEqual(table.nextSort({ sort: "", dir: "asc" }, desc), { sort: "x", dir: "desc" });
  assert.deepEqual(table.nextSort({ sort: "x", dir: "desc" }, desc), { dir: "asc" });
});

test("stage order draws a band per step present, and never an empty one", () => {
  reset();
  const html = table.bodyHtml(table.visibleRows().filter((row) => row.id !== "arax"));
  const bands = [...html.matchAll(/class="band" data-step="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(bands, ["Step 1", "Step 3"]);
  assert.match(html, /Front door/);
  assert.doesNotMatch(html, /ARAs/);
});

test("a sort by date draws no bands, and no rows draws the empty message", () => {
  reset({ sort: "env-prod", dir: "asc" });
  assert.doesNotMatch(table.bodyHtml(table.visibleRows()), /class="band"/);
  assert.match(table.bodyHtml([]), /No components match these filters/);
});

test("a SmartAPI sort puts the problems first in both directions, banded by state", () => {
  for (const dir of ["asc", "desc"]) {
    reset({ sort: "smartapi", dir });
    const column = table.COLUMNS.find((entry) => entry.key === "smartapi");
    const ids = TD.sort.rows(table.visibleRows(), column, dir).map((row) => row.id);
    // arax has an environment its record leaves out; ars has a clean record;
    // ui has none at all.
    assert.deepEqual(ids, ["arax", "ui", "ars"]);
    const html = table.bodyHtml(TD.sort.rows(table.visibleRows(), column, dir));
    const bands = [...html.matchAll(/class="band" data-step="([^"]+)"/g)].map((m) => m[1]);
    assert.deepEqual(bands, ["Deployments missing from the record", "Not registered", "Registered"]);
  }
});

test("an expanded row shows only the fields some environment answered", () => {
  reset();
  const arax = table.detailRowsHtml(ROWS[1], "Step 2");
  assert.match(arax, /TRAPI/);
  assert.doesNotMatch(arax, /Biolink/);
  // The label is written into every non-environment cell, each with its
  // column's drop class, so CSS can show the one beside the first environment.
  // At narrow widths that includes the Component column.
  assert.match(arax, /class="dk dk-smartapi drop-sm"/);
  assert.doesNotMatch(arax, /class="dk dk-name "/);
  assert.match(table.detailRowsHtml(ROWS[1], "Step 2", { narrow: true }), /class="dk dk-name "/);
  // And a (?) that says where the row comes from.
  assert.match(arax, /class="help" data-tip="fact" data-id="arax"\s+data-fact="TRAPI"/);
  const ars = table.detailRowsHtml(ROWS[0], "Step 1");
  assert.match(ars, /Nothing else is recorded/);
  // Releases are not a detail row: they sit in the Repository cell, for CSS
  // to show once the row is open.
  assert.doesNotMatch(ars, /v1\.0/);
  assert.match(table.bodyHtml([ROWS[0]]), /class="rels"><a class="rel deployed"[^>]*>v1\.0</);
});

test("a cell's state follows the model: known absences are white, a lone deployment is not green", () => {
  reset();
  const state = (m, peers = 2) => table.cellState({ deployed: false, knownAbsent: false, reach: "", version: "", drift: [], ...m }, peers);
  assert.equal(state({ knownAbsent: true }), "none");
  assert.equal(state({}), "off");
  assert.equal(state({ deployed: true, reach: "down", version: "1.0" }), "down");
  assert.equal(state({ deployed: true, reach: "up" }), "nov");
  // "nov" says the host is up, and nothing contacted this one.
  assert.equal(state({ deployed: true, reach: "" }), "off");
  assert.equal(state({ deployed: true, reach: "", version: "1.0" }), "same");
  assert.equal(state({ deployed: true, version: "1.0", drift: ["version"] }), "diff");
  assert.equal(state({ deployed: true, version: "1.0" }), "same");
  assert.equal(state({ deployed: true, version: "1.0" }, 1), "one");
});

test("the repository and SmartAPI cells each carry their own date, whichever is newer", () => {
  reset();
  const row = {
    ...ROWS[0],
    // The registration changed after the release: last_updated is the
    // registry's, and the release date must stay under the repository anyway.
    last_updated: { at: "2026-10-02T00:00:00Z", date: "2026-10-02", source: "registry", tag: null },
    releases_detail: [{ tag: "v1.0", published: "2026-10-01", url: "https://github.com/x/ars/releases/tag/v1.0" }],
    smartapi_record: { id: "abc", registry_url: "https://smart-api.info/ui/abc",
      status: { uptime_status: "fail" }, meta: { last_updated: "2026-10-02T00:00:00Z" } },
  };
  const html = table.bodyHtml([row]);
  assert.match(html, /class="repo drop-md"><a[^>]*href="https:\/\/github\.com\/x\/ars"/);
  assert.match(html, /class="l2" data-tip="rel" data-id="ars" data-tag="v1\.0"><span class="age">[^<]+<\/span> · v1\.0/);
  assert.match(html, /class="sapi drop-sm" data-tip="sapi" data-id="ars"><span class="sapil"><span class="dot down" aria-label="Registry probe failing"><\/span><span class="sapiw"><a[^>]*href="https:\/\/smart-api\.info\/ui\/abc"[^>]*>probe failing<\/a><\/span><span class="l2">changed <span class="age">/);
  // A release newer than the registration leaves the registry date in place.
  const released = { ...row, last_updated: { at: "2026-10-03T00:00:00Z", date: "2026-10-03", source: "release", tag: "v1.0" } };
  assert.match(table.bodyHtml([released]), /class="sapi[\s\S]*changed <span class="age">/);
  // No record: say so, or count the candidates, with no dot but the gutter kept.
  assert.match(table.bodyHtml([{ ...ROWS[0], smartapi_record: null }]),
    /<span class="sapil"><span class="sapiw"><span class="why">not registered<\/span>/);
  assert.match(table.bodyHtml([{ ...ROWS[0], smartapi_record: null, smartapi_candidates: [{}, {}] }]), /2 possible records/);
});

test("the SmartAPI tooltip names the state, each problem and the failing probe lines", () => {
  const row = { ...ROWS[1], smartapi: "def", smartapi_record: { id: "def",
    status: { uptime_status: "fail", uptime_ts: "2026-10-21T07:00:00Z",
      uptime_msg: ["🟢 200: (/ok) All good!", "🔴 /get: (400) Invalid <request>."] } } };
  TD.boot({ rows: [row], environments: ["ci", "prod"] });
  const html = table.tipHtml({ dataset: { tip: "sapi", id: "arax" } });
  assert.match(html, /SmartAPI · Registry probe failing/);
  assert.match(html, /<dt>probed<\/dt><dd>2026-10-21<\/dd>/);
  assert.match(html, /ci, but the record lists no server there/);
  assert.match(html, /🔴 \/get: \(400\) Invalid &lt;request&gt;\./);
  assert.doesNotMatch(html, /All good/);
});

test("an environment cell says why it has no version, and marks drift", () => {
  reset();
  assert.match(table.envCell(ROWS[2], "prod"), /no version endpoint to read/);
  assert.match(table.envCell(ROWS[2], "prod"), /dot up/);
  assert.match(table.envCell(ROWS[2], "ci"), /class="env absent"/);
  // A lone deployment agrees with nobody, so it is not tinted "same".
  assert.match(table.envCell(ROWS[2], "prod"), /class="env nov"/);
  assert.match(table.envCell(ROWS[0], "ci"), /class="env same"/);
  const drifting = table.envCell(ROWS[1], "ci");
  assert.match(drifting, /class="env drift diff/);
  assert.match(drifting, /≠/);
  assert.match(drifting, /aria-label="disagrees with the row"/);
  assert.doesNotMatch(table.envCell(ROWS[1], "prod"), /drift/);
});

test("a cell draws the data it runs on as pills, each with its own ≠ and glyphs", () => {
  reset();
  const row = { id: "nn", name: "NodeNorm", environments: {
    ci: cell("1.0", { version_source: "status", status_url: "https://nn.ci/status",
      babel: "2026jul22", babel_source: "status", babel_url: "https://babel/2026jul22",
      biolink: "v4.4.3", biolink_source: "status", drift: ["babel"],
      findings: [{ key: "biolink-mismatch", severity: "moderate", about: "biolink", text: "loads v4.4.3, declares 4.4.2" }] }),
    prod: cell("1.0", { babel: "2025sep1", babel_source: "status", biolink: "v4.4.3", drift: ["babel"] }),
  } };
  const ci = table.envCell(row, "ci");
  assert.match(ci, /class="env drift diff"/);
  // The version pill agrees with the row, so it carries no ≠ and no status.
  assert.match(ci, /<a class="v" href="https:\/\/nn.ci\/status"[^>]*>1\.0<\/a><\/span>/);
  // Babel differs: its border says so; Biolink's says a finding, and carries its glyph.
  assert.match(ci, /<a class="v data warn" href="https:\/\/babel\/2026jul22"[^>]*><span class="ax">Babel<\/span> 2026jul22<\/a><span class="neq"[^>]*on Babel">≠<\/span>/);
  assert.match(ci, /<a class="v data warn" [^>]*><span class="ax">Biolink<\/span> v4\.4\.3<\/a><button type="button" class="fg moderate" data-tip="findings" data-id="nn" data-env="ci" data-about="biolink"/);
  // The old captions are gone: a finding is a glyph, not a word in the cell.
  const arax = table.envCell(ROWS[1], "ci");
  assert.doesNotMatch(arax, /not in SmartAPI|inferred/);
  assert.match(arax, /class="v copied warn">2\.1<\/span><span class="neq"[^>]*on version">≠<\/span><button type="button" class="fg warning"[^>]*data-about="version"/);
  // A down cell does not redden a version it copied from the registry.
  assert.match(table.envCell(ROWS[0], "prod"), /<span class="dot down" aria-label="not reachable"><\/span><span class="v copied">1\.0<\/span>/);
  // A cell with no version still shows what data it has loaded.
  const nov = table.envCell({ id: "x", environments: { ci: { deployed: true, reachable: true,
    reason: "API document has no version", reason_key: "no-version-in-document", babel: "2025sep1" } } }, "ci");
  assert.match(nov, /class="why">API document has no version<\/span><span class="dataline">/);
  assert.match(nov, /<span class="ax">Babel<\/span> 2025sep1/);
});

test("findings about the host are the dot itself, with every severity in its tooltip", () => {
  reset();
  const findings = [
    { key: "unverified-host", severity: "warning", about: "reach", text: "unconfirmed" },
    { key: "document-error", severity: "severe", about: "reach", text: "HTTP 500" },
  ];
  const row = { id: "svc", environments: {
    ci: cell("1.0", { reachable: true, version_source: "status", findings }),
    prod: { deployed: false, reason: "a host answers, unconfirmed", reason_key: "unverified-host",
      findings: findings.slice(0, 1) },
  } };
  const ci = table.envCell(row, "ci");
  // Red for the severe finding although the host answered; no glyph after it.
  assert.match(ci, /<span class="envline"><button type="button" class="dot down" data-tip="findings" data-id="svc" data-env="ci" data-about="reach" data-sev="all" aria-label="reachable; 2 findings"><\/button><span class="v">1\.0/);
  assert.doesNotMatch(ci, /class="fg (severe|warning)"/);
  // An undeployed cell whose conventional address answered gets an amber dot before its reason.
  assert.match(table.envCell(row, "prod"), /<button type="button" class="dot warn"[^>]*aria-label="not checked; 1 finding"><\/button><span class="why">a host answers, unconfirmed/);
  TD.boot({ rows: [row], environments: ["ci", "prod"] });
  const tip = table.tipHtml({ dataset: { tip: "findings", id: "svc", env: "ci", about: "reach", sev: "all" } });
  assert.match(tip, /<div class="title">host · svc · ci<\/div><div>reachable<\/div><ul class="fl"><li><span class="fg severe"[^>]*>✕<\/span> HTTP 500<\/li><li><span class="fg warning"[^>]*>◆<\/span> unconfirmed<\/li><\/ul>/);
});

test("the releases summary is a line that opens into a table of bars across the environments", () => {
  const strip = [
    { axis: "babel", label: "Babel", versions: [
      { version: "2025sep1", envs: [{ env: "ci", ids: ["nn", "nr"] }, { env: "prod", ids: ["nn", "nr"] }],
        // The two are in ci and prod and not in test between them: two bars and a rule.
        lanes: [[{ ids: ["nn", "nr"], runs: [{ start: 1, span: 1, loaded: true }, { start: 3, span: 1, loaded: true }] }]] },
      { version: "2026jul22", envs: [{ env: "dev", ids: ["redis"] }],
        lanes: [[{ ids: ["redis"], runs: [{ start: 0, span: 1, loaded: true }] }]] },
    ] },
    { axis: "biolink", label: "Biolink", versions: [{ version: "v4.4.3", envs: [{ env: "test", ids: ["redis"] }, { env: "prod", ids: ["redis"] }],
      lanes: [[{ ids: ["redis"], runs: [{ start: 2, span: 2, loaded: false }] }]] }] },
  ];
  TD.boot({ rows: [{ id: "redis", name: "NodeNorm <Redis>", owner: "X" }], environments: ["dev", "ci", "test", "prod"] });
  const html = table.axesHtml(strip, ["dev", "ci", "test", "prod"]);
  assert.match(html, /<summary><span class="axsum"><b>Babel<\/b>: 2025sep1 \(ci, prod\), 2026jul22 \(dev\) · <b>Biolink<\/b>: v4\.4\.3 \(test, prod\)<\/span><\/summary>/);
  assert.match(html, /<thead><tr><th>Release<\/th><th>dev<\/th><th>ci<\/th><th>test<\/th><th>prod<\/th><th>Filter<\/th><\/tr><\/thead>/);
  // The band says how each environment splits: ci and prod are two components on one release, dev one.
  assert.match(html, /<tr class="axband"><th>Babel<\/th><td colspan="4"><div class="axgrid" style="--envs:4"><span class="axsplit" style="grid-column:1" role="img" tabindex="0" data-tip="split" data-axis="babel" data-env="dev" aria-label="dev, 2026jul22: 1"><i style="flex-grow:1" data-release="babel:2026jul22"><\/i><b>1<\/b><\/span><span class="axsplit" style="grid-column:2"[^>]*aria-label="ci, 2025sep1: 2"><i style="flex-grow:2" data-release="babel:2025sep1"><\/i><b>2<\/b><\/span><span class="axsplit" style="grid-column:4"[^>]*>.*?<\/span><\/div><\/td><td><\/td><\/tr>/);
  // One cell across every environment holds the bars; a group of two is counted, and a row with no name is its id.
  assert.match(html, /<tr data-release="babel:2025sep1"><th scope="row"><span class="v data"><span class="ax">Babel<\/span> 2025sep1<\/span><\/th><td class="axlanes" colspan="4"><div class="axgrid" style="--envs:4"><span class="axbar" style="grid-row:1;grid-column:2\/span 1" role="group" aria-label="ci, loaded"><b class="axn">2<\/b><button type="button" class="axchip" data-open="nn" data-tip="onrelease" data-id="nn" data-axis="babel" data-version="2025sep1"><span>nn<\/span><\/button>/);
  assert.match(html, /<span class="axbar" style="grid-row:1;grid-column:4\/span 1" role="group" aria-label="prod, loaded">.*?<\/span><i class="axlink" style="grid-row:1;grid-column:3\/4"><\/i><\/div><\/td>/);
  assert.match(html, /<td class="axpick"><input type="checkbox" value="babel:2025sep1" aria-label="Filter the table to components on Babel 2025sep1"><\/td><\/tr>/);
  // A declared release is a dashed bar across the environments it spans, and a name is the row's, escaped, behind its owner's coin.
  assert.match(html, /<span class="axbar declared" style="grid-row:1;grid-column:3\/span 2" role="group" aria-label="test, prod, declared"><button type="button" class="axchip" data-open="redis"[^>]*data-version="v4\.4\.3"><span class="coin"[^>]*><\/span><span>NodeNorm &lt;Redis&gt;<\/span><\/button><\/span><\/div>/);
  assert.equal(table.axesHtml([], ["dev"]), "");
});

test("a name in the releases summary says what runs there and where the release was read", () => {
  const rows = [{ id: "svc", name: "Service", owner: "X", environments: {
    test: { deployed: true, version: "1.3.4", released: "2026-10-01", biolink: "4.1.6", biolink_source: "openapi" },
    prod: { deployed: true, version: "1.3.4", biolink: "4.1.6", biolink_source: "status" },
    ci: { deployed: true, version: "2.5.0", biolink: "4.4.4", biolink_source: "openapi" },
  } }];
  TD.boot({ rows, environments: ["ci", "test", "prod"], data_axes: { biolink: "Biolink" },
    source_labels: { openapi: "OpenAPI", status: "status" } });
  const tip = table.tipHtml({ dataset: { tip: "onrelease", id: "svc", axis: "biolink", version: "4.1.6" } });
  assert.equal(tip, '<div class="title">Service · Biolink 4.1.6</div><dl>'
    + '<dt>test</dt><dd>runs 1.3.4, released 2026-10-01<div class="note">declared, from OpenAPI</div></dd>'
    + '<dt>prod</dt><dd>runs 1.3.4<div class="note">loaded, from status</div></dd></dl>');
});

test("a release search lists exactly the rows the summary drew", () => {
  const on = (babel) => ({ deployed: true, version: "1", babel });
  const rows = [
    { id: "a", name: "A", owner: "X", environments: { ci: on("2025sep1") } },
    { id: "b", name: "B", owner: "X", environments: { ci: on("2025sep10") } },
    // Its own version matches the text, and it runs no Babel at all.
    { id: "c", name: "C", owner: "X", environments: { ci: { deployed: true, version: "2025sep1" } } },
    { id: "d", name: "D", owner: "X", environments: { prod: { deployed: false, babel: "2025sep1" } } },
  ];
  TD.boot({ rows, environments: ["ci", "prod"], data_axes: { babel: "Babel" } });
  TD.state = { ...TD.url.defaults(), q: "babel:2025sep1" };
  const counted = TD.summary.axes(TD.DATA)[0].versions.find((v) => v.version === "2025sep1");
  assert.deepEqual(counted.envs, [{ env: "ci", ids: ["a"] }]);
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["a"]);
  // Two releases are the rows on either.
  TD.state.q = "babel:2025sep1 babel:2025sep10";
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["a", "b"]);
  // The words alone are still a text search, and find all four.
  TD.state.q = "2025sep1";
  assert.deepEqual(table.visibleRows().map((row) => row.id), ["a", "b", "c", "d"]);
});

test("row-level findings sit after the name, and the tooltip lists one anchor's findings", () => {
  reset();
  const row = { ...ROWS[0], findings: [
    { key: "no-chart", severity: "warning", about: "row", text: "no chart" },
    { key: "otel-missing", severity: "warning", about: "row", text: "ghost unseen" }] };
  const html = table.bodyHtml([row]);
  assert.match(html, /class="cname">ARS<\/span><button type="button" class="fg warning" data-tip="findings" data-id="ars" data-env="" data-about="row" data-sev="warning" aria-label="2 warning findings">/);
  TD.boot({ rows: [row], environments: ["ci", "prod"] });
  const tip = table.tipHtml({ dataset: { tip: "findings", id: "ars", env: "", about: "row", sev: "warning" } });
  assert.match(tip, /<div class="title">warning · ars<\/div><ul class="fl"><li>no chart<\/li><li>ghost unseen<\/li><\/ul>/);
  assert.equal(table.tipHtml({ dataset: { tip: "findings", id: "ars", env: "", about: "row", sev: "severe" } }), "");
});

test("an expanded row's Component column holds the connections, in one cell spanning the detail", () => {
  const rows = [
    { ...ROWS[0], connections: { gets_results_from: ["arax"], calls: ["ui"], planned_calls: ["nope"] } },
    { ...ROWS[1], connections: {},
      environments: { ...ROWS[1].environments, prod: cell("2.0", { trapi: "1.5", biolink: "4.2", location: "ITRB" }) } },
    ROWS[2],
    { ...ROWS[2], id: "lone", name: "Lone" },
  ];
  TD.boot({ rows, environments: ["ci", "prod"] });
  TD.state = { ...TD.url.defaults() };
  table.ensureColumns();
  const html = table.detailRowsHtml(rows[1], "Step 2");
  const trs = html.match(/<tr /g).length;
  // One cell, in the first row, spanning every detail row; the rest start at
  // Owner, marked so CSS does not make that cell sticky or draw the spine on it.
  assert.equal(trs, 3);
  assert.match(html, new RegExp(`^<tr class="detail grp detail-first"[^>]*><td class="dk-conn" rowspan="${trs}">`));
  assert.equal((html.match(/class="dk-conn"/g) || []).length, 1);
  assert.equal((html.match(/class="detail grp[^"]*spanned"/g) || []).length, trs - 1);
  // arax is what ars gets results from, so ars is what arax provides them to.
  assert.match(html, /<span class="cgl">Provides results to<\/span><button type="button" class="conn" data-open="ars"/);
  assert.doesNotMatch(html, /Gets results from/);
  // ars's own: an unknown id keeps its id as its name, and planned is marked.
  const ars = table.detailRowsHtml(rows[0], "Step 1");
  assert.match(ars, /Gets results from<\/span><button[^>]*data-open="arax"[^>]*>.*ARAX<\/button>/s);
  assert.match(ars, /class="conn planned" data-open="nope" title="Open nope \(planned, not yet implemented\)">nope</);
  // Nothing recorded either way says so.
  assert.match(table.detailRowsHtml(rows[3], "Step 3"), /No connections recorded/);
  assert.match(table.detailRowsHtml(rows[2], "Step 3"), /Called by<\/span><button[^>]*data-open="ars"/);
  // Narrow: today's rows, no connections, every row with its own label cell.
  const narrow = table.detailRowsHtml(rows[1], "Step 2", { narrow: true });
  assert.doesNotMatch(narrow, /dk-conn|spanned/);
  assert.equal((narrow.match(/class="dk dk-name "/g) || []).length, trs);
});

test("the name opens the row; the arrow and the open row's button open the page", () => {
  reset();
  const html = table.bodyHtml([ROWS[0]]);
  // The name is text, so a click on it falls through to the row and expands it.
  assert.match(html, /<span class="cname">ARS<\/span>/);
  assert.doesNotMatch(html, /class="cname"[^>]*data-open/);
  assert.match(html, /<button\s+type="button" class="openpage" data-open="ars" title="Open the ARS page"/);
  assert.match(table.detailRowsHtml(ROWS[0], "Step 1"),
    /<td class="dk-conn" rowspan="1"><button type="button" class="openlink" data-open="ars">Open the ARS page /);
});

test("a detail label keeps its last word with its (?), so a narrow column never strands the (?)", () => {
  reset();
  const html = table.detailRowsHtml({ ...ROWS[1], environments: { prod: cell("2.0", { asyncquery: true }) } }, "Step 2");
  assert.match(html, /<span class="dkl">Async <span class="dkw">query<button type="button" class="help"/);
});
