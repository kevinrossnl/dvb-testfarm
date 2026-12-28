# Tuners that only pretend, for enigma2 on the pc. docs/stream.md explains them.
#
# The result is a folder with everything in its place in the installation, as for
# a plugin (docs/pc.md). enigma2 itself is not changed and not built again.

# The build environment of enigma2, see ../Dockerfile: the same C library.
FROM ghcr.io/openatv/enigma2-buildenv/enigma2-buildenv@sha256:40dc3c3de508a5956413fce413d415fcae9aae02fded8c7e83889ce756c29b4c AS environment
USER root

FROM environment AS build
COPY . /src/
WORKDIR /src
# This is not the work of another project, so `commit` is the version of the files.
RUN set -e; own=/out/opt/dvb-testfarm \
 && mkdir -p "$own/pretend-tuner" "$own/start.d" /out/etc/tuxbox \
 && gcc -O2 -Wall -Werror -shared -fPIC -o "$own/pretend-tuner/tuner.so" tuner.c \
 && cp tuner.py nim_sockets settings "$own/pretend-tuner/" \
 && cp start.sh "$own/start.d/pretend-tuner.sh" \
 && cp satellites.xml cables.xml terrestrial.xml /out/etc/tuxbox/ \
 && cat tuner.c tuner.py start.sh | sha1sum | cut -c1-40 >"$own/pretend-tuner/commit"

FROM scratch
COPY --from=build /out /
