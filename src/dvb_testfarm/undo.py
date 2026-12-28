# SPDX-License-Identifier: GPL-2.0-or-later
"""Put back what a test changed on a receiver.

Before a test may change something, a folder on the receiver gets a copy of all
settings and channel lists, and a script that puts everything back. Later files are
added just before they change. Nothing of that depends on this computer: after a cut
off round any other computer can run the script, and so can the user by hand.

The folder is on the storage of the image itself, never on a shared disk: it holds
the settings with their passwords, and it belongs to this image only. Files that hold
nothing but a secret, such as a token, are not copied. A test cannot change them.
"""

import hashlib
import io
import re
import shlex
import tarfile
import time
from fnmatch import fnmatchcase

from .lock import NETWORK
from .outcome import NoResult, Reason
from .screens.files import KEPT
from .state import EACH, SECRET_FILE, match, quoted

ROOT = "/var/lib/dvb-testfarm"
STOP_LIMIT = 60  # seconds
TOO_OLD = 24 * 60 * 60  # seconds; by then the user may have changed things on purpose
MARGIN_KB = 10 * 1024
LONGEST = 10  # names in a message
# Ours, or what Python and a crash leave behind.
IGNORED = re.compile(r"/__pycache__(/|$)|/[^/]*rash[^/]*\.log$")
# What any receiver changes by itself, and why; a system can add to it. `*` is a part of
# one name, `**` anything.
# Databases of Samba with settings, such as the passwords, are not here on purpose.
BY_ITSELF = (
    (("/var/log/**",), "logs; what is new in them is in the report"),
    (("/var/run/**", "/var/lock/**", "/var/volatile/**"), "only for this start of the receiver"),
    (
        (
            *(f"/var/lib/samba/{name}.tdb" for name in ("brlock", "g_lock", "gencache", "leases")),
            *(f"/var/lib/samba/{name}.tdb" for name in ("locking", "names", "smbd_cleanupd")),
            *("/var/lib/samba/smbXsrv_*.tdb", "/var/lib/samba/msg.*/**"),
        ),
        "Samba notes who is connected",
    ),
)
# Files here cannot be put back, or decide whether the receiver starts at all.
# Some receivers mount the storage with /boot a second time as /, and then those are in / too.
REFUSED = (
    "/boot|/boot/*|/STARTUP*|/zImage*|/linuxrootfs*|/dev/*|/proc/*|/sys/*|/var/lib/dvb-testfarm*"
)

# In every script: whether a program runs, by the name the kernel gives it.
RUNNING = """\
running() {
  for file in /proc/[0-9]*/comm; do
    read -r program <"$file" && [ "$program" = "$1" ] && return 0
  done 2>/dev/null
  return 1
}
stop_program() {
  running @PROGRAM@ || return 0
  @STOP@
  tries=0
  while running @PROGRAM@; do
    tries=$((tries + 1))
    [ $tries -lt @LIMIT@ ] || { echo "@NAME@ does not stop"; return 1; }
    sleep 1
  done
}
""".replace("@LIMIT@", str(STOP_LIMIT))

# `list` has a line for every file that is not in one of the folders:
#   kept PATH    there is a copy                  none PATH    it did not exist
#   folder PATH  this folder did not exist        cache PATH   remove PATH.*.pyc
CRASHES = """\
crashes() {
  for path in @CRASHES@; do
    [ ! -e "$path" ] || echo "$path"
  done
}
"""

# What is not as a file with sums says. Not with `md5sum -c`: not every image has that.
DAMAGED = """\
damaged() {
  while IFS= read -r line; do
    path=${line#*  }
    now=$(md5sum 2>/dev/null <"$path" | cut -c 1-32)
    [ "$now" = "${line%%  *}" ] || echo "$path"
  done <"$1" 2>/dev/null
}
"""

# Of every file and folder; a link has no rights of its own.
RIGHTS = (
    EACH
    + """\
rights() {
  find "$1" ! -type l | each stat -c '%a %u %g %n' 2>/dev/null
}
"""
)

