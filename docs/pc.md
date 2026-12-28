# enigma2 on the pc

The place `pc` runs a test in enigma2, built for the pc and not modified, in a
Docker container. That is openATV enigma2, unless you choose
[another variant](#variants-and-ways-of-drawing). There is no receiver and no
tuner, but the screens, the settings and the Python code are the real ones. For a
search or the EPG there are [tuners that only pretend](stream.md).

## What you need

- Python 3.11 or newer, on Linux or in WSL;
- Docker 23 or newer with its part buildx (`docker buildx version`), and permission to use it;
- about 10 GB of disk space and, for the first run, an internet connection.

```yaml
devices:
  desk:
    kind: pc
```

The first test builds enigma2. That takes minutes; pytest says when it starts and
when it is done. The result is kept as an image, so the next run starts in seconds.

| Setting | Meaning | Default |
|---|---|---|
| `builds` | The commits for which enigma2 is built, as full hashes. A test that does not ask for a commit gets the first one | one recent commit |
| `name` | What the names of images and containers start with | `dvb-testfarm-pc` |
| `cpus` | How many processors a build and a test may use | all |
| `build` | Build a commit when none of `builds` fits | `false` |
| `kept_gb` | How many gigabytes these builds may take together | `5` |
| `variant` | Whose enigma2: `openatv`, `openpli` or `openvix` | `openatv` |
| `drawing` | How it draws: `sdl`, `framebuffer` or `egl` | `sdl` |
| `plugin` | [Your own plugin](your-plugin.md): a folder or a package | none |
| `plugin_at` | Where a folder with `plugin.py` belongs, such as `Extensions/Example` | |

## In a test

`run`, `read` and `write` work as at every place. This place also has `python`:

```python
@pytest.mark.dut("enigma2.python", impact="safe")
def test_width(dut):
    assert (
        dut.python("from enigma import getDesktop; result = getDesktop(0).size().width()") == 1280
    )
```

- The code runs inside enigma2, in its main loop, with the real `enigma` module.
  Until it is done, enigma2 does nothing else.
- What it puts in `result` comes back. It must fit in JSON. `session` is there
  as well.
- It waits until enigma2 has started. An error in the code, or an enigma2 that
  has ended, makes the test fail, with the traceback or the end of the log.

To open screens and press keys, see [Screens](screens.md). `dut.picture()` returns the
display as a PNG.

`dut.restart()` restarts enigma2 as its menu does: it saves its settings, and starts
again in the same container. The call returns when enigma2 is ready. The need is
`enigma2.restart`, here and [in an image](images.md).

| Call | Does |
|---|---|
| `dut.restart()` | Restarts and keeps the settings. After a crash it only starts |
| `dut.wait_for_the_end()` | Waits until enigma2 stops, for an action that stops it |
| `dut.stop_enigma2()` | Stops enigma2 at once, without saving its settings: to change its files |
| `dut.start_enigma2()` | Starts it again after that |

Every test gets a new container, so what a test changes is gone afterwards. The
container has no network, no extra rights and no open ports. It is removed after
the test, also after Ctrl-C or when pytest is killed. It may take 3 GB of memory. When that
stops a program, the last line of the log of enigma2 says so.

## Another commit

A test can ask for a commit of openATV enigma2, by its hash of 7 to 40
characters. `^` is the commit before it, `~3` the third one before it:

```python
@pytest.mark.dut("enigma2.commit=102bb5737b^")
```

enigma2 is not built again for that. The files of the commit are compared with
those of every commit in `builds`, and the closest build is used:

| What differs | What happens |
|---|---|
| Python that is installed | These files, and only these, are placed on the build |
| Translations, documentation, tests of enigma2 | Left out; the log of the test lists them |
| Anything else, such as C++, `Makefile.am`, `data/` | With `build: true` the commit is built. Otherwise `no result`, with the names of the files |

The whole difference between the build and the commit counts, not only what the
commit itself changes. Otherwise new Python could run on C++ it does not belong
to.

If you test such commits often, `builds` is the place for the full hash of one
that many others fit on: Python can then be placed on it in seconds.

Python of a plugin that the build does not contain is not placed. The log lists
that too.

## With a plugin

**Your own plugin?** Two settings put it next to enigma2:
[Test your own plugin](your-plugin.md).

A few plugins of others have a recipe here. Such a plugin is put on the build for a
test that asks for it by name: `openwebif`, or `openwebif.commit=14d72bec` for one
commit. The result shows that commit as `dut.openwebif.commit`. These plugins are only
for openATV:

| Name | What it is |
|---|---|
| `openwebif` | [OpenWebif](openwebif.md) |
| `autobouquetsmaker` | [AutoBouquetsMaker](stream.md#autobouquetsmaker) |
| `imdb`, `umbra` | A plugin and a skin, for `replays/t21_key_closes_screen.py` |
| `pretend-tuner` | [Tuners that only pretend](stream.md) |
| `unreliable-storage`, `settable-clock` | [Storage that fails, and the clock](recording.md) |

Every folder in `docker/pc` with a `Dockerfile` is such a plugin. It gives the files with
their place in the installation, and `/opt/dvb-testfarm/NAME/commit`. A script in
`/opt/dvb-testfarm/start.d` is read before enigma2 starts.

## Building a commit

```yaml
devices:
  desk:
    kind: pc
    settings: { build: true, kept_gb: 10 }
```

A commit with other C++ is now built when a test asks for it. That takes
minutes. The build is kept, so the second time takes seconds. Other
commits use it too, if only Python differs. What the compiler
made of files that did not change is kept as well, so a commit close to an
earlier one takes less time.

If a commit does not build, the test has `no result`: we do not know whether it
would pass. The message has the first errors, and says where the whole log is.
The rest of the tests in that run do not try it again. A commit of openATV from
before April 2025 does not build: it needs an older library than there is here.

The builds are files in `~/.cache/dvb-testfarm/builds`, or below
`XDG_CACHE_HOME` if you use that. After every build, those that were not used
for the longest time are removed until `kept_gb` is enough. The newest one
always stays. The cache of the compiler is a Docker volume, `NAME-ccache`, of at
most 2 GB for every variant.

A build may take 2 GB of memory for every processor in `cpus`, at least 4 GB, and at most three
quarters of what the computer has. If it needs more, the message says so. Docker cannot limit
the builds in `builds` like this, because they are made by `docker build`: there, `cpus` is what
keeps the use of memory low.

A build runs scripts from the commit, with access to the internet, in a
container without extra rights and without your files. Build only commits that
you would also build by hand.

## Variants and ways of drawing

| `variant` | Source | On the pc |
|---|---|---|
| `openatv` | openATV, branch `master` | Not modified, with the skin MetrixHD |
| `openpli` | OpenPLi, branch `wrynose` | Built with `-Wno-error` when it draws with SDL: its own warnings stop that build. With the skin in its source, of 720x576 |
| `openvix` | OpenViX, branch `Developer` | Not modified while building. To start, one line of the installed Python is changed and `RcModel.py` is a stand-in. Its source has no skin; it uses a changed MetrixHD |

SWIG makes the part between Python and C++. `openatv` and `openvix` use version 4.5.1 here, as
their images do, and `openpli` uses 4.4.0, where its image has 4.4.1. An older one crashes on
a file name that is not UTF-8, and a receiver does not.

Use the last two for how enigma2 behaves. Their pictures say little: a receiver
with these images has another skin.

enigma2 draws in one way, chosen while building. A commit can build for one and
not for another:

| `drawing` | Used by | On the pc |
|---|---|---|
| `sdl` | the pc | Runs |
| `framebuffer` | most receivers | Only builds: enigma2 stops at once without the chip of a receiver |
| `egl` | newer receivers; in the source of `openvix`, and in branches of `openatv` | `openatv` runs, without a graphics card; `openvix` only builds |

A test can ask for it:

```python
@pytest.mark.dut("enigma2.variant=openpli", "enigma2.python")
def test_in_openpli(dut): ...


@pytest.mark.dut("enigma2.drawing=framebuffer", "enigma2.commit=102bb5737b")
def test_it_builds(dut): ...
```

## Before and after a commit

Does a test notice what a commit repaired? One command runs it on the version
before the commit and on the version after it:

```sh
python -m dvb_testfarm.replay 102bb5737b replays/t01_saved_empty_setting.py \
    --dut-config replays/devices.yaml
```

```
                                                           before                  after
replays/t01_saved_empty_setting.py::test_empty_value       failed at 2801f1a328af  passed at 102bb5737b8a
```

After the commit come the tests and any other options of pytest. The exit status
is 0 only if every test failed before the commit and passed after it. `no
result` and `skipped` never count as proof.

Read the message of the failure as well: it should be about the fault, not about
something else that is missing in the older version. A control helps. It must
pass in both versions:

```python
from dvb_testfarm.replay import control


@control
def test_ordinary_value(dut): ...
```

For a commit of a [plugin](#with-a-plugin), put its name in front. Then enigma2
is the same in both versions:

```sh
python -m dvb_testfarm.replay openwebif.commit=14d72bec replays/t05_empty_value_openwebif.py \
    --dut-config replays/devices.yaml --dut-impact=reversible
```

### A change that is not published

Test a repair before anybody else sees it. Put a diff on a published commit:

```sh
git diff >fix.diff
python -m dvb_testfarm.replay 2773339113+fix.diff test_repair.py --dut-config devices.yaml
```

```
                            before                  after
test_repair.py::test_fault  failed at 2773339113f8  passed at 2773339113f8+4c1d0a6be9f2
```

Before is the commit, after is the commit with the diff. Behind the `+` is the fingerprint of
the diff: another diff is another version, and another build. Or name a commit or a branch in
your own clone, which nobody else has:

```sh
python -m dvb_testfarm.replay ~/src/enigma2@my-branch test_repair.py --dut-config devices.yaml
```

Before is the commit before it. If the repair is more than one commit, say where it began:
`~/src/enigma2@origin/master..my-branch`.

- Python is placed on a build. For anything else, such as C++ or a translation, use
  [`build: true`](#building-a-commit).
- Only what is committed in the clone counts. Your clone is only read.
- A clone needs a commit that is on GitHub to start from. dvb-testfarm takes the newest one
  that the clone knows from a remote there.
- If the diff does not fit on the commit, or does not build, there is `no result`, with what
  git or the compiler said.
- It works for every [variant](#variants-and-ways-of-drawing): the commit is one of that source.
- A test can ask for it as well: `@pytest.mark.dut("enigma2.commit=2773339113+fix.diff")`. A
  path begins where you start pytest.
- The public report leaves out the names of your files and folders.

### Another version, pictures and searching

To compare with another version than the one before the commit, name both:
`2b14e2b863..9f5a0de4be`. That is how to replay a pull request of several commits.
A commit that is only in a pull request needs its full hash.

More replays go in a file, one on every line. A table at the end says which are proven:

```sh
python -m dvb_testfarm.replays replays.txt --dut-config=replays/devices.yaml
```

```
# replays.txt: what you would type after dvb_testfarm.replay
102bb5737b replays/t01_saved_empty_setting.py
openwebif.commit=14d72bec replays/t05_empty_value_openwebif.py --dut-impact=reversible
```

```
PROVEN       35 s  102bb5737b replays/t01_saved_empty_setting.py
NOT PROVEN  102 s  openwebif.commit=14d72bec replays/t05_empty_value_openwebif.py --dut-impact=reversible

1 of 2 proven
```

The options after the file are for all of them. The exit status is 0 only if every replay is
proven. For a [report](report.md) of each, give `--dut-report` on its line, with a folder of its own.

To put the pictures of both versions next to each other, or to search in which
version a fault began, see [Compare](compare.md).

The folder `replays` has a file for every commit we use this way. For a commit
that only changes Python, add the one before it to `builds` in
`replays/devices.yaml`. The others are built.

## Cleaning up

Builds that `build: true` makes are [cleaned up by themselves](#building-a-commit).
Images and the cache of Docker stay, because building takes long. List the
images with `docker images dvb-testfarm-pc`, and remove those you no longer need
with `docker rmi`. The cache of the compiler, only there after `build: true`, goes away with
`docker volume rm dvb-testfarm-pc-ccache`.

## Working on the recipe

It is in `docker/pc`, and in `docker/build` for a commit that is built. An image belongs to
the content of that folder: after a change enigma2 is built again. `pytest tests/pc` uses the real Docker if there
is one, except in CI.
