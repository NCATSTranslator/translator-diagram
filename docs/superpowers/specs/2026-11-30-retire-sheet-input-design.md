# Retire the Google Sheet as an input

2026-11-30. Two stacked pull requests: the first records the removed components
and adds a check of the sheet against the component files, and the second
switches `generate-diagram` from the sheet to those files.

## Intent

`catalog/components/*.yaml` becomes the only source of truth for what the
platform contains. Right now two stacks read two sources. `generate-diagram`
draws from the Google Sheet through `loading.py`, and `sync-components` and
`build-dashboard` read the component files through `components.py`. Because
of that, the diagram and the dashboard can disagree
([FUTURE.md, *Retire the sheet as an input*](../../../FUTURE.md)).

The sheet does not go away at once. For a few weeks it stays as a
**verification tool**, so changes people still make there aren't lost. The
maintainer runs the check **by hand, whenever needed**, and it only goes
**one way**: anything in the sheet that the files would lose gets moved into
YAML by hand, and nothing is ever moved back. After those weeks the sheet is
retired and the check is deleted.

**The 70 sheet rows for removed components are not converted.** These are the
rows with the statuses `Removed after DINGO integration`,
`Removed after Refactor` and `Already removed`, and none has a file. The
maintainer has decided they are not worth keeping as components, since most if
not all of them are already gone. What *is* worth keeping is a record that they
were reviewed, so the repo stores that list. This replaces what
[#20](https://github.com/NCATSTranslator/translator-diagram/issues/20) asked for.

## Goals

- The repo records which sheet components were reviewed and found removed.
- A one-way check that reports anything in the sheet the files would lose.
- `generate-diagram` reads the component files and nothing else. Running it
  needs no `.env`, no `GOOGLE_SHEET_ID` and no network.
- No sheet-reading code is left in the `translator_diagram` package. Retiring
  the sheet later means deleting one script, its test and `env.default`.

## Non-goals

- **Converting the removed rows** (the old #20).
- **A spreadsheet generated from the files**. That is
  [#39](https://github.com/NCATSTranslator/translator-diagram/issues/39).
  #19's suggested `--export-csv` belongs there and is not part of this work.
- **Changing how the diagram looks.** The renderer, the validation, the legend
  and the JSON export all keep the `Component` dataclass they take today.
- **Changing which statuses `generate-diagram` draws by default.**

## Anti-goals

These count as failures even if everything else works:

- **The check writes YAML or the sheet.** It only reports. A person reads the
  report and edits the files.
- **The diagram silently drops a component the sheet drew.** PR 1 exists so
  that the check finds every such component before PR 2 switches the source.
- **Sheet contents get committed.** The sheet's publication status is still
  open
  ([#7](https://github.com/NCATSTranslator/translator-diagram/issues/7)), so
  downloaded CSVs stay in `data/`. The removed list takes only `id`, `name` and
  the sheet status for each row, and never the notes or URLs.
- **The sheet ID leaks.** It must stay out of the repo, out of the check's
  output and out of error messages, as `download_sheet_csv` already ensures.

## Constraints

- There is no `.env` reading by agents. Test the check against a local CSV,
  such as `data/sheet-now/components.csv`, not the live sheet.
- The catalog is data, and each file in it is validated
  ([CONTRIBUTING.md](../../../CONTRIBUTING.md#the-catalog-and-config-are-data-not-code)).
  So the removed list gets a schema and a test.
- The module import rules are enforced by `tests/test_package_layout.py`.
- Each change that adds a source, a fetch or a field runs the security
  checklist at the end of `docs/security.md`.
- PRs are drafts, and the second is stacked on the first.
- **PR 1 is based on `main`, not on `security-doc`.** *(Builder check; my
  call.)* `docs/security.md` is only on `security-doc` (#43) for now. PR 1
  doesn't edit it, so its checklist is run from #43's copy. PR 2 does need to
  edit its `GOOGLE_SHEET_ID` notes, so whichever of PR 2 and #43 lands second
  carries that edit.

## Approaches

These are the ways of splitting the work that were considered:

1. **Two stacked PRs** (chosen). The first adds the removed list and the check,
   and leaves `generate-diagram` alone. The second switches the diagram to the
   files.

   This lets the maintainer run the check against today's sheet and fill any
   gaps *before* anything switches over. The list of about 70 names also gets
   reviewed on its own, separately from the code.
2. **One PR with separate commits.** This needs one review session. But the
   check can't be run until the switch has already landed, which defeats the
   point of checking first.
3. **The check as an installed `check-sheet` command.** It would be easier to
   find, but it would put a temporary command in the package. Removing it later
   would touch `pyproject.toml`, the module map and the import-rule test.

   A script under `tools/`, next to `shoot.py` and `replay_sync.py`, is deleted
   in one step. This option was not taken.

## Current state, measured 2026-11-29

These figures come from a download of the sheet on 2026-11-29.

- **Rows:** 96. Of those, 26 have a component file: 13 `Continues into
  Refactor`, 11 `New in Refactor`, 1 `In development`, and `docmetadata-api`,
  which is `Removed after Refactor`.
- **Removed rows without a file:** 70. That is 39 `Removed after DINGO
  integration`, 27 `Removed after Refactor` and 4 `Already removed`.
- **Files without a sheet row:** `toss`, `nodenorm-redis` and `cam-pipeline`.
- **References:** no component file refers to a removed id, so the switch
  loses no ghost nodes.
- **Differences:** the one known connection difference is `shepherd-arax`.
  Its file adds a `calls` to `nodenorm-es`, which is newer than the sheet.
- **Text not found in a file:** for the 26 rows with files, a rough
  verbatim-containment pass found these sheet values missing from the matching
  file:
  - 4 `URL`
  - 1 `GitHub Repo`, whose cell holds two repositories separated by `|`
  - 5 `OpenAPI URL`
  - 2 `Notes`
  - 10 `7/20 Comments`, six of which are only reviewer initials

  Several of these will turn out to be normalisation, such as trailing slashes
  or endpoint URLs built from an environment URL plus a path. The rest are
  what the first run of the check should surface.
- **The `Tier` column** holds one value in 96 rows (`Tier 2`, on
  `pending-api`). The README's example `--layer-column Tier` is out of date;
  `Layer` is the column in use.

## PR 1: record the removed components, and check the sheet against the files

`generate-diagram` does not change in this PR. It closes #20, once the
maintainer has agreed to rewrite #20 to match this scope.

### `catalog/removed-components.yaml`

This file is a list of entries, one per removed sheet row that was reviewed
and is not kept as a component. Each entry has:

- `id`: the sheet id.
- `name`: the sheet name.
- `sheet_status`: one of the three removed statuses.

A comment at the top of the file says:

- what the list is;
- that the maintainer reviewed it on 2026-11-30;
- that an entry means "reviewed, not kept", not "confirmed shut down";
- how to add an entry.

It also carries the schema pointer that `unknown.yaml` uses.

The file is validated by `catalog/schema/removed-components.schema.json` and
by tests in `tests/test_component_files.py`:

- the file passes the schema;
- ids are unique;
- no id is also a component file;
- no component file's connections reference a listed id. A reference to a
  listed id would be a ghost node pointing at something we said is gone.

The file is seeded from the 70 rows. The seeding is a one-off and is not
committed (#20 explains why a converter shouldn't be). `docmetadata-api`
keeps its file and is not listed.

`catalog/README.md` and `catalog/AGENTS.md` get a short section describing
the file.

### `tools/check_sheet.py`

Run it as `uv run python tools/check_sheet.py [--csv PATH] [--since OLD.csv]`.

**Input.** By default it downloads the sheet using the package's
`download_sheet_csv`, into `data/sheet-check/components-<UTC timestamp>.csv`.
Downloads are never overwritten, so every run leaves a copy a later run can
compare against. `--csv` reads a local file instead. *(Builder check; my
call.)*

**What it checks.** For each sheet row with an id:

1. **A file `catalog/components/<id>.yaml` exists.** The check compares the
   row against the file using the mapping below, and reports each sheet value
   that the file lacks or contradicts.
2. **The id is on the removed list.** The check skips the row, unless its
   sheet status is no longer one of the removed statuses. In that case it
   reports the row as "revived".
3. **Neither.** The check reports the row as "would be lost".

The check doesn't report anything that runs the other way. Files without a
sheet row, and list entries the sheet has since deleted, are fine.

**`--since OLD.csv`, or `--since previous`.** `previous` means the newest
earlier download in `data/sheet-check/`. There is no baseline before the first
run: the first run is the full review. With this flag, the check only reports a
cell that differs from the same cell in `OLD.csv`, plus any row that is new. A
"would be lost" row is always reported. This is what makes repeat runs
useful: after the first full review, a later run shows only what someone has
changed in the sheet. Without it, free-text findings the maintainer chose not
to carry over would come back on every run.

**Output and exit status.** The output is plain text, grouped by component,
and quotes sheet values as they are. It goes to the terminal only, never to a
file in the repo. The exit status is 1 if anything was reported and 0 if the
run was clean.

**The column mapping.** Each sheet column is compared against the file:

| Sheet column | Compared with | Rule |
|---|---|---|
| `id` | the file's stem and `id` | — |
| `Name` | `name` | Equal |
| `Owner` | `owner` | Equal; a blank cell compares with no owner |
| `Part of` | `part_of` | Equal |
| `Layer` | `layer` | Equal |
| `Tier` | — | No field exists, so any value is reported for a person to place |
| `URL` | any URL in `environments`, `repositories`, `documentation`, `third_party.url` | Present, after normalising |
| `GitHub Repo` | `repositories[*].url` | Each `\|`-separated value is present, after normalising |
| `OpenAPI URL` | `endpoint_url_in(file, env, "openapi")` for each environment, plus any literal URL in the file | Present, after normalising; `NA` means none |
| `Helm chart` | `helm_charts` | Present; `NA` means none |
| `Hosted at` | `hosted_at` | Equal |
| `Component in ITRB` | `itrb.group` | Equal; `Not in ITRB` matches null |
| `ITRB App Name` | `itrb.app` | Equal |
| `Refactor status` | `refactor_status` | Equal |
| `Gets results from`, `Calls` | `connections.gets_results_from`, `connections.calls` | Each sheet id, with `~` meaning planned, is present. Extra ids in the file are fine |
| `Externals` | `connections.externals` | Each (direction, name) is present |
| `Hide`, `Ubiquitous` | `diagram.hide`, `diagram.ubiquitous` | Equal; absent means false |
| `Notes`, `7/20 Comments` | `summary`, `description`, `notes` | Reported unless the text, with whitespace normalised, appears in one of them |

The free-text rows are reported because a person decides whether each one
carries anything worth keeping. Initials and notes that have been reworded
will show up once. After that, `--since` is what keeps them from coming back.

**Tests.** These go in `tests/test_check_sheet.py`, the way
`tests/test_shoot.py` covers `tools/shoot.py`. They use small CSVs and
component directories built in `tmp_path`, and never touch the network.

**Docs.**

- README gets a short *Checking the sheet* section saying who runs the check,
  that it is one-way, and that it will be deleted along with the sheet.
- The `tools/` listing in README's project tree gets an entry.
- FUTURE.md's *Retire the sheet as an input* steps are updated: step 2 becomes
  the removed list.

**Security checklist.** This adds no new fetch, since it reuses the existing
download. It prints sheet contents to a terminal only. The removed list commits
`id`, `name` and a status: the same kind of fact the component files already publish
for active components, but for components that were never in a file. Whether
that is fine under #7 is the reviewer's call, and the PR description should ask.

## PR 2: draw the diagram from the component files

This PR is stacked on PR 1, and it closes
[#19](https://github.com/NCATSTranslator/translator-diagram/issues/19).

### Loading

`loading.py` becomes the adapter from `ComponentFile` to `Component`. It uses
`components.load_components(directory)` and maps each file like this:

| `Component` field | From the file |
|---|---|
| `id`, `name`, `refactor_status`, `part_of`, `layer` | Same names (`None` → `""`) |
| `owner` | `owner`, or `"None"` when absent (what the CSV loader did) |
| `itrb` | `itrb.group`, or `""`. Informational only; it isn't drawn |
| `notes` | `summary`. The SVG tooltip shows it, as the data-model table in `src/translator_diagram/AGENTS.md` already plans |
| `url` | The first of: the `prod`, `test`, `ci` or `dev` environment URL; the source repository; the first documentation URL. Still passed through `_valid_url` |
| `hosted_at` | `hosted_at`, or `""` |
| `ubiquitous`, `hide` | `diagram.ubiquitous`, `diagram.hide`, with `hide` meaning what the files mean (see below) |
| `externals` | `connections.externals` |
| `depends_on(_planned)`, `uses(_planned)` | From `connection_ids()` |

**`hide` and `ubiquitous` follow the files** (the maintainer's decision,
2026-11-30). In the files, `diagram.hide` keeps a component off the Map but in
the Overview table. In the sheet, `Hide` dropped a component from
`components.json` as well. So, in the generated diagram:

- `hide` leaves a component out of the picture, but keeps it in
  `components.json`. `export.py` stops filtering on `hide`. Its comment says the
  filter was there to keep a hidden row's sheet Notes off a public site, and
  that no longer applies, because the notes now come from `summary` in a public
  file. Today this affects `ploverdb`.
- `ubiquitous` draws per-caller clones, as it does now. `jaeger` sets it in
  its file and not in the sheet, so Jaeger becomes clones.

Whether either flag should survive is open in
[#113](https://github.com/NCATSTranslator/translator-diagram/issues/113)
(`hide`, which may go) and
[#114](https://github.com/NCATSTranslator/translator-diagram/issues/114)
(`ubiquitous`).

The CSV parsing (`load_components(csv_path)`, `parse_id_list`,
`parse_externals`, `_parse_bool`) and `download_sheet_csv` move into
`tools/check_sheet.py`, so the package keeps no sheet code. Their tests move
from `tests/test_loading.py` to `tests/test_check_sheet.py`, and
`test_loading.py` then tests the adapter.

### `generate-diagram` options

- `--input` takes a directory, with `catalog/components` as the default.
  (#19 named this flag.)
- `--google-sheet` and `--sheet-gid` are removed.
- `--layer-column TEXT` becomes `--layers/--no-layers`, with `--no-layers` as
  the default. The files have one `layer` field, so there is no column to name.
- `--refactor-status` and `--all` keep their meaning. `--all` now draws every
  file, which includes `docmetadata-api`, and no longer the 70 removed rows.

### Dependencies

- `python-dotenv` moves to the dev dependency group. Only the tool uses it
  now, and `uv run python tools/...` installs that group.
- `pyyaml` is already in the main dependencies, so #19's note about moving it
  is obsolete.

### Verification

1. Generate from today's sheet CSV with the old code, and from the files with
   the new code.
2. Diff the `components.json` and `.dot` outputs.
3. Explain every difference as one of four things:
   - a check finding the maintainer chose not to carry over;
   - a file that is newer than the sheet (`shepherd-arax`);
   - a file the sheet never had (`toss`, `nodenorm-redis`, `cam-pipeline`),
     when its status is drawn by default;
   - a deliberate mapping change *(builder check; my call)*. These are:
     - the tooltip and the JSON `Notes` now come from `summary`, which 19 of 29
       files don't have, so those nodes lose their tooltip;
     - the node link now comes from the environments rather than the sheet's
       `URL`;
     - the JSON `Layer` is always filled in;
     - names and ITRB groups now come from the file, e.g. `docmetadata-api`
       becomes "Document Metadata API";
     - `ploverdb` is no longer drawn but stays in `components.json`, and
       `jaeger` is drawn as per-caller clones.
4. Put that list in the PR description.
5. Render the diagram so the reviewer can look at it.

### Docs

Every place that says `generate-diagram` reads the sheet has to change:

- `AGENTS.md`'s first paragraph;
- CONTRIBUTING's command list;
- README's commands, flags, outputs and `.env` setup;
- `docs/design.md` (*two stacks*);
- `src/translator_diagram/AGENTS.md` (the module map and the *Data model*
  table, which becomes the file-to-`Component` table above);
- the security notes about `GOOGLE_SHEET_ID` in `docs/security.md`;
- FUTURE.md (step 1 done).

`env.default` stays, because the tool still needs it.

## When the sheet is retired, later

Delete `tools/check_sheet.py`, its test, `env.default` and `python-dotenv`,
along with the README section. `catalog/removed-components.yaml` stays as the
record.

## Left to the builder

- The exact report format and wording.
- How URLs are normalised.
- How the seeding script reads the CSV.
- The commit breakdown, which should have several commits per PR.
- Whether the "revived" and "would be lost" findings are printed first.
