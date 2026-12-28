# Security

dvb-testfarm logs in to receivers as root, and starts containers. So a fault can matter.

## Report a fault

Please do not open an issue for it. On GitHub, open the tab **Security** of this repository and
choose **Report a vulnerability**. Only the maintainer sees what you write there.

Say which version you use, what somebody could do with it, and how to see it happen. Leave out
your own addresses, passwords and names. You get an answer in the same place. This is a
project in spare time, so that can take some days.

Is the fault in enigma2, in an image or in a plugin that you test? Report it to that project.

## Which version

Only the newest version is repaired. Your `requirements.txt` says which one you have;
[the list of changes](CHANGELOG.md) says what was repaired.

## What to count on

- A receiver is only used when `devices.yaml` describes it. An unknown host key is
  refused. By default only tests that promise to change nothing run there.
- **A test is a program.** It can do on your receiver and on your computer whatever you can do.
  Read a test of somebody else before you run it. `forbidden` and the impact protect against
  mistakes, not against a test that means harm.
- Reports and logs can hold private data. Only the
  [public version](docs/report.md#what-is-public) is made to be shared, and look at it first.
- Keep a runner with your receivers away from public repositories: whoever can change a
  workflow there can use it. See [runners](docs/runners.md).
