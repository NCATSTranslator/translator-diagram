# src/translator_diagram/web/

The browser half of the dashboard: the CSS and JS that `CSS_FILES` and
`JS_FILES` in `dashboard.py` concatenate and inline into the generated page.
How to work in this repository is in
[../../../CONTRIBUTING.md](../../../CONTRIBUTING.md), and the Python side —
the payload this code reads, and which module builds which part of it — is in
[../AGENTS.md](../AGENTS.md).

## Looking at the page

`CONTRIBUTING.md` says to render the page and look before calling it fine, in
every view and both themes. This is how.

**The short way is `tools/shoot.py`.** It serves a build over HTTP on a
free port, drives headless Chromium through Playwright with the theme and
reduced motion set on the browser context, and writes one PNG per surface,
named so that two runs compare by name:

```bash
uv run --group shots playwright install chromium          # once
uv run build-dashboard --output-dir data/dashboard-mine   # not under a --watch
uv run --group shots python tools/shoot.py --build-dir data/dashboard-mine
uv run --group shots python tools/shoot.py --build-dir data/dashboard-mine --measure
uv run --group shots python tools/shoot.py --build-dir data/dashboard-mine \
  --path '?' --hover '[data-tip="src"]' --theme dark --width 1200
uv run --group shots python tools/shoot.py --build-dir data/dashboard-mine \
  --path '?view=map' --hover '.mp-node'
```

The defaults are the Overview, the Map and the Component view
(`?view=component&sel=arax`), both themes, at 1700, 1200 and 760px. `--full`
grows the window until nothing scrolls, so every row is in the shot. `--hover`
and `--click` act on the first visible match and fail (exit 2) if there is
none, or if the hover opens no tooltip; the tooltip targets are `[data-tip]` in
the table and the Component view and `.mp-node`, `.mp-edge` and `.mp-lane` on
the Map. A `--path` the page ignored, such as a component this build does not
have, fails the same way, because the page itself would just show the Overview.
`--measure` sweeps 1000–1700px, reports the table's `scrollWidth` against its
`clientWidth` with a classic scrollbar taking its room, and exits 1 on an
overflow it does not know about, as it does today (see below; no screenshot
shows this); it exits 2 if there is no table to measure. The docstring has the
rest. Build to a directory of your own while a `build-dashboard --watch` is
running: the watcher rewrites `data/dashboard/` with the published policy on
every code change, and a shot of it is a shot of that build.

To compare two builds, shoot each with its own `--out` and
`diff -rq data/shots/before data/shots/after`; the same `--out` overwrites the
first run. The page's clock is frozen at the build's sync, so a shot's ages and
its "synced just now" do not move with the wall clock, and the same build shot
hours apart is the same PNG.

**The long way**, for a machine without Playwright, is below: either
browser works. Chromium's headless shell runs from the command line with
no Python package; Firefox runs through Playwright's API, which also
handles the theme and the reduced motion itself (see *Firefox* below).
Playwright's bundled headless shell needs no install. From the repo root:

```bash
uv run build-dashboard
CHROME=~/Library/Caches/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell
cd data/dashboard && python3 -m http.server 8765 &   # see file:// note below
$CHROME --headless --disable-gpu --hide-scrollbars \
  --force-prefers-reduced-motion --virtual-time-budget=8000 \
  --screenshot="$PWD/data/shots/overview.png" --window-size=1700,1400 \
  --user-data-dir="$PWD/data/cp1" "http://localhost:8765/index.html"
```

Each run needs its **own `--user-data-dir`**, or concurrent shots collide.
`?view=map` selects the Map view.

**`--force-prefers-reduced-motion` is not optional.** The map's nodes
stagger in and a view switch crossfades, and a screenshot without it catches
either mid-animation, which is indistinguishable from a rendering bug. (The
stat tiles that used to count up on load, and once invented a tile-counting
bug in exactly this way, are gone.)

**Forcing the theme needs a `matchMedia` stub, not a flag.** Chromium's
`--force-dark-mode` does not move the page's `prefers-color-scheme`, and the
shots come back byte-identical. The page resolves its theme through
`matchMedia("(prefers-color-scheme: dark)")` (`app.js`), so copy `index.html`
beside itself — relative paths must still resolve — and inject a script before
the bootstrap that returns a fixed `matches` for that query. This is the same
stubbing trick as the JS note below. Insert it straight after
`<meta charset="utf-8">`: the page writes no `<head>` tag (HTML implies it), so
a script that looks for `<head>` to insert after finds nothing.

