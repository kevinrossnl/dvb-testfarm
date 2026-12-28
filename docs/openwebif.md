# OpenWebif

OpenWebif is the web interface of enigma2. A test can call it and look at the
answer, and at what the call did in enigma2.

```python
import pytest

from dvb_testfarm.connect.openwebif import OpenWebif


@pytest.mark.dut("openwebif", impact="safe")
def test_about(dut):
    answer = OpenWebif(dut).get("/api/about")

    assert answer.status == 200
    assert answer.json()["info"]["model"] == "PC"
```

| Call | Does |
|---|---|
| `get("/api/zap", sRef="1:0:1:...")` | Sends a GET. The arguments are encoded as `encodeURIComponent` in a browser does |
| `post("/api/saveconfig", key="...", value="")` | The same with a POST; the arguments go in the address, as the pages of OpenWebif do |

The answer has `status`, `headers` (names in lower case), `body` (bytes), `text`
and `json()`. A page with an error is an answer too, so check `status`. Without
any answer the test fails with `NoAnswer`. The first call waits up to 60 seconds
until OpenWebif has started.

The call is made on the device itself, with `dut.run`. So it needs no open port
and no password, but the device must have Python. Whether you are allowed in
from another computer is not tested this way.

## On a receiver

In a [safe test on a receiver](receiver.md) only calls that surely change nothing go through:
the `/api/` and `/web/` pages that just read, such as `about`, `timerlist` or `epgservice`, and
`powerstate` and `vol` without arguments. All others raise `PermissionError`, because a GET can
change something as well. That includes the pages of plugins, for nobody here knows
what those do. Give the test `impact="reversible"` for them.

## On the pc

The place `pc` puts OpenWebif next to enigma2 for a test that asks for it, and
only for that test:

| Need | You get |
|---|---|
| `openwebif` | One recent commit of OpenWebif |
| `openwebif.commit=14d72bec` | That commit; `^` and `~3` work as for enigma2 |

enigma2 is not built again for it. The files come from the source of OpenWebif
and are installed as its own package does it. The first time takes some seconds
and an internet connection.

There is no tuner and no channel, so requests about those have little to say.
AutoTimer and other plugins that OpenWebif works with are not there either.

## What this does not test

Only the server: what OpenWebif does with a request. The JavaScript in its pages
runs in a browser, and there is no browser here. A commit that changes both can
pass while the page is still wrong. Say so in the test, as the files `t05` and
`t06` in `replays` do.
