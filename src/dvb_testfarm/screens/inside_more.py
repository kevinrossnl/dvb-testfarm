# SPDX-License-Identifier: GPL-2.0-or-later
"""More that runs inside enigma2: whole lists, windows without keys, and typing.

more.py sends this file behind inside.py, and uses what is there.
"""
# ruff: noqa: F821

KEY_ASCII = 510  # what enigma2 makes of a letter on a keyboard


def lines(session, crash_folders, wanted):
    """Return every line of the list, with its help."""
    dialog = session.current_dialog
    if not (session.in_exec and fits(dialog, wanted)):
        return answer(session, crash_folders, done=False)
    part = list_of(dialog)
    content = getattr(part, "list", None)
    if part is not None and not isinstance(content, (list, tuple)):
        return answer(session, crash_folders, done=True, lines=None)
    return answer(
        session, crash_folders, done=True, lines=[line_with_help(i) for i in content or ()]
    )


def line_with_help(item):
    """Return (texts, help). A setting is a line of (name, setting, help)."""
    if isinstance(item, (list, tuple)) and len(item) > 1 and is_setting(item[1]):
        help = item[2] if len(item) > 2 and is_text(item[2]) else ""
        return line_of(list(item[:2])), help
    return line_of(item), ""


def is_setting(item):
    return hasattr(item, "getText") and hasattr(item, "value")


def windows(session, crash_folders):
    """Return the windows that show and get no keys, such as those of instantiateDialog."""
    import gc

    from Screens.Screen import Screen

    found = []
    for dialog in gc.get_objects():
        # Not isinstance: that asks an object for its class, and some of them mind.
        if not issubclass(type(dialog), Screen) or dialog is session.current_dialog:
            continue
        instance = getattr(dialog, "instance", None)
        if not instance or not getattr(dialog, "shown", False) or not is_visible(instance):
            continue
        if getattr(dialog, "desktop", None) is not session.desktop:  # the front display
            continue
        found.append(view_of(dialog))
    return answer(session, crash_folders, windows=sorted(found, key=lambda view: view["name"]))


def state(dialog):
    """Return what can change when somebody types."""
    part = list_of(dialog)
    item = part.getCurrent() if part is not None else None
    if isinstance(item, (list, tuple)) and len(item) > 1:
        item = item[1]
    # Everything simple that a setting remembers: the place of the cursor has many names.
    more = {
        name: value
        for name, value in getattr(item, "__dict__", {}).items()
        if isinstance(value, (bool, int, str, list, tuple))
    }
    return repr((texts_of(dialog), more))


def type_text(session, crash_folders, wanted, text):
    """Type as on a keyboard. Return how many letters the screen took."""
    import sys

    from enigma import eActionMap

    name, letter = "getPrevAsciiCode", [0]
    # The C++ of enigma2 keeps the letter to itself, so its question is answered here.
    modules = [module for module in list(sys.modules.values()) if name in vars(module)]
    old = [(module, vars(module)[name]) for module in modules]
    for module in modules:
        setattr(module, name, lambda: letter[0])
    taken = 0
    try:
        for each in text:
            dialog = session.current_dialog
            if not (session.in_exec and fits(dialog, wanted)):
                return answer(session, crash_folders, done=False, taken=taken)
            before, letter[0] = state(dialog), ord(each)
            eActionMap.getInstance().keyPressed(REMOTE, KEY_ASCII, MAKE)
            if session.current_dialog is dialog and state(dialog) == before:
                break
            taken += 1
    finally:
        for module, function in old:
            setattr(module, name, function)
    return answer(session, crash_folders, done=True, taken=taken)


def press_all(session, crash_folders, wanted, keys, long):
    """Press keys as long as the wanted screen is open. Return how many that were."""
    from keyids import KEYIDS

    if any(key not in KEYIDS for key in keys):
        return answer(session, crash_folders, unknown=True)
    pressed = 0
    for key in keys:
        if not press(session, crash_folders, wanted, key, long)["done"]:
            break
        pressed += 1
    return answer(session, crash_folders, done=pressed > 0, pressed=pressed)