# Whether a path is on storage that other devices may share. Answers without touching it.
ON_NETWORK = """\
on_network() {
  on= type=
  while read -r device point kind rest; do
    case $1/ in "${point%/}"/*) [ ${#point} -ge ${#on} ] && on=$point type=$kind ;; esac
  done </proc/mounts
  case $type in @NETWORK@) return 0 ;; esac
  return 1
}
"""

RESTORE = (
    """\
#!/bin/sh
# Puts back what a test with dvb-testfarm changed on this receiver, and starts
# @NAME@ again. To run it by hand: sh restore.sh
# Exit code: 0 all is as it was; 20 @NAME@ does not stop; 21 not everything is.
PATH=$PATH:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
export PATH
unset DVB_TESTFARM_RUN DVB_TESTFARM_ROUND
here=@HERE@
[ -e $here/ready ] || exit 0  # nothing has been changed yet
"""
    + RUNNING
    + CRASHES
    + DAMAGED
    + RIGHTS
    + ON_NETWORK
    + """\
stop_program || exit 20

if [ -f $here/mounts ]; then
  while IFS= read -r path; do
    ! grep -q " $path " /proc/mounts || umount "$path" || echo "wrong $path"
  done <$here/mounts
fi

put_back() {
  mkdir -p "${1%/*}"
  cp -pP "$here/files$1" "$1.dvb-testfarm" || { rm -f "$1.dvb-testfarm"; return 1; }
  # Into a folder, or a link to one, `mv` would put it inside.
  if [ -L "$1" ]; then rm -f "$1"; elif [ -d "$1" ]; then rm -rf "$1"; fi
  mv -f "$1.dvb-testfarm" "$1"
}
while IFS= read -r folder; do
  find "$folder" ! -type d | grep -ivE @SKIPPED@ | while IFS= read -r path; do
    [ -e "$here/files$path" ] || [ -L "$here/files$path" ] || rm -f "$path"
  done
  find "$folder" -type d | sort -r | while IFS= read -r path; do
    [ -d "$here/files$path" ] || rmdir "$path" 2>/dev/null
  done
  find "$here/files$folder" ! -type d | while IFS= read -r copy; do
    path=${copy#$here/files}
    [ ! -L "$copy" ] && [ ! -L "$path" ] && cmp -s "$copy" "$path" || put_back "$path"
  done
  find "$here/files$folder" -type d | while IFS= read -r copy; do
    mkdir -p "${copy#$here/files}"
  done
  rights "$folder" >$here/now
  grep -vxFf $here/now $here/rights | while read -r mode user group path; do
    case $path in "$folder"|"$folder"/*) [ -e "$path" ] || continue ;; *) continue ;; esac
    chown "$user:$group" "$path"
    chmod "$mode" "$path"
  done
done <$here/folders
if [ -f $here/list ]; then
  while read -r kind path; do
    case $kind in cache) rm -f "$path".*.pyc ;; esac
  done <$here/list
  while read -r kind path; do
    case $kind in
      kept) put_back "$path" ;;
      none) rm -f "$path" ;;
      folder) rm -rf "$path" ;;
    esac
  done <$here/list
fi
crashes | while IFS= read -r path; do  # they are in the report of the test
  # Another receiver can write in the same folder, and then it is not ours to remove.
  grep -qxF "$path" $here/crashes || on_network "$(readlink -f "$path")" || rm -f "$path"
done
rm -rf /tmp/dvb-testfarm-*  # what our own tools leave there; /tmp stays until a restart
sync

# The sums are of the files themselves, made before the copies.
damaged $here/sums | sed 's/^/wrong /' >$here/wrong
[ ! -f $here/list ] || while read -r kind path; do
  case $kind in
    none|folder) [ ! -e "$path" ] && [ ! -L "$path" ] || echo "wrong $path" ;;
    kept) [ "$(readlink "$here/files$path")" = "$(readlink "$path")" ] || echo "wrong $path" ;;
  esac
done <$here/list >>$here/wrong
# And the other way around: nothing that is new, and all rights. A part of this script
# that was stopped shows here.
while IFS= read -r folder; do
  find "$folder" ! -type d | grep -ivE @SKIPPED@ | while IFS= read -r path; do
    [ -e "$here/files$path" ] || [ -L "$here/files$path" ] || echo "wrong $path"
  done
  find "$here/files$folder" -type l | while IFS= read -r copy; do
    path=${copy#$here/files}
    [ "$(readlink "$copy")" = "$(readlink "$path")" ] || echo "wrong $path"
  done
  rights "$folder" >$here/now
  grep -vxFf $here/now $here/rights | while read -r mode user group path; do
    case $path in "$folder"|"$folder"/*) [ ! -e "$path" ] || echo "wrong $path" ;; esac
  done
done <$here/folders >>$here/wrong
sort -u $here/wrong >$here/now && cat $here/now >$here/wrong
cat $here/wrong

@START@
if [ -f $here/cron ]; then
  while read -r name script; do
    running "$name" && continue
    if [ -n "$script" ]; then
      "$script" start </dev/null >/dev/null 2>&1
    else
      each sh -c '"$@" </dev/null >/dev/null 2>&1 &' sh <$here/cron.$name
    fi
    sleep 1
    running "$name" || echo "wrong $name" | tee -a $here/wrong
  done <$here/cron
fi
[ ! -s $here/wrong ] || exit 21
# Nobody may do this again when the answer gets lost: the user can change things from now on.
rm -f $here/ready
sync
"""
)

