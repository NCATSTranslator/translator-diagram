# Where Translator component metadata already lives

An inventory of the places that know something about a Translator component,
what each one actually offers, and where each one falls short. Everything
below was checked against the live source on **2026-08-31**; the commands are
included so it can be re-checked rather than believed.

This is the research behind
[`component-metadata.md`](component-metadata.md).

## Summary

| Source | Covers | Gives us | Usable today? |
|---|---|---|---|
| SmartAPI registry | 127 Translator APIs | Deployment URLs per environment, component type, team, TRAPI version, infores | **Yes** — the best source |
| OpenAPI `info` | every registered API | Title, version, description, `x-translator`, `x-trapi` | **Yes** |
| GitHub | every component | Source, README, releases, issue tracker | **Yes**, but six orgs |
| `/status` | some components | Software version, data release, liveness | Partly — no shared schema |
| OpenTelemetry | 41 service names | Runtime service identity, and the real call graph | **Yes**, with attribution work |
| Helm charts | 8 of our 26 | Image, resources, storage, data downloads | Partly — see below |
| translator-deployments | 2 apps, as of 2026-12-10 | The chart, chart version and image tags proposed for ci, test and prod | Not yet: ITRB does not deploy from it |
| infores catalog | 496 resources | Stable CURIE, knowledge level, consumers | As a cross-reference only |
| Technical Documentation | ~15 components | Prose architecture pages | Sparse and stale |
| Translator-All wiki | hundreds of pages | Prose, links | Not machine-readable |

## SmartAPI registry

The strongest source, and the only one that knows deployment URLs.

```bash
curl -s 'https://smart-api.info/api/query?q=tags.name:translator&size=200&meta=1\
&fields=info.title,info.version,info.x-translator,info.x-trapi,servers'
```

127 records: 108 KP, 12 ARA, 6 Utility, 1 ARS.

**Gotcha: `meta=1` is required to get `_id` back.** Without it the response
carries no record identifier at all, which makes the results impossible to
link back to a registry page.

Each record's `servers` array carries two Translator extensions:

```json
"servers":[
 {"url":"https://name-lookup.ci.transltr.io/",   "x-location":"ITRB", "x-maturity":"staging"},
 {"url":"https://name-lookup.test.transltr.io/", "x-location":"ITRB", "x-maturity":"testing"},
 {"url":"https://name-lookup.transltr.io/",      "x-location":"ITRB", "x-maturity":"production"},
 {"url":"https://name-resolution-sri.renci.org/","x-location":"RENCI","x-maturity":"development"}]
```

**Gotcha: `ci` is `x-maturity: staging`, not `development`.** Our ladder maps
onto SmartAPI's as:

| Ours | `x-maturity` |
|---|---|
| `dev` | `development` |
| `ci` | `staging` |
| `test` | `testing` |
| `prod` | `production` |

Where the registry is uneven, and a fetcher must cope:

- `answer-appraiser` registers **production only**; `retriever` registers no
  production at all, and its `dev` is `dev.retriever.biothings.io`.
- `node-annotator` and `smartapi` carry **no `x-maturity`** on some servers,
  and `node-annotator`'s ci/test entries are declared `http://`, not `https://`.
- `arax` registers the API version *in the path*
  (`https://arax.ci.transltr.io/api/arax/v1.4`), so the base URL moves when
  TRAPI does. It also lists four separate `development` servers.
- `name-lookup` and `sri-node-normalizer` list every server **twice**.
- Registration is manual and tied to a GitHub username, so a component nobody
  registered is simply absent.

