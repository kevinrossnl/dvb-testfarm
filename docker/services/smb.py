# SPDX-License-Identifier: GPL-2.0-or-later
"""Network storage with SMB (Samba). The share is called `media`; no password."""

from pathlib import Path

PORT = 445
SETTINGS = """\
[global]
server role = standalone server
smb ports = {port}
disable netbios = yes
map to guest = bad user
guest account = root
load printers = no
printcap name = /dev/null
disable spoolss = yes
log file = /dev/stdout
max log size = 0
lock directory = /tmp/samba
state directory = /tmp/samba
cache directory = /tmp/samba
pid directory = /tmp/samba
private dir = /tmp/samba
ncalrpc dir = /tmp/samba/ncalrpc

[media]
path = {files}
guest ok = yes
read only = {read_only}
"""


def prepare(options, files):
    Path("/tmp/samba").mkdir(exist_ok=True)
    text = SETTINGS.format(
        port=PORT, files=files, read_only="yes" if options.get("read_only") else "no"
    )
    Path("/tmp/smb.conf").write_text(text)
    return [
        "smbd", "--foreground", "--no-process-group", "--debug-stdout",
        "--configfile=/tmp/smb.conf",
    ]  # fmt: skip
