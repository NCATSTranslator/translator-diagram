/*
  TD.helm.status: what the Helm column says about where a component's chart
  lives. The table's cell, its sort, its tooltip, the no-helm view and the
  Component view's Helm tab all read this one answer, so the states, their
  words and their order are pinned here.
*/

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const CORE = path.join(__dirname, "..", "..", "src", "translator_diagram", "web", "core.js");

globalThis.TD = {};
vm.runInThisContext(fs.readFileSync(CORE, "utf8"), { filename: "core.js" });
const { helm } = globalThis.TD;

const CHART_URL = "https://github.com/helxplatform/translator-devops/tree/develop/helm/shepherd";

test("a recorded chart names translator-devops and links to the chart", () => {
  const got = helm.status({ helm_status: "recorded", chart_names: ["shepherd"],
    helm_charts: [{ chart: "shepherd", source_url: CHART_URL }] });
  assert.equal(got.word, "translator-devops");
  assert.equal(got.href, CHART_URL);
  assert.deepEqual(got.names, ["shepherd"]);
});

test("no known public chart is 'not known', and says it cannot tell how it is deployed", () => {
  const got = helm.status({ helm_status: "none-in-devops" });
  assert.equal(got.word, "not known");
  assert.equal(got.href, "");
  assert.match(got.note, /private chart or from instructions/);
});

test("a component running outside ITRB says where it runs", () => {
  assert.equal(helm.status({ helm_status: "not-devops-hosted", hosted_at: "Scripps" }).word, "runs at Scripps");
  assert.equal(helm.status({ helm_status: "not-devops-hosted", hosted_at: "Local" }).word, "runs locally");
});

test("a component that needs no chart says why", () => {
  const library = helm.status({ helm_status: "none-expected", recorded: { kind: "library" } });
  assert.equal(library.word, "no chart");
  assert.match(library.note, /library/);
  const recorded = helm.status({ helm_status: "none-expected", recorded: { kind: "service" } });
  assert.match(recorded.note, /records that this component has no Helm chart/);
});

test("the unknown sort first and the rows with nothing to find sort last", () => {
  const rank = (key) => helm.status({ helm_status: key }).rank;
  assert.ok(rank("none-in-devops") < rank("recorded"));
  assert.ok(rank("recorded") < rank("not-devops-hosted"));
  assert.ok(rank("not-devops-hosted") < rank("none-expected"));
});

test("a value the page does not know reads as not known rather than throwing", () => {
  // An older payload, or one from a build that adds a value: never a blank cell.
  assert.equal(helm.status({}).key, "none-in-devops");
  assert.equal(helm.status({ helm_status: "somewhere-new" }).key, "none-in-devops");
});

test("a status the published build emptied reads as withheld, not as a gap", () => {
  // privacy.apply empties helm_status to null along with the chart names.
  const got = helm.status({ helm_status: null, chart_names: [], helm_charts: [] });
  assert.equal(got.key, "withheld");
  assert.equal(got.word, "withheld");
  assert.equal(got.href, "");
  assert.ok(got.rank > helm.status({ helm_status: "none-expected" }).rank);
});

test("a recorded chart the sync could not read says so, and links nowhere", () => {
  // A typo, or a chart removed upstream: helm_status is still `recorded`,
  // because the file says so, but there is no block to vouch for it.
  const got = helm.status({ helm_status: "recorded", chart_names: ["typo-chart"], helm_charts: [] });
  assert.equal(got.key, "recorded");
  assert.equal(got.href, "");
  assert.match(got.note, /could not read it/);
  assert.doesNotMatch(got.note, /^A public chart/);
});
