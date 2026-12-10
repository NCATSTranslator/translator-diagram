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

/* --- A deployment record in translator-deployments ------------------------ */

const APP_URL = "https://github.com/NCATSTranslator/translator-deployments/tree/main/apps/gandalf";
const RECORD = { app: "gandalf", chart: "oci://ghcr.io/ranking-agent/charts/gandalf",
  release: null, source_url: APP_URL };

test("a component with no app in translator-deployments has no record", () => {
  for (const row of [{}, { deployment_apps: [] }, { deployment_apps: null },
    { helm_status: "recorded", chart_names: ["shepherd"] }]) {
    const got = helm.status(row);
    assert.equal(got.record, null);
    assert.equal(got.second, null);
  }
  assert.equal(helm.record({}), null);
});

test("a chart in translator-devops and a record keeps its word and gains a second line", () => {
  // helm_status is about translator-devops alone, so the cell's own word and
  // link do not move when a component gets a directory in the other repository.
  const got = helm.status({ helm_status: "recorded", chart_names: ["gandalf"],
    helm_charts: [{ chart: "gandalf", source_url: CHART_URL }],
    deployment_apps: ["gandalf"], deployment_records: [RECORD] });
  assert.equal(got.key, "recorded");
  assert.equal(got.word, "translator-devops");
  assert.equal(got.href, CHART_URL);
  assert.equal(got.second.word, "record proposed");
  assert.equal(got.second.href, APP_URL);
  assert.deepEqual(got.record.apps, ["gandalf"]);
});

test("every sentence about a record says it is proposed, not deployed", () => {
  // ITRB has not adopted the repository. When it does, this is the one
  // place the wording changes.
  const got = helm.record({ deployment_apps: ["gandalf"], deployment_records: [RECORD] });
  assert.match(got.note, /ITRB does not deploy from that repository yet/);
  assert.match(got.note, /what is proposed, not what is deployed/);
  assert.match(got.word, /proposed/);
  assert.match(got.pinsWithheld, /withheld from the published page/);
});

test("a record with no translator-devops chart is its own state, not a gap", () => {
  const got = helm.status({ helm_status: "none-in-devops",
    deployment_apps: ["gandalf"], deployment_records: [RECORD] });
  assert.equal(got.key, "deployments");
  assert.equal(got.word, "record proposed");
  assert.equal(got.href, APP_URL);
  assert.match(got.group, /translator-deployments/);
  assert.match(got.note, /what is proposed, not what is deployed/);
  assert.match(got.note, /No chart for it is known in translator-devops/);
  // Its word is already the record's, so there is no second line to draw.
  assert.equal(got.second, null);
  // After the charts that are known, ahead of the rows with nothing to find.
  const rank = (key) => helm.status({ helm_status: key }).rank;
  assert.ok(got.rank > rank("recorded") && got.rank < rank("not-devops-hosted"));
});

test("the record state comes from the row's apps, never from the payload's status", () => {
  // `deployments` is the page's word. A payload that says it with no app
  // behind it is a value this page does not know.
  assert.equal(helm.status({ helm_status: "deployments" }).key, "none-in-devops");
  // And a row with somewhere else to be keeps its own state beside a record.
  for (const [status, key] of [["not-devops-hosted", "not-devops-hosted"],
    ["none-expected", "none-expected"], [null, "withheld"]]) {
    const got = helm.status({ helm_status: status, hosted_at: "Scripps",
      deployment_apps: ["gandalf"], deployment_records: [RECORD] });
    assert.equal(got.key, key);
    assert.equal(got.second.word, "record proposed");
  }
});

test("an app the last sync could not read is said to be unread, not vouched for", () => {
  const none = helm.record({ deployment_apps: ["typo"], deployment_records: [] });
  assert.match(none.note, /the last sync could not read it/);
  assert.equal(none.href, "");
  assert.deepEqual(none.unread, ["typo"]);
  // One read and one not: the record's note stands, and the other is named.
  const some = helm.record({ deployment_apps: ["gandalf", "typo"], deployment_records: [RECORD] });
  assert.match(some.note, /what is proposed/);
  assert.match(some.unreadNote, /could not read typo/);
  assert.equal(helm.record({ deployment_apps: ["gandalf"], deployment_records: [RECORD] }).unreadNote, "");
});

test("a withheld record reads as no record", () => {
  // privacy.apply empties deployment_apps along with the records.
  const got = helm.status({ helm_status: "recorded", chart_names: ["gandalf"],
    deployment_apps: [], deployment_records: [], deployment_pins: [], config_home: null });
  assert.equal(got.record, null);
});

test("a pin that is not there says why", () => {
  assert.equal(helm.pinProblem("missing"), "not pinned");
  assert.equal(helm.pinProblem("not-text"), "a number, not text");
  assert.equal(helm.pinProblem("bad-path"), "tag path not understood");
  assert.equal(helm.pinProblem("something-new"), "not pinned");
});
