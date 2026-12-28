# A place and a service of your own

dvb-testfarm knows enigma2 on the pc, an image and a receiver. You may want to test something
else, such as a program that enigma2 uses. Or your tests need a camera or a message broker
that can go away. Both are a folder with a `Dockerfile` and a few lines of Python.

The example is in [`examples/own_place`](../examples/own_place). It tests `greeter`, a program
that asks a camera for its name:

```
pyproject.toml           says that there is a place
greeter_place.py         the place
recipe/                  its Dockerfile, and the program
devices.yaml             uses the place
tests/camera/Dockerfile  the service
tests/test_greeter.py    the tests
```

## The building blocks

```python
from dvb_testfarm.containers import Container, build, docker, trouble
```

These four stay as they are: a new version may add something, but takes nothing away. What
you import from other modules can change, except `Place` and `Result` of
`dvb_testfarm.places.base`, which every place needs.

| Name | Does |
|---|---|
| `build(name, recipe, target=None, arguments=())` | Returns the image of a folder with a `Dockerfile`. It is built when there is none for these files; the folders below it count too. `arguments` are for `ARG`, as `("NAME=value",)` |
| `Container(name, run_id)` | One container. `name` is the start of its name; `run_id` is a text of your own, in its label `dvb-testfarm.services` |
| `docker("images", "--quiet", limit=120)` | Runs docker and returns its output as bytes. If it fails, the test has no result |
| `raise trouble("why", repeat=False)` | No result, because the test farm went wrong. With `repeat=True` the test is tried again |

A container goes away by itself when pytest ends, also when it is killed. It has no extra
rights, and at most 3 GB of memory.

| Of a container | Does |
|---|---|
| `start(image, *command, options=(), files=None, folder="/opt/dvb-testfarm")` | Starts it. `options` are for `docker create`; `files` is `{path: bytes}`, placed below `folder`, which must exist |
| `expect(count, limit, what)` | Waits until it has printed that many lines, and returns the last one. `what` is for the message when that takes longer than `limit` seconds |
| `send(line)` | Gives its program a line of input |
| `execute(command, timeout=120, input=None)` | Runs a command in it with `timeout`, a program that the image must have, and returns `returncode`, `stdout` and `stderr`, as bytes |
| `printed()` | Returns all it printed, as bytes |
| `alive` | Whether it runs. It stops when its program ends |
| `remove()` | Removes it. Call this in `release` |

The program in the container must end when its input closes. That is how it goes away when
pytest is killed: `cat` at the end of the `CMD` is enough.

## A place

```python
"""A place of your own: a container with the program that you test."""

import uuid
from pathlib import Path

from dvb_testfarm.containers import Container, build, trouble
from dvb_testfarm.places.base import Place, Result

RECIPE = Path(__file__).parent / "recipe"


class GreeterPlace(Place):
    receiver = False  # nobody watches television with it
    running = None

    def properties(self):  # what a test can ask for
        return {"greeter": True}

    def prepare(self, needs, test):
        image = build("greeter", RECIPE)
        self.running = Container("greeter", uuid.uuid4().hex)
        self.running.start(image, options=["--network=none"])
        if self.running.expect(1, 60, "the greeter") != "ready":
            raise trouble("the greeter did not start")

    @property
    def container(self):  # so that a service can start beside it
        return self.running and self.running.name

    def health(self):
        return [] if self.running.alive else ["the container stopped"]

    def run(self, command, timeout=30):
        done = self.running.execute(command, timeout)
        return Result(done.returncode, done.stdout.decode(), done.stderr.decode())

    def release(self):
        if self.running:
            self.running.remove()
        self.running = None

    # Every test gets a new container, so there is nothing to put back.

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []
```

The steps, and what each must do, are explained in the code of
[`Place`](../src/dvb_testfarm/places/base.py). pytest finds the place by its name in
`pyproject.toml`:

```toml
[project]
name = "greeter-testfarm"
version = "1.0"

[project.entry-points."dvb_testfarm.places"]
greeter = "greeter_place:GreeterPlace"

[tool.setuptools]
py-modules = ["greeter_place"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

It is a package of somebody else for dvb-testfarm, so `devices.yaml` has to allow it:

```yaml
enable: [greeter]
devices:
  desk:
    kind: greeter
```

Install it where dvb-testfarm is, with `pip install -e .`, and run `pytest`.

## A service

The folder has the `Dockerfile`:

```dockerfile
FROM busybox:1.36
CMD ["httpd", "-f", "-p", "8080", "-h", "/opt/dvb-testfarm/files"]
```

The test says where the folder is, and at which port the program listens:

```python
"""The program, with a camera that can go away."""

from pathlib import Path

import pytest

from dvb_testfarm.services import OwnService

pytestmark = pytest.mark.dut("greeter", impact="safe")

CAMERA = OwnService(Path(__file__).parent / "camera", port=8080)


@pytest.mark.parametrize("how", ["refused", "silent"])
def test_camera_that_goes_away(dut, services, how):
    camera = services.start(CAMERA, files={"name": b"front door"}, beside=dut)
    assert dut.run(["greeter", camera.url]).stdout == "Hello, front door\n"

    with camera.away(how):
        assert dut.run(["greeter", camera.url]).stdout == "no camera\n"

    assert dut.run(["greeter", camera.url]).stdout == "Hello, front door\n"
```

This works with every device, also with enigma2 on the pc. `vanish`, `come_back`, `away` and
`log` are those of [the other services](services.md#going-away-and-coming-back).

| Of `OwnService` | Meaning |
|---|---|
| `folder` | The folder with the `Dockerfile` |
| `port` | Where the program listens. The service is ready when it does |
| `url` | How to write its address; `"http://{host}:{port}"` if you leave it out |
| `rights` | What Docker calls capabilities, such as `("SETUID", "SETGID")` for a program that changes to another user. None if you leave it out |

- The program starts with the `CMD` or `ENTRYPOINT` of the `Dockerfile`, as in Docker. It must
  stay in the foreground.
- It finds the `files` of `services.start` in `/opt/dvb-testfarm/files`, and the other options as
  JSON in `/opt/dvb-testfarm/options.json`.
- The image needs a shell and the usual small programs, such as `cat`. So `FROM scratch` does not work; `busybox`,
  `alpine` and `debian` do.
- What it prints is in `/tmp/service.log`, so `/tmp` must be writable.
