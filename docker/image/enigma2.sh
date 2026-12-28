#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Run the enigma2 of the image once, and write down how it ended. The script of
# the image itself starts enigma2 again and again, and wants the drivers.
here=/opt/dvb-testfarm

rm -f "$here/ended" "$here/socket"
ulimit -c 0
export HOME=/home/root LANG=C.UTF-8 ENIGMA_DEBUG_LVL=4
# Not every image knows that language, so take what its own script sets.
own=$(sed -n 's/^[[:space:]]*export LC_ALL=//p' /usr/bin/enigma2.sh 2>/dev/null | head -n 1)
test -z "$own" || export LC_ALL="$own"

preload=$here/screen.so
if [ -e "$here/gles/mesa.json" ]; then  # it draws with OpenGL ES, see window.c
  preload=$preload:$here/window.so:$here/gles/libEGL.so.1:$here/gles/libGLESv2.so.2
  export __EGL_VENDOR_LIBRARY_FILENAMES="$here/gles/mesa.json" LIBGL_DRIVERS_PATH="$here/gles"
  export LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=2 MESA_SHADER_CACHE_DISABLE=true
fi
cd "$HOME" || exit 1
LD_PRELOAD=$preload /usr/bin/enigma2 >>/tmp/enigma2.log 2>&1 </dev/null
echo $? >"$here/ended"
