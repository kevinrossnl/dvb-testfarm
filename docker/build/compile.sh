#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Compile enigma2 in a container that is used once. The source is not modified.
#
# Usage: compile.sh COMMIT DRAWING JOBS [SIZE]
#
# With SIZE, the input begins with a diff of so many bytes, to put on top of the commit.
#
# The installation goes to standard output as a tar.gz file, the log to standard
# error. The Dockerfile of the variant sets what differs between variants:
#   PYTHON_VERSION   such as 3.13
#   CONFIGURE        more options for configure
#   EGL_OPTIONS      what goes with egl, if it can draw in a window
#   SDL_CXXFLAGS     more options for the compiler, only when it draws with SDL
set -euo pipefail
exec 3>&1 1>&2 4<&0
commit=$1 drawing=$2 jobs=$3 size=${4:-0}
head -c "$size" <&4 >/change.diff

# The input closes when pytest is gone, also when it was killed. Stop then.
{ cat <&4 >/dev/null; kill -KILL -1; } &

case $drawing in
  sdl) options="--with-libsdl=yes" ;;
  framebuffer) options="--with-libsdl=no" ;;
  egl) options="${EGL_OPTIONS:---with-libsdl=no} --with-egl=yes" ;;
  *) echo "error: unknown way of drawing: $drawing"; exit 2 ;;
esac

cd /src
git cat-file -e "$commit^{commit}" 2>/dev/null || git fetch --quiet origin "$commit"
git checkout --quiet --detach "$commit"
test "$size" = 0 || git apply --index --whitespace=nowarn /change.diff
if [ "$drawing" = egl ] && ! grep -q with-egl configure.ac; then
  # configure only warns about an option it does not know, and draws in another way.
  echo "error: this commit cannot draw with egl"
  exit 1
fi

# Files that did not change since an earlier build come from this cache.
export CC="ccache $CC" CXX="ccache $CXX"
export LIBS="-L/usr/lib/x86_64-linux-gnu -lpython$PYTHON_VERSION"
export CPPFLAGS="-I/usr/include/python$PYTHON_VERSION"

autoreconf -i
# shellcheck disable=SC2086 # these are lists of options
./configure --prefix=/usr --libdir=/usr/lib --sysconfdir=/etc --localstatedir=/var \
  --with-boxtype=nobox --with-textlcd ac_cv_prog_c_openmp=-fopenmp $options ${CONFIGURE:-}
flags=()
if [ "$drawing" = sdl ] && [ -n "${SDL_CXXFLAGS:-}" ]; then
  flags=("CXXFLAGS=$(sed -n 's/^CXXFLAGS = //p' Makefile) $SDL_CXXFLAGS")
fi
make -j"$jobs" "${flags[@]}"
make install DESTDIR=/built "${flags[@]}"
# The build of OpenViX updates its translations; nothing else may change.
changed=$(git diff --name-only -- . ':!po')
test -z "$changed" || { echo "error: the build changed the source: $changed"; exit 1; }

# An image of a receiver has a package for every language.
mkdir -p /built/var/lib/opkg/info
for folder in /built/usr/share/enigma2/po/*/; do
  language=$(basename "$folder" | tr A-Z_ a-z-)
  touch "/built/var/lib/opkg/info/enigma2-locale-$language.control"
done
ccache --show-stats | head -n 5

cd /built
tar --create -- * | gzip -1 >&3
