# Sheet Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** This is PR 1 of the sheet retirement. It records the 70 removed
sheet rows as reviewed, and adds a one-way, hand-run check that reports
anything in the Google Sheet the component files would lose.

**Architecture:** The plan adds two files and a tool:

- a data file, `catalog/removed-components.yaml`, with a JSON Schema and the
  tests in `tests/test_component_files.py`;
- a standalone script, `tools/check_sheet.py`, that reuses
  `translator_diagram.loading` for downloading and parsing the sheet, and
  `translator_diagram.components` for reading the files.

`generate-diagram` does not change.

**Tech Stack:** Python 3.12, argparse, PyYAML, jsonschema and pytest, all
already in the project.

**Spec:**
[`docs/superpowers/specs/2026-11-30-retire-sheet-input-design.md`](../specs/2026-11-30-retire-sheet-input-design.md),
section *PR 1*.

## Global Constraints

- **The sheet copy this plan uses:** `data/sheet-now/components.csv`.
  - It is a download from 2026-11-29. `data/` is gitignored, so another
    checkout won't have it.
  - If it is missing, ask the maintainer to run
    `uv run generate-diagram --google-sheet --output-dir data/sheet-now`.
    Don't fetch the sheet yourself.
  - If the copy is newer, the counts in Task 1 may differ. Trust the copy,
    and say in the PR what changed.
- **The `.env` file:** never read it. Test against
  `data/sheet-now/components.csv` or against CSVs built in `tmp_path`. Never
  run the default download, which fetches the live sheet.
- **Sheet contents:** these never enter the repo. The removed list takes
  `id`, `name` and `sheet_status` only.
- **Removed statuses:** exactly `Removed after DINGO integration`,
  `Removed after Refactor` and `Already removed`.
- **Direction:** the check is one-way. It only reports, and it never writes
  YAML or CSV, except for its own download under `data/sheet-check/`.
- **Exit status:** 1 if anything was reported, 0 if the run was clean, and 2
  for a usage error.
- **Line length:** Markdown is limited to 80 columns (`rumdl`), and Python
  follows `ruff`.
- **Commits:** several commits, each ending
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

These are the most likely ways for the check to fail a person using it. Each
one has a test in the task that owns the code.

1. **A sheet CSV with no `id` column**, which is what a wrong tab or a login
   page looks like. The check must stop with an error, not report "clean".
   (Task 2)
2. **`NA` in `OpenAPI URL` or `Helm chart`** means "none". It must not be
   reported as missing when the file records null or nothing. (Task 2)
3. **URLs that differ only by a trailing slash or by case** must not be
   reported. (Task 2)
4. **`--since previous` with no earlier download** must stop with a clear
   message, and must not compare against the file it has just downloaded.
   (Task 3)
5. **A "would be lost" row whose cells are unchanged since the old CSV** must
   still be reported under `--since`. (Task 3)

---

### Task 1: The removed list

**Files:**

- Create: `catalog/removed-components.yaml`
- Create: `catalog/schema/removed-components.schema.json`
- Modify: `tests/test_component_files.py`, adding `TestRemoved` after
  `TestUnknown`
- Modify: `catalog/README.md`, adding a `removed-components.yaml` section
  beside the `unknown.yaml` one
- Modify: `catalog/AGENTS.md`, adding a one-line pointer

**Interfaces:**

- Produces: the file format that `tools/check_sheet.py` reads. It has a
  top-level key `removed:`, a list of `{id: str, name: str, sheet_status:
  <one of the three statuses>}`. The id is the sheet id, verbatim.
- [ ] **Step 1: Write the failing tests** in `TestRemoved`:
  - `test_validates`: the file passes its schema, using `_validator_for`
    exactly as `TestUnknown.test_validates` does.
  - `test_a_status_outside_the_three_is_refused`: validate
    `{"removed": [{"id": "x", "name": "X", "sheet_status": "New in
    Refactor"}]}` and expect at least one error.
  - `test_ids_are_unique_case_insensitively`.
  - `test_no_id_is_also_a_component`: no listed id (lowercased) is a key of
    the `components` fixture. The message should say to delete the entry or
    the file.
  - `test_no_component_references_a_removed_id`: no id in any file's
    `connections.gets_results_from` or `connections.calls`, with `~`
    stripped, is listed.
