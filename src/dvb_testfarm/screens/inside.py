# SPDX-License-Identifier: GPL-2.0-or-later
"""The part that runs inside enigma2. control.py sends this file with every question.

It only uses what every image has, and nothing here stays behind in enigma2,
except a mark on a screen, to know it again.
"""

import glob
import os
import uuid

MARK = "dvb_testfarm_mark"
REMOTE = "dreambox advanced remote control (native)"  # the name every keymap accepts
MAKE, BREAK, LONG = 0, 1, 3


def describe(dialog):
    """Return which screen this is, in short."""
    if dialog is None:
        return None
    if not hasattr(dialog, MARK):
        setattr(dialog, MARK, uuid.uuid4().hex)
    title = dialog.getTitle() if hasattr(dialog, "getTitle") else ""
    texts = [text for name, text in texts_of(dialog).items() if name in ("text", "Text")]
    return {
        "mark": getattr(dialog, MARK),
        "name": type(dialog).__name__,
        "title": str(title or ""),
        "says": texts[0] if texts else "",
    }


def fits(dialog, wanted):
    """Tell whether this is the wanted screen: that one by its mark, or any by class."""
    if dialog is None:
        return False
    if wanted.get("mark"):
        return getattr(dialog, MARK, None) == wanted["mark"]
    if type(dialog).__name__ not in wanted["classes"]:
        return False
    if not wanted.get("when"):
        return True
    try:
        return bool(eval(wanted["when"], {"dialog": dialog}))
    except AttributeError:  # another use of the same class
        return False


def answer(session, crash_folders, **more):
    paths = [path for folder, name in crash_folders for path in glob.glob(folder + "/" + name)]
    return {
        # Between two screens nobody gets the keys.
        "ready": bool(session.in_exec),
        "open": describe(session.current_dialog),
        "crash_logs": sorted(paths, key=os.path.getmtime),
        **more,
    }


def look(session, crash_folders, wanted=None):
    found = session.in_exec and wanted and fits(session.current_dialog, wanted)
    return answer(session, crash_folders, fits=bool(found))


def start(session, crash_folders, source, arguments):
    """Run the source that opens a screen."""
    if not session.in_exec:
        return answer(session, crash_folders, done=False)
    exec(compile(source, "<description>", "exec"), {"session": session, "arguments": arguments})
    return answer(session, crash_folders, done=True)


def press(session, crash_folders, wanted, key, long):
    """Send a key, but only to the wanted screen."""
    from enigma import eActionMap
    from keyids import KEYIDS

    if key not in KEYIDS:
        return answer(session, crash_folders, unknown=True)
    if not (session.in_exec and fits(session.current_dialog, wanted)):
        return answer(session, crash_folders, done=False)
    actions = eActionMap.getInstance()
    for flag in (MAKE, LONG, BREAK) if long else (MAKE, BREAK):
        actions.keyPressed(REMOTE, KEYIDS[key], flag)
    return answer(session, crash_folders, done=True)


def read(session, crash_folders, wanted):
    dialog = session.current_dialog
    if not (session.in_exec and fits(dialog, wanted)):
        return answer(session, crash_folders, done=False)
    return answer(session, crash_folders, done=True, view=view_of(dialog))


def view_of(dialog):
    row, rows, line = chosen(dialog)
    return {
        "name": type(dialog).__name__,
        "title": str(dialog.getTitle() or ""),
        "texts": texts_of(dialog),
        "row": row,
        "rows": rows,
        "line": line,
        "cut_off": cut_off(dialog),
    }


def is_text(text):
    """Tell whether there is something to read. Skins draw icons as private characters."""
    return isinstance(text, str) and any(
        not letter.isspace() and not "\ue000" <= letter <= "\uf8ff" for letter in text
    )


def text_of(part):
    for name in ("text", "getText"):
        try:
            text = getattr(part, name, None)
            text = text() if callable(text) else text
        except Exception:  # some parts have no text yet, and say so like this
            continue
        if is_text(text):
            return text
    return ""


def texts_of(dialog):
    texts = {name: text_of(part) for name, part in dialog.items()}
    return {name: text for name, text in texts.items() if text}


def is_visible(widget):
    try:
        return bool(widget.isVisible())
    except AttributeError:
        return True


def list_of(dialog):
    """Return the part with the list, or None."""
    for part in dialog.values():
        instance = getattr(part, "instance", None)
        if not hasattr(part, "getCurrent") or (instance and not is_visible(instance)):
            continue
        if rows_of(part):
            return part
    return None


def chosen(dialog):
    """Return the number of the chosen line, how many there are, and the texts of the line."""
    part = list_of(dialog)
    if part is None:
        return None, 0, []
    for name in ("getCurrentIndex", "getSelectedIndex", "getSelectionIndex", "getIndex"):
        if callable(getattr(part, name, None)):
            row = getattr(part, name)()
            break
    else:
        row = getattr(part, "index", None)
    return row, rows_of(part), line_of(part.getCurrent())


def rows_of(part):
    """Return how many lines a list has. Some only count, and keep the lines to themselves."""
    content = getattr(part, "list", None)
    if isinstance(content, (list, tuple)):
        return len(content)
    count = getattr(part, "count", None)
    return count() if callable(count) else 0


def line_of(item, depth=0):
    """Return the texts in one line of a list; what is in it differs for every list."""
    if isinstance(item, str):
        return [item] if is_text(item) else []
    if isinstance(item, (list, tuple)):
        if depth > 2:
            return []
        return [text for part in item for text in line_of(part, depth + 1)]
    if hasattr(item, "getText") and hasattr(item, "value"):  # a setting
        text = text_of(item) or str(item.value)
        return [text]
    name = getattr(item, "name", None)  # such as a timer
    return [name] if is_text(name) else []


def cut_off(dialog):
    """Return the texts that need more room than they have."""
    from enigma import eLabel

    names = {id(part): name for name, part in dialog.items()}
    widgets = [(name, part) for name, part in dialog.items()]
    for renderer in getattr(dialog, "renderer", []):
        source = getattr(renderer, "source", None)
        while source is not None and id(source) not in names:
            source = getattr(source, "source", None)  # behind converters
        widgets.append((names.get(id(source), type(renderer).__name__), renderer))
    found = []
    for name, part in widgets:
        label, text = getattr(part, "instance", None), text_of(part)
        if not isinstance(label, eLabel) or not text or not is_visible(label):
            continue
        needs, has = label.calculateSize(), label.size()
        if has.width() <= 0 or has.height() <= 0:  # the skin does not show it
            continue
        # The room above and below the letters may fall outside, half a line may not.
        spare = label.getFont().pointSize // 2
        if needs.width() > has.width() or needs.height() > has.height() + spare:
            found.append(
                {
                    "name": name,
                    "text": text,
                    "needs": [needs.width(), needs.height()],
                    "has": [has.width(), has.height()],
                }
            )
    return found


def available(session, crash_folders, skins_folder):
    from Components.International import international

    skins = glob.glob(skins_folder + "/*/skin.xml")
    return answer(
        session,
        crash_folders,
        skins=sorted(path[len(skins_folder) + 1 :] for path in skins),
        languages=sorted(international.getLocaleList()),
    )


def in_use(session, crash_folders):
    """Return the skin and the language that enigma2 really took."""
    import skin
    from Components.International import international

    return answer(
        session,
        crash_folders,
        skin=getattr(skin, "currentPrimarySkin", None),
        language=international.getLocale(),
    )
