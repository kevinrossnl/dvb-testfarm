# SPDX-License-Identifier: GPL-2.0-or-later
"""The part of monkey.py that runs inside enigma2. It looks, and changes nothing."""

import os
import re

LONGEST = 100  # lines of a list that are looked at
DEEPEST = 4


def words_of(item, depth=0):
    """Return the texts in a line of a list, also those that the user does not see.

    A line of a menu holds what it opens, such as the name of a module. Those
    names are the same in every language.
    """
    if isinstance(item, str):
        return [item]
    if item is None or depth > DEEPEST:
        return []
    if isinstance(item, (list, tuple)):
        return [word for part in item for word in words_of(part, depth + 1)]
    if isinstance(item, type):
        return [item.__module__ + "." + item.__name__]
    found = [getattr(item, "__qualname__", None)]
    if hasattr(item, "fnc") and hasattr(item, "args"):  # a function with its arguments
        found += words_of(item.fnc, depth + 1) + words_of(item.args, depth + 1)
    found += [getattr(item, name, None) for name in ("name", "path", "description")]
    return [word for word in found if isinstance(word, str)]


def list_of(dialog):
    """Return the chosen line of the screen, and all lines."""
    for part in dialog.values():
        lines = getattr(part, "list", None)
        if hasattr(part, "getCurrent") and isinstance(lines, (list, tuple)) and lines:
            instance = getattr(part, "instance", None)
            try:
                if instance and not instance.isVisible():
                    continue
            except AttributeError:
                pass
            return part.getCurrent(), lines[:LONGEST]
    return None, []


def in_menu(dialog, line):
    """Return the whole entry of a menu; its list on the screen lacks what it opens."""
    keys = set(words_of(line))
    for entry in getattr(dialog, "menuList", ()):
        if len(entry) > 2 and entry[2] in keys:
            return entry
    return line


def peek(session, avoid):
    """Return what the monkey must know before it presses a key."""

    def first(texts):
        for text in texts:
            match = avoid and re.search(avoid, text, re.IGNORECASE)
            if match:
                return match.group(0)
        return ""

    dialog = session.current_dialog
    kinds = type(dialog).__mro__
    # Not what else a screen is made of: a picture with the hot keys is no ButtonSetup.
    base = next((kind for kind in kinds if kind.__name__ == "Screen"), object)
    kinds = [kind.__name__ for kind in kinds if issubclass(kind, base) and kind is not base]
    line, lines = list_of(dialog)
    about = [type(dialog).__module__, *kinds, getattr(dialog, "menuID", None) or ""]
    chosen, others = first(words_of(in_menu(dialog, line))), ""
    if "config" not in dialog:  # in a list of settings a number is a value, not a line
        lines = [*lines, *getattr(dialog, "menuList", ())]
        others = first(word for other in lines for word in words_of(other))
    return {
        "name": type(dialog).__name__,
        "menu": getattr(dialog, "menuID", None) or "",
        "screen": first(about),
        "chosen": chosen,
        "lines": others,
        "question": "MessageBox" in kinds and bool(getattr(dialog, "list", None)),
    }


def usage():
    """Return what enigma2 uses: memory in kB, seconds of processor time, open files."""
    with open("/proc/self/status") as file:
        memory = next(int(line.split()[1]) for line in file if line.startswith("VmRSS:"))
    times = os.times()
    return {
        "process": os.getpid(),
        "memory": memory,
        "processor": round(times[0] + times[1], 2),
        "files": len(os.listdir("/proc/self/fd")),
    }