- [ ] **Step 2: Run the tests and confirm they fail.**
  Run `uv run pytest tests/test_component_files.py -k Removed -v`. The
  expected result is a FAIL with FileNotFoundError.
- [ ] **Step 3: Write the schema.**
  - Use draft 2020-12, and an `$id` following `unknown.schema.json`'s
    pattern.
  - Set `additionalProperties: false` at both levels.
  - Make all three item fields required, and make `sheet_status` an `enum` of
    the three statuses.
- [ ] **Step 4: Seed the file.**
  - Write a one-off script in the session scratchpad. It must not be
    committed.
  - The script reads `data/sheet-now/components.csv` and writes one entry for
    every row that has a removed status and no
    `catalog/components/<id>.yaml`. That should be 70 entries:
    - 39 `Removed after DINGO integration`
    - 27 `Removed after Refactor`
    - 4 `Already removed`
  - Order the entries by status, then by id.
  - Head the file with a comment in `unknown.yaml`'s style that says:
    - what the list is;
    - that the maintainer reviewed it on 2026-11-30;
    - that an entry means "reviewed, not kept as a component", not "confirmed
      shut down";
    - that a removed row with no file is added here;
    - that the list stays after the sheet is retired, as the record;
    - and the `# yaml-language-server: $schema=...` line.
- [ ] **Step 5: Run the tests and confirm they pass.**
  Run `uv run pytest tests/test_component_files.py -v`. Everything should
  pass.
- [ ] **Step 6: Write the docs.** Add the README section, which says what an
  entry means and when to add one, and the AGENTS.md pointer. Then run
  `uv run rumdl check catalog`.
- [ ] **Step 7: Commit.** Use the message "Record the 70 removed sheet
  components as reviewed".

### Task 2: The row check

**Files:**

- Create: `tools/check_sheet.py`, with the module docstring and the functions
  below. There is no `main` yet.
- Create: `tests/test_check_sheet.py`, which loads the tool with the same
  `importlib` fixture that `tests/test_shoot.py` uses.

**Interfaces:**

- Consumes:
  - `translator_diagram.loading.parse_id_list(str) -> (list, list)`
  - `parse_externals(str, where) -> list[tuple[str, str]]`
  - `translator_diagram.components.parse_component`, `load_components`,
    `endpoint_url_in`, and `ComponentFile`.
- Produces:
  - `REMOVED_STATUSES: tuple[str, ...]`
  - `@dataclass(frozen=True) class Finding:` with fields `component: str`,
    `column: str`, `kind: str`, `sheet: str` and `recorded: str = ""`.
    `kind` is one of:
    - `"would-be-lost"`
    - `"revived"`
    - `"missing"`: the sheet value is not found in the file
    - `"differs"`: the file records a different value
    - `"unmapped"`: there is no field for it
  - `read_sheet(path: Path) -> list[dict[str, str]]`
  - `load_removed(path: Path) -> dict[str, str]`, mapping lowercased id to
    status
  - `normalise_url(url: str) -> str`
  - `check_row(row, component: ComponentFile | None, removed) -> list[Finding]`
  - `check(rows, components: dict[str, ComponentFile], removed) ->
    list[Finding]`. Components are keyed by lowercased id, as
    `components.index_by_id` does.
