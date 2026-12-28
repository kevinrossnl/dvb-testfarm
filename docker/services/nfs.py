# SPDX-License-Identifier: GPL-2.0-or-later
"""Network storage with NFS 4 (NFS-Ganesha). The export is called `/media`.

An NFS server normally needs the kernel, or the right to open any file of the
computer. This one keeps its files in memory instead and needs neither. So a
file is at most 2 MB, and what a client wrote is gone after `down`.
"""

import subprocess
from pathlib import Path

PORT = 2049
LARGEST = 2 * 1024 * 1024
SETTINGS = """\
NFS_CORE_PARAM {{
  Protocols = 4; NFS_Port = {port}; Enable_UDP = false; Enable_NLM = false;
  Enable_RQUOTA = false; allow_set_io_flusher_fail = true;
}}
NFSv4 {{ Graceless = true; RecoveryBackend = fs; }}
MEM {{ Inode_Size = {largest}; }}
EXPORT {{
  Export_Id = 1; Path = /media; Pseudo = /media; Access_Type = RW;
  Squash = None; SecType = sys; FSAL {{ Name = MEM; }}
}}
"""


def prepare(options, files):
    for file in files.iterdir():
        if file.is_dir() or file.stat().st_size > LARGEST:
            raise RuntimeError(f"{file.name}: only files of at most 2 MB, and no folders")
    Path("/run/ganesha").mkdir(exist_ok=True)
    Path("/tmp/ganesha.conf").write_text(SETTINGS.format(port=PORT, largest=LARGEST))
    return [
        "ganesha.nfsd", "-F", "-f", "/tmp/ganesha.conf", "-L", "/dev/stdout",
        "-p", "/tmp/ganesha.pid",
    ]  # fmt: skip


def fill(files):
    for file in sorted(files.iterdir()):
        target = f"nfs://127.0.0.1/media/{file.name}?version=4&nfsport={PORT}"
        done = subprocess.run(["nfs-cp", file, target], capture_output=True, text=True, timeout=20)
        if done.returncode:
            raise RuntimeError(f"cannot fill the share: {done.stderr or done.stdout}")
