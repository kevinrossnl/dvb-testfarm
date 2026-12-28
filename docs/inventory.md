# A list of your devices

```sh
python -m dvb_testfarm.inventory
```

This prints a table in Markdown of the devices in `devices.yaml`, with what
[their model](compat.md) says:

| Device | Kind | Model | Tuners | Signal | Multiboot | Power | Use | Most impact |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | receiver | Vu+ Solo 4K | 2 (satellite, cable) | satellite 19.2E, 28.2E | kexec, 3 slots | plug | free | disruptive |

The table is made again every time, so it says what a test can really use. Nothing has to be
kept up to date by hand, and no device is contacted. What nobody wrote down is `not known`.

| Option | Meaning |
|---|---|
| `--dut-config FILE` | Another file than `devices.yaml` in the current folder |
| `--names` | Show the names of the devices, instead of a number |

Addresses, labels, settings and properties of your own are never in it. With `--names` it is
for yourself: the name of a device is often the name of a room.

What is not a device in `devices.yaml` is not in this list either: spare parts, cables, what
something cost and where you bought it. Keep those in your own, private repository.
