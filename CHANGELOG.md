# Changes

What somebody who uses dvb-testfarm notices. The newest version is on top.

## Not released yet

New:

- Infrared with a transmitter with ESPHome, through Home Assistant; the signals of a remote control
  in the format of Linux, a program that reads them from a receiver, and waking a receiver from deep
  standby: [infrared](docs/remote.md#a-transmitter-with-esphome).
- A description of the Octagon SF8008.
- The serial console of a real receiver, through a port of the computer or over the network with
  ser2net: [the serial console](docs/multiboot.md#the-serial-console).
- With a UPS, a round begins no test during a power cut, and stops when it takes too long:
  [power cuts](docs/power-cut.md).

Repaired:

- `KeyWatch` did not see the end of a long press in openATV.
- When a receiver refused another time, the program that puts its clock back could stay there, and
  set the clock to 1970 after a quarter of an hour. Now it ends at once.
- On a busy computer the pretended tuners could refuse the first connection. The same went for the
  virtual tuner of the SAT>IP client.

## 0.2.0

New:

- One command for a round over several devices, in the order of the queue, with one outcome that has
  no names in it; and a schedule that is off until you enable it: [rounds](docs/nightly.md).
- A workflow in the template for rounds on receivers, with a runner of its own that keeps the
  backups; and which runner takes which round: [runners](docs/runners.md).
- A queue for whatever only one round can use at a time, such as a dish: a slot with a name and an
  end time, and an order by priority and then by who asked first: [the queue](docs/queue.md).
- A matrix of functions, images and hardware, with the outcome and date of each, from the history
  of your rounds: [the matrix](docs/testing-matrix.md).
- Measure how long something takes, before and after a change, and fail when it became slower:
  [time](docs/perf.md).
- `--dut-logcheck` makes a round fail when there is a new error in the logs of a device or of a
  Docker container. One with a reference in `--dut-known` does not: [logs](docs/logcheck.md).
- More crashes of programs are recognised in a log, and the same message with other numbers is
  counted as one.
- A list of your devices in Markdown, without names and addresses:
  [your devices](docs/inventory.md).
- Put a receiver in standby and wake it, and turn on parental control with a test pin for one
  test: [a real receiver](docs/receiver.md#standby).
- Cut the power to a receiver and bring it back, through a plug that `devices.yaml` chooses, and
  measure what it draws; refused unless the receiver is free and may be disrupted:
  [the plug](docs/multiboot.md#power).
- A receiver with Neutrino, tried on one real receiver: [Neutrino](docs/neutrino.md). With
  `system: neutrino` in `devices.yaml` it has the same safe and reversible rounds as enigma2.
- Read the lists of Neutrino as Neutrino does, and try them there:
  [service information](docs/si.md#the-lists-of-neutrino).
- A receiver that runs something else than enigma2: [a system of your own](docs/your-system.md).
  Choose it with `system` in `devices.yaml` and `system=NAME` in the mark. A test that names no
  system runs on enigma2 only, as before.
- VDR in a container, to see what it makes of your lists of channels: [VDR](docs/vdr.md).
- TVHeadend in a container: give it your lists, let it search a made-up signal, and compare the
  channels and the guide. Kodi can be its client. One command gives the same lists to TVHeadend and
  VDR: [TVHeadend](docs/tvheadend.md).
- Many replays with one command, and a table at the end: [the pc](docs/pc.md#before-and-after-a-commit).
- `feed()` takes `.ipk` files that are there already: [services](docs/services.md#good-to-know).
- Read a whole list with the explanation of every setting, and windows that get no keys; type a
  text or a number; press keys in one step; and wait until the picture stays open:
  [screens](docs/screens.md).
- A service of your own, from a folder with a `Dockerfile`, and four building blocks for a place of
  your own that stay as they are: [your place](docs/your-place.md).
- Your own plugin, from a folder, a commit or a package, on the pc and in an image:
  [your plugin](docs/your-plugin.md).
- The images of OpenPLi and OpenViX start in a container too, with pictures, screens and tuners
  that pretend, as on the pc: [images](docs/images.md).
- An image can be updated from packages of your own, and the report says what changed:
  [an update](docs/images.md#an-update).
- `enigma2: false` runs only the files of an image, for scripts and packages:
  [only the files](docs/images.md#only-the-files).
- A change of enigma2 that is not published, as a diff or in your own clone, before and after:
  [the pc](docs/pc.md#a-change-that-is-not-published).
- Models for more receivers, with the tuners, multiboot slots, DiSEqC and power each in a fixed
  form and every fact with its source: [compatibility](docs/compat.md).
- Read the service information (PAT, NIT, SDT, BAT) of a saved stream, compare it with an earlier
  time or with a `satellites.xml`, and scan more satellites behind a switch or with a motor:
  [service information](docs/si.md).
- `dut.restart()` on the pc too. It keeps the settings, as in an image.
- A web server with https under the names of real sites, with faults for each address:
  [services](docs/services.md#https-under-a-real-name).
- A search with the list of enigma2 itself, and a tuner that is strict:
  [streams](docs/stream.md#with-the-list-of-enigma2).
- A folder that is full: [recording](docs/recording.md#a-folder-that-is-full).
- `--dut-if-changed` stops a round when nothing changed since one that passed:
  [configuration](docs/configuration.md#only-when-something-changed).
- Any commit of enigma2 can be built, and also OpenPLi and OpenViX: [the pc](docs/pc.md).
- Tuners that pretend, for search, guide and recording: [streams](docs/stream.md).
- Storage that fails, a clock that a test may set, the signal that is connected, and tests with
  two devices: [recording](docs/recording.md).
- Random keys for hours, and answers that come too late: [endurance](docs/endurance.md).
- Pictures compared to the pixel, keys with exact times, and a search for the version in which
  a fault began: [compare](docs/compare.md).
- Tests on a receiver that change something, and put it back: settings, files, a build of your
  own, and one commit of enigma2. Tried on one receiver, where the changes t10 and t12 were
  replayed: [a real receiver](docs/receiver.md#a-test-that-changes-something).
- Disruptive tests in a test image, tried on one receiver, and a plug and a serial console, tried
  without hardware only: [multiboot](docs/multiboot.md).
- The picture that leaves the receiver, from the HDMI signal, tried without hardware only:
  [capture](docs/capture.md).
- What was proven, and what was not: [proven](docs/proven.md).

Changed:

- The report gives the version the name of the system, and not always `enigma2`.
- `files.settings` and `screens.use` start from the file as it is now. Before, a second call threw
  away what enigma2 had saved since the first one, and what the first one had changed.
- Building a commit has a limit for its memory too: [the pc](docs/pc.md#building-a-commit).
- An option of dvb-testfarm without a `devices.yaml` is an error that names the folder. Before,
  every test was skipped, and the round looked good.
- A container may take 3 GB of memory. A broken file can make enigma2 take all there is, and then
  the whole computer stops answering. The log says when this limit stopped a program.
- enigma2 on the pc is made with the SWIG of the images. The recordings no longer crash there on a
  file name that is not UTF-8. Every build is made again, once.
- A safe test on a receiver can no longer press keys, send CEC, type on the serial console, cut
  the power or set the clock. State the impact.
- A safe test on a receiver tells every file on the storage of the image that changed, also in
  `/home/root` and `/etc`, whatever `dut.run` did: [what a safe test
  changed](docs/receiver.md#what-a-safe-test-changed). And through OpenWebif and the web
  interface of Neutrino it can only read; for all else state `impact="reversible"`.
- `dut.read` refuses files in `/etc` of a receiver that hold the login of network storage.
- The report shows the last 50 steps of a test, and how many came before.
- The set of `dvb_testfarm.compat` no longer calls it a difference when OpenPLi has its own name for
  the remote control, or its own number behind that of the kernel.
- Without buildx, Docker now says that this part is missing.
- When every test stops on the same fault, such as Docker that is off, it is told in full once.

Repaired:

- On images whose `xargs` has no `-0`, such as OpenPLi 10, a program that changed was not seen,
  and the rights of settings and channel lists did not come back after a reversible test.
- After a reversible test, a new crash log on network storage is left alone. It can be that of
  another receiver.
- A change in a folder below a recipe did not make a new image.
- Reading what a container printed could make it write its next line over an earlier one. The test
  then waited a minute for an answer that was there, and had no result.
- `--dut-report FOLDER`, with a space, could make pytest look for `devices.yaml` in another folder.
- After a power cut just before it, a disruptive test could run in the default image. Not any more.
- A round that lost its lock restarts nothing, puts nothing back and leaves the power on.
- Ctrl-C while the receiver goes to a test image no longer leaves it without enigma2, and the
  power is switched on again also when the plug does not answer at first.
- Ctrl-C while the lock of a receiver changed could leave a directory in its `/tmp`. Every later
  test then had no result until somebody removed it.
- After a test without a result, the next one could name a plugin that it did not have.
- A crash in an image was told as "an unknown reason" when its log has the time of day.
- The fixture `files` did not work on images without `cksum`, and `head -c`.
- The public report showed the options of a replay, with the names of devices and folders.

## 0.1.0

The first version, for trying out:

- tests that ask for a device by what it offers, with four outcomes;
- [enigma2 on the pc](docs/pc.md), [the image of a receiver](docs/images.md) in a container, and
  safe tests on [a real receiver](docs/receiver.md);
- [screens](docs/screens.md), [OpenWebif](docs/openwebif.md), [CEC and infrared](docs/remote.md),
  [services that can go away](docs/services.md) and [writing an image](docs/flash.md) to disks
  that pretend;
- a test [before and after a commit](docs/pc.md#before-and-after-a-commit);
- [a report](docs/report.md) with a public version, and [a template](docs/setup.md) for your own
  repository.
