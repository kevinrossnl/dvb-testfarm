# dvb-testfarm

A [pytest](https://docs.pytest.org/) plugin for testing software for enigma2
receivers: plugins, skins and enigma2 itself.

**Status: early.** It runs tests in [enigma2 on the pc](docs/pc.md) and in
[your own receiver image](docs/images.md), and safe and reversible tests on
[a real receiver](docs/receiver.md).

## The idea

A test says what it needs. dvb-testfarm then finds a place to run it, from fast
to slow:

1. enigma2 built for the pc;
2. a receiver image in a container;
3. a real receiver.

Most tests should not need a receiver at all.

## Install

You need Linux, or WSL on Windows, with git and Python 3.11 or newer. On Debian and Ubuntu
also the package `python3-venv`.

```sh
git clone https://github.com/kevinrossnl/dvb-testfarm.git
cd dvb-testfarm
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
pytest --version --version
```

The last command lists the plugins pytest has found. `dvb-testfarm` should be
one of them. To run a test you also need Docker or a receiver.

## Read more

- **[First run](docs/first-run.md): start here**
- [What was proven](docs/proven.md), where, and what was not
- [Your own repository](docs/setup.md), with a round after every push and every night
- [Runners](docs/runners.md): one for rounds in containers, one for receivers
- [Test your own plugin](docs/your-plugin.md), from your own repository
- [Writing tests](docs/writing-tests.md)
- [Configuration](docs/configuration.md)
- [The report](docs/report.md) of a round, also a version to share
- [The matrix](docs/testing-matrix.md): what was tested where, when, and what is too long ago
- [How long something takes](docs/perf.md), before and after a change
- [New errors in the logs](docs/logcheck.md) of devices and containers make a round fail
- [A list of your devices](docs/inventory.md), without names and addresses
- [enigma2 on the pc](docs/pc.md), also before and after a commit
- [Screens](docs/screens.md): open, press keys, read, and notice a crash
- [Compare pictures, exact keys, and search in versions](docs/compare.md)
- [Hours of random keys, and late answers](docs/endurance.md)
- [Look for errors that nobody knows](docs/findings.md): every key on every screen
- [OpenWebif](docs/openwebif.md), on the pc
- [The image of a receiver](docs/images.md), in a container
- [A real receiver](docs/receiver.md)
- [Disruptive tests](docs/multiboot.md) in a test image; tried on one receiver, the plug and serial console without hardware only
- [The real HDMI picture](docs/capture.md); tried without hardware only
- [CEC and infrared](docs/remote.md); CEC also on the pc
- [Models, and a small set of tests for any receiver](docs/compat.md)
- [Tuners that pretend](docs/stream.md): search, guide and recording without a dish
- [Service information, and a dish](docs/si.md) behind a switch or with a motor; the motor tried without hardware only
- [Recording, the clock and two devices](docs/recording.md)
- [Power cuts](docs/power-cut.md): begin no test while the UPS runs on its battery
- [Rounds over several devices](docs/nightly.md), by hand or every night, with one outcome
- [The queue](docs/queue.md): one round at a time on a dish, a receiver or anything else
- [Services that can go away](docs/services.md), such as network storage
- [A place and a service of your own](docs/your-place.md)
- [Neutrino](docs/neutrino.md), on a real receiver; tried on one
- [VDR](docs/vdr.md) in a container, for lists of channels
- [A system of your own](docs/your-system.md): a receiver that runs something else than enigma2 or Neutrino
- [TVHeadend](docs/tvheadend.md) in a container, with Kodi as its client, and one round for both servers
- [Writing an image](docs/flash.md), only on disks that pretend

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). What changed is in [CHANGELOG.md](CHANGELOG.md), and how to
report a fault that somebody could abuse is in [SECURITY.md](SECURITY.md).

## Licence

GPL-2.0-or-later. See [LICENSE](LICENSE).

Everything in this repository was made for it, also the [test files](media/README.md) with
picture and sound. No receiver images, drivers or other closed files are included. You
provide your own image.

enigma2, its plugins and skins, ofgwrite, satip-client, VDR, TVHeadend and Kodi are the work of
others, each under its own licence. They are not included either: when a test needs one, Docker on
your computer fetches it from its makers, from Debian or from LinuxServer.io.
