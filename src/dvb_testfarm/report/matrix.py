# SPDX-License-Identifier: GPL-2.0-or-later
"""Make testing-matrix.json from the history: function by image by hardware.

    python -m dvb_testfarm.report.matrix history --define matrix.yaml

Every name in the matrix comes from the definition, never from a result. So the
name of a test, a device or an image cannot bring anything private along. What
the definition does not name is left out, and the command says so.

The code is 0 when the matrix was written, and 2 when it was not.
"""

import argparse
import html
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import yaml

from ..config import Loader, load_config
from ..outcome import Outcome
from . import history
from .cases import plural
from .known import fits
from .public import NameCleaner, private_words

FORMAT, VERSION = "dvb-testfarm-matrix", 1
# Of every list in the definition: the fields that must be there, and those that may.
LISTS = {
    "functions": (("name", "tests"), ("without",)),
    "images": (("name", "image"), ()),
    "hardware": (("name", "kind"), ("model",)),
}
OF_TESTS = ("tests", "without")


class MatrixError(Exception):
    """The matrix cannot be made."""


# The definition


def read_definition(path):
    """Read the definition. A message about a mistake names the field, not the value."""
    try:
        data = yaml.load(Path(path).read_text(encoding="utf-8"), Loader)  # a SafeLoader
    except (OSError, UnicodeDecodeError) as error:
        reason = getattr(error, "strerror", None) or "not UTF-8 text"
        raise MatrixError(f"cannot read {path}: {reason}") from None
    except (yaml.YAMLError, ValueError) as error:
        mark = getattr(error, "problem_mark", None)
        where = f", line {mark.line + 1}" if mark else ""
        raise MatrixError(f"{path}{where}: this is not valid YAML") from None
    if problem := wrong(data):
        raise MatrixError(f"{path}: {problem}")
    return data


def wrong(data):
    if not isinstance(data, dict):
        return "must be a mapping"
    known = ("old_after", *LISTS)
    for name in data:
        if name not in known:
            return f"{name}: unknown field; known: {', '.join(known)}"
    for name in known:
        if name not in data:
            return f"{name}: is missing"
    if type(data["old_after"]) is not int or data["old_after"] < 1:
        return "old_after: must be a number of days, 1 or more"
    for name in LISTS:
        if not isinstance(data[name], list) or not data[name]:
            return f"{name}: must be a list with at least one entry"
        names = set()
        for index, entry in enumerate(data[name]):
            if problem := wrong_entry(entry, *LISTS[name]):
                return f"{name}[{index}]{problem}"
            if entry["name"] in names:
                return f"{name}[{index}].name: is there twice"
            names.add(entry["name"])
    return ""


def wrong_entry(entry, required, optional):
    if not isinstance(entry, dict):
        return " must be a mapping"
    for name in entry:
        if name not in required + optional:
            return f".{name}: unknown field; known: {', '.join(required + optional)}"
    for name in required:
        if name not in entry:
            return f".{name}: is missing"
    for name, value in entry.items():
        if name in OF_TESTS:
            if not isinstance(value, list) or not value or not all(map(is_text, value)):
                return f".{name}: must be a list of texts"
        elif not is_text(value) and not (name == "image" and value == ""):
            return f".{name}: must be text on one line; put it in quotes"
    return ""


