# SPDX-License-Identifier: GPL-2.0-or-later
"""What counts as an error in a log, and what is the same error."""

import pytest

from dvb_testfarm.logs import errors, findings


@pytest.mark.parametrize(
    "line",
    [
        "Fatal Python error: Aborted",
        "terminate called after throwing an instance of 'std::out_of_range'",
        "*** stack smashing detected ***: terminated",
        "free(): invalid pointer",
        "double free or corruption (out)",
        "Illegal instruction (core dumped)",
        "qemu: uncaught target signal 11 (Segmentation fault) - core dumped",
        "==12==ERROR: AddressSanitizer: heap-use-after-free on address 0x60",
        "Unable to handle kernel NULL pointer dereference at virtual address 00000008",
    ],
)
def test_the_end_of_a_program(line):
    assert [found.message for found in findings({"log": f"fine\n{line}\nfine\n"})] == [line]


@pytest.mark.parametrize(
    "line",
    [
        "GET /error.html 200",
        "0 errors, 0 warnings",
        "[Example] no error",
        "loaded the module core",
        "set the signal strength to 11",
    ],
)
def test_an_ordinary_line(line):
    assert findings({"log": line}) == []


def test_the_same_message_with_other_numbers_is_one():
    text = "a[12]: segfault at 7f3a ip 00b6f1\na[345]: segfault at 9b2c ip 00b6f2\n"

    assert errors({"kernel": text}) == [
        "new error in kernel: a[12]: segfault at 7f3a ip 00b6f1 (2 times)"
    ]


def test_a_known_number_does_not_hide_another():
    text = "I/O error, dev sr0, sector 1\nI/O error, dev sr0, sector 2\n"

    assert errors({"kernel": text}, [("*sector 1", "#1")]) == [
        "new error in kernel: I/O error, dev sr0, sector 2"
    ]
