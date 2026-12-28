# SPDX-License-Identifier: GPL-2.0-or-later
"""Kodi as a client of TVHeadend: how it starts, and how it is asked."""

import importlib.util
import json
import socketserver
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from dvb_testfarm.clients.kodi import Kodi, in_seconds
from dvb_testfarm.outcome import NoResult

RECIPE = Path(__file__).resolve().parents[2] / "docker/clients/kodi"
SERVER = SimpleNamespace(container="tvheadend-1", receiver=False)


@pytest.fixture(scope="module")
def inside():
    """The program in the container."""
    spec = importlib.util.spec_from_file_location("kodi_inside", RECIPE / "kodi.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Asking Kodi


@pytest.fixture
def ask(inside, monkeypatch):
    """Ask a Kodi that only pretends. Real ones tell what happens in between."""

    class Player(socketserver.StreamRequestHandler):
        def handle(self):
            asked = json.loads(self.request.recv(65536))
            news = {"jsonrpc": "2.0", "method": "Player.OnPlay", "params": {"a": "}{"}}
            good = asked["method"] == "Good"
            answer = {"result": asked["params"]} if good else {"error": {"message": "no such"}}
            data = json.dumps(news) + json.dumps({"id": 1, **answer})
            for at in range(0, len(data), 7):  # it comes in pieces
                self.wfile.write(data[at : at + 7].encode())
                self.wfile.flush()

    with socketserver.TCPServer(("127.0.0.1", 0), Player) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        monkeypatch.setattr(inside, "PORT", server.server_address[1])
        yield inside.call
        server.shutdown()


def test_an_answer_between_the_news(ask):
    assert ask("Good", {"name": "Zigö"}) == {"name": "Zigö"}


def test_a_refusal(ask, inside):
    with pytest.raises(inside.Refused, match="Bad: no such"):
        ask("Bad", {})


def test_the_program_only_works_in_a_container(inside, monkeypatch):
    monkeypatch.setattr(inside, "in_container", lambda: False)
    with pytest.raises(SystemExit, match="belongs in a container"):
        inside.main("serve")


# From the start to the end, with a docker that pretends


def test_it_shares_the_network_of_tvheadend(docker):
    docker.answer(greeting="ready")
    with Kodi(SERVER, name="example") as kodi:
        (create,) = docker.calls("create")
        assert "--name=example-" in create and "--cap-drop=ALL" in create
        assert "--network=container:tvheadend-1" in create and "--publish" not in create
        assert kodi.container.name == docker.containers[0].name
    assert docker.containers == []


def test_it_is_gone_after_a_failure(docker):
    docker.answer(greeting="ready")
    with pytest.raises(ZeroDivisionError), Kodi(SERVER):
        raise ZeroDivisionError
    assert docker.containers == []


def test_kodi_that_does_not_start(docker):
    docker.answer(greeting="failed: no screen")
    with pytest.raises(NoResult, match="Kodi did not start: failed: no screen"), Kodi(SERVER):
        pass
    assert docker.containers == []


def test_it_needs_a_tvheadend_in_a_container():
    with pytest.raises(ValueError, match="in a container"), Kodi(SimpleNamespace(container=None)):
        pass


@pytest.mark.parametrize(
    "text, seconds", [("00:05", 5), ("-00:01", -1), ("1:02:03", 3723), ("", None), ("Zigö", None)]
)
def test_the_clock_of_kodi(text, seconds):
    assert in_seconds(text) == seconds
