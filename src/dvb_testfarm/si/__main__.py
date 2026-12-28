# SPDX-License-Identifier: GPL-2.0-or-later
"""Read and compare saved streams on the command line.

    python -m dvb_testfarm.si read saved.ts > saved.json
    python -m dvb_testfarm.si compare saved.json later.ts
    python -m dvb_testfarm.si list satellites.xml 19.2E saved.ts

The code is 0 when nothing differs, 1 when something does, and 2 when it did not work.
"""

import argparse
import sys
from pathlib import Path

from . import Found, compare, read_file, read_list, with_list


def load(path, pids):
    if Path(path).suffix == ".json":
        return Found.from_json(Path(path).read_text(encoding="utf-8"))
    return read_file(path, pids)


def words(row):
    text = f"{row['frequency']} kHz {row['polarisation']} {row['symbol_rate']}"
    return text + (f" stream {row['stream']}" if "stream" in row else "")


def show_list(result):
    for listed, sent, fields in result.different:
        changes = ", ".join(f"{name} {listed.get(name)} -> {sent.get(name)}" for name in fields)
        print(f"other parameters: {words(listed)}: {changes}")
    for row in result.only_sent:
        print(f"only sent: {words(row)}")
    for row in result.only_listed:
        print(f"only in the list: {words(row)}")
    print(
        f"{result.same} the same, {len(result.different)} with other parameters,"
        f" {len(result.only_sent)} only sent, {len(result.only_listed)} only in the list"
    )
    return bool(result.different or result.only_sent or result.only_listed)


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.si", description="Read and compare service information."
    )
    parser.add_argument(
        "--pid", type=int, action="append", default=[], help="also read this pid; may be repeated"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("read", help="print what is in a stream, as JSON").add_argument("file")
    both = commands.add_parser("compare", help="two streams, or what `read` printed (.json)")
    both.add_argument("before")
    both.add_argument("after")
    listed = commands.add_parser("list", help="a satellites.xml with what is sent")
    listed.add_argument("list")
    listed.add_argument("position", help="such as 19.2E")
    listed.add_argument("file")
    given = parser.parse_args(arguments)
    try:
        if given.command == "read":
            print(load(given.file, given.pid).as_json(), end="")
            return 0
        if given.command == "compare":
            found = compare(load(given.before, given.pid), load(given.after, given.pid))
            print("\n".join(map(str, found)) or "no differences")
            return int(bool(found))
        rows = read_list(Path(given.list).read_bytes()).get(given.position, [])
        return int(
            show_list(with_list(rows, load(given.file, given.pid).satellite(given.position)))
        )
    except (OSError, ValueError, SyntaxError) as error:  # SyntaxError: no XML
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