- [ ] **Step 1: Write the failing tests.**
  - Build each component with `parse_component({...})`.
  - Build each row with a small helper, `_row(**cells)`, that fills every
    sheet column with `""`. The column list is the header of today's sheet,
    which is in the spec's mapping table.
  - The tests are:
    - `test_a_csv_without_an_id_column_is_refused`: `read_sheet` raises
      `SystemExit` with a message naming the file.
    - `test_blank_id_rows_are_skipped`.
    - `test_a_row_with_neither_file_nor_entry_would_be_lost`: you get exactly
      one Finding, of kind `would-be-lost`.
    - `test_a_listed_row_is_skipped` (status `Removed after Refactor`), giving
      `[]`.
    - `test_a_listed_row_with_a_live_status_is_revived`.
    - `test_a_matching_row_is_clean`. It uses a component that sets every
      mapped field (name, owner, part_of, layer, hosted_at, itrb, status,
      connections with one planned id, externals, diagram flags, an
      environment, a repository and a helm_chart) and a row that agrees with
      it. The result must be `[]`.
    - `test_each_mapped_column_reports_a_difference`, parametrised over
      `Name`, `Owner`, `Part of`, `Layer`, `Hosted at`, `Component in ITRB`,
      `ITRB App Name`, `Refactor status`, `Hide` and `Ubiquitous`. Each case
      has one Finding with `kind == "differs"` and the column named.
    - `test_not_in_itrb_matches_a_null_group`.
    - `test_absent_diagram_flags_mean_false`: the cells say `FALSE`, the
      component has no `diagram` block, and the result is `[]`.
    - `test_a_connection_the_file_lacks_is_missing`. Extra ids in the file
      give nothing.
    - `test_a_planned_connection_the_file_implements_is_clean`. A sheet `~x`
      is satisfied by `x`, because the file is newer.
    - `test_an_implemented_connection_the_file_plans_differs`. A sheet `x`
      that the file has only as `~x` gives `kind == "differs"`.
    - `test_an_external_the_file_lacks_is_missing`.
    - `test_urls_compare_without_trailing_slash_or_case`.
    - `test_github_repo_cells_split_on_pipe`. The cell is `a|b`; the file has
      only `a`; you get one Finding for `b`.
    - `test_openapi_url_matches_a_built_endpoint`. The environment URL is
      `https://x.ci.transltr.io`, endpoints `{openapi: webapp/openapi.json}`,
      and the cell is `.../webapp/openapi.json`. The result is clean.
    - `test_na_means_none` for `OpenAPI URL` and `Helm chart`. It is clean
      whether the file has explicit null or nothing.
    - `test_free_text_found_with_other_whitespace_is_clean`, and
      `test_free_text_not_found_is_missing`, for both `Notes` and
      `7/20 Comments`.
    - `test_tier_is_unmapped`. A non-empty `Tier` gives `kind == "unmapped"`.
- [ ] **Step 2: Run the tests and confirm they fail.**
  Run `uv run pytest tests/test_check_sheet.py -v`. They should fail because
  the module is missing.
- [ ] **Step 3: Implement it.** Follow the spec's mapping table exactly.
  - `read_sheet` opens the file with `utf-8-sig` and `DictReader(restval="")`,
    strips every value, and skips rows whose id is blank.
  - `normalise_url` strips the value, removes one trailing `/`, and lowercases
    it.
  - A URL "present" check compares against the normalised set of:
    - every `Deployment.url` and `endpoint_url_in(c, d, "openapi")`;
    - every `repositories[*].url` and `documentation[*].url`;
    - `third_party.url`.
  - For free text, normalise whitespace (`" ".join(s.split())`) and casefold.
    Then look for it as a substring of the same normalisation of `summary`,
    `description` and `notes` joined.
  - For booleans, use the `TRUE/yes/y/1` rule from `loading._parse_bool`.
  - `check` sorts its findings by `(component.lower(), column)`.
- [ ] **Step 4: Run the tests and confirm they pass.**
  Run `uv run pytest tests/test_check_sheet.py -v && uv run ruff check`.
  Everything should pass and ruff should be clean.
- [ ] **Step 5: Commit.** Use the message "Add a one-way check of a sheet row
  against its component file".

### Task 3: The command line, `--since` and the report

**Files:**

- Modify: `tools/check_sheet.py`, adding `main` and the module docstring's
  usage section.
- Modify: `tests/test_check_sheet.py`.

**Interfaces:**

- Consumes: everything from Task 2, plus
  `translator_diagram.loading.download_sheet_csv(gid, output_dir) -> Path`.
- Produces:
  - `changed_cells(rows, old_rows) -> set[tuple[str, str]]`, which gives
    `(lower id, column)` pairs. Every column of a row that is new counts as
    changed.
  - `since_filter(findings, changed) -> list[Finding]`. It always keeps
    `would-be-lost`. Otherwise it keeps a finding only if its cell changed.
  - `previous_download(directory: Path, exclude: Path) -> Path`. It returns
    the newest `components-*.csv` that is not `exclude`, and raises
    `SystemExit` with a message when there is none.
  - `format_report(findings) -> str`
  - `main(argv: list[str] | None = None) -> int`