**The stub must answer the reduced-motion query too.** `core.js` asks
`matchMedia("(prefers-reduced-motion: reduce)")` through `TD.motion.enabled`,
and a stub that returns `matches: false` for every query but the colour
scheme switches every animation back on (four shots taken with the flag above
once showed the then-tiles mid-count). This one answers the colour scheme
itself and hands every other query to the real `matchMedia`, so the flag
keeps working. Run it in the build directory; it writes `light.html` and
`dark.html` beside `index.html`:

```bash
for theme in light dark; do python3 - "$theme" <<'PY'
import sys
theme = sys.argv[1]
dark = "true" if theme == "dark" else "false"
stub = (
    '<meta charset="utf-8"><script>'
    "const realMatchMedia = window.matchMedia.bind(window);"
    "window.matchMedia = (q) => q.includes('prefers-color-scheme')"
    "  ? { matches: q.includes('dark') && " + dark + ", media: q,"
    "      addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }"
    "  : realMatchMedia(q);"
    "</script>"
)
page = open("index.html", encoding="utf-8").read()
assert page.count('<meta charset="utf-8">') == 1
open(f"{theme}.html", "w", encoding="utf-8").write(page.replace('<meta charset="utf-8">', stub, 1))
PY
done
```

Checked on 8b5d40d: both themes render.