def is_text(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def refuse_private(definition, words):
    """Refuse a name that holds an address or a private word."""
    clean = NameCleaner(words).clean
    for part in LISTS:
        for index, entry in enumerate(definition[part]):
            if clean(entry["name"]) != entry["name"]:
                raise MatrixError(f"{part}[{index}].name: holds something private")


# The cells


def read_results(paths):
    """Return the tests that passed or failed, the oldest first, and how many lines were bad."""
    found, bad = [], 0
    for path in paths:
        try:
            entries, unread = history.read(Path(path))
        except OSError as error:
            raise MatrixError(f"cannot read {path}: {error.strerror}") from None
        bad += unread
        for entry in entries:
            try:
                entry["day"] = date.fromisoformat(entry["at"][:10])
            except ValueError:
                bad += 1
                continue
            if entry["outcome"] in (Outcome.PASSED, Outcome.FAILED):
                found.append(entry)
    return sorted(found, key=lambda entry: entry["at"]), bad


def first(entries, result, fields):
    """Return the name of the first entry of the definition that fits, or None."""
    for entry in entries:
        if all(fits(str(result.get(name, "")), entry[name]) for name in fields if name in entry):
            return entry["name"]
    return None


def functions_of(definition, test):
    return [
        entry["name"]
        for entry in definition["functions"]
        if any(fits(test, pattern) for pattern in entry["tests"])
        and not any(fits(test, pattern) for pattern in entry.get("without", ()))
    ]


def last_results(definition, results):
    """Return the last result of every test at every place, by cell, and what is left out."""
    cells, left_out = {}, set()
    for result in results:
        functions = functions_of(definition, result["test"])
        image = first(definition["images"], result, ("image",))
        hardware = first(definition["hardware"], result, ("kind", "model"))
        if not functions:
            left_out.add(f"test: {result['test']}")
            continue
        if image is None:
            left_out.add(f"image: {result.get('image') or '(none)'}")
        if hardware is None:
            place = f"{result.get('kind', '')} {result.get('model', '')}".strip()
            left_out.add(f"hardware: {place or '(none)'}")
        if image is None or hardware is None:
            continue
        for function in functions:
            tests = cells.setdefault((function, image, hardware), {})
            before = tests.get(result["test"])
            # In one round the test can run on two devices of this model: a failure stays.
            if (
                before
                and before["round"] == result["round"]
                and before["outcome"] == Outcome.FAILED
            ):
                continue
            tests[result["test"]] = result
    return cells, sorted(left_out)


def make_matrix(definition, results, day):
    """Return the matrix as it is on this day, and what is left out."""
    found, left_out = last_results(definition, [one for one in results if one["day"] <= day])
    names = {part: [entry["name"] for entry in definition[part]] for part in LISTS}
    cells = []
    for function in names["functions"]:
        for image in names["images"]:
            for hardware in names["hardware"]:
                tests = found.get((function, image, hardware), {}).values()
                if not tests:
                    continue
                failed = [one for one in tests if one["outcome"] == Outcome.FAILED]
                tested = min(one["day"] for one in failed or tests)
                cells.append(
                    {
                        "function": function,
                        "image": image,
                        "hardware": hardware,
                        "outcome": str(Outcome.FAILED if failed else Outcome.PASSED),
                        "date": tested.isoformat(),
                        "old": (day - tested).days > definition["old_after"],
                    }
                )
    matrix = {
        "format": FORMAT,
        "version": VERSION,
        "made": day.isoformat(),
        "old_after": definition["old_after"],
        **names,
        "cells": cells,
    }
    return matrix, left_out


# The page


def show(cell):
    if cell is None:
        return "not tested"
    outcome = "**FAILED**" if cell["outcome"] == Outcome.FAILED else cell["outcome"]
    return "**OLD** " * cell["old"] + f"{outcome} {cell['date']}"


def markdown(matrix):
    """Return the matrix as a table: a row per function, a column per image and hardware."""
    cells = {(one["function"], one["image"], one["hardware"]): one for one in matrix["cells"]}
    columns = [
        (image, hardware)
        for image in matrix["images"]
        for hardware in matrix["hardware"]
        if any(key[1:] == (image, hardware) for key in cells)
    ]
    rows = [
        ["Function", *(", ".join(column) for column in columns)],
        ["---"] * (len(columns) + 1),
        *(
            [function, *(show(cells.get((function, *column))) for column in columns)]
            for function in matrix["functions"]
        ),
    ]
    old = sum(cell["old"] for cell in matrix["cells"])
    lines = [
        "# What was tested",
        "",
        f"Made on {matrix['made']}. OLD: longer than {plural(matrix['old_after'], 'day')} ago;"
        f" {old} of {plural(len(cells), 'result')}.",
        "",
        *("| " + " | ".join(map(in_table, row)) + " |" for row in rows),
    ]
    return "\n".join(lines) + "\n"


def in_table(text):
    return html.escape(text, quote=False).replace("|", "\\|")


# The command


def words_of(path):
    """Return the private words of the devices, or None without a file about them."""
    if path is None:
        path = Path("devices.yaml")
        if not path.exists():
            return None
    # The root has no name, so the folder this happens to be in is no private word.
    return private_words(load_config(path).devices, Path("/"))


def a_day(text):
    return date.fromisoformat(text)


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.report.matrix",
        description="Make testing-matrix.json from what --dut-history kept.",
    )
    parser.add_argument("history", nargs="+", help="a file of --dut-history")
    parser.add_argument("--define", metavar="FILE", required=True, help="what the matrix has")
    parser.add_argument(
        "--out", metavar="FILE", default="testing-matrix.json", help="default: %(default)s"
    )
    parser.add_argument(
        "--day", type=a_day, metavar="YYYY-MM-DD", help="the matrix as it was; default: today, UTC"
    )
    parser.add_argument("--dut-config", metavar="FILE", help="default: devices.yaml, if it is here")
    given = parser.parse_args(arguments)
    day, out = given.day or datetime.now(UTC).date(), Path(given.out)
    try:
        definition = read_definition(given.define)
        words = words_of(given.dut_config)
        refuse_private(definition, words or private_words((), Path("/")))
        results, bad = read_results(given.history)
        matrix, left_out = make_matrix(definition, results, day)
        for line in left_out:
            print(f"left out: {line}")
        if later := sum(one["day"] > day for one in results):
            print(f"{plural(later, 'result')} {'is' if later == 1 else 'are'} from after {day}")
        if bad:
            print(f"{plural(bad, 'line')} of the history could not be read")
        if not matrix["cells"]:
            raise MatrixError("no result fits the definition; nothing was written")
        out.parent.mkdir(parents=True, exist_ok=True)
        page = out.with_suffix(".md")
        out.write_text(json.dumps(matrix, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        page.write_text(markdown(matrix), encoding="utf-8")
    except (MatrixError, pytest.UsageError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if words is None:
        print("no devices.yaml here: the names of your devices were not looked for")
    print(f"written: {out} and {page}, {plural(len(matrix['cells']), 'cell')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