BEGIN = (
    CRASHES
    + DAMAGED
    + RIGHTS
    + """\
here=@HERE@
umask 077
room=$(df -Pk @PARENT@ | sed -n '$s/  */ /gp' | cut -d ' ' -f 4)
used=$(du -sk @FOLDERS@ 2>/dev/null | cut -f 1 | while read -r one; do
  total=$((${total:-0} + one)); echo $total; done | tail -n 1)
[ "$room" -gt $((${used:-0} + @MARGIN@)) ] || { echo "failed: too little room"; exit 0; }
mkdir -p $here/files || exit 1
echo @NOW@ @STANDBY@ >$here/begin
cat >$here/restore.sh <<'END_OF_RESTORE'
@RESTORE@END_OF_RESTORE
crashes >$here/crashes
: >$here/folders
for folder in @FOLDERS@; do
  [ -d "$folder" ] || continue
  echo "$folder" >>$here/folders
  rights "$folder" >>$here/rights
  find "$folder" -type d | while IFS= read -r path; do mkdir -p "$here/files$path"; done
  find "$folder" ! -type d | grep -ivE @SKIPPED@ | while IFS= read -r path; do
    [ -L "$path" ] || echo "$(md5sum <"$path" | cut -c 1-32)  $path" >>$here/sums
    cp -pP "$path" "$here/files$path" || echo "failed: no copy of $path"
  done
done
@COUNT@# Did the program write one of them in the meantime?
[ ! -f $here/sums ] || damaged $here/sums | sed 's/^/failed: this changed while copying: /'
: >>$here/sums
: >>$here/rights
# Programs write small files in /etc again with the same content. That is no change.
cd / && find ./etc -xdev ! -type d >$here/etc.names
each stat -c '%F %a %u:%g %N' <$here/etc.names >$here/etc.rights 2>/dev/null
find ./etc -xdev -type f -size -1024k | each md5sum >$here/etc.sums 2>/dev/null
sync
"""
)

# What has no copy would be taken for new, and removed. So count them.
COUNT = """\
wanted=$(find $(cat $here/folders) ! -type d | grep -civE @SKIPPED@)
[ "$wanted" -gt 0 ] && [ "$(find $here/files ! -type d | wc -l)" -eq "$wanted" ] ||
  echo "failed: not every file was copied"
"""

# A copy that is not complete never gets `ready`, and then nothing may change.
READY = """\
here=@HERE@
: >$here/ready
sync
"""

