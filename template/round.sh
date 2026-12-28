#!/bin/sh
# One round: build the environment from this repository, look whether everything
# is ready, run the tests. GitHub, Forgejo and you all use this script.
#
#   ./round.sh [options of pytest]
#   ./round.sh nightly run NAME      a round of rounds.yaml, over several devices
#
# In CI this comes from the secrets of the platform. It may be missing:
#   TESTFARM_SSH_KEY    the key that logs in to your receivers
set -eu
cd "$(dirname "$0")"

# The environment belongs to requirements.txt. Another version: a new environment.
if ! cmp -s requirements.txt .venv/requirements.txt; then
  rm -rf .venv
  python3 -m venv .venv
  .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt
  cp requirements.txt .venv/requirements.txt
fi

# An existing key is never replaced, and what is written here is removed again.
written=
trap '[ -z "$written" ] || rm -f "$written"' EXIT
trap 'exit 130' INT TERM
if [ -n "${TESTFARM_SSH_KEY:-}" ] && [ ! -e ~/.ssh/testfarm ]; then
  mkdir -p ~/.ssh
  written=~/.ssh/testfarm
  (umask 077 && printf '%s\n' "$TESTFARM_SSH_KEY" >~/.ssh/testfarm)
  [ -e ~/.ssh/testfarm-known-hosts ] || cp known_hosts ~/.ssh/testfarm-known-hosts
fi
unset TESTFARM_SSH_KEY

# A part that is wrong does not stop the round: a test may not need it.
.venv/bin/python -m dvb_testfarm.check || true
echo
if [ "${1:-}" = nightly ]; then
  shift
  .venv/bin/python -m dvb_testfarm.nightly "$@"
else
  .venv/bin/python -m pytest "$@"
fi
