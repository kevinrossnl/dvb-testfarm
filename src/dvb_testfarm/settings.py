# SPDX-License-Identifier: GPL-2.0-or-later
"""Read and change one setting of enigma2, in the way that the test chooses.

    setting = Settings(dut, via="openwebif")
    setting.set("config.usage.setup_level", "simple")
    dut.restart()
    assert setting.get("config.usage.setup_level") == "simple"

`ssh` works on the file with settings, with enigma2 stopped. `helper` works inside
enigma2; ask for it with the need `enigma2.python`. `openwebif` sends what a browser
sends. A value is the text that stands in the file; None means: as enigma2 has it by
itself. What may hold a password is refused, both ways.
"""

import json
import re
import shlex

from .connect.openwebif import OpenWebif
from .state import SECRET_SETTING, quoted

FILE = "/etc/enigma2/settings"
NAME = re.compile(r"config(\.[\w-]+)+")

READ = """\
line=$(grep -m 1 '^{pattern}=' {file}) || exit 1
echo "$line" | grep -qiE {secret} && exit 3
echo "$line"
"""
WRITE = """\
umask 077
{{ grep -v '^{pattern}=' {file}; echo {line}; }} >{file}.new && cat {file}.new >{file}
code=$?
rm -f {file}.new
exit $code
"""

# All settings stay on the device, also the passwords; only one comes over.
FROM_OPENWEBIF = """\
import json, re, sys, urllib.request
name, secret = json.loads(sys.argv[1])
with urllib.request.urlopen("http://127.0.0.1/api/settings", timeout=30) as answer:
    found = dict(json.load(answer)["settings"])
value = found.get(name)
if value is not None and re.search(secret, "%s=%s" % (name, value), re.I):
    sys.exit(3)
print(json.dumps(value))
"""

INSIDE = """\
import json
from Components.config import config, configfile
name, change, value = json.loads({words!r})
element = config
for part in name.split(".")[1:]:
    element = element.dict()[part] if hasattr(element, "dict") else element[int(part)]
if change:
    element.saved_value = value
    element.load()
    element.save()
    configfile.save()
result = element.saved_value or None
"""


class Files:
    """With ssh, in the file. enigma2 writes that file when it stops, so it must be off."""

    def __init__(self, dut):
        self.dut = dut

    def _run(self, script, name, **more):
        pattern = name.replace(".", "[.]")
        script = script.format(pattern=pattern, file=FILE, secret=quoted(SECRET_SETTING), **more)
        return self.dut.run(["sh", "-c", script])

    def get(self, name):
        done = self._run(READ, name)
        if done.code == 3:
            raise PermissionError(f"{name} may hold a secret")
        return done.stdout.rstrip("\n").partition("=")[2] if done.code == 0 else None

    def set(self, name, value):
        self.dut.stop_enigma2()
        done = self._run(WRITE, name, line=shlex.quote(f"{name}={value}"))
        self.dut.start_enigma2()
        if done.code:
            raise OSError(f"{FILE}: {done.stderr.strip()}")


class Helper:
    def __init__(self, dut):
        self.dut = dut

    def _ask(self, *words):
        return self.dut.python(INSIDE.format(words=json.dumps(words)))

    def get(self, name):
        value = self._ask(name, False, None)
        return None if value is None else str(value)

    def set(self, name, value):
        self._ask(name, True, value)


class Web:
    def __init__(self, dut):
        self.dut = dut
        self.openwebif = OpenWebif(dut)

    def get(self, name):
        self.openwebif.get("/api/statusinfo")  # waits until it has started
        words = json.dumps([name, SECRET_SETTING])
        done = self.dut.run(["python3", "-I", "-c", FROM_OPENWEBIF, words], timeout=60)
        if done.code == 3:
            raise PermissionError(f"{name} may hold a secret")
        if done.code:
            raise OSError(f"OpenWebif: {done.stderr.strip().splitlines()[-1:]}")
        value = json.loads(done.stdout)
        return None if value is None else str(value)

    def set(self, name, value):
        answer = self.openwebif.post("/api/saveconfig", key=name, value=value)
        if answer.status != 200 or not answer.json().get("result"):
            raise OSError(f"OpenWebif did not save {name}: status {answer.status}")


WAYS = {"ssh": Files, "helper": Helper, "openwebif": Web}


class Settings:
    def __init__(self, dut, via="ssh"):
        if via not in WAYS:
            raise ValueError(f"unknown way {via!r}; known: {', '.join(WAYS)}")
        self._way = WAYS[via](dut)

    def _check(self, name, value=""):
        if not NAME.fullmatch(name):
            raise ValueError(f"not the name of a setting: {name!r}")
        if re.search(SECRET_SETTING, f"{name}={value}", re.IGNORECASE):
            raise PermissionError(f"{name} may hold a secret; a test does not touch it")

    def get(self, name):
        """Return the value as text, or None when enigma2 uses its default."""
        self._check(name)
        return self._way.get(name)

    def set(self, name, value):
        """Change it and store it, so that it is still there after a restart."""
        if not isinstance(value, str) or "\n" in value:
            raise ValueError("a value is one line of text, as in the file with settings")
        self._check(name, value)
        self._way.set(name, value)