The command line is:

```text
check_sheet.py [--csv PATH] [--since PATH|previous] [--components DIR]
               [--removed PATH] [--sheet-gid N]
```

The defaults are `catalog/components`, `catalog/removed-components.yaml` and
gid `0`.

- If `--csv` is absent, the check calls `download_sheet_csv` with
  `data/sheet-check/`, then renames the result to
  `components-<UTC %Y%m%dT%H%M%SZ>.csv`. It prints the path, and never prints
  the URL.
- `--since previous` requires the download, or a `--csv` that sits in
  `data/sheet-check/`, and it excludes the current file.
- The report:
  - starts with a section for `would-be-lost` and `revived` rows;
  - then has one block per component, with one line per finding, in the
    form `<column>: <kind> — sheet: <value>[; file: <value>]`;
  - ends with a summary line giving the count, or `clean`.
- [ ] **Step 1: Write the failing tests.**
  - `test_since_keeps_only_changed_cells`.
  - `test_since_always_keeps_would_be_lost`.
  - `test_a_new_row_counts_as_changed`.
  - `test_previous_download_picks_the_newest_other_file`: create three files
    with sortable names, and exclude the newest.
  - `test_previous_download_with_none_is_refused`.
  - `test_main_exits_1_on_findings_and_0_when_clean`. Use `--csv`,
    `--components` and `--removed` in `tmp_path`, with no network.
  - `test_main_downloads_into_a_timestamped_file`. Monkeypatch
    `download_sheet_csv` to write a fixture CSV, and run from `tmp_path`
    using `monkeypatch.chdir`. Assert that one `components-*.csv` exists and
    that no `components.csv` is left behind.
  - `test_the_report_names_the_component_and_column`.
- [ ] **Step 2: Run the tests and confirm they fail.**
  Run `uv run pytest tests/test_check_sheet.py -v`. The new tests should
  fail.
- [ ] **Step 3: Implement it.** Use argparse, in the style of
  `tools/shoot.py`'s `parse_args` and `main`. Finish with
  `if __name__ == "__main__": sys.exit(main())`.
- [ ] **Step 4: Run the tests and confirm they pass.**
  Run `uv run pytest && uv run ruff check`. Everything should pass and ruff
  should be clean.
- [ ] **Step 5: Run it against real data.**
  Run `uv run python tools/check_sheet.py --csv
  data/sheet-now/components.csv`.
  - Expect exit status 1 with no `would-be-lost` and no `revived` rows.
  - Expect a handful of findings across the 26 rows that have files. The
    spec's rough count was about 22. Hide and Ubiquitous should differ for
    `ploverdb` and `jaeger`, and the shepherd-arax connection shows nothing,
    because extra ids in the file are fine.
  - Read the whole report. A finding that is a normalisation artefact, rather
    than a real gap, is a bug: fix it and add a test.
  - Save the report in the scratchpad for the PR description.
- [ ] **Step 6: Commit.** Use the message "Give the sheet check a command
  line, --since, and a report".

### Task 4: Docs

**Files:**

- Modify: `README.md`. Add a *Checking the sheet against the component files*
  section near the `generate-diagram` docs. It covers:
  - who runs it and when: the maintainer, by hand, until the sheet is
    retired;
  - that it is one-way, and what to do with each kind of finding;
  - `--since previous`;
  - that it will be deleted along with the sheet.

  Also add the tool to the `tools/` line of the project tree.
- Modify: `FUTURE.md`, under *Retire the sheet as an input*:
  - step 2 now reads "Removed rows are recorded in
    `catalog/removed-components.yaml`, not converted";
  - add the check, with the spec linked;
  - drop the ghost-node rationale, since no file references a removed id.
- Modify: `docs/design.md`, only if its account of the two stacks names #20's
  conversion. Check that.
- [ ] **Step 1: Make the edits.** Then run
  `uv run rumdl check . && uv run pytest`. Everything should be clean.
- [ ] **Step 2: Commit.** Use the message "Document the sheet check and the
  removed list".
