#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Collect Mesa with every library that it needs, except those of the C compiler:
# those of the image are at least as new, and a program can only have one of them.
#
# Usage: mesa.sh LIBRARIES OUTPUT PLACE
#
# PLACE is the folder where they will be. They look there first for each other.
set -e
from=$1 out=$2 place=$3
mkdir -p "$out"
todo="libEGL.so.1 libGLESv2.so.2 libEGL_mesa.so.0"
while [ -n "$todo" ]; do
  next=
  for name in $todo; do
    case $name in
      ld-linux* | libc.so.* | libm.so.* | libdl.so.* | libpthread.so.* | librt.so.* | \
        libgcc_s.so.* | libstdc++.so.*) continue ;;
    esac
    test -e "$out/$name" && continue
    cp -L "$from/$name" "$out/$name"
    next="$next $(patchelf --print-needed "$out/$name" | tr '\n' ' ')"
    patchelf --set-rpath "$place" "$out/$name"
  done
  todo=$(echo $next)
done
cat >"$out/mesa.json" <<END
{"file_format_version": "1.0.0", "ICD": {"library_path": "$place/libEGL_mesa.so.0"}}
END
