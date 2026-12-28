# SPDX-License-Identifier: GPL-2.0-or-later
"""The state of a receiver as fingerprints, to compare before and after a test.

The content stays on the receiver. Of a setting, a file or a package only the
name and a fingerprint come over. A fingerprint of a short value, such as a pin
code, could still be guessed. So of anything that looks like a secret, only its
presence is recorded.
"""

import re
import secrets

# These work the same in `grep -E` and in Python, both ignoring case.
SECRET_SETTING = (
    r"^[^=]*(pass|pwd|pincode|token|secret|credential|auth|login|user|card|serial|account)[^=]*="
    r"|^([^=]*[._])?((setup|service|ci|cam)?_?pin|(api|private|enc|licen[cs]e)?_?key)="
    r"|=.*(://[^/]*@|://.*[?&]|password=|token=|username=)"
    r"|=[A-Za-z0-9+/_-]{32,}=*$"
)
SECRET_FILE = (
    r"\.(token|key|pem|p12|pfx|kdbx|ovpn)$"
    r"|/[^/]*(passw|secret|credential|token|netrc|id_rsa|id_dsa|id_ecdsa|id_ed25519|shadow"
    r"|wpa_supplicant|cccam|newcamd|softcam|oscam|host_?key)[^/]*$"
)
# A login in a stream address has no fixed form, so every such address counts.
SECRET_TEXT = (
    r"(password|passwd|passwort|pwd|token|secret|api_?key|username|pincode)[\"']?[ \t]*[=:>]"
    r"|(^|[^a-z])pass[\"']?[ \t]*[=:>]"
    r"|://[^/ ]*@|%3a//|private key-----"
)

SETTINGS = """\
if [ -f {file} ]; then
  grep -iE {secret_setting} {file} | sed 's/=.*//; s/^/setting - /'
  grep -ivE {secret_setting} {file} | while IFS= read -r line; do
    printf '%s\\n' {salt}"$line" | md5sum | {{
      read -r sum rest
      echo "setting $sum ${{line%%=*}}"
    }}
  done
fi
"""

SCRIPT = """\
{settings}files() {{
{folders}  find /etc/crontab /etc/cron /etc/cron.d /var/spool/cron /etc/network -type f
  for file in /boot/STARTUP* {image_files} /proc/cmdline /etc/resolv.conf; do
    [ -f "$file" ] && echo "$file"
  done
}} 2>/dev/null
files | grep -iE {secret_file} | sed 's/^/secret - /'
files | grep -ivE {secret_file} | while IFS= read -r file; do
  {{ echo {salt}; cat "$file"; }} 2>/dev/null | md5sum | {{
    read -r sum rest
    echo "file $sum $file"
  }}
done
for file in /proc/stb/avs/0/input /proc/stb/power/standby /proc/stb/fp/standby; do
  [ -r "$file" ] && read -r value <"$file" 2>/dev/null && echo "standby $value $file"
done
for file in /proc/[0-9]*/comm; do
  read -r name <"$file" || continue
  case $name in {program}|crond|cron|atd|anacron) echo "process running $name" ;; esac
done 2>/dev/null
for file in /var/lib/opkg/status /usr/lib/opkg/status /var/lib/dpkg/status; do
  [ -f "$file" ] || continue
  sed -n '/^Package: /p; /^Version: /p; /^Status: /p' "$file"
  break
done
"""


# `each COMMAND` runs it for the names on the lines of the input. The `xargs` of some images has
# no `-0`, and nothing would then say that no name was looked at. There the shell does it, a
# hundred at a time, and that takes some seconds more.
EACH = """\
batch() {
  own=$#
  while [ $(($# - own)) -lt 100 ] && IFS= read -r one; do set -- "$@" "$one"; done
  [ $# -gt $own ] || return 1
  "$@" </dev/null || true
  [ $(($# - own)) -eq 100 ]
}
each() {
  if echo x | xargs -0 echo >/dev/null 2>&1; then
    tr '\\n' '\\0' | xargs -0 "$@"
  else
    while batch "$@"; do :; done
  fi
}
"""

# After a test that changed something: every installed program, every file of the
# system, and what we put on the receiver ourselves. Reading them all takes long, so size
# and time do.
INSTALLED = (
    EACH
    + """\
for folder in /bin /sbin /usr/bin /usr/sbin @PROGRAMS@ /var/lib/dvb-testfarm; do
  find $folder/ -type f 2>/dev/null | sed 's,//*,/,g'
done | each stat -c 'installed %s-%Y-%a-%u-%g %n' 2>/dev/null
# Of a link only where it goes to. Not every `cp` can keep its time, and that means nothing.
for folder in /bin /sbin /usr/bin /usr/sbin @PROGRAMS@ @FOLDERS@; do
  find $folder/ -type l 2>/dev/null | sed 's,//*,/,g'
done | each stat -c 'link %N' 2>/dev/null
true
"""
)


QUOTES = "'`\""  # that a program puts around the name of a link


def quoted(pattern):
    return "'" + pattern.replace("'", "'\\''") + "'"


def find_files(system, more=""):
    """Return the lines that name the files of a system, without its file with settings."""
    lines = []
    for folder, pattern in system.folders.items():
        line = f"  find {folder}"
        if pattern != "*":
            line += f" -name {quoted(pattern)}"
        line += " -type f"
        if (system.settings_file or "").startswith(f"{folder}/"):
            line += f" ! -path {system.settings_file}"
        lines.append(f"{line}{more}\n")
    return "".join(lines)


def record(ssh, system, salt=None, installed=False):
    """Return the state, as something that fits in JSON."""
    salt = salt or secrets.token_hex(8)
    known = {"salt": salt, "secret_setting": quoted(SECRET_SETTING)}
    settings = system.settings_file and SETTINGS.format(file=system.settings_file, **known)
    script = SCRIPT.format(
        salt=salt,
        secret_file=quoted(SECRET_FILE),
        settings=settings or "",
        folders=find_files(system),
        image_files=" ".join(system.image_files),
        program=system.program,
    )
    if installed:  # first: the packages at the end have lines of another form
        script = (
            INSTALLED.replace("@PROGRAMS@", " ".join(system.program_folders)).replace(
                "@FOLDERS@", " ".join(system.folders)
            )
            + script
        )
    found, package = {}, ""
    for line in ssh.ask(script, timeout=120).splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "Package:":
            package = f"package:{rest}"
            found[package] = ""
        elif kind in ("Version:", "Status:"):
            found[package] += f"{rest} "
        elif kind == "link":
            name, _, target = rest.partition(" -> ")
            found[f"link:{name.strip(QUOTES)}"] = target.strip(QUOTES)
        elif kind:
            fingerprint, _, name = rest.partition(" ")
            found[f"{kind}:{name}"] = fingerprint
    return {"salt": salt, "installed": installed, "found": found}


def match(name, pattern):
    """Tell whether a name fits; only * is special."""
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), name) is not None


def differences(before, after, expected=()):
    """Return the names of what differs and is not expected. Both need the same salt."""
    old, new = before["found"], after["found"]
    found = []
    for name in sorted(old.keys() | new.keys()):
        if old.get(name) == new.get(name) or any(match(name, one) for one, _ in expected):
            continue
        what = "new" if name not in old else "gone" if name not in new else "changed"
        found.append(f"{name} ({what})")
    return found
