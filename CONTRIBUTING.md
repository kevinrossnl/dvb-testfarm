# Contributing

## Set up

You need git and Python 3.11 or newer. On Debian and Ubuntu also `python3-venv`.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
```

## Before you push

Run the same checks as GitHub does:

```sh
ruff format
ruff check
CI=1 pytest -n auto
python tools/privacy_check.py
```

The tests take about ten minutes on two cores. With one folder, such as
`CI=1 pytest tests/core`, it is seconds to minutes. GitHub divides them over a few computers;
`--part 1/4` runs what one of those does.

Many tests use a receiver that pretends, once with the shell of your computer and once with
busybox. Without a busybox that fits they are left out, and pytest counts them as skipped. That of
Debian and Ubuntu does not fit. This gets the one GitHub uses, with Docker:

```sh
name=$(docker create busybox:1.37.0-musl)
docker cp "$name:/bin/busybox" .venv/bin/busybox
docker rm "$name"
```

Leave out `CI=1` to run the tests that need Docker too. They build enigma2 and download a lot, so
the first time a line can stand still for many minutes, and nothing says why. One file at a time
is easier, for example `pytest tests/pc/test_real_docker.py`.

`tools/privacy_check.py` reads the whole history, so it needs a clone without `--depth`.

## Open a pull request

Nobody pushes to `main`, the maintainer neither. Every change goes through a pull request:

1. Fork the repository, and make a branch from the newest `main`.
2. Make one change, with its test. The title says what changes, in one short sentence.
3. Run the checks above, push the branch to your fork, and open a pull request against `main`. Say
   what it changes and why, and on which device or image you tried it.
4. Wait for **All checks**. That one is green only when all others are. The checks of
   a pull request from outside start when the maintainer has looked at it.
5. Is something red? Repair it, and push again to the same branch. That stops the old checks and
   starts new ones.

The maintainer reads it and merges it, as one commit or with the commits as they are.

Every change comes with a test. Write the test first and see it fail. Somebody who uses
dvb-testfarm notices it? Then add a line to `CHANGELOG.md`. A new file in `replays` also gets
a line in `docs/proven.md`.

Do you want to know first whether a change fits? Open an issue with a question.

## Words we use

- In code a receiver is a `device`. In a test it is the `dut`, the device under
  test. The check refuses the usual nickname for a receiver, but accepts
  ordinary technical terms that contain it, such as `toolbox` or `checkbox`.
- Everything is in English: code, documentation and commit messages.

## The privacy check

Test set-ups are full of things that belong to one household: addresses, names
of rooms and people, host names. None of that goes into this repository, and
git never forgets. `tools/privacy_check.py` therefore reads

- every file, including new files that are not committed yet;
- every old version of every file, on all branches and tags;
- the author, committer and message of every commit and annotated tag;
- the names of files, branches and tags.

It refuses what has a form of its own: network, hardware and e-mail addresses, names of hosts
on a home network, keys, logins in an address, passwords, and home folders. It says where the
match is, not what it is. Look up the line yourself.

It cannot know the names of your people, rooms and hosts, and says so in a note. Nor is there a
list of them here, not even as hashes: the hash of a common word is guessed within a minute. Keep
a list of your own outside this repository, for example in the private one with your devices, and
name it in `DVB_TESTFARM_WORDS` or with `--words FILE`. Make a line for it with
`python tools/privacy_check.py --hash private`; type the word, press Enter and Ctrl-D.

These are always fine:

- addresses from `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24` and
  `2001:db8::/32`, and the computer itself (`127.0.0.1`, `::1`, `0.0.0.0`);
- hardware addresses like `00:00:5e:00:53:01` and `02:00:00:00:00:01`, and hosts like
  `tv.example.local`;
- e-mail addresses at `example.com`, and logins in an address there;
- a password with `example` or `hunter2` in it;
- the noreply address GitHub gives you. Your commits must use it:

```sh
git config user.email "YOUR-LOGIN@users.noreply.github.com"
```

A match in a commit stays a match after a later commit removes it. As long as
you have not pushed, rewrite the commit. If you have, tell the maintainer.

Of images and other binary files it only sees the name and the readable pieces. It names them;
look at them yourself before you add them. It finds no phone numbers, streets, or words that are
split over two lines.

## What not to add

No receiver images, drivers, recordings, keys or other closed files. For every
test file that you did not make yourself, say where it comes from and under
which licence.

## Licence

Contributions are accepted under GPL-2.0-or-later.
