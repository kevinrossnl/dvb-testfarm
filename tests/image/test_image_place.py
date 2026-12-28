# SPDX-License-Identifier: GPL-2.0-or-later
"""The place `image`, with a docker that only pretends."""

import pytest
from image_files import AFTER, INFO, program, root_file_system

PASS = "def test_it(dut): pass\n"
COMMIT = "@pytest.mark.dut('enigma2.commit=2222222')\n"
OPENATV = INFO.replace("distro='example'", "distro='openatv'")


def no_result(result, text):
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*= no result =*", f"*test_it: error: {text}"])


def version(**more):
    found = {"commit": AFTER, "python": {}, "left_out": [], "needs_build": [], **more}
    return {"commits": {"2222222": found}}


def test_what_is_in_the_result(image):
    result = image.run("def test_it(dut): assert 0\n")

    result.stdout.fnmatch_lines(
        [
            "version: 1.2",
            "commit: 0123abcdef",
            "image: example 1.2 20260102 example4k",
            "python: 3.13.1",  # from the program itself, not from what the image says
            "shell: /bin/example version 5.3",
            "*not tested: the kernel, the drivers and the hardware of the receiver",
            "a line of enigma2",
        ]
    )


def test_an_image_that_does_not_say_what_it_is(image):
    image.answers(info="distro='example'")

    result = image.run("def test_it(dut): assert 0\n")

    result.stdout.fnmatch_lines(["image: example ? ? ?", "python: 3.13.1"])


def test_how_a_container_starts(image):
    image.settings(cpus=3)
    image.run(PASS).assert_outcomes(passed=1)

    (create,) = image.calls("create")
    words = create.split()
    for option in ("--rm", "--network=none", "--cap-drop=ALL", "--cpus=3"):
        assert option in words
    for word in ("--privileged", "--cap-add", "--volume", "-v", "--mount", "--device"):
        assert not any(found.partition("=")[0] == word for found in words)
    assert image.containers == []


def test_the_image_is_brought_in_once(image):
    image.run(PASS + "def test_again(dut): pass\n").assert_outcomes(passed=2)
    image.pytester.runpytest_subprocess().assert_outcomes(passed=2)
    assert len(image.calls("import")) == len(image.calls("build")) == 1

    image.zip({"example/rootfs.tar.bz2": root_file_system(), "more": b"another image"})
    image.pytester.runpytest_subprocess().assert_outcomes(passed=2)
    assert len(image.calls("import")) == len(image.calls("build")) == 2


@pytest.mark.parametrize("compression", ["", "gz", "bz2", "xz"])
def test_a_tar_file(image, compression):
    image.file.write_bytes(root_file_system(compression=compression))

    image.run(PASS).assert_outcomes(passed=1)


@pytest.mark.parametrize(
    ("files", "text"),
    [
        ({"example/rootfs.ubi": b"ubi"}, "example_usb.zip must hold one rootfs.tar, *ubi*"),
        ({"rootfs.tar": root_file_system(8, "")}, "example_usb.zip is for MIPS; only 32-bit ARM*"),
        ({"rootfs.tar": root_file_system(1000, "")}, "example_usb.zip is for an unknown*"),
        ({"rootfs.tar.bz2": b"BZh9 broken"}, "settings.file: is not an image that can be read*"),
        ({"rootfs.tar": program(40)}, "settings.file: is not an image that can be read*"),
    ],
)
def test_a_file_that_does_not_work(image, files, text):
    image.zip(files)

    no_result(image.run(PASS), text)
    assert image.calls("import") == []


@pytest.mark.parametrize(
    ("settings", "text"),
    [
        ({"file": None}, "settings.file: is missing*"),
        ({"file": "no/such/file"}, "settings.file: cannot read the image: *"),
        ({"cpus": 0}, "settings.cpus: must be 1 or more"),
    ],
)
def test_mistakes_in_the_settings(image, settings, text):
    image.settings(**settings)

    no_result(image.run(PASS), text)


@pytest.mark.parametrize("command", ["import", "build", "create"])
def test_docker_that_fails(image, command):
    image.answers(fail={command: "the reason of docker"})

    result = image.run(PASS + "def test_again(dut): pass\n")

    no_result(result, f"docker {command} failed: the reason of docker")
    assert len(image.calls(command)) == (2 if command == "create" else 1)


def test_a_computer_that_cannot_run_the_programs(image):
    image.answers(start="exec /bin/sh: exec format error")

    no_result(image.run(PASS), "Docker on this computer cannot run programs for linux/arm/v7*")


@pytest.mark.parametrize(
    ("need", "why"),
    [
        ("tuners>=1", "there is no tuner in a container"),
        ("satellite.position=19.2E", "there is no tuner in a container"),
        ("kernel", "a container uses the kernel of this computer, *"),
        ("drivers", "a container uses the kernel of this computer, *"),
    ],
)
def test_what_a_container_cannot_do_is_skipped_with_the_reason(image, need, why):
    result = image.run(f"@pytest.mark.dut('{need}')\n{PASS}", "-rs")

    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines([f"*image: does not offer {need} ({why})"])
    assert image.calls("create") == []


def test_what_is_only_missing_has_no_reason(image):
    result = image.run(f"@pytest.mark.dut('power')\n{PASS}", "-rs")

    result.stdout.fnmatch_lines(["*image: does not offer power"])


def test_commit(image):
    image.answers(info=OPENATV, **version(python={"skin.py": "M", "Plugins/Other/plugin.py": "M"}))

    result = image.run(COMMIT + "def test_it(dut): assert 0\n")

    result.stdout.fnmatch_lines(
        [f"commit: {AFTER}", "files as in that commit*: 1", "  skin.py", "not in this image*: 1"]
    )
    (build,) = image.calls("build")
    assert "--target=commit" in build and "REVISION=2222222" in build


