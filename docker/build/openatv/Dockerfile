
# From here on: docker/build/openatv/Dockerfile. It comes after docker/pc/Dockerfile,
# and uses its stages, so that what comes from outside is pinned in one place.
#
#   builder  compiles any commit, see compile.sh
#   runner   what goes around such a build, as in the stage `pc`

FROM runtime AS builder
RUN apt-get update --snapshot "$UBUNTU_DATE" \
 && apt-get install --snapshot "$UBUNTU_DATE" -y --no-install-recommends \
      ccache libegl-dev libgles-dev \
 && rm -rf /var/lib/apt/lists/*
COPY --from=swig /swig /
COPY --from=source /src /src
ENV CC=gcc-14 CXX=g++-14 PYTHON_VERSION=3.13 \
    CONFIGURE="PYTHON=python3.13 --with-gstversion=1.0" EGL_OPTIONS=--with-libsdl=yes
COPY --from=recipes compile.sh /

FROM runtime AS runner
# For a build that draws with egl: OpenGL ES without a graphics card.
RUN apt-get update --snapshot "$UBUNTU_DATE" \
 && apt-get install --snapshot "$UBUNTU_DATE" -y --no-install-recommends \
      libegl-mesa0 libegl1 libgl1-mesa-dri libgles2 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=locales /usr/lib/locale /usr/lib/locale
COPY --from=skin /skin/usr /usr
COPY --from=skin /skin/etc /etc
RUN mkdir -p /etc/enigma2 /media/hdd
COPY enigma.info /usr/lib/enigma.info
COPY settings /etc/enigma2/settings
COPY probe.py /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/plugin.py
RUN touch /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/__init__.py
COPY ask.py place.py start.sh /opt/dvb-testfarm/
ENV DISPLAY=:7 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 ENIGMA_DEBUG_LVL=4 ENIGMA_DEBUG_TIME=1
WORKDIR /root
ENTRYPOINT []
CMD ["bash", "/opt/dvb-testfarm/start.sh"]
