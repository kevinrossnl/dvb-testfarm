# SPDX-License-Identifier: GPL-2.0-or-later
"""The logs of a receiver: what is new, without private things, and what is wrong."""

import ipaddress
import re
import shlex
from dataclasses import dataclass

from .state import match

LARGEST = 1_000_000  # bytes of one log
LONGEST = 200  # characters of an error

# Where images keep their logs. A file is followed by its number on the disk, so
# that a log that gets another name during the test is still the same log.
LIST = """\
read -r uptime rest </proc/uptime
echo "uptime $uptime"
echo "boot $(cat /proc/sys/kernel/random/boot_id)"
echo "host $(cat /proc/sys/kernel/hostname)"
for file in /proc/[0-9]*/comm; do
  read -r name <"$file" && [ "$name" = @PROGRAM@ ] || continue
  echo "program $(sed 's/.*) //' "${file%/comm}/stat" | cut -d ' ' -f 20)"
  break
done 2>/dev/null
seen=
for folder in /var/log @FOLDERS@; do
  folder=$(cd "$folder" 2>/dev/null && pwd -P) || continue
  case "$seen" in *" $folder "*) continue ;; esac
  seen="$seen $folder "
  for file in "$folder"/messages* @NAMES@; do
    [ -f "$file" ] && ls -lin "$file" | {
      read -r inode mode links user group size rest
      echo "file $inode $size $file"
    }
  done
done | sort -u
"""

SYSLOG = re.compile(r"^\w{3} +\d+ [\d:]{8} \S+ (?:\w+\.\w+ )?")
# enigma2 writes the seconds since its start, or the time, with or without the date.
STAMP = re.compile(
    r"^(?:\{\d+\})?(?:<? *\d+\.\d+> ?|(?:\d{4}-\d\d-\d\d )?\d\d:\d\d:\d\d\.\d+ )|^<\d>(?=\[)"
)
KERNEL_STAMP = re.compile(r"(^|kernel: )(?:<\d>)?\[ *\d+\.\d+\] ?")
KERNEL_TIME = re.compile(r"^(?:<\d>)?\[ *(\d+\.\d+)\]")
TRACEBACK = "Traceback (most recent call last)"
SERIOUS = re.compile(
    r"segmentation fault|segfault at|\bSIG(SEGV|ABRT|BUS|ILL)\b|\bOops\b|\bBUG:|kernel panic"
    r"|out of memory|oom-kill|I/O error|(EXT\d|UBIFS|SQUASHFS|XFS)\S* error|soft lockup"
    r"|blocked for more than \d+ seconds|unable to handle kernel"
    # The last words of a program: of the shell, Python, the C library and qemu.
    r"|illegal instruction|core dumped|fatal python error|terminate called after"
    r"|stack smashing detected|double free or corruption|free\(\): invalid"
    r"|uncaught target signal \d|\bAddressSanitizer: ",
    re.IGNORECASE,
)
CRASH_REPORT = "a crash report"  # the message about a file that is one as a whole
NUMBER = re.compile(r"0x[0-9a-f]+|\b[0-9a-f]*\d[0-9a-f]*\b", re.IGNORECASE)


def look(ssh, system):
    names = " ".join(f'"$folder"/{name}' for name in system.log_names)
    script = LIST.replace("@FOLDERS@", " ".join(system.log_folders)).replace("@NAMES@", names)
    found = {"files": {}}
    for line in ssh.ask(system.fill(script), timeout=60).splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "file":
            inode, size, path = rest.split(" ", 2)
            found["files"][f"{path.rpartition('/')[0]} {inode}"] = [int(size), path]
        else:
            found[kind] = rest
    return found


def mark(ssh, system):
    """Remember where the logs are now, as something that fits in JSON."""
    found = look(ssh, system)
    del found["host"]
    return found


def fetch(ssh, system, before, cleaner, largest=LARGEST):
    """Return what is new since `mark` as {name: text}, and what happened."""
    now = look(ssh, system)
    cleaner.add(now["host"])
    restarted = now["boot"] != before["boot"]
    happened = []
    if restarted:
        happened.append("the receiver was restarted")
    elif "program" in before and now.get("program") != before["program"]:
        happened.append(f"{system.name} {'was restarted' if 'program' in now else 'stopped'}")

    logs = {}
    for key, (size, path) in sorted(now["files"].items(), key=lambda item: item[1][1]):
        start = before["files"].get(key, [0])[0]
        if size < start:  # emptied and used again
            start = 0
        if size == start:
            continue
        cut = size - start > largest
        how = f"-c {largest}" if cut else f"-c +{start + 1}"
        answer = ssh.call(f"tail {how} {shlex.quote(path)}", timeout=60)
        if answer.code == 0:
            text = "(the first part is left out)\n" * cut + answer.text
            logs[cleaner.clean(path)] = cleaner.clean(text)

    since = 0 if restarted else float(before["uptime"])
    lines, new = [], False
    for line in ssh.call("dmesg").text.splitlines():
        if stamp := KERNEL_TIME.match(line):
            new = float(stamp[1]) > since
        if new:
            lines.append(line + "\n")
    if lines:
        logs["kernel"] = cleaner.clean("".join(lines))
    return logs, happened