# Tasks that the receiver runs by the clock. Those of plugins are in the program itself.
CRON_OFF = """\
here=@HERE@
unset DVB_TESTFARM_RUN DVB_TESTFARM_ROUND
for file in /proc/[0-9]*/comm; do
  read -r name <"$file" || continue
  case $name in crond|cron|atd|anacron) ;; *) continue ;; esac
  grep -q "^$name " $here/cron 2>/dev/null && continue
  folder=${file%/comm}
  tr '\\0' '\\n' <$folder/cmdline >$here/cron.$name
  script=
  for one in /etc/init.d/*; do
    case $name:${one##*/} in
      "$name:$name"|"$name:"*-"$name"|*cron*:*cron*) [ -x "$one" ] && script=$one ;;
    esac
  done
  echo "$name $script" >>$here/cron
  sync
  [ -z "$script" ] || "$script" stop </dev/null >/dev/null 2>&1
  tries=0
  while read -r now 2>/dev/null <"$file" && [ "$now" = "$name" ]; do
    tries=$((tries + 1))
    [ $tries -ne 3 ] || kill ${folder##*/}
    [ $tries -lt 10 ] || { echo "$name does not stop"; break; }
    sleep 1
  done
done 2>/dev/null
"""

# For `find` from /: what does not belong to the storage of the image, as a list of paths
# after `-prune`. The storage can be mounted twice, such as on / and on /boot. What was seen
# already is skipped, or all of it would be told twice, and by names that nobody knows.
ON_IMAGE = """\
set -- -path ./proc -o -path ./sys -o -path ./dev -o -path ./run -o -path ./tmp
seen=" $(stat -c %d:%i .) "
storage=${seen%%:*}:
folder=$(sed -n 's,^.*rootsubdir=\\([^ ]*\\).*,\\1,p' /proc/cmdline)
while read -r device point kind rest; do
  [ "$point" != / ] || continue
  case $kind in @NETWORK@) continue ;; esac  # a server that is gone would not answer
  for place in ".$point" ${folder:+".$point/$folder"}; do
    [ -d "$place" ] && id=$(stat -c %d:%i "$place") || continue
    case " $id" in "$storage"*) ;; *) continue ;; esac  # `-xdev` skips the others
    case $seen in *" $id "*) set -- "$@" -o -path "$place" ;; *) seen="$seen$id " ;; esac
  done
done </proc/mounts
"""

# What changed on the storage of the image since the copies were made. The moment on
# which the system noted a change (%Z) cannot be set back by a program, as other times can.
CHANGED = (
    EACH
    + ON_NETWORK
    + """\
here=@HERE@
[ -e $here/ready ] || exit 0
[ ! -f $here/list ] || sed 's/^/known /' $here/list
[ ! -f $here/mounts ] || sed 's/^/known kept /' $here/mounts
since=$(stat -c %Z $here/begin 2>/dev/null)
if [ -n "$since" ]; then
  cd / || exit 1
"""
    + ON_IMAGE
    + """\
  # Without an answer here nothing would be told, as if nothing had changed.
  [ "$(find . -maxdepth 0 \\( "$@" \\) -prune -o -print 2>/dev/null)" = . ] || echo blind
  find . -xdev \\( "$@" \\) -prune -o -print 2>/dev/null |
    each stat -c '%Z %A %n' 2>/dev/null |
    while read -r moment mode path; do
      [ "$moment" -gt "$since" ] || continue
      kind=changed
      case $mode$path in
        d*) ;;
        *./etc/*)
          if grep -qxF "$(stat -c '%F %a %u:%g %N' "$path")" $here/etc.rights 2>/dev/null &&
            { [ -L "$path" ] || grep -qxF "$(md5sum "$path")" $here/etc.sums; }
          then kind=same; fi ;;
      esac
      echo "$kind $mode ${path#.}"
    done
  while IFS= read -r path; do
    [ -e "$path" ] || [ -L "$path" ] || echo "gone - ${path#.}"
  done <$here/etc.names
else
  echo blind
fi
# Recordings go where the settings say, and that can be a folder of another device.
{
@RECORDINGS@  :
} >$here/recordings
(
  sort -u $here/recordings | while IFS= read -r folder; do
    folder=$(readlink -f "$folder") && on_network "$folder" || continue
    find "$folder" -maxdepth 1 -type f -newer $here/begin | sed 's/^/network /'
  done
) >$here/network 2>/dev/null &
# A server that is gone lets everything wait that asks for it.
tries=0
while kill -0 $! 2>/dev/null && [ $tries -lt 10 ]; do tries=$((tries + 1)); sleep 1; done
kill $! 2>/dev/null
cat $here/network
"""
)