def test_commit_with_c_plus_plus(image):
    image.answers(info=OPENATV, **version(needs_build=["lib/base/file.cpp"]))

    result = image.run(COMMIT + PASS)

    no_result(result, f"commit {AFTER} cannot be tested in an image, *: lib/base/file.cpp")
    assert image.containers == []


def test_two_commits(image):
    result = image.run("@pytest.mark.dut('enigma2.commit=3333333')\n" + COMMIT + PASS)

    no_result(result, "the test asks for more than one commit: 2222222, 3333333")


def test_what_is_not_a_commit_is_not_offered(image):
    result = image.run(f"@pytest.mark.dut('enigma2.commit=main')\n{PASS}", "-rs")

    result.stdout.fnmatch_lines(["*does not offer enigma2.commit=main"])


def test_restart(image):
    image.run("def test_it(dut): dut.restart(); dut.restart()\n").assert_outcomes(passed=1)

    calls = (image.home / "journal.txt").read_text().splitlines()
    assert calls.count("started again") == 2


def test_enigma2_that_does_not_end(image):
    result = image.run(
        """
def test_it(dut):
    with pytest.raises(TimeoutError, match="the end of enigma2"):
        dut.wait_for_the_end(timeout=0.2)
"""
    )

    result.assert_outcomes(passed=1)


def test_files(image):
    image.run(
        """
def changed(before, after):
    return {path for path in before | after if before.get(path) != after.get(path)}

def test_it(dut):
    dut.write("a", b"one")
    first = dut.files()
    assert "/a" in first and not any(path.startswith("/opt/dvb-testfarm/") for path in first)
    dut.write("a", b"one")
    assert changed(first, dut.files()) == set()
    dut.write("a", b"two")
    assert changed(first, dut.files()) == {"/a"}
    dut.run(["ln", "-s", "a", "b"])
    dut.run(["chmod", "700", "tmp"])
    assert changed(first, dut.files()) == {"/a", "/b", "/tmp"}
"""
    ).assert_outcomes(passed=1)


def test_files_when_docker_fails(image):
    image.answers(fail={"export": "the reason of docker"})

    no_result(image.run("def test_it(dut): dut.files()\n"), "docker export failed*")


def test_info_is_read_as_text_only(image):
    """What an image says about itself is not run."""
    image.answers(info=INFO + "evil='$(touch /tmp/x)'\nodd=it's\n")

    image.run(PASS).assert_outcomes(passed=1)


# With or without enigma2


def test_picture(image):
    result = image.run(
        """
import zlib

def test_it(dut):
    picture = dut.picture()
    assert picture.startswith(b"\\x89PNG") and picture[16:24] == bytes((0, 0, 0, 2, 0, 0, 0, 1))
    size = int.from_bytes(picture[33:37], "big")
    assert zlib.decompress(picture[41 : 41 + size]) == bytes((0, 255, 0, 0, 0, 0, 255))
"""
    )

    result.assert_outcomes(passed=1)


def test_only_files(image):
    image.settings(enigma2=False)

    result = image.run(
        """
@pytest.mark.dut("files", "opkg")
def test_it(dut):
    assert dut.run(["test", "-e", "opt/dvb-testfarm/without-enigma2"]).code == 0
    assert dut.enigma2 is False

@pytest.mark.dut("enigma2.python")
def test_inside(dut): pass

@pytest.mark.dut("enigma2.commit=2222222")
def test_commit(dut): pass
""",
        "-rs",
    )

    result.assert_outcomes(passed=1, skipped=2)
    result.stdout.fnmatch_lines_random(
        ["*does not offer enigma2.python (devices.yaml says `enigma2: false`)"]
    )
    (build,) = image.calls("build")
    assert "--target=files-only" in build


@pytest.mark.parametrize("draws", ["True", "False"])
def test_an_enigma2_that_draws_with_opengl(image, draws):
    image.zip({"rootfs.tar": root_file_system(info=f"e2egl={draws}\n")})

    image.run(PASS).assert_outcomes(passed=1)

    (build,) = image.calls("build")
    assert ("--build-arg=GLES=mesa" in build) == (draws == "True")


def test_pretended_tuner(image):
    result = image.run("@pytest.mark.dut('pretend-tuner')\ndef test_it(dut): assert 0\n")

    result.stdout.fnmatch_lines(["pretend-tuner.commit: abc"])
    assert len(image.calls("build")) == 2


def test_variant(image):
    image.answers(info=INFO.replace("'example'", "'openpli'"), **version())
    image.settings(variant="openpli")

    image.run(COMMIT + "@pytest.mark.dut('enigma2.variant=openpli')\n" + PASS).assert_outcomes(
        passed=1
    )

    (build,) = image.calls("build")
    assert "--build-arg=REPOSITORY=OpenPLi/enigma2" in build


@pytest.mark.parametrize(
    ("settings", "text"),
    [
        ({"variant": "openvix"}, "settings.variant is openvix, but the image says that it is *"),
        ({}, "without settings.variant this is openatv, but the image says that it is example"),
    ],
)
def test_the_wrong_variant(image, settings, text):
    image.answers(**version())
    image.settings(**settings)

    no_result(image.run(COMMIT + PASS), text)


def test_a_commit_of_an_image_without_a_known_repository(image):
    image.settings(variant="example")

    image.run(COMMIT + PASS).assert_outcomes(skipped=1)
