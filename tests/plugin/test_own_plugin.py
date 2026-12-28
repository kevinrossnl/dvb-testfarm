# SPDX-License-Identifier: GPL-2.0-or-later
"""What becomes of a folder, a commit and a package."""

import io
import tarfile

import pytest

from dvb_testfarm.outcome import NoResult
from dvb_testfarm.own_plugin import OwnPlugin
from dvb_testfarm.services.packages import Package, ar, archive

from .conftest import HOME


def files_of(found):
    with tarfile.open(fileobj=io.BytesIO(found.content)) as tar:
        return {
            member.name: tar.extractfile(member).read() if member.isfile() else member.linkname
            for member in tar
        }


def own(path, at="Extensions/Example"):
    return OwnPlugin({"plugin": str(path)} | ({"plugin_at": at} if at else {}))


def test_no_plugin():
    plugin = OwnPlugin({})

    assert (plugin.get(), plugin.properties(), plugin.commits) == (None, {}, ())


def test_folder(tmp_path):
    (tmp_path / "plugin.py").write_text("one")
    (tmp_path / "plugin.py").chmod(0o600)
    (tmp_path / "tool").write_text("two")
    (tmp_path / "tool").chmod(0o700)
    (tmp_path / "locale/nl").mkdir(parents=True)
    (tmp_path / "locale/nl/a.mo").write_bytes(b"\0")
    (tmp_path / "link").symlink_to("tool")
    for left_out in ("__pycache__", ".git", ".venv"):
        (tmp_path / left_out).mkdir()
        (tmp_path / left_out / "x").touch()

    found = own(tmp_path).get()

    assert files_of(found) == {
        f"{HOME}/plugin.py": b"one",
        f"{HOME}/tool": b"two",
        f"{HOME}/locale/nl/a.mo": b"\0",
        f"{HOME}/link": "tool",
    }
    with tarfile.open(fileobj=io.BytesIO(found.content)) as tar:
        modes = {member.name.rpartition("/")[2]: member.mode for member in tar}
        assert (modes["plugin.py"], modes["tool"]) == (0o644, 0o755)
        assert all((member.uid, member.gid) == (0, 0) for member in tar)
    assert found.commit is None


def test_folder_with_the_layout_of_a_receiver(tmp_path):
    for name in (f"{HOME}/plugin.py", "etc/example.conf", "tests/test_it.py", "README.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()

    assert set(files_of(own(tmp_path, at=None).get())) == {f"{HOME}/plugin.py", "etc/example.conf"}


def test_a_commit(repository):
    first = repository.commit(plugin="one", removed="x")
    (repository.path / "src/removed.py").unlink()
    second = repository.commit(plugin="two")
    repository.write(plugin="three")
    plugin = own(repository.path / "src")

    for revision, commit, files in (
        (f"{second[:7]}^", first, {"plugin.py": b"one", "removed.py": b"x"}),
        (second[:7], second, {"plugin.py": b"two"}),
        (None, f"{second}+changes", {"plugin.py": b"three"}),
    ):
        found = plugin.get(revision)
        assert found.commit == commit
        assert files_of(found) == {f"{HOME}/{name}": data for name, data in files.items()}
    assert repository.git("status", "--porcelain") == "M src/plugin.py"


def test_changes_elsewhere_in_the_repository_do_not_count(repository):
    commit = repository.commit(plugin="one")
    (repository.path / "README.md").touch()

    assert own(repository.path / "src").get().commit == commit


def test_in_a_hook_of_another_repository(repository, monkeypatch):
    commit = repository.commit(plugin="one")
    monkeypatch.setenv("GIT_DIR", "/no/such/repository")

    assert own(repository.path / "src").get().commit == commit


@pytest.mark.parametrize("old", [False, True])
def test_package(tmp_path, old):
    package = Package(
        "example",
        "1.2",
        {f"/{HOME}/plugin.py": b"one"},
        depends="python3-x",
        scripts={"postinst": "exit 1"},
    )
    path = tmp_path / package.file
    path.write_bytes(package.data)
    if old:  # an outer layer of tar instead of ar
        with tarfile.open(path, "w:gz") as tar:
            for name, data in (
                ("./control.tar.gz", archive({"control": b"Version: 1.2\n"})),
                ("./data.tar.gz", archive({f"{HOME}/plugin.py": b"one"})),
            ):
                member = tarfile.TarInfo(name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))

    found = own(path, at=None).get()

    assert files_of(found) == {f"{HOME}/plugin.py": b"one"}
    assert found.about[0] == "plugin: example_1.2_all.ipk, version 1.2"
    if not old:
        assert "python3-x" in found.about[1] and "postinst" in found.about[2]


def problem(plugin, revision=None):
    with pytest.raises(NoResult) as error:
        plugin.get(revision)
    return error.value.detail


def test_mistakes(tmp_path, repository):
    (tmp_path / "text").write_text("not a package")
    (tmp_path / "half.ipk").write_bytes(ar({"debian-binary": b"2.0\n"}))
    bad = {"control.tar.gz": archive({"control": b""}), "data.tar.zst": b"\x28\xb5\x2f\xfd"}
    (tmp_path / "other.ipk").write_bytes(ar(bad))
    repository.commit(plugin="one")
    source = repository.path / "src"

    assert "cannot read" in problem(own(tmp_path / "none"))
    assert "cannot read text" in problem(own(tmp_path / "text", at=None))
    assert "has no control.tar" in problem(own(tmp_path / "half.ipk", at=None))
    assert "cannot read data.tar.zst" in problem(own(tmp_path / "other.ipk", at=None))
    assert "leave out `plugin_at`" in problem(own(tmp_path / "half.ipk"))
    assert "`plugin_at: Extensions/Example`" in problem(own(source, at=None))
    assert "has no plugin.py" in problem(own(repository.path))
    assert "must be like Extensions/Example" in problem(own(source, at="../Example"))
    assert "is missing" in problem(OwnPlugin({"plugin_at": "Extensions/Example"}))
    assert "does not know commit 1234567" in problem(own(source), "1234567")
    assert "a package has no commits" in problem(own(tmp_path / "half.ipk"), "1234567")
