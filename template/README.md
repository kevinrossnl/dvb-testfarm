# My testfarm

Tests for enigma2 with [dvb-testfarm](https://github.com/kevinrossnl/dvb-testfarm).
**Keep this repository private:** it holds the addresses of your devices, and the
reports of your rounds.

```sh
./round.sh                                    # one round
./round.sh -k menus                           # with any option of pytest
./round.sh nightly run every-night            # a round of rounds.yaml
.venv/bin/python -m dvb_testfarm.check        # is everything ready?
```

The report is `out/report.html`.

| File | What it is |
|---|---|
| `devices.yaml` | Your devices |
| `rounds.yaml` | Rounds over several devices, by hand or at a fixed time |
| `tests/` | Your tests; they run in every round |
| `replays/` | Tests that show what one commit repaired; you start them yourself |
| `requirements.txt` | The version of dvb-testfarm. To update, change only the version |
| `known_hosts` | The host keys of your receivers, for a round in CI |
| `round.sh` | One round, the same for you and for CI |
| `.github/`, `.forgejo/` | When a round starts: by hand, after a push and every night. On a receiver by hand only |