Getting these fixed is upstream work; see
[`FUTURE.md`](../FUTURE.md#upstream-gaps-worth-reporting).

## OpenAPI `info`

```bash
curl -s https://name-lookup.ci.transltr.io/openapi.json | jq .info
```

```json
{"title":"Name Resolver",
 "version":"1.5.2",
 "x-translator":{"component":"Utility",
                 "team":["Standards Reference Implementation Team"],
                 "infores":"infores:sri-name-resolver"},
 "description":"Name Resolution/Name Lookup service<p/>This service takes …"}
```

`contact` and `license` are commonly absent. `description` contains raw HTML.

The `x-translator` and `x-trapi` extensions are schema'd in
[`NCATSTranslator/translator_extensions`](https://github.com/NCATSTranslator/translator_extensions),
and they give us two controlled vocabularies worth adopting rather than
reinventing:

- `component` ∈ `KP`, `ARA`, `ARS`, `Utility`, `DINGO`, `DAWG`, `SHEPHERD`,
  `COCO`;
- `team`, whose enum **already contains `DOGSLED`, `DOGSURF` and `CATRAX`** —
  so the sheet's `Owner` column is largely this vocabulary already.

A TRAPI component adds `x-trapi` with `version`, `operations`, `asyncquery`,
`rate_limit`, `batch_size_limit` and `test_data_location`.

## GitHub

Every component has source somewhere, but **not in one organisation**. The 26
components recorded here draw on six:

`NCATSTranslator`, `TranslatorSRI`, `RTXteam`, `biothings`, `BioPack-team`,
`helxplatform` — plus `jaegertracing` for the third-party piece we deploy.

Repository names follow no convention a parser could rely on: PascalCase
(`NameResolution`, `TestHarness`), kebab-case (`answer-appraiser`,
`translator-ingests`), snake_case (`Translator_sdk`), and dotted
(`pending.api`). Roughly a third of `NCATSTranslator` repos have an empty
`description`.

The mapping is not one-to-one in either direction: `ui` is `ui-fe` **and**
`ui-be`; `shepherd-arax`, `shepherd-aragorn` and `shepherd-bte` are all one
repo, `BioPack-team/shepherd`.

### Releases

```bash
curl -s 'https://api.github.com/repos/TranslatorSRI/answer-appraiser/releases?per_page=100'
```

`tag_name`, `name`, `html_url`, `published_at`, `prerelease`, `draft`. The
dashboard's Repository column is built from this, matching a tag to a running
version on the `v` prefix alone — `v1.5.2` is what NameResolution tags and
`1.5.2` is what it reports.

**Half of what is running is not a release.** The 21 components with a source
repository point at 19 repositories; 7 of those publish releases at all, and
10 of the 20 distinct running versions match one. The misses are not all the
same kind of miss:

- **No releases published**, in 12 of the 19: the four `biothings`
  repositories, `Relay`, `ui-fe`, `retriever`, `kgx-storage`,
  `Translator_sdk`, `Translator_component_toolkit`, `smartAPI` and
  `DogPark-Ranger`. Nothing can be matched for them.
- **Tags that are not versions.** `RTXteam/RTX` publishes releases, but they
  mark deployments (`itrb-test-premerge-2026-08-04`, `tier0-20260408`) rather
  than the `1.6.2` ARAX reports. The tags and the version are different
  vocabularies, and no normalisation joins them.
- **Running ahead of the repository.** PloverDB reports `2.10.2` while its
  newest release *and* newest tag are both `v2.1.0` — that version is not
  tagged anywhere, so falling back from `/releases` to `/tags` would not find
  it either.

Which of these an upstream team could fix is in
[`FUTURE.md`](../FUTURE.md#upstream-gaps-worth-reporting).

Note also that `published_at` is not the order `/releases` returns: it sorts
by when the release was created, and NameResolution's `v1.5.2` was published
after `v1.6.2`.

Rate limit: 60 requests an hour per address unauthenticated, 5000 with a
token. One sync spends about 47 — the breakdown is in the comment above
`_source_repos` in `sync.py` — so a second sync inside the hour runs out
without one; `sync.py` sends `GITHUB_TOKEN` when the environment has one.

### Dates

The registry is one of only two places that dates anything, and the useful
field is not the obvious one:

| Field | What it means | Usable? |
|---|---|---|
| `_meta.last_updated` | when the registered document last changed | **Yes** — 11 of our 26 |
| `_meta.date_created` | when it was first registered | As history only |
| `_status.refresh_ts` | when SmartAPI last re-fetched the registration | No |
| `_status.uptime_ts` | when SmartAPI last probed the API | No |

The two `_status` stamps look like what you want and are not: across all 127
records they span two minutes of the same morning, because they record
SmartAPI's own polling rather than any change to a component. `_meta` has to be
asked for by name in the `fields=` list — `meta=1` is a different parameter,
and what it does is make `_id` appear.

`_meta.last_updated` is worth reading carefully too. Its **date** is real — the
day the registered document changed — but its **time** is the crawler's: of our
eleven registered components, six land in a 07:00–07:03 window on their various
days, which is when SmartAPI's refresh runs. And five of them share
`2026-05-24T15:47`, nineteen seconds apart, which is a bulk re-registration
rather than five people editing five documents that afternoon. So it dates
registry events as well as component ones, and a registry event can look newer
than a real release. Rank accordingly if that ever matters.

Nothing in any source dates a *deployment*. See [`../FUTURE.md`](../FUTURE.md).

## Status endpoints

```bash
curl -s 'https://name-lookup.ci.transltr.io/status?full=true'
```

```json
{"status":"ok",
 "nameres_version":"v1.5.2",
 "babel_version":"2025sep1",
 "babel_version_url":"https://github.com/ncatstranslator/Babel/blob/master/releases/2025sep1.md",
 "biolink_model":{"tag":"master","url":"…","download_url":"…"},
 "recent_queries":{…}, "solr":{…}}
```

**There is no Translator-wide `/status` schema** — this shape is NameRes's
own, and its OpenAPI declares the response `additionalProperties: true`. So
`/status` is a per-component pointer, not something a fetcher can parse
generically. Every deployed URL in the catalog was tried at `status`,
`status?full=true`, `webapp/status`, `api/status` and `1.5/status` on
2026-10-15. The table lists the ones that answer JSON and what they put in
it, plus `kgx-storage-pipeline`, whose JSON is at `health` (none of those
five paths); its file has recorded that path since 2026-09-02:

| Component | Software version | Data release | Else |
|---|---|---|---|
| `name-lookup` | `nameres_version` | `babel_version`, `biolink_model.tag` | `recent_queries`, `solr` |
| `nodenorm-es` (ci, test) | `version` | `babel_version` | `biolink_model_toolkit_version`, `elasticsearch` |
| `nodenorm-redis` (RENCI dev) | `version` | `babel_version`, `biolink_model.tag` | `databases` |
| `nameres-es` (ci) | none | `babel_version`, null on an empty index | `biolink_model_toolkit_version`, `numDocs` |
| `pending-api` (`status`), `kgx-storage-pipeline` (`health`) | none | none | liveness only |
| `node-annotator` | none | none | `{"success": true}`; **not recorded**, its OpenAPI document already says it is up |

`cells._status_facts` reads a plain, non-empty `version` first, then the
first `*_version` key that is not a data or spec release. A plain `version`
says nothing about what it versions, so it is taken on trust: in every body
above that has one, it is the software's.
`biolink_model_toolkit_version` is in that exclusion list: it is the library
the service loads, pinned to a model release, and neither the software's
version nor the data release the page shows.

What it uniquely offers is **data provenance**: `babel_version` and
`biolink_model.tag` are a different axis from software version, and nothing
else exposes them at runtime. `?full=true` adds JVM/OS/cache detail; the
default is cheap enough for a liveness probe. A shared schema would make them
readable generically; see
[`FUTURE.md`](../FUTURE.md#upstream-gaps-worth-reporting).

## The deployment root

The cheapest question there is, and for a while the one nothing here asked:
**does anything answer at the deployment's own URL?** `sync-components` sends
one GET per deployment and saves three fields — status, content type, error —
under `data/sync/root/<component>/<env>.json`. Never the body: what these
hosts answer with is a page, and a page under `data/sync/` is a document no
reader there can parse.

It exists because "reachable" used to mean "an API document parsed", which is
a different claim and wrong in both directions. Four environments of the
Translator UI record `openapi: null` — checked, the app answers its own HTML
to every path — so nothing was ever fetched for them and the page drew four
live hosts as unreachable, with no HTTP status beside the red dot.

What the roots actually serve, checked 2026-09-02:

| Host | `/` | Version anywhere? |
|---|---|---|
| `ui.{ci,test,}.transltr.io`, `transltr-bma-ui-dev.ncats.io` | 200 HTML | no |
| `kgx-storage.ci.transltr.io` | 200 HTML, a file browser | no |
| `biothings.{ci,test,}.transltr.io` | 200 HTML | no |
| `docmetadata.{ci,}.transltr.io` | 200 HTML, 404 elsewhere | no |
| `ars.ci.transltr.io/ars/api/` | 200 JSON index | no |

Two of those answer a health endpoint and no document: kgx-storage's
`/health` is `{"metrics_loaded":478,"service":"kgx-storage",
"status":"healthy"}` and pending-api's `/status` is `{"success":true,
"status":"green"}`. Both are JSON, neither carries a version, and both are
recorded as `endpoints.status` so the page can say "up" without inventing a
number to put beside it.

**A single-page app is worse than a 404.** `biothings.*.transltr.io` answers
200 `text/html` to a request for `openapi.json`, so the fetch looks like a
success and the body parses as nothing. Those components record
`endpoints.openapi: null` — checked, there is none — which is why the format
distinguishes an absent key from an explicit null.

## OpenTelemetry collectors

One Jaeger per environment, all three publicly readable:

| Environment | Collector | Services reporting |
|---|---|---|
| ci | <https://translator-otel.ci.transltr.io/> | 26 |
| test | <https://translator-otel.test.transltr.io/> | 33 |
| prod | <https://translator-otel.transltr.io/> | 15 |

```bash
curl -s https://translator-otel.ci.transltr.io/api/services
curl -s 'https://translator-otel.ci.transltr.io/api/traces?service=ARS&limit=6&lookback=168h'
```

41 distinct service names across the three, and **the three sets barely
overlap** — only `ARAX` and `infores:sri-name-resolver` report in all of them.
Prod is still running the pre-refactor architecture (`strider`, `molepro`,
`automat-*`, `COHD`), while ci and test run Shepherd and Retriever. So the
service list is also a rough picture of what each environment actually is.

### Service names are not component names

They are a sixth naming space, and a messier one than the rest:

- **A component reports under several names.** `shepherd-aragorn` emits as
  `aragorn`, `aragorn.lookup`, `aragorn.omnicorp`, `aragorn.pathfinder` and
  `aragorn.score`. So `identifiers.otel_services` is a list, not a scalar.
- **Case distinguishes different components.** `ARAX` is the standalone ARAX;
  lowercase `arax` is the Shepherd worker that calls it. The call graph shows
  `arax -> ARAX` directly, which is the only reason we can tell.
- **One name is an infores CURIE.** Name Lookup reports as both `Nameres` and
  `infores:sri-name-resolver`, so the naming spaces have already started to
  leak into each other.
- **Processing steps get their own service names.** `merge_message`,
  `score_paths`, `filter_results_top_n` and four others are child spans of
  `shepherd-server` and appear in the service list beside real components.
- **The same component is named differently per environment.**
  `answer-appraiser` is `ANSWER-APPRAISER` in prod; `strider` is
  `STRIDER-DEV` in test.

`identifiers.otel_services` absorbs all of this today. Whether the names could
converge upstream is in
[`FUTURE.md`](../FUTURE.md#upstream-gaps-worth-reporting).

### Traces carry the call graph

This is what the other sources cannot give us. Span parent/child
relationships across services, from 15 traces in ci:

```text
ARS              -> shepherd-server, NodeNorm
shepherd-server  -> aragorn, arax, bte, and the seven operations
arax             -> ARAX
retriever        -> gandalf
ARAX             -> NodeNorm, retriever
```

Every one of those edges is an observation, not a declaration, which makes it
the natural check on the `connections:` edges we record by hand — not built
yet, and planned in
[`FUTURE.md`](../FUTURE.md#check-the-recorded-data-flow-against-what-is-observed).
It is also how the ambiguous service names above were attributed at all: `gandalf`
is `dogpark-tier-0` because `retriever` calls it, and `arax` is the Shepherd
worker because it calls `ARAX`.

Two cautions before treating the graph as truth: async work shows up with
surprising parentage (`retriever` appears as a parent of `shepherd-server`),
and a trace only shows the edges that were exercised, so absence proves
nothing.

### A deployment you find in the wild identifies itself

Before writing a new component file for a URL someone hands you, fetch its
OpenAPI document and read `info.x-translator.infores` and `servers[]`. The
infores names the component, and `x-maturity` / `x-location` name the
environment and the site — so `https://gandalf.renci.org` resolves to
`infores:dogpark-tier0`, maturity `development`, location `RENCI`, which is
the *dev deployment of a component we already had*, not a 27th component. The
name on the tin (`GANDALF`) matched a component whose file is called
`dogpark-tier-0`, so the title alone would have sent you the wrong way.

The source repository is findable the same way when nothing records it: the
document a deployment serves is generated from a file in its repository —
`gandalf/openapi-config.yaml` in `ranking-agent/gandalf` — so an identical
contact block and description is a match rather than a guess. Worth the two
minutes, because a `source` repository is what fills the Repository column and
the `Last updated` date.

## The ITRB hostname convention

Deployments follow a fixed pattern, so knowing one environment's host says
where to look for the others:

| Environment | Hostname |
|---|---|
| ci | `<stem>.ci.transltr.io` |
| test | `<stem>.test.transltr.io` |
| prod | `<stem>.transltr.io` |

This matters because SmartAPI registration is manual and routinely
incomplete. `answer-appraiser` registers only production, and is deployed to
ci and test as well — where it runs two minor versions and a TRAPI version
ahead of the prod its registration describes.

`sync-components` derives the missing hosts and probes them. **Deriving is not
guessing, and the confirmation step is the difference**: a candidate is
believed only if the document it returns reports the same `infores` the
component records. Where a component records no infores there is nothing to
check against and the candidate is dropped. A host that answers 200 with
something else has its body deleted rather than cached — several Translator
hosts answer 200 with an HTML error page, and a later run would read one as
real.

`dev` is not derivable. Development deployments live at RENCI, at BioThings
and elsewhere, with no convention to follow.

### What the convention does not buy

Guessing a hostname from a component's **id** or its **ITRB app name**, rather
than deriving it from a host already known, finds nothing. Tried across the
ten components with no known deployment at all — `dingo-ingest`, the three
`dogpark-*`, `test-harness`, `translator-sdk`,
`translator-component-toolkit`, `smartapi`, `docmetadata-api`,
`ars-test-server` — it produced 42 candidates and 42 DNS failures. Those
components have no transltr.io deployment to find, and this is worth not
retrying: it is the obvious next idea.

One of those ten was wrong, and the way it was wrong is the lesson.
`docmetadata-api` has no host under its id — but `docmetadata.ci.transltr.io`
and `docmetadata.transltr.io` both answer, because the stem is the component
minus the `-api`. Nothing derives that, and nothing should: a rule that
strips suffixes until something resolves would attach hosts to components on
the strength of a truncation. Both are recorded in
`catalog/components/docmetadata-api.yaml` by hand; no infores is registered to
confirm them, and a maintainer has confirmed them instead.

## Helm charts

The public charts are in
[`helxplatform/translator-devops`](https://github.com/helxplatform/translator-devops/tree/develop/helm)
— 50 directories under `helm/` on `develop` as of 2026-09-02, one of which
(`redirects`) is raw Ingress manifests with no `Chart.yaml` at all.

```bash
gh api "repos/helxplatform/translator-devops/contents/helm?ref=develop" \
  --jq '.[] | select(.type=="dir") | .name'
```

**Coverage is the first problem.** Six of those charts are recorded by the 26
components here — `answer-appraiser`, `gandalf`, `jaeger`, `name-lookup`,
`shepherd`, `test-harness` — and they cover eight components, because all
three `shepherd-*` components share one chart. The rest are deployed from
charts that are private, elsewhere, or not Helm at all. Two components are
confirmed to have no chart at all rather than an unfound one:
`translator-component-toolkit` and `translator-sdk` carry
`helm_chart: null`.

**`Chart.yaml` is empty boilerplate.** Across the charts checked, `home`,
`sources`, `maintainers` and `keywords` are universally absent, and
`description` is usually the literal `helm create` default:

```yaml
apiVersion: v2
name: name-lookup
description: A Helm chart for Kubernetes   # the default string, unedited
type: application
version: 0.5.2
appVersion: 1.5.2_2025sep1                 # image tag + Babel release date
```

**`values.yaml` is where the real information is**, and some of it exists
nowhere else:

```yaml
webServer:
  image: {repository: ghcr.io/ncatstranslator/nameresolution, tag: v1.5.2}
dataUrl: "https://stars.renci.org/var/babel_outputs/2025sep1/nameres/snapshot.backup.tar.gz"
data: {babelVersion: 2025sep1, babelVersionURL: "https://github.com/…"}
solr:
  storage: 400Gi
  heap_mem: "-Xms30G -Xmx30G"
  resources: {requests: {memory: "32Gi", cpu: 4000m},
              limits:   {memory: "32Gi", cpu: 6000m}}
app:
  serverName: "infores:sri-name-resolver"   # the chart ↔ infores link
```

Resource requests, storage sizes and the data-download URL are genuinely
unique to the chart. `app.serverName` is the only place a chart states its
infores.

Two caveats:

- The values schema is **per-chart, not standardised**. `automat/values.yaml`
  puts `image:` at the top level and uses a different registry entirely.
- **Every environment-specific values file is git-crypt encrypted**
  (`ncats-{dev,test,prod}-values.yaml`, `*-values-populated.yaml` — they begin
  with the bytes `\0GITCRYPT`), and `ingress.host` is null in the plaintext
  `values.yaml`. So **hostnames cannot come from the charts**, and under the
  public-information-only rule nothing in those files may be read.

There is also a per-chart `ncats-images-meta.yaml`, which is plain, small and
machine-readable:

```yaml
nameLookup:      {image: ghcr.io/ncatstranslator/nameresolution, version: v1.5.2}
solr:            {image: solr, version: "9.1"}
renciPythonImage:{image: ghcr.io/translatorsri/renci-python-image, version: latest}
```

### Matching a chart to a component

`charts.chart_matches` tries five rules and stops at the first that
matches, ordered by how much each claims:

| Rule | Confidence | Reads |
|---|---|---|
| `identifiers.helm_chart` names the chart | `recorded` | the component file |
| the chart name is a component id | `strong` | the component file |
| the chart name is one of `otel_services` | `strong` | the component file |
| the chart's values name the component's infores | `strong` | `values.yaml` |
| an image repository names the source repository | `plausible` | `values.yaml`, `ncats-images-meta.yaml` |

The last two only ever fire for charts a component already claims, because
`values.yaml` and `ncats-images-meta.yaml` are fetched for those alone —
`Chart.yaml` is fetched for all fifty. That is the cache staying proportional
to what the page can show, and it means the two evidence-based rules currently
confirm recorded matches rather than finding new ones.

Run over today's cache: **7 charts of 50 attributed, 43 not** — tracked in
[#41](https://github.com/NCATSTranslator/translator-diagram/issues/41). Six are
recorded; the seventh is `aragorn`, matched to `shepherd-aragorn` because
that component records the OpenTelemetry service `aragorn`. **That one is a
name collision, not a finding**: the chart deploys the standalone ARAGORN
stack, not the Shepherd worker, and nothing in it names the component. It is
the rule that finds `gandalf` for `dogpark-tier-0`, where the chart also
carries `provenanceTag: infores:dogpark-tier0`; without a second piece of
evidence a name match is worth reporting and not worth recording.

The 43 remaining are named in the sync summary and land in the payload as
`unclaimed_charts`; eight of them deploy services we can identify, and whether
those are components is
[#52](https://github.com/NCATSTranslator/translator-diagram/issues/52). They are never written into a component file: those and
`unknown.yaml` are hand-edited and test-enforced, and the matcher's job is to
say what needs deciding, not to decide it.

**Conclusion:** charts are not usable for *identity* today, but they are the
only source for resources and data downloads, and they are the one artifact
every deployed component must have. That makes them the natural place to
*require* a metadata block, if we ever want to require one — see
[`FUTURE.md`](../FUTURE.md#require-a-metadata-block-in-the-helm-chart).

## translator-deployments

[`NCATSTranslator/translator-deployments`](https://github.com/NCATSTranslator/translator-deployments)
is where Translator is moving its deployment configuration. Read on
**2026-12-10**, at commit `3249f00`, when it held two apps. ITRB has not
agreed to deploy from it, so everything in it is a proposal.

```bash
gh api "repos/NCATSTranslator/translator-deployments/contents/apps?ref=main" \
  --jq '.[] | select(.type=="dir") | .name'
```

**It is not a chart repository.** It holds a *deployment record* per app,
and the chart stays in the component's own repository, published as an OCI
artifact:

```text
apps/<app>/app.yaml            where the chart and images are published
apps/<app>/values-ci.yaml      chartVersion, image tags, ci's configuration
apps/<app>/values-test.yaml    the same for test (ITRB's to change)
apps/<app>/values-prod.yaml    the same for prod (ITRB's to change)
charts/<chart>/                a chart with no repository of its own
```

```yaml
# apps/gandalf/app.yaml
chart: oci://ghcr.io/ranking-agent/charts/gandalf
namespace: sri
images:
  - repo: ranking-agent/gandalf            # GitHub releases produce the image
    image: ghcr.io/ranking-agent/gandalf   # where it is published
    tagPath: .image.gandalf.tag            # the values key holding its tag
```

**What it gives that nothing else does.** Each values file pins the chart
with a top-level `chartVersion` and sets every image tag explicitly, so the
repository says, per maturity level, which version is meant to run. In
translator-devops the per-environment values files are git-crypt encrypted
and a chart's `appVersion` is one default for every environment. On
2026-12-10 gandalf pinned chart 0.3.0 at ci and 0.2.0 at test and prod.

**There is no list of apps, on purpose.** The repository's helmfile reads
the `apps/` directory, and its own notes forbid a shared file listing them.
The directory listing above is the only index, and it costs one GitHub API
call; every file under it is on the raw host.

**The levels are ci, test and prod**, by file name on one branch. There is
no dev: an application's dev deployment stays in its own repository.

**A values file is a level's whole environment configuration**: security
group names, load balancer tags, node placement, storage classes, resource
sizes, the names of Kubernetes Secrets. None of that belongs on this
dashboard, so `deployment_records.level_pins` reads `chartVersion` and the
value at each `tagPath` and nothing else. `tagPath` is written for yq; the
reader follows a dot and plain keys, and reports any other shape rather
than guess.

**Matching an app to a component** is easier than matching a chart, because
`images[].repo` is declared as the repository whose releases produce the
image: `gandalf` names `ranking-agent/gandalf`, which is `dogpark-tier-0`'s
source. An app made only of third-party images lists none (`jaeger`), and
is found by its name instead: the repository's developer guide tells a team
to name its directory for the release ITRB already runs, which is usually
the translator-devops chart's name. `Chart.yaml`'s `home` and `sources`
would help, but the chart is not in the repository to read.

| Rule | Confidence | Finds |
|---|---|---|
| `identifiers.deployment_app` names the app | `recorded` | both, once recorded |
| an `images[].repo` is the component's source repository | `strong` | gandalf → dogpark-tier-0 |
| the app is named for a chart the component records | `suggested` | jaeger → jaeger |
| the app is named for the component's id | `suggested` | — |

Only the first puts anything on the page. The rest are printed by
`sync-components` beside each app no component records.

**Its issues are a second source, unread.** A `deployment-questionnaire`
issue per component records where that component stands in the move. The
bodies hold account ids and internal endpoints, so only a title and a state
could ever be shown.

**Conclusion:** the best source there has been for what is *meant* to run
at each level, and not yet a source for what does. Read now so that the
page can show which components have moved, and so the comparison with what
is running is ready when ITRB asks for it; see
[`FUTURE.md`](../FUTURE.md#finish-the-move-to-translator-deployments).

## infores catalog

```bash
curl -sL https://raw.githubusercontent.com/biolink/information-resource-registry/main/infores_catalog.yaml
```

498 entries under one `information_resources:` key (496 when this was first
surveyed). LinkML-schema'd, with a
rule making `knowledge_level` and `agent_type` required once `status:
released`.

```yaml
  - status: released
    name: Name Resolver
    id: infores:sri-name-resolver
    xref:
      - https://github.com/NCATSTranslator/Translator-All/wiki/Name-Resolution-Service
    knowledge_level: knowledge_assertion
    agent_type: not_provided
```

The complete field set, with usage counts across the 496 entries: `name` 496,
`id` 496, `knowledge_level` 496, `agent_type` 496, `status` 496, `xref` 469,
`description` 267, `consumed_by` 247, `synonym` 178, `consumes` 68.

**There is no field for a repository, an endpoint, an image, a team or a
deployment.** What it does uniquely offer is `consumes`/`consumed_by`, which
makes the catalog a dataflow graph in its own right, though it describes
knowledge flow between resources rather than API calls between services. The
map draws it beside ours; comparing the two is in
[`FUTURE.md`](../FUTURE.md#check-the-recorded-data-flow-against-what-is-observed).

Measured on the current cache: 9 of the 26 components record an infores, all
9 are in the catalog, and between them they yield **9 edges with both ends on
a component here** (`catalog_edges` in the payload). Every other reference
points at a knowledge source with no component file — `infores:arax` alone
consumes 44 of them — which is why both ends have to resolve to a row before
an edge is drawn.

Two reasons it cannot be our primary key: it mixes upstream data sources
(`infores:aact`) with Translator software (`infores:arax`) with no field
separating them, and several components here have no infores at all.

Its `xref` field is also the best index of the Translator-All wiki: 469 of the
496 entries point into it.

## Technical Documentation and the wiki

[TranslatorTechnicalDocumentation](https://github.com/NCATSTranslator/TranslatorTechnicalDocumentation)
is MkDocs + Material, rendered at
<https://ncatstranslator.github.io/TranslatorTechnicalDocumentation/>. Content
is a hand-maintained `nav:` tree with no per-page front matter and no
generation from any registry.

Two per-component conventions exist, both partial: `docs/architecture/ara/*.md`
and `docs/architecture/kp/*.md` (e.g.
`/architecture/ara/arax/`), and `docs/teams/*.md`. Several pages exist on disk
but are absent from `nav:`, and the whole `teams/` tree is unlinked. Linking
components to these pages is
[#5](https://github.com/NCATSTranslator/translator-diagram/issues/5).

The [Translator-All wiki](https://github.com/NCATSTranslator/Translator-All/wiki)
carries hundreds of one-page-per-resource entries and is where most infores
`xref`s point. Pages are free-text Markdown with a loose section convention —
the Name Resolution Service page keeps its actual metadata as prose bullets
under a **Links** heading. Nothing is machine-parseable, and page slugs are
yet another naming space (`Name-Resolution-Service`).
