"""Say whether two dashboard builds carry the same payload, apart from what you name.

The proof CONTRIBUTING.md asks of a change that should not alter the output is
that `overview.json` is byte-identical before and after. A change that adds a
key to every row cannot pass that, and "it only added the key" is then a claim
somebody has to check by hand. This checks it: it removes what you name from
both payloads and compares what is left.

    uv run build-dashboard --output-dir data/before      # on main
    uv run build-dashboard --output-dir data/after       # on the branch
    uv run python tools/compare_overview.py data/before data/after \
        --ignore 'rows.*.config_home' \
        --ignore component_schema.properties.identifiers.properties.deployment_app \
        --ignore redacted.fields.deployment_pins

Each argument is an `overview.json` or the directory `build-dashboard` wrote
one into. Build both from the same sync cache (`--sync-dir`), or what differs
is what upstream said in between.

`--ignore PATH` is a dotted path, repeatable. A `*` segment is every item of a
list or every value of a mapping. The last segment is the key to remove from a
mapping, or, where the path ends at a list, the value to remove from it
(`redacted.fields.deployment_pins` takes that one name out of the list). It is
removed from both payloads, so a value that changed is ignored as well as one
that was added.

An `--ignore` that matches nothing in either payload is an error. It is a
typo, or a claim about the change that is no longer true, and either would
otherwise pass unnoticed inside a result that says "identical".

It compares the payload and nothing else. `index.html` inlines the payload, so
it differs whenever the payload does; for a change to the page itself, compare
screenshots (`tools/shoot.py`).

Exit status: 0 when the payloads are identical apart from what was ignored, 1
when they differ, 2 when it could not compare them (a missing or unreadable
file, an `--ignore` that matched nothing).

ponytail: a key that itself contains a dot cannot be named. No payload key
does today; the way out is an escape in `_segments`.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PAYLOAD = "overview.json"
SHOWN = 20
"""How many differences are listed before the rest are only counted."""


class Unusable(Exception):
    """The comparison could not be made; the message says why."""


def load(path: Path) -> Any:
    """The payload at `path`, which is the file or the build directory holding it."""
    file = path / PAYLOAD if path.is_dir() else path
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except OSError as error:
        raise Unusable(f"cannot read {file}: {error.strerror or error}") from None
    except ValueError as error:
        raise Unusable(f"{file} is not JSON: {error}") from None


def _segments(path: str) -> list[str]:
    segments = path.split(".")
    if not path or not all(segments):
        raise Unusable(f"--ignore {path!r} is not a dotted path")
    return segments


def remove(node: Any, path: str) -> int:
    """Remove what `path` names from `node`, in place; how many values went."""
    *parents, last = _segments(path)
    return sum(_remove_from(holder, last) for holder in _reach(node, parents))


def _reach(node: Any, segments: list[str]) -> list[Any]:
    """Every node at the end of `segments`, through `*` wherever it appears."""
    found = [node]
    for segment in segments:
        reached = []
        for item in found:
            if segment == "*":
                if isinstance(item, dict):
                    reached.extend(item.values())
                elif isinstance(item, list):
                    reached.extend(item)
            elif isinstance(item, dict) and segment in item:
                reached.append(item[segment])
        found = reached
    return found


def _remove_from(holder: Any, last: str) -> int:
    if isinstance(holder, dict):
        if last == "*":
            removed = len(holder)
            holder.clear()
            return removed
        return 1 if holder.pop(last, _ABSENT) is not _ABSENT else 0
    if isinstance(holder, list):
        kept = [item for item in holder if last != "*" and item != last]
        removed = len(holder) - len(kept)
        holder[:] = kept
        return removed
    return 0


_ABSENT = object()


def differences(before: Any, after: Any, path: str = "") -> list[tuple[str, str]]:
    """Every place the two differ, as (path, what differs), in document order.

    A list is compared item by item, so a reordering is reported as the items
    that moved: the payload's order is the page's order, and a build that
    sorts its rows differently has changed the page.
    """
    if isinstance(before, dict) and isinstance(after, dict):
        found = []
        for key in dict.fromkeys([*before, *after]):
            where = f"{path}.{key}" if path else str(key)
            if key not in after:
                found.append((where, "only in the first"))
            elif key not in before:
                found.append((where, "only in the second"))
            else:
                found.extend(differences(before[key], after[key], where))
        return found
    if isinstance(before, list) and isinstance(after, list):
        found = []
        for index in range(max(len(before), len(after))):
            if index >= len(after):
                found.append((f"{path}[{_label(before[index], index)}]", "only in the first"))
            elif index >= len(before):
                found.append((f"{path}[{_label(after[index], index)}]", "only in the second"))
            else:
                where = f"{path}[{_label(before[index], index)}]"
                found.extend(differences(before[index], after[index], where))
        return found
    # `1 == 1.0 == True` in Python, and none of the three is the same JSON.
    if type(before) is not type(after) or before != after:
        return [(path, f"{_short(before)} → {_short(after)}")]
    return []


def _label(item: Any, index: int) -> str:
    """A row by its id where it has one, so `rows[arax]` and not `rows[14]`."""
    if isinstance(item, dict) and isinstance(item.get("id"), str):
        return item["id"]
    return str(index)


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + "..."


def compare(before: Any, after: Any, ignored: list[str]) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """The differences left once `ignored` is removed from both, and how many
    values each path removed. Both payloads are changed in place."""
    removed = {path: remove(before, path) + remove(after, path) for path in ignored}
    unmatched = [path for path, count in removed.items() if not count]
    if unmatched:
        raise Unusable(
            "--ignore matched nothing in either payload: " + ", ".join(unmatched)
            + ". A typo, or a claim about the change that no longer holds."
        )
    return differences(before, after), removed


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("before", type=Path, help="an overview.json, or the build directory holding one")
    parser.add_argument("after", type=Path, help="the other one")
    parser.add_argument("--ignore", action="append", default=[], metavar="PATH",
                        help="a dotted path to leave out of both, e.g. 'rows.*.config_home'; repeatable")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        found, removed = compare(load(args.before), load(args.after), args.ignore)
    except Unusable as error:
        print(error, file=sys.stderr)
        return 2
    for path, count in removed.items():
        print(f"ignored {path}: {count} value{'' if count == 1 else 's'} across both")
    if not found:
        print("identical" + (" apart from what was ignored" if removed else ""))
        return 0
    print(f"{len(found)} difference{'' if len(found) == 1 else 's'}:")
    for path, what in found[:SHOWN]:
        print(f"  {path}: {what}")
    if len(found) > SHOWN:
        print(f"  and {len(found) - SHOWN} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
