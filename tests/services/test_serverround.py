# SPDX-License-Identifier: GPL-2.0-or-later
"""The round of servers: which lists it takes, and what it says about every client."""

import json

import pytest

from dvb_testfarm import serverround
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.serverround import (
    Verdict,
    channel_of_vdr,
    differences,
    groups,
    guide_of_vdr,
    lists_in,
    main,
    origin,
)
from dvb_testfarm.services.tvheadend import Channel, Programme, read_list

# Which lists


@pytest.fixture
def lists(tmp_path):
    for name in (
        "dvbv5/README.md dvbv5/SHA256SUMS dvbv5/dvbv5.tar.gz dvbv5/dvb-s/Example-1.0E"
        " dvbv5/dvb-c/nl-One dvbv5/dvb-t/nl-One dvbv5/dvb-c/de-Two"
        " vdr/README.md vdr/SHA256SUMS vdr/dvb-c/nl-One.conf vdr/dvb-s/Example-1.0E.conf"
    ).split():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    return tmp_path


def names(paths):
    return [path.name for path in paths]


def test_the_lists_of_a_client(lists):
    assert names(lists_in(lists, "tvheadend")) == ["de-Two", "nl-One", "Example-1.0E", "nl-One"]
    assert names(lists_in(lists, "vdr")) == ["nl-One.conf", "Example-1.0E.conf"]


def test_a_choice_of_lists(lists):
    """One pattern is for all clients, though their files have other names."""
    assert names(lists_in(lists, "tvheadend", ["nl-*", "*1.0E"])) == [
        "nl-One",
        "Example-1.0E",
        "nl-One",
    ]
    assert names(lists_in(lists, "vdr", ["*1.0E"])) == ["Example-1.0E.conf"]


@pytest.mark.parametrize("only", [["be-*"], ["nl-*", "be-*"]])
def test_a_choice_without_lists_is_a_mistake(lists, only):
    """Otherwise a typing error looks like a good round."""
    with pytest.raises(ValueError, match="no lists .*be-"):
        lists_in(lists, "tvheadend", only)


def test_groups_have_no_name_twice(lists):
    """A name is that of a network in TVHeadend."""
    paths = lists_in(lists, "tvheadend")
    found = groups(paths, 3)
    assert [names(group) for group in found] == [["de-Two", "nl-One", "Example-1.0E"], ["nl-One"]]
    assert [len(group) for group in groups(paths, 2)] == [2, 2]


def test_the_list_that_a_mux_comes_from(tmp_path):
    """Among a thousand lists a mux alone says too little."""
    block = "[CHANNEL]\nDELIVERY_SYSTEM = DVBC/ANNEX_A\nFREQUENCY = {}\nSYMBOL_RATE = 6875000\n"
    paths = [tmp_path / name for name in ("nl-One", "nl-Two", "nl-Three")]
    for path, frequency in zip(paths, (114000000, 122000000, 122000000), strict=True):
        path.write_text(block.format(frequency))
    (mux,) = read_list(paths[1].read_text()).muxes
    assert origin(mux, paths) == "nl-Two, nl-Three"


# What VDR says, in the same words as TVHeadend


def test_a_channel_of_vdr():
    line = "Zigö;Example:11494:HC23M5O35P0S1:S19.2E:22000:256=2:257=@3:0:0:102:8:7:0"
    assert channel_of_vdr(line) == Channel("Zigö", 102, 7, 8)
    assert channel_of_vdr("11494 H;Example:11494:HC23M5S1:S19.2E:22000:0:0:0:0:1:0:0:0") is None


def test_the_guide_of_vdr():
    lines = (
        "C S19.2E-8-7-1 First|E 1 1000 1800 4E 0|T News|S Short|e|E 2 2800 600 4E 0|T Weather|e|c"
        "|C S19.2E-8-7-2 Zigö|E 1 1000 1800 4E 0|T A film|e|c|End of EPG data"
    ).split("|")
    assert guide_of_vdr(lines) == [
        Programme("First", 1000, 2800, "News"),
        Programme("First", 2800, 3400, "Weather"),
        Programme("Zigö", 1000, 2800, "A film"),
    ]


def test_differences():
    one, two = Channel("One", 1, 1, 1), Channel("Two", 2, 1, 1)
    assert differences([one, two], [two, one]) == []
    assert differences([one, two], [two]) == [f"missing: {one}"]
    assert differences([one], [one, two]) == [f"too many: {two}"]


# The outcome of every client


class Client:
    """A client that only pretends. `ends` says how each of its checks goes."""

    def __init__(self, **ends):
        self.ends = ends
        self.released = False

    def __call__(self, name, options):
        self.name = name
        return self

    def __enter__(self):
        if error := self.ends.get("start"):
            raise error
        return self

    def __exit__(self, *problem):
        self.released = True

    def checks(self):
        def make(end):
            def check():
                if isinstance(end, BaseException):
                    raise end
                return end

            return check

        return [(name, make(end)) for name, end in self.ends.items() if name != "start"]


def run(monkeypatch, capsys, *words, **clients):
    monkeypatch.setattr(serverround, "CLIENTS", clients)
    code = main(["lists", *words])
    return code, capsys.readouterr().out


def test_every_client_has_its_own_outcome(monkeypatch, capsys):
    good, bad = Client(lists="3 lists"), Client(lists=AssertionError("1 missing"), signal="fine")
    code, out = run(monkeypatch, capsys, good=good, bad=bad)

    assert code == 1
    rows = [line.split("|")[1:-1] for line in out.splitlines() if line.startswith("| ")]
    assert [[cell.strip() for cell in row] for row in rows[1:]] == [
        ["good", "lists", "passed", "3 lists"],
        ["bad", "lists", "failed", "1 missing"],
        ["bad", "signal", "passed", "fine"],
    ]
    assert good.released and bad.released


def test_all_passed(monkeypatch, capsys):
    assert run(monkeypatch, capsys, one=Client(lists="1 list"))[0] == 0


def test_a_client_that_does_not_start(monkeypatch, capsys):
    """The fault is not in the lists, and the other client goes on."""
    broken = Client(start=NoResult(Reason.ERROR, "no Docker"))
    code, out = run(monkeypatch, capsys, broken=broken, good=Client(lists="1 list"))
    assert code == 2
    assert "| no result | " in out and "no Docker" in out and "| 1 list" in out


def test_a_choice_of_clients(monkeypatch, capsys):
    code, out = run(
        monkeypatch, capsys, "--client", "one", one=Client(lists="1 list"), two=Client(lists="2")
    )
    assert code == 0 and "two" not in out


def test_an_unknown_client(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run(monkeypatch, capsys, "--client", "three", one=Client())


def test_the_outcome_as_json(monkeypatch, capsys, tmp_path):
    path = tmp_path / "round.json"
    run(monkeypatch, capsys, "--json", str(path), one=Client(lists=AssertionError("a\nb")))
    assert json.loads(path.read_text()) == [
        {"client": "one", "check": "lists", "outcome": "failed", "detail": "a b"}
    ]
    assert Verdict("one", "lists", "failed", "a b") == Verdict(**json.loads(path.read_text())[0])


def test_ctrl_c_ends_the_round(monkeypatch, capsys):
    stopped, next_one = Client(lists=KeyboardInterrupt()), Client(lists="1 list")
    with pytest.raises(KeyboardInterrupt):
        run(monkeypatch, capsys, one=stopped, two=next_one)
    assert stopped.released and not next_one.released