# `keep PATH` copies a file that is going to change, and prints where it really is.
KEEP = (
    ON_NETWORK
    + """\
here=@HERE@
umask 077
# Another computer can have done it, when this one slept and its lock expired.
[ -e $here/ready ] || { echo "what this round changed was put back already"; exit 0; }
there() { [ -e "$1" ] || [ -L "$1" ]; }
real() {
  base=${1%/*}
  rest=/${1##*/}
  while [ ! -d "$base/" ]; do
    rest=/${base##*/}$rest
    base=${base%/*}
  done
  base=$(readlink -f "$base/")
  echo "${base%/}$rest"
}
keep() {
  path=$(real "$1")
  if [ "$2" != itself ] && [ -L "$path" ]; then
    link=$path
    path=$(readlink -f "$link")
    [ -n "$path" ] || { echo "$link points to nothing"; return; }
  fi
  case $path in
    @REFUSED@) echo "refused $path"; return ;;
  esac
  if echo "$path" | grep -qiE @SECRET@; then echo "secret $path"; return; fi
  if on_network "$path"; then echo "network $path"; return; fi
  echo "path $path"
  # With a copy over it the file itself does not change, and what is here is not the original.
  ! grep -qxF "$path" $here/mounts 2>/dev/null || return 0
  # Writing in the file would change it under its other name too.
  if [ "$2" != itself ] && [ -f "$path" ] &&
    ! ls -ld "$path" | grep -qE '^[^ ]+ +1 '; then echo "linked $path"; return; fi
  [ ! -e "$here/files$path" ] || return 0
  while IFS= read -r folder; do
    case $path in "$folder"/*) return ;; esac
  done <$here/folders
  ! grep -qxF -e "kept $path" -e "none $path" $here/list 2>/dev/null || return 0
  # The fixture `files` puts the original in a folder next to it first.
  aside=${path%/*}/@KEPT@
  from=$path
  # A link that was moved there may point to nothing, so ask for the link as well.
  if ! there "$path" && there "$aside/${path##*/}"; then
    from=$aside/${path##*/}
    grep -qxF "folder $aside" $here/list 2>/dev/null || echo "folder $aside" >>$here/list
  fi
  if there "$from"; then
    mkdir -p "$here/files${path%/*}"
    [ -L "$from" ] || echo "$(md5sum <"$from" | cut -c 1-32)  $path" >>$here/sums
    cp -pP "$from" "$here/files$path" || { echo "failed $path"; return; }
    sync
    echo "kept $path" >>$here/list
  else
    new=${path%/*}
    if [ ! -d "$new" ]; then
      while [ ! -d "${new%/*}" ]; do new=${new%/*}; done
      grep -qxF "folder $new" $here/list 2>/dev/null || echo "folder $new" >>$here/list
    fi
    echo "none $path" >>$here/list
  fi
  sync
}
"""
)

