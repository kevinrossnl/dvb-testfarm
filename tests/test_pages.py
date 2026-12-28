# SPDX-License-Identifier: GPL-2.0-or-later
"""The pages fit together: every link works, and docs/proven.md says what the replays say."""

import ast
import re
import tomllib
from importlib.metadata import entry_points
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGES = sorted(
    path.relative_to(ROOT).as_posix()
    for folder in (ROOT, *(ROOT / name for name in ("docs", "media", "template")))
    for path in folder.glob("*.md")
)
PROVEN = (ROOT / "docs/proven.md").read_text(encoding="utf-8")
PROJECTS = {
    "openwebif": "OpenWebif",
    "autobouquetsmaker": "AutoBouquetsMaker",
    "satip-client": "satip-client",
    "ofgwrite": "ofgwrite",
}


def text_of(path):
    """Return a page without its examples."""
    return re.sub(r"^ *```.*?^ *```", "", path.read_text(encoding="utf-8"), flags=re.S | re.M)


def anchors(path):
    """Return what a link can point at, by the rules of GitHub."""
    titles = re.findall(r"^#+ (.+)$", text_of(path), re.MULTILINE)
    plain = (re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", title).lower() for title in titles)
    return {re.sub(r"[^\w\- ]", "", title).strip().replace(" ", "-") for title in plain}


@pytest.mark.parametrize("page", PAGES)
def test_links(page):
    wrong = []
    for link in re.findall(r"\]\(([^)\s]+)\)", text_of(ROOT / page)):
        if link.startswith("https://"):
            continue
        name, _, anchor = link.partition("#")
        target = (ROOT / page).parent / name if name else ROOT / page
        if not target.exists() or (anchor and anchor not in anchors(target)):
            wrong.append(link)
    assert wrong == []


@pytest.mark.parametrize("page", PAGES)
def test_files_that_are_named(page):
    """A page of the template is about the repository of the user."""
    if page.startswith("template/"):
        return
    folders = "docker|docs|examples|media|models|replays|src|template|tests|tools"
    named = re.findall(rf"(?<![\w/.])(?:{folders})/[\w./-]*\w", (ROOT / page).read_text("utf-8"))
    # Of the repository that docs/setup.md makes, and a word of opkg.
    inside = ("tests/test_first_run.py", "src/gz")
    # Two pages are about an example that is a repository by itself.
    examples = {"docs/your-plugin.md": "plugin", "docs/your-place.md": "own_place"}
    places = [ROOT, *([ROOT / "examples" / examples[page]] if page in examples else [])]
    wrong = [name for name in named if not any((place / name).exists() for place in places)]
    assert [name for name in wrong if name not in inside] == []


def test_nobody_is_told_to_install_from_pypi():
    """dvb-testfarm is not there, and somebody else could take that name."""
    paths = [ROOT / page for page in PAGES] + sorted((ROOT / "src").rglob("*.py"))
    wrong = [path for path in paths if "pip install dvb-testfarm" in path.read_text("utf-8")]
    assert wrong == []


def test_the_readme_names_every_page():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    pages = [page for page in PAGES if page.startswith("docs/")]
    assert len(pages) > 15
    assert [page for page in pages if f"({page})" not in readme] == []


def test_every_kind_of_place_is_explained():
    table = (ROOT / "docs/configuration.md").read_text(encoding="utf-8")
    kinds = [
        entry.name
        for entry in entry_points(group="dvb_testfarm.places")
        if entry.dist.name == "dvb-testfarm"
    ]
    assert "pc" in kinds
    assert [kind for kind in kinds if f"\n| `{kind}` |" not in table] == []


def test_the_list_of_changes_has_this_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    changes = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"\n## {project['version']}\n" in changes


# What was proven


def replay(path):
    """Return what a replay says about itself: (project and commit, kind of place)."""
    source = path.read_text(encoding="utf-8")
    command = re.search(r"python -m dvb_testfarm\.replay\s+(?:\\\s+)?(\S+)", source)
    if command is None:  # nothing to replay, as with a fault that nobody could repeat
        return None, None
    project, _, commit = command[1].rpartition(".commit=")
    change = f"{PROJECTS[project] if project else 'enigma2'} `{commit.rpartition('..')[2][:10]}`"
    needs = [
        node.value
        for statement in ast.parse(source).body
        if isinstance(statement, ast.Assign)
        and getattr(statement.targets[0], "id", "") == "pytestmark"
        for node in ast.walk(statement)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    assert needs, path.name
    places = {
        "kind=image": "image",
        "satip-client": "satip-client",
        "flash.pretend": "flash",
        "multiboot.image=openatv": "receiver",
        "receiver": "receiver",
    }
    return change, next((places[need] for need in needs if need in places), "pc")


def test_proven_says_what_the_replays_say():
    """A new replay needs a line there, and so does one that needs another place."""
    table = PROVEN.partition("## Proven\n")[2].partition("\n## ")[0]
    rows = {}
    for line in table.splitlines():
        if link := re.search(r"\| \[(t\d\d)\]\(\.\./replays/(\w+\.py)\) \| (.+)", line):
            change, where, not_shown = (cell.strip() for cell in link[3].strip(" |").split(" | "))
            assert not_shown, line
            assert link[2].startswith(f"{link[1]}_"), line
            rows[link[2]] = change, where
    rest = PROVEN.partition("## Not proven\n")[2].partition("\n## ")[0]
    receiver = PROVEN.partition("## On a real receiver\n")[2]
    there = dict(re.findall(r"\| \[t\d\d\w*\]\(\.\./replays/(\w+\.py)\) \| (.+?) \|", receiver))
    assert len(there) == 2  # "Two of the changes", and at the top too
    for name, change in there.items():
        assert change == replay(ROOT / "replays" / name)[0], name

    for path in sorted((ROOT / "replays").glob("t*.py")):
        if path.name in rows:
            assert rows.pop(path.name) == replay(path), path.name
        elif path.name in there:
            assert replay(path)[1] == "receiver", path.name
        else:
            assert f"(../replays/{path.name})" in rest, path.name
    assert rows == {}


def test_all_22_are_accounted_for():
    table = PROVEN.partition("## Proven\n")[2].partition("\n## ")[0]
    rest = PROVEN.partition("## Not proven\n")[2].partition("\n## ")[0]
    proven = re.findall(r"^\| [^|]+ \| \[(t\d\d)\]", table, re.MULTILINE)
    others = re.findall(r"^\| \[?(t\d\d)\b", rest, re.MULTILINE)

    assert sorted([*proven, *others]) == [f"t{number:02}" for number in range(1, 23)]
    assert f"**{len(proven)} of the 22 are proven**" in PROVEN