class Cleaner:
    """Removes addresses, names and secrets from a log."""

    SECRET = re.compile(
        r"""((?:pass(?:w(?:or)?d)?|pwd|token|secret|api_?key|user(?:name)?|login|pin(?:code)?)
        ["']?[ ]?[=:][ ]?["']?)[^\s"'&,;]+""",
        re.IGNORECASE | re.VERBOSE,
    )
    PATTERNS = (
        (
            re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*-----|\Z)", re.S),
            "***",
        ),
        (
            re.compile(r"((?:proxy-)?authorization[\"']?[ ]?[=:][ ]?[\"']?)[^\r\n\"']+", re.I),
            r"\1***",
        ),
        # Of a card server: "C: address port user password".
        (re.compile(r"\b([CNL]: ?)\S+ \d{2,5} \S+ \S.*"), r"\1***"),
        (re.compile(r"(\w+(?::|%3a)//)[^\s\"'<>]+", re.IGNORECASE), r"\1***"),
        (re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+"), "***"),
        (SECRET, r"\1***"),
        (re.compile(r"(/movie/)[^\"'\n]+?(\.\w{2,6})(?=[\s\"':,)]|$)", re.MULTILINE), r"\1***\2"),
        (re.compile(r"\b(?:SHA256|MD5):[A-Za-z0-9+/:=]{20,}"), "***"),  # of a login key
        (re.compile(r"(?<![\w:])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![\w:])", re.I), "***"),
        (re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.]*\d)"), "***"),
        (re.compile(r"\b[0-9a-f]{24,}\b|[A-Za-z0-9+_-]{40,}", re.IGNORECASE), "***"),
    )
    IPV6 = re.compile(r"(?<![\w:.])[0-9a-f:]*:[0-9a-f:]*:[0-9a-f:]*(?![\w:])", re.IGNORECASE)

    def __init__(self, words=()):
        self._words = []
        for word in words:
            self.add(word)

    def add(self, word):
        if word and word != "localhost":
            self._words.append(
                re.compile(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])", re.IGNORECASE)
            )

    def clean(self, text):
        for word in self._words:
            text = word.sub("***", text)
        for pattern, instead in self.PATTERNS:
            text = pattern.sub(instead, text)
        return self.IPV6.sub(self._address, text)

    @staticmethod
    def _address(found):
        try:
            ipaddress.IPv6Address(found[0])
        except ValueError:  # a time, or the reference of a channel
            return found[0]
        return "***"


def plain(line):
    """Return a line without its time, so that the same error looks the same."""
    return KERNEL_STAMP.sub(r"\1", STAMP.sub("", SYSLOG.sub("", line)))


@dataclass
class Finding:
    """One error in a log."""

    log: str  # the name of the file, without its folder
    message: str
    count: int = 1
    reference: str = ""  # where it is explained, if it is known


def findings(logs, reference=lambda log, message: ""):
    """Return the errors in {name: text}, each of them once. Crash reports come first.

    `reference` gets the name of a log and a message, and returns where that is explained.
    A message with other numbers, such as an address or a process, is the same one.
    """
    reports, found = [], {}
    for path, text in logs.items():
        name = path.rpartition("/")[2]
        here = [(message, reference(name, message)) for message in messages(text)]
        if re.search(r"crash[^/]*\.log$", path, re.IGNORECASE):
            why = reference(name, CRASH_REPORT)
            if not why and here and all(one for _, one in here):
                why = here[-1][1]  # all that is in it is known
            reports.append(Finding(name, CRASH_REPORT, reference=why))
        for message, why in here:
            key = name, NUMBER.sub("0", message), why
            if key in found:
                found[key].count += 1
            else:
                found[key] = Finding(name, message, reference=why)
    return reports + list(found.values())


def messages(text):
    """Yield the message of every error in a log."""
    inside = False  # an exception: it ends at the first line that is not indented
    for line in map(plain, text.splitlines()):
        if TRACEBACK in line:
            inside = True
        elif inside:
            if line.startswith((" ", "\t")) or not line:
                continue
            inside = False
            yield line.strip()[:LONGEST]
        elif SERIOUS.search(line):
            yield line.strip()[:LONGEST]
    if inside:
        yield "an exception without its last line"


def errors(logs, known=()):
    """Return the new errors in the logs. `known` has pairs of a message and a reference."""

    def reference(log, message):
        return next((why for pattern, why in known if match(message, pattern)), "")

    texts = []
    for one in findings(logs, reference):
        if one.message == CRASH_REPORT:
            texts.append(f"new crash report: {one.log}")
        elif not one.reference:
            times = "" if one.count == 1 else f" ({one.count} times)"
            texts.append(f"new error in {one.log}: {one.message}{times}")
    return texts