# Python stores a compiled copy of a module: in `__pycache__`, or in many images right
# next to it. None of them may stay when the module changes, and those of the new one go
# away after the test.
COMPILED = """\
compiled() {
  module=${1%.*}
  cache=${module%/*}/__pycache__
  if [ -d "$cache" ]; then
    for old in "$cache/${module##*/}".*.pyc; do
      [ ! -e "$old" ] || { keep "$old" itself >/dev/null; rm -f "$old"; }
    done
    echo "cache $cache/${module##*/}" >>$here/list
  elif [ -d "${cache%/*}" ]; then
    grep -qxF "folder $cache" $here/list 2>/dev/null || echo "folder $cache" >>$here/list
  fi
  other=$module.py
  [ "$2" = pyc ] || other=$module.pyc
  # Of a build that brings both, both are new.
  case " @BOTH@ " in *" $other "*) return 0 ;; esac
  keep "$other" itself >/dev/null
  rm -f "$other"
}
"""

COVER = """\
echo "$path" | grep -q '[[:space:]]' && { echo "failed: a space in the name"; exit 0; }
[ -f "$path" ] || { echo "failed: there is no such file"; exit 0; }
! grep -qxF "$path" $here/mounts 2>/dev/null || exit 0
mkdir -p "$here/cover${path%/*}"
cp -p "$path" "$here/cover$path" || { echo "failed: no copy"; exit 0; }
echo "$path" >>$here/mounts
sync
mount --bind "$here/cover$path" "$path" || echo "failed: mount"
"""

LEFT = """\
for folder in @ROOT@/*/; do
  [ -d "$folder" ] || continue
  # Nothing was changed yet, or everything is put back.
  [ -e "$folder/ready" ] || { rm -rf "$folder"; continue; }
  begin=0 standby=
  read -r begin standby <"$folder/begin"
  folder=${folder%/}
  echo "${folder##*/} ${begin:-0} $standby"
done 2>/dev/null
rmdir @ROOT@ 2>/dev/null
true
"""


def by_itself(path, more=()):
    """Tell whether the receiver changes this by itself: a file, or the folder of `**`."""
    for names, _ in (*BY_ITSELF, *more):
        for name in names:
            words = re.split(r"(/\*\*|\*)", name)
            parts = {"/**": "(/.*)?", "*": "[^/]*"}
            if re.fullmatch("".join(parts.get(word, re.escape(word)) for word in words), path):
                return True
    return False


class CannotKeep(Exception):
    """A test wants to change something that dvb-testfarm does not put back."""


def word(path):
    """Return a path as one word for the shell. It must be a full one, without tricks."""
    path = str(path)
    parts = path.split("/")
    if parts[0] or not parts[-1] or {".", ".."} & set(parts) or "\n" in path:
        raise ValueError(f"not the full path of a file: {path!r}")
    return shlex.quote(path)


