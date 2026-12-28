# SPDX-License-Identifier: GPL-2.0-or-later
"""The report as one HTML file that needs nothing else, not even the internet."""

import base64
import difflib
import hashlib
from html import escape

from ..outcome import Outcome
from .cases import plural, relevant
from .known import log_proposal, proposal
from .style import SCRIPT, STYLE
from .texts import failure, last_steps, measured, what

CLASSES = {
    Outcome.PASSED: "passed",
    Outcome.FAILED: "failed",
    Outcome.NO_RESULT: "none",
    Outcome.SKIPPED: "skipped",
}
ORDER = [Outcome.FAILED, Outcome.NO_RESULT, Outcome.PASSED, Outcome.SKIPPED]
MOST_COMPARED = 4000  # lines; comparing takes much longer with more


def page(round):
    digest = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
    # The browser itself refuses to fetch anything, or to run a script from a log.
    policy = (
        "default-src 'none'; img-src data:; style-src 'unsafe-inline';"
        f" script-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'"
    )
    title = f"{round.headline} \u2013 dvb-testfarm"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{STYLE}</style>
</head>
<body>
<main>
{"".join(body(round))}
</main>
<script>{SCRIPT}</script>
</body>
</html>
"""


def body(round):
    cases = sorted(round.cases, key=lambda case: (not case.new, ORDER.index(case.outcome)))
    known = sum(bool(case.outcome == Outcome.FAILED and case.expected) for case in cases)
    counts = [f"{round.count(outcome)} {outcome}" for outcome in ORDER if round.count(outcome)]
    if known:
        counts.append(f"{known} of the failures expected")
    yield f'<header class="{"good" if round.good else "bad"}">\n<h1>{escape(round.headline)}</h1>\n'
    yield f"<p>{plural(len(cases), 'test')}: {', '.join(counts) or 'none'}.</p>\n"
    yield (
        f'<p class="soft">{escape(round.started)}, {duration(round.seconds)},'
        f" dvb-testfarm {escape(round.tool)}</p>\n"
    )
    for note in round.notes:
        yield f"<p>{escape(note)}</p>\n"
    yield "</header>\n"
    if cases:
        yield '<nav class="strip" aria-label="Every test">'
        for number, case in enumerate(cases):
            label = escape(f"{case.outcome}: {case.test}")
            yield (
                f'<a class="{look(case)}" href="#test-{number}" title="{label}"'
                f' aria-label="{label}"></a>'
            )
        yield "</nav>\n"

    yield f"<h2>Statement</h2>\n{paste(round.statement)}"
    if round.errors:
        yield "<h2>Could not be read</h2>\n"
        for name, text in round.errors:
            yield f"<h3>{escape(name)}</h3>\n{pre(text) if text else ''}"
    if round.log_errors or round.unread_logs:
        yield from in_the_logs(round)
    if cases:
        yield "<h2>Tests</h2>\n"
    for number, case in enumerate(cases):
        yield from test(case, number, round)
    if round.not_run:
        yield "<h2>Not run</h2>\n<p>The round was stopped before these tests.</p>\n"
        yield pre("\n".join(round.not_run))
    if round.earlier:
        yield from earlier(round.earlier)


def in_the_logs(round):
    yield "<h2>In the logs</h2>\n<p>An error here need not come from a test.</p>\n"
    for where, reason in round.unread_logs:
        yield f"<p>The log of {escape(where)} could not be read. {escape(reason)}</p>\n"
    if round.log_errors:
        rows = [
            (
                escape(error.where),
                escape(error.log),
                escape(error.message),
                str(error.count),
                link(error.reference) or "<strong>new</strong>",
            )
            for error in round.log_errors
        ]
        yield table(("Where", "Log", "Error", "Times", "Known"), rows)
    if round.new_log_errors and not round.public:
        entries = "".join(map(log_proposal, round.new_log_errors))
        about = "<p>Are these described somewhere? Then add them to your list.</p>\n"
        yield folded("As known errors", "", about + paste(entries))


def link(reference):
    text = escape(reference)
    if reference.startswith(("https://", "http://")):
        return f'<a href="{text}" rel="noreferrer">{text}</a>'
    return text


def look(case):
    return "known" if case.outcome == Outcome.FAILED and case.expected else CLASSES[case.outcome]


def duration(seconds):
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, seconds = divmod(round_up(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min {seconds} s"


def round_up(seconds):
    return int(seconds + 0.5)


def pre(text):
    return f"<pre>{escape(text)}</pre>\n"


def paste(text):
    return f'<div class="paste"><button type="button" hidden>Copy</button>{pre(text)}</div>\n'


def folded(title, about, content):
    return (
        f"<details><summary>{escape(title)}"
        f' <span class="soft">{escape(about)}</span></summary>\n{content}</details>\n'
    )


def test(case, number, round):
    file, _, name = case.test.partition("::")
    word = "failed, expected" if look(case) == "known" else case.outcome
    about = what(case) if case.kind else "no device needed"
    found = [
        plural(sum(len(one["parts"]) for one in case.of("pictures")), "picture"),
        plural(0 if round.public else len(case.all_logs), "log"),
        plural(len(case.of("comparison")), "comparison"),
        plural(len(case.of("measurement")), "measurement"),
    ]
    found = ", ".join(one for one in found if not one.startswith("0 "))
    yield (
        f'<details class="test {look(case)}" id="test-{number}"{" open" if case.new else ""}>\n'
        f'<summary><span class="word">{escape(word)}</span>'
        f'<span class="title"><span class="name">{escape(name or file)}</span>'
        f'<span class="file">{escape(file) if name else ""}</span>'
        f'<span class="about">{escape(about)}</span></span>'
        f'<span class="side">{duration(case.seconds)}<br>{escape(found)}</span></summary>\n'
        '<div class="inside">\n'
    )
    yield facts(case)
    if case.outcome in (Outcome.FAILED, Outcome.NO_RESULT):
        yield "<h3>To repeat it</h3>\n"
        if not round.public:
            yield '<p class="soft">This one is private. To share it, copy it from public.html.</p>'
        yield paste(failure(case, round.tool))
        if case.new and case.outcome == Outcome.FAILED and not round.public:
            entry = "<p>Is this described somewhere? Then add this to your list.</p>\n"
            yield folded("As a known deviation", "", entry + paste(proposal(case)))
    elif steps := case.of("step"):
        left_out, steps = last_steps(steps)
        items = "".join(f"<li>{escape(step['text'])}</li>" for step in steps)
        note = f"<p>{plural(left_out, 'earlier step')} left out.</p>\n" if left_out else ""
        yield f'<h3>Steps</h3>\n{note}<ol start="{left_out + 1}">{items}</ol>\n'
    for one in case.of("pictures"):
        yield show_pictures(one)
    if measurements := case.of("measurement"):
        yield show_measurements(measurements)
    for one in case.of("comparison"):
        yield f"<h3>{escape(one['name'])}: before and after</h3>\n{difference(one)}"
    # In the public version the logs hold only the lines that matter, and those
    # are in the steps above.
    if not round.public and case.all_logs:
        yield "<h3>Logs</h3>\n"
        for name, text in case.all_logs:
            lines = text.splitlines()
            short = relevant(text)
            content = paste(text)
            if len(lines) > 2 * len(short.splitlines()):
                content = (
                    "<p>The lines that matter:</p>\n"
                    + pre(short)
                    + folded("The whole log", plural(len(lines), "line"), paste(text))
                )
            yield folded(name, plural(len(lines), "line"), content)
    if case.traceback:
        yield folded("Traceback", "", pre(case.traceback))
    for name, text in case.output:
        yield folded(name, plural(len(text.splitlines()), "line"), pre(text))
    yield "</div>\n</details>\n"


def first_line(text):
    return next(iter(text.strip().splitlines()), "")


def facts(case):
    messages = case.messages if case.outcome == Outcome.FAILED else []  # or it is the reason
    rows = [
        ("Reason", escape(case.reason)),
        ("What happened", escape(" / ".join(first_line(one) for one in messages))),
        ("Expected", escape("" if case.reference else case.expected)),
        ("Known", link(case.reference)),
        ("Counted", escape(case.counts)),
        ("Place", escape(case.place)),
        ("Model", escape(case.model)),
        ("Image", escape(case.image)),
        (escape(case.system or "Version"), escape(case.version)),
        ("Commit", escape(case.commit)),
        ("Drivers", escape(case.drivers)),
        *((escape(name), escape(value)) for name, value in case.others.items()),
        ("Impact", escape(case.impact)),
        ("Remarks", escape(case.remarks)),
        ("Repeated after", escape(case.repeated_after)),
        ("Left out here", escape(", ".join(case.left_out))),
    ]
    rows = [f"<dt>{name}</dt><dd>{value}</dd>" for name, value in rows if value]
    return f"<dl>{''.join(rows)}</dl>\n" if rows else ""


def show_pictures(one):
    figures = []
    for part in one["parts"]:
        data = base64.b64encode(part["data"]).decode()
        label = part["label"]
        alt = escape(f"{one['name']}, {label}" if label else one["name"])
        caption = f"<figcaption>{escape(label)}</figcaption>" if label else ""
        figures.append(
            f'<figure>{caption}<img alt="{alt}" src="data:{part["type"]};base64,{data}"></figure>'
        )
    return f'<h3>{escape(one["name"])}</h3>\n<div class="pictures">{"".join(figures)}</div>\n'


def table(names, rows):
    head = "".join(f"<th>{name}</th>" for name in names)
    lines = "".join(
        "<tr>"
        + "".join(
            f'<td data-name="{name}">{cell}</td>' for name, cell in zip(names, row, strict=True)
        )
        + "</tr>\n"
        for row in rows
    )
    return (
        '<div class="scroll"><table class="stack">'
        f"<thead><tr>{head}</tr></thead>\n<tbody>{lines}</tbody></table></div>\n"
    )


def show_measurements(measurements):
    rows = []
    for found in map(measured, measurements):
        found = {name: escape(text) for name, text in found.items()}
        rows.append(
            (
                found["name"],
                f"{found['before']}<small>{found['before spread']}</small>",
                f"{found['after']}<small>{found['after spread']}</small>",
                f"{found['difference']}<small>{found['note']}</small>",
            )
        )
    return "<h3>Measurements</h3>\n" + table(("Measured", "Before", "After", "Difference"), rows)


def difference(one):
    before, after = one["before"].splitlines(), one["after"].splitlines()
    if before == after:
        return "<p>There is no difference.</p>\n"
    # Lines that are the same at the start and at the end cost time and show nothing.
    start = 0
    while start < min(len(before), len(after)) and before[start] == after[start]:
        start += 1
    end = 0
    while end < min(len(before), len(after)) - start and before[-1 - end] == after[-1 - end]:
        end += 1
    first = max(0, start - 3)
    old = before[first : len(before) - max(0, end - 3)]
    new = after[first : len(after) - max(0, end - 3)]
    note = ""
    if max(len(old), len(new)) > MOST_COMPARED:
        note = f"<p>Only {MOST_COMPARED} lines are compared, from line {first + 1}.</p>\n"
        old, new = old[:MOST_COMPARED], new[:MOST_COMPARED]
    lines = []
    for line in list(difflib.unified_diff(old, new, lineterm=""))[2:]:
        tag = {"+": "ins", "-": "del"}.get(line[:1])
        text = escape(line)
        if line.startswith("@@"):
            lines.append("...\n" if lines else "")
        else:
            lines.append(f"<{tag}>{text}</{tag}>" if tag else f"{text}\n")
    return f"{note}<pre>{''.join(lines)}</pre>\n"


def earlier(entries):
    yield (
        "<h2>Earlier evidence</h2>\n<p>The last result at every place that this round"
        " did not test.</p>\n"
    )
    rows = []
    for entry in entries:
        version = entry.get("commit", "")[:12] or entry.get("version", "") or "not known"
        old = "<small>out of date: another version was tested since</small>" if entry["old"] else ""
        place = [entry.get("kind"), entry.get("model"), entry.get("image")]
        rows.append(
            (
                escape(entry["test"]),
                escape(entry["outcome"]),
                escape(entry["at"]),
                escape(", ".join(filter(None, place)) or "no device needed"),
                escape(version) + old,
            )
        )
    yield table(("Test", "Outcome", "When", "Place", "Version"), rows)