**Firefox** needs two environment variables on macOS 27, and nothing else.
Without them every launch dies with `Could not find profile folder`, whatever
`-profile` names: macOS 27 denies a shell-launched process access to
`~/Library/Application Support/Firefox`, and Firefox reads that directory even
when given a profile elsewhere. Pointing `MOZ_APP_DATA` and
`MOZ_LOCAL_APP_DATA` at a directory under `data/` gives it app data of its
own. The diagnosis and the upstream fix (Firefox 158, after which the
variables can go) are in prcoder's
[firefox-runner README](https://github.com/gaurav/prcoder/blob/main/tools/firefox-runner/README.md).

Playwright's `color_scheme` and `reduced_motion` drive the page's own
`matchMedia` queries, so this needs neither the stub above nor a copy of
`index.html`. Serve the build as above, then:

```bash
cat > data/ff_shot.py <<'PY'
import os, sys
from pathlib import Path
from playwright.sync_api import sync_playwright
url, out, theme = sys.argv[1:4]
appdata = Path("data/firefox-appdata").resolve()
appdata.mkdir(parents=True, exist_ok=True)
env = {**os.environ, "MOZ_APP_DATA": str(appdata), "MOZ_LOCAL_APP_DATA": str(appdata)}
with sync_playwright() as p:
    browser = p.firefox.launch(env=env)
    page = browser.new_page(viewport={"width": 1700, "height": 1400},
                            reduced_motion="reduce", color_scheme=theme)
    page.goto(url)
    page.wait_for_timeout(1500)
    page.screenshot(path=out)
    browser.close()
PY
uv run --with playwright==1.64.0 python data/ff_shot.py \
  "http://localhost:8765/index.html?view=map" data/shots/map-dark.png dark
```

The Playwright version has to match a Firefox build in
`~/Library/Caches/ms-playwright/`: 1.64.0 wants `firefox-1555`, and
`uv run --with playwright==1.64.0 playwright install firefox` fetches it.
Checked on c6b97a8 with Firefox 157: Overview light and dark and Map dark
render.

Shoot it narrow (`--window-size=760,1100`) and at the widths *between* the
breakpoints. Measured with `tools/shoot.py --measure` in Chromium with a
classic 15px scrollbar, on a sync from 2026-12-06 (the bands move with the
data: an older cache measured up to 50px on this table). With every row
collapsed, `div.tablewrap` overflows at 1000 and 1160px, at most 6px over
(issue #108). At 900px and below the environment columns run past the window,
and the wrap scrolls at every width, so nothing is unreachable. With every row
open (`--open-every 1`) nothing overflows. With every third row open
(`--open-every 3`) it overflows at 1000–1010, 1160–1190 and 1410–1480px, at
most 77px over.
Three rules in `table.css` keep the
all-open case clean, each written where it applies: the Owner
column's labels wrap between 800 and 1150px, a host label longer than its
column may break inside itself there, and a long connection name wraps inside
its button. Each was a measured overflow first. The earlier table overflowed
between about 1490 and 1535px (issue #31) because a wide-window rule widened
the environment columns and the names and repository slugs could not wrap;
both are gone. The overflow is not visible in a screenshot: measure
`scrollWidth` against `clientWidth` instead of judging by eye, which is what
`tools/shoot.py --measure` does, always with the classic scrollbar, the worse
of the two. Its `KNOWN_OVERFLOW` and `KNOWN_OVERFLOW_MAX` still hold the earlier
table's 1500–1544px band, which this one does not have, so it exits 1 on the
bands above until #108 settles them. At 760px the Map's EDGES legend still
sits over the Translator UI / Node Annotator row.

Serve the build over HTTP rather than opening `file://`: Map export and other
features are blocked on a `file://` origin, and the copies the theme stub
needs are simpler to reach over a server anyway.

**A change that should not move a pixel can be proved, not judged.** The
headless shell's screenshots are deterministic here: the same build, the same
flags and the same `--window-size` give byte-identical PNGs run after run, so
a refactor of the JS or CSS is checked the way `CONTRIBUTING.md` checks a
Python one — shoot before and after from one `data/sync/` snapshot and `cmp`
the files. Shoot every surface the change can reach: every view, both
themes, a narrow width, the Component view on a component with data in every
section (`?view=component&sel=arax`, scrolled down as well: the page is
taller than any window), and an expanded row (`?expand=<id>`).
The ten commits of #86 that only moved code (fd0c9c3–f6e7321) were each
checked this way; a differing PNG means something moved, and `--dump-dom` on
the two builds, diffed, says what. In this recipe one pixel block is allowed to
differ: the sync note in the top bar says "N minutes ago" against the reader's
clock, so two shots minutes apart differ there and nowhere else. PIL's
`ImageChops.difference(a, b).getbbox()` names the box; a box confined to
the top bar's right end is the clock. `tools/shoot.py` freezes the clock, so
its shots do not differ at all.

**To shoot a tooltip by hand, hover it synthetically.** (`tools/shoot.py
--hover` needs none of this.) The headless shell's window is
never focused, so `element.focus()` fires no `focusin` and the tooltip stays
hidden; `dispatchEvent(new MouseEvent("mouseover", { bubbles: true }))` on
the element does open it. Pick the *visible* element: an expanded row writes
its label and (?) into every non-environment cell and shows one, so
`querySelector` finds a hidden copy with a zero-size box and the tooltip
lands at the top-left corner. Filter by `offsetParent`. And do not scroll
first: the page hides the tooltip on any scroll, so size the window to hold
the row instead. Run such loops under `bash`: in `zsh`, a loop variable
named `path` overwrites `PATH`.

Whether the result *reads* well is still the operator's call: report what you
saw and let them look.

## Testing JS with judgement in it

There is no JS harness here, and that has not stopped anything being tested.
The rule is that judgement is a pure function and the DOM is a thin layer over
it: the filter, the band grouping, the detail-field pruning and the cell
rendering in `table.js`, the edge kind, node version, reachability and tooltip
buckets in `map.js`, the catalog edge direction, the picker's groups, the
Recorded section and the whole page as a string in `component.js`, and the
cell model, the sync panel's figures, the theme cycle and
the clock formatting in `core.js` are all exported and driven under `node
--test` from `tests/web/`, which `tests/test_web_assets.py` runs. Anything
that needs a clock or the system preference takes it as an argument
(`relativeAge(iso, now)`, `TD.theme.next(choice, systemDark)`), so "a future
timestamp says today" is a test rather than a stub. What is still untested is
the DOM itself — the Component view's picker and click handling, the row
expansion animation — which issue #22 tracks. `TD.row` is where a fact about
a row is said once for every view.

## Things that look wrong but aren't

**This is not a module system, on purpose.** The files are concatenated in
`JS_FILES` order into one `<script>`. Each wraps its body in its own
`(() => { … })()`, so a `const` in one file cannot collide with one in
another; the only shared name is `TD`, which each file publishes its half of
the page on (`TD.fmt`, `TD.table`, `TD.map`, …) and reads the others' from.

The CSS has no such scope: `CSS_FILES` are concatenated into one stylesheet,
so a class name in `table.css` shares one namespace with `controls.css` and
the rest. Search `web/*.css` for a class before using it. A `.seg` in the
SmartAPI cell once picked up the segmented control's flex layout and
swallowed the space in "changed 5 months ago".

ES modules were considered and not adopted. The page has to open from
`file://`, where `import` across files is blocked, so modules would mean a
bundler and a Node toolchain inside a build that otherwise needs only Python,
in `build-dashboard` and in the Pages workflow alike. That belongs to the
whole-repository decision in issue #45, not to this directory. What modules
would have bought — load order made explicit, and a misspelled import caught
before a browser runs it — `tests/web/namespace.test.js` checks instead: it
runs the files in `JS_FILES` order and fails if a file reads a `TD` name
while loading before an earlier file defines it, or if any `TD.x` or `TD.x.y`
in the source names nothing. So moving a file in `JS_FILES` is safe exactly
when that suite passes.

**The page opens on every component**, having once opened on
`Environments disagree` — which showed 7 rows of 24 and hid the platform to
make a point about drift, so someone looking up one component found it missing
from a page that never said it was filtered. Drift is still the first thing the
page says, in the sync panel's shares. The views (`all`, `differ`, `known`,
`none`, `unreachable`, `unregistered`, `no-smartapi`, `no-helm`) live in
`SHOW_VIEWS` in `table.js`, listed in that order so the default reads first, with
`DEFAULT_VIEW` naming it. `differ` means any of the three tinted axes, not
versions alone. It replaced a "Drift only" toggle rather than joining it: two
controls that select the same rows cannot be told apart by a reader. The last
four are the complements of the sync panel's shares, which link to them.

**The Helm chart column is `drop-lg`, the only column that is.** It hides
at 1630px and below, and it is the first column to go. It was tried at three
other breakpoints first:

- `drop-sm`, like SmartAPI. The two together overflowed the collapsed
  table at 1160–1280px (`tools/shoot.py --measure`).
- `drop-md`, with Repository. That passed `--measure`, which measures with
  every row collapsed. But an open row widens Repository (release chips)
  and SmartAPI, and the table overflowed at 1401–1510px, by up to 115px
  with every third row open.
- 1520px. That cleared the table without the data axes' cells, but their
  three-line open rows made it 1559px wide, and it overflowed at
  1521–1620px, by up to 101px, with every third row open.

Measure a new column with rows open as well as collapsed:
`tools/shoot.py --measure --open-every 1`, and `--open-every 3`. `no-helm`
still filters at any width. Its `not known` is the muted `why` style, with no
dot or warning colour: it is something the page has not been told, not a
fault.

**The table is a tinted board, and it was chosen over two others.** Three
directions were mocked up over the real payload and compared side by side: a
ruled ledger on the page's own tokens, this status matrix, and a GitHub-styled
table. The matrix won because the four environment columns are what a reader
comes to compare, and a tint per state lets them be read without reading
every cell; the GitHub mockup's rounded pills and underlined links were kept
because they parse faster than hairline rectangles. The mockups were deleted
once the choice was made (the commit that deleted them says why), and their
shared cell model moved into `core.js` as `TD.cell`. Two rules in the tint:
a lone deployment is not tinted "same", because it agrees with nobody; and an
absence the page is sure of (no such host, no server listed, not a hosted
service) is left white, while the page's own gap is grey: no address on file,
an address it could not confirm, or a host it never checked. The light green
"up, no version" needs a host that answered; a null `reachable` is grey.

**The expanded row's label sits beside the environments, not in the first
column.** It is written into every non-environment cell and CSS shows the
rightmost one still on screen (`td.dk-smartapi .dkl` and the ladder under it
in `table.css`). The first-column
label was tried in #90 and read as detached from the numbers it named; the
ladder is more rules, and the right answer.

**An expanded row's connections are decided in JS, at render time.** They
fill the Component column of the detail rows, which is empty above 800px
because the labels sit in the rightmost non-environment column (the ladder).
They are one cell with a `rowspan`, and a rowspan cannot be undone in CSS:
hiding that cell at 800px, where the Component column becomes the label
column, would move every later row's cells one column left. So
`detailRowsHtml` takes `narrow` as an argument, `isNarrow` reads `NARROW` in
`table.js`, a `change` listener on it redraws the open rows, and the 800px
there and in the ladder must change together. The rows the cell spans start
at Owner, so `tr.detail.spanned` stops that cell being sticky or drawing the
group spine. The grouping is `TD.row.connections`, which the Component view
reads too.

**A component's name in the table is not a link.** A click on it opens the
row, like a click anywhere else on the row, because the open row is where the
connections are and it is the better first click. The page is behind the
arrow at the cell's right edge, which sits in the same place on every row so
the arrows read as a column without costing one, and behind a labelled button
at the top of the open row. A new column for it would have had to take width
from the environment columns.

**A component has a view of its own, not a drawer beside the table.** The
440px side drawer this replaced could not fit its six tabs on one row, could
not show two environments side by side, and needed its own column ladder in
the table CSS so the table would not run under it. The Component view shows
every section at once, at full width, and the table no longer shares the
window. It is a view of the one page, `?view=component&sel=<id>`, and not a
separate HTML file per component: #51 weighed that and turned it down,
because each file would inline the payload again and `privacy.verify` would
have to cover every copy.

**The view reuses `sel` rather than a key of its own.** #51 used
`component=<id>` because `sel` then meant "the drawer is open"; with the
drawer gone, one key for "the component being looked at" lets the table's
highlighted row, the map's ring and the Component view's subject follow each
other, and Show on map is just a change of `view`. `TD.navigate`, unlike
`TD.commit`, pushes a history entry, and records the picked component on the
entry it leaves, so Back lands on the row highlighted rather than on the
table as it was before the click.

**The picker is a native `<select>`.** Twenty-seven components in stage
groups, found by typing: the browser's own control does type-to-find, the
keyboard and a phone's picker, and `TD.ui.listbox` would have had to be
taught all three. So `TD.component.render` redraws around it rather than
replacing it, because a replaced `<select>` loses focus after one arrow key
and forgets a half-typed name. For the same reason, picker changes less than a
second apart share one history entry, so a keyboard walk through the list is
one Back rather than one per component.

**A published page can say "withheld".** `privacy.apply` lists what it emptied
out of a component's own file in the row's `recorded_withheld`. The Recorded
section and the Connections section read it, because the format's `[]` means
"checked, there are none", and six components' `calls: [jaeger]` is pruned to
exactly that.

**The SmartAPI column says what to do, not whether a record exists.** It
used to print "registered" for every record and draw the registry's
`uptime_status` as green for `pass` and red for anything else, so the three
shepherds, whose paths the registry skipped (`unknown`), looked as broken as
RTX/ARAX's failing probe, and Retriever and PloverDB, whose recorded ids match
no Translator-tagged record, read "not registered". `TD.smartapi.status`
(`core.js`) now names one state per row, worst first, and the cell, the
column's sort and its tooltip all read it, so they cannot disagree. Only
`pass` is green. The cell's date is the record's own `meta.last_updated`, not
`last_updated`: that one is the newer of the release and the registration,
and showing it only when the registry won hid the registry date from every
component with a newer release, and the release date from the Repository
column of every component whose registration was newer.

**Environment columns sort by the age of the release running there**, not by
version string: comparing `2.10.2` against `1.0` across two different
components means nothing. Cells rank in tiers — running a release we can date,
running something no release names, not deployed — and the tiers hold in both
directions.

**Finding glyphs sit beside the thing they are about, not one per cell.**
A cell can carry a finding about its deployment (the version pill) and each
release it runs on (a data pill), and a reader scanning a column for a ✕
should land on the thing that is wrong. One glyph
per cell would send them to the tooltip to find out which. The anchor is
the payload's `about`, and `TD.findings.marks` draws one button per
severity present at that anchor, so three warnings about one version are
one ◆ whose tooltip lists three lines. The severities are three *shapes*
(✕ ▲ ◆) and not three colours alone, for the same reason the drift tint
comes with a ≠. A glyph is a `<button>` because it opens the component's
page at its Findings section; in the Component view's own matrix the same
click only scrolls.

**Findings about the host are the dot, not a glyph beside it.** A glyph
after the green light read as belonging to the version pill next to it.
So the online light itself carries them (`hostState` in core.js): red when
the host is down or something severe is wrong with what it serves, amber
when it answers but a finding says look closer, green when it answers and
nothing does, and no dot when nothing was probed — unless a host finding
exists anyway, which is the undeployed cell whose conventional address
answered as another service. With findings the dot is a button whose
tooltip lists every severity, worst first.

**A pill's border is its own status; the cell's tint is the cell's.** The
version pill used to take the down ink whenever its cell was down, so a
version copied from the registry turned red for a host that had nothing to
do with it, and the Biolink pill with it. Now `TD.findings.status` colours a
pill's border amber for a finding about *that* pill or drift on it and red
for a severe one, and nothing else reaches the border.

**The data pills are the version pill's size, and white.** The data a
deployment runs on used to be a micro-font caption, and read as a footnote
to the version. A release of Babel or of the Biolink Model moves through
the environments on its own schedule, and whether it has reached prod is
read off this line as much as off the version's, so the pill is the same
size and weight, with the axis's name inside at a lighter weight and the
accent on the text so the two kinds of version cannot be mistaken for each
other. It was filled in the accent at first, and went white because a fill
leaves the border nothing to say. Below 1300px it may break between name
and number — on one
line it pushed the table past the window at 1000 and 1200px, which is
issue #31's failure — and a broken pill is drawn as a box.

**The data releases summary is one line, and a table of bars on request.**
It sits under the filters and says, per axis, which releases are on the
platform and in which environments — the flow dev → ci → test → prod read in
one line rather than down a column. The line is a native `<details>` summary
clipped with an ellipsis so it never takes a second row. It does not follow
the filter: it describes the platform, and a line that shrank with the search
would stop saying where a release *is not*. It is hidden on the Map and
Component views by naming them in `html[data-view]`, as the filters are on
the Component view.

Opening it shows a row per release and an equal column per environment, at
the page's width, with the components drawn as bars (`TD.summary.lanes`). A
bar holds names rather than a count because the next question after "three
in test are on 4.1.6" is which three, and why: a count per cell, as narrow as
its digits, answered neither, and a strip of pills and environment names
before that was unreadable past two axes. A bar spans environments because a
release's reach is the thing being read, and components that share a reach
share a bar because they usually share a reason (the three Shepherd workers
are one repository). Three things follow from that and look odd alone:

- The environments are one `<td colspan>` holding a CSS grid, not a cell
  each: a bar that crosses a cell border cannot be drawn in table cells.
- A group in environments that are not adjacent has a bar in each and a
  dotted rule between, and its lane covers the gap, so nothing else is
  packed into it.
- A bar ends where *loaded* (from /status) turns to *declared* (the API
  document or the registry), and is dashed when declared. Most Biolink
  values are declarations, and a declared 4.1.6 beside a loaded 4.4.3 is
  two kinds of claim.

Each axis's band carries, under every environment, a thin bar cut into a
piece per release there (`TD.summary.split`): one piece is an environment
that agrees. The pieces are one ink and not a colour per release, because
seven hues beside the owners' coins would be a second colour code on a page
whose only saturated colour is the coin. Which release a piece is comes from
its order, its tooltip, and the Filter boxes, which ink the ticked releases'
pieces.
||||||| b5cf5ab

Open, the table takes at most half the window, scrolls inside itself, and
shrinks before the table below it does. `.page` clips whatever does not fit,
so a summary that kept its height in a 700px-tall window cut off the main
table's last rows, where no scrolling reached them. `tools/shoot.py
--measure` opens the summary at each width and fails on that, and on the
summary being wider than its box.

A name's tooltip is `tipHtml`'s `onrelease`, read from `TD.cell`, so it
says the same version and release date the table does.

**A Filter box in that table writes a search, and is not a second filter**,
which is the mistake the "Drift only" toggle was. A ticked release is the
term `babel:2025sep1` in the search box, so anyone can type it, and several
ticked are several terms, matching a row on any of them. It is not a text
search: `haystack` holds every version on the row, so `2025sep1` also found
`2025sep10` and any component whose own version matched, and listed more
than the bar holds. `releaseQuery` reads the `<axis>:` terms, each running
to the next `<word>:` so a release with a space in it is one term, and the
search and the bars both read `TD.summary.releaseOn`, which counts a
deployed cell only. The boxes are set from the search (`syncReleases` in
`app.js`) rather than keeping state of their own, so typing, Back and Reset
cannot leave one ticked over a table that is not filtered. Ticking also puts
Owner and Show back to their defaults, since the bars are over every
component. Whether the table is open is `releases=open` in the URL, so a
copied link shows the comparison and not just the filtered rows.

**The theme cycle starts by moving away from the system**, not at light: the
page defaults to following the operating system, so `auto → light → dark`
would spend the first click repainting a light machine light and read as a
dead button. `TD.theme.next` (core.js) therefore takes the system preference
to decide which way to go first, and the one click that does not change the
appearance is the trip back to auto, which says so in the button's title.
