# The image of a receiver, supplied by the user, with what is needed to run it in
# a container. docs/images.md explains it. What comes out holds closed files of
# that image: never publish it.
#
#   image          the image itself, made ready
#   commit         the same, with the files that one commit of enigma2 changes
#   pretend-tuner  the files of docker/pc/pretend-tuner, for the processor of a receiver
#
# `BASE` is the file system of the receiver, brought in with `docker import`. The
# extra build context `pc` is the folder docker/pc. `GLES=mesa` is for an enigma2
# that draws with OpenGL ES. No program of the receiver runs here, so building
# works on any computer.

ARG BASE=scratch
ARG GLES=none
FROM --platform=$BUILDPLATFORM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS tools
ENV DEBIAN_FRONTEND=noninteractive

# The libraries are linked with nothing. They then take what they need from the C
# library of the image, however old that is.
FROM --platform=$BUILDPLATFORM tools AS compiler
RUN apt-get update && apt-get install -y --no-install-recommends \
      gcc-arm-linux-gnueabihf libc6-dev-armhf-cross libegl-dev libgles-dev patchelf
# Without the 64-bit clock of Debian, that gives ioctl and open other names.
ENV LIBRARY="arm-linux-gnueabihf-gcc -U_TIME_BITS -U_FILE_OFFSET_BITS -shared -fPIC -O2 -Wall -Werror -nostdlib"

FROM --platform=$BUILDPLATFORM compiler AS programs
COPY screen.h screen.c limit.c picture.c window.c /src/
WORKDIR /src
# Only the headers of EGL: they are the same for every processor.
RUN mkdir /headers /out && cp -r /usr/include/EGL /usr/include/GLES2 /usr/include/KHR /headers/ \
 && $LIBRARY -o /out/screen.so screen.c -lgcc \
 && $LIBRARY -DEGL_NO_X11 -I/headers -o /out/window.so window.c -lgcc \
 && for name in limit picture; do \
      arm-linux-gnueabihf-gcc -static -O2 -Wall -Werror -o "/out/$name" "$name.c" || exit 1; done

FROM --platform=$BUILDPLATFORM compiler AS tuner
COPY --from=pc pretend-tuner /src
WORKDIR /src
RUN set -e; own=/out/opt/dvb-testfarm \
 && mkdir -p "$own/pretend-tuner" "$own/start.d" /out/etc/tuxbox \
 && $LIBRARY -o "$own/pretend-tuner/tuner.so" tuner.c -lgcc \
 && cp tuner.py nim_sockets settings "$own/pretend-tuner/" \
 && cp start.sh "$own/start.d/pretend-tuner.sh" \
 && cp satellites.xml cables.xml terrestrial.xml /out/etc/tuxbox/ \
 && cat tuner.c tuner.py start.sh | sha1sum | cut -c1-40 >"$own/pretend-tuner/commit"

FROM scratch AS pretend-tuner
COPY --from=tuner /out /

FROM --platform=$BUILDPLATFORM tools AS gles-none
RUN mkdir /gles

# Mesa draws without a graphics chip. It gets a folder of its own, with all that it
# needs except the C library, so that the image keeps its own versions of the rest.
FROM --platform=$BUILDPLATFORM compiler AS gles-mesa
RUN dpkg --add-architecture armhf && apt-get update \
 && apt-get install -y --no-install-recommends \
      libegl-mesa0:armhf libegl1:armhf libgl1-mesa-dri:armhf libgles2:armhf
COPY mesa.sh /
RUN sh /mesa.sh /usr/lib/arm-linux-gnueabihf /gles /opt/dvb-testfarm/gles

FROM --platform=$BUILDPLATFORM gles-${GLES} AS gles

FROM --platform=$BUILDPLATFORM tools AS source
ARG REPOSITORY=openatv/enigma2
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git python3
# The history, without the content of the files. Git fetches that when needed.
RUN git clone --quiet --no-checkout --filter=blob:none "https://github.com/$REPOSITORY.git" /src
COPY --from=pc changes.py /tools/
COPY commit.py /tools/

FROM --platform=$BUILDPLATFORM source AS files
ARG REVISION
RUN python3 /tools/commit.py /src /out "$REVISION"

# Only the files, a shell and what they need: for a test without enigma2.
FROM ${BASE} AS files-only
COPY --from=programs /out/limit /opt/dvb-testfarm/
COPY start.sh /opt/dvb-testfarm/
ENTRYPOINT []
CMD ["/bin/sh", "/opt/dvb-testfarm/start.sh"]

FROM files-only AS image
COPY --from=programs /out/screen.so /out/window.so /out/picture /opt/dvb-testfarm/
COPY --from=gles /gles /opt/dvb-testfarm/gles
COPY --from=pc ask.py /opt/dvb-testfarm/
COPY place.py enigma2.sh /opt/dvb-testfarm/
COPY settings /etc/enigma2/settings
COPY --from=pc probe.py /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/plugin.py
COPY empty.py /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/__init__.py

FROM image AS commit
COPY --from=files /out /opt/dvb-testfarm/version