class Undo:
    """What one round changed on a receiver. `id` is that of the round."""

    def __init__(self, ssh, id, system):
        if not re.fullmatch(r"[\w-]+", id):
            raise ValueError(f"not the id of a round: {id!r}")
        self.ssh = ssh
        self.system = system
        self.folder = f"{ROOT}/{id}"

    def _fill(self, script, **values):
        values = {
            "HERE": self.folder,
            "PARENT": "/var/lib",
            "ROOT": ROOT,
            "COUNT": COUNT if self.system.folders else "",
            "FOLDERS": " ".join(self.system.folders) or "''",
            "SKIPPED": quoted("|".join(filter(None, (SECRET_FILE, self.system.skipped)))),
            "CRASHES": " ".join(self.system.crash_logs),
            "RECORDINGS": self.system.recordings,
            "SECRET": quoted(SECRET_FILE),
            "REFUSED": REFUSED,
            "KEPT": KEPT,
            "MARGIN": str(MARGIN_KB),
            "NETWORK": "|".join(NETWORK),
            **values,
        }
        for name, value in values.items():
            script = script.replace(f"@{name}@", value)
        return self.system.fill(script)

    def begin(self, standby=False, now=None):
        """Copy the settings and channel lists, and stop the tasks of the receiver.

        `standby` is for whoever has to finish this.
        """
        script = self._fill(
            BEGIN,
            NOW=str(int(now or time.time())),
            STANDBY="standby" if standby else "on",
            RESTORE=self._fill(RESTORE),
        )
        failed = [line for line in self.ssh.ask(script, timeout=180).splitlines() if line]
        if failed:
            self.forget()
            raise NoResult(
                Reason.ERROR,
                f"{self.ssh.name}: cannot keep a copy on the receiver, so the test may not change"
                f" anything: {failed[0].removeprefix('failed: ')}",
            )
        self.ssh.ask(self._fill(READY))
        if problem := self.ssh.ask(self._fill(CRON_OFF), timeout=60).strip():
            raise RuntimeError(problem)

    def _keep(self, script, timeout=60):
        """Run a script that calls `keep`, and return the real paths and the other lines."""
        paths, rest = [], []
        for line in self.ssh.ask(self._fill(KEEP) + script, timeout).splitlines():
            kind, _, path = line.partition(" ")
            if kind == "path":
                paths.append(path)
            elif kind == "refused":
                raise CannotKeep(f"{path}: a test never changes this on a receiver")
            elif kind == "secret":
                raise CannotKeep(f"{path}: holds a secret, so it is not copied and not changed")
            elif kind == "network":
                raise CannotKeep(f"{path}: is on network storage, that other devices use too")
            elif kind == "linked":
                raise CannotKeep(f"{path}: has another name too, and that would change with it")
            else:
                rest.append(line)
        if rest:
            raise RuntimeError(f"{self.ssh.name}: {'; '.join(rest)}")
        return paths

    def keep(self, path):
        """Make sure that this file is put back after the test. Return its real path."""
        (path,) = self._keep(f"keep {word(path)}\n")
        return path

    def write(self, path, data):
        """Put bytes in a file, which keeps its rights."""
        path = shlex.quote(self.keep(path))
        self.ssh.put(f"{self.folder}/new", data)
        answer = self.ssh.call(f"cat {self.folder}/new >{path} && rm -f {self.folder}/new")
        if answer.code:
            message = answer.stderr.decode(errors="replace").strip()
            missing = re.search("No such file|nonexistent", message)
            raise (FileNotFoundError if missing else OSError)(f"{path}: {message}")

    def cover(self, path):
        """Put a copy over a file. What is written goes to the copy.

        The file itself is never touched, and a restart of the receiver takes the copy
        away. For files that the receiver needs to be reached.
        """
        self._keep(f"path=$(readlink -f {word(path)})\n" + self._fill(COVER))

    def install(self, files):
        """Put files in their place: {path: (bytes, mode)}. The program must not run.

        None instead of the bytes: there must be no such file.

        The compiled forms of Python that do not belong to them go away.
        """
        archive, sums, script = io.BytesIO(), "", COMPILED
        script += "! running @PROGRAM@ || { echo '@NAME@ still runs'; exit 0; }\n"
        with tarfile.open(fileobj=archive, mode="w") as tar:
            for path, (data, mode) in sorted(files.items()):
                name = word(path)
                script += f"keep {name} itself\n"
                if path.endswith((".py", ".pyc")) and "/__pycache__/" not in path:
                    script += f"compiled {name} {path.rpartition('.')[2]}\n"
                if data is None:
                    script += f"rm -f {name}\n"
                    continue
                member = tarfile.TarInfo(path.lstrip("/"))
                member.size, member.mode, member.mtime = len(data), mode, int(time.time())
                tar.addfile(member, io.BytesIO(data))
                sums += f"{hashlib.md5(data, usedforsecurity=False).hexdigest()}  {path}\n"
        both = " ".join(path for path in files if files[path][0] is not None)
        self._keep(self.system.fill(RUNNING + script).replace("@BOTH@", both), timeout=120)
        self.ssh.put(f"{self.folder}/new", archive.getvalue(), timeout=300)
        done = self.ssh.call(
            f"{DAMAGED}cd / && tar xf {self.folder}/new &&"
            f" rm -f {self.folder}/new && sync || exit 1\n"
            f"cat >{self.folder}/check <<'END_OF_SUMS'\n{sums}END_OF_SUMS\n"
            f"wrong=$(damaged {self.folder}/check)\n"
            '[ -z "$wrong" ] || { echo "$wrong" >&2; exit 1; }\n',
            timeout=180,
        )
        if done.code:
            raise OSError(
                f"{self.ssh.name}: the files are not in their place:"
                f" {done.stderr.decode(errors='replace').strip()}"
            )

    def unexpected(self, expected=(), ours=()):
        """Return what changed and will not be put back, as texts for a person.

        For the moment after the test and before `restore`. Of other disks than that of
        the image nothing is known, apart from new files where recordings go.
        """
        known, trees, caches, files, folders, network = set(ours), [], [], [], [], []
        same, gone, blind = [], [], False
        for line in self.ssh.ask(self._fill(CHANGED), timeout=180).splitlines():
            kind, _, rest = line.partition(" ")
            what, _, path = rest.partition(" ")
            if kind == "blind":
                blind = True
            elif kind == "network":
                network.append(rest)
            elif kind in ("same", "gone"):
                (same if kind == "same" else gone).append(path)
            elif kind == "known":
                {"folder": trees, "cache": caches}.get(what, []).append(path)
                known.add(path)
            elif kind == "changed":
                (folders if what.startswith("d") else files).append(path)

        def expect(path):
            return (
                path in known
                or IGNORED.search(path)
                or any(fnmatchcase(path, one) for one in self.system.crash_logs)
                or f"{path}/".startswith((*(f"{one}/" for one in self.system.folders), f"{ROOT}/"))
                or by_itself(path, self.system.by_itself)
                or any(path.startswith(f"{tree}/") for tree in trees)
                or any(path.startswith(f"{cache}.") for cache in caches)
                or any(match(f"file:{path}", one) for one, _ in expected)
            )

        texts = [path for path in files if not expect(path)]
        texts += [f"{path} (gone)" for path in gone if not expect(path)]
        # A folder changes with the names in it. Without a reason there, a name is gone.
        reasons = {path.rpartition("/")[0] for path in [*files, *folders, *known, *same, *gone]}
        reasons |= {path.rpartition("/")[0] for path in (ROOT, *self.system.folders)}
        texts += [
            f"{path or '/'} (a name was removed there, or its rights changed)"
            for path in folders
            if path not in reasons and not expect(path)
        ]
        found = []
        if blind:
            found.append(
                "this receiver cannot tell which other files changed: `stat` or `find` misses"
                " something there"
            )
        if texts:
            more = f" and {len(texts) - LONGEST} more" if len(texts) > LONGEST else ""
            found.append(
                "changed outside what is put back, by the test or by the receiver itself:"
                f" {', '.join(texts[:LONGEST])}{more}"
            )
        if network:
            found.append(f"new on network storage, and it stays there: {', '.join(network)}")
        return found

    def restore(self):
        """Put everything back, check the content, and forget the copies."""
        script = f"[ ! -d {self.folder} ] || sh {self.folder}/restore.sh"
        try:
            answer = self.ssh.call(script, timeout=300)
        except TimeoutError as error:
            raise NoResult(Reason.NOT_RESTORED, str(error)) from None
        if answer.code:
            wrong = "; ".join(
                line.removeprefix("wrong ") for line in answer.text.strip().splitlines()[:10]
            )
            raise NoResult(
                Reason.NOT_RESTORED,
                f"{self.ssh.name}: not put back: {wrong or f'exit code {answer.code}'}. The copies"
                f" are still on the receiver; to try again there: sh {self.folder}/restore.sh",
            )
        self.forget()

    def forget(self):
        self.ssh.ask(f"rm -rf {self.folder}\nrmdir {ROOT} 2>/dev/null\ntrue", timeout=60)


def left_behind(ssh):
    """Return the rounds that changed something and were cut off: {id: (when, in standby)}."""
    lines = [line.split() for line in ssh.ask(LEFT.replace("@ROOT@", ROOT)).splitlines()]
    return {id: (int(begin), rest == ["standby"]) for id, begin, *rest in lines}
