# OpenPLi enigma2, not modified, built for the pc. The steps are those of its own
# workflow, .github/workflows/enigma2.yml, on the same Ubuntu.
#
#   version  as in docker/pc/Dockerfile
#   builder  compiles any commit, see compile.sh
#   runner   what goes around such a build

FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS packages
ENV DEBIAN_FRONTEND=noninteractive
ARG UBUNTU_DATE=20261222T000000Z
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates \
 && apt-get update --snapshot "$UBUNTU_DATE" \
 && apt-get install --snapshot "$UBUNTU_DATE" -y --no-install-recommends \
      autoconf automake build-essential ccache chrony docbook-xsl g++-15 gcc-15 gettext git \
      gstreamer1.0-plugins-good libavahi-client-dev libcrypt-dev libfreetype6-dev libfribidi-dev \
      libgif-dev libgstreamer-plugins-base1.0-dev libgstreamer1.0-dev libjpeg-turbo8-dev \
      libsdl1.2-dev libssl-dev libtool libunwind-dev libxml2-dev locales mm-common pkg-config \
      python3-dev python3-pip python3-setuptools swig tzdata xvfb zlib1g-dev \
 && rm -rf /var/lib/apt/lists/*
ENV CC=gcc-15 CXX=g++-15

# The locale of every translation, as in docker/pc/Dockerfile.
FROM packages AS locales
RUN for locale in ar_EG bg_BG ca_AD cs_CZ da_DK de_DE el_GR en_AU en_GB en_US es_ES et_EE \
      fa_IR fi_FI fr_FR fy_NL he_IL hr_HR hu_HU id_ID is_IS it_IT lt_LT lv_LV nb_NO nl_NL \
      nn_NO pl_PL pt_BR pt_PT ro_RO ru_RU sk_SK sl_SI sq_AL sr_RS sv_SE ta_IN th_TH tr_TR \
      uk_UA vi_VN zh_CN zh_HK; do localedef -i $locale -f UTF-8 $locale.UTF-8 || exit 1; done

FROM packages AS libraries
RUN set -e; get() { git init --quiet "/tmp/$1" && cd "/tmp/$1" \
      && git fetch --quiet --depth 1 "$2" "$3" && git checkout --quiet FETCH_HEAD; }; \
    make_it() { autoreconf -i && ./configure "$@" && make -j4 && make install; }; \
    get libdvbsi https://github.com/jack2015/libdvbsi.git f3c40ea6daa94a3bfeeee1ef9381c68629a68b81; make_it; \
    get libsigc https://github.com/dbus-cxx/libsigc--3.0.git 8238dc308d6e2712c980f5c69d14dadcb91e52c8; make_it; \
    get tuxtxt https://github.com/OpenPLi/tuxtxt.git 1402795d660955757d87967b8ff1e3790625f9c1; \
    cd libtuxtxt; make_it --with-boxtype=generic DVB_API_VERSION=5; \
    cd ../tuxtxt; make_it --with-boxtype=generic DVB_API_VERSION=5; \
    mkdir -p /usr/share/fonts; cp /usr/local/share/fonts/tuxtxt.ttf /usr/share/fonts/; \
    ldconfig; rm -rf /tmp/*
COPY requirements.txt /tmp/
COPY --from=recipes openpli/requirements.txt /tmp/more.txt
RUN python3 -m pip install --break-system-packages --ignore-installed --no-cache-dir --no-deps \
      -r /tmp/requirements.txt -r /tmp/more.txt

FROM libraries AS source
RUN git clone --quiet --no-checkout --filter=blob:none https://github.com/OpenPLi/enigma2.git /src

FROM source AS changes
COPY changes.py /
COPY --from=change . /change/
ARG REVISION
ARG BASES
RUN python3 /changes.py /src /out /change "$REVISION" $BASES

FROM scratch AS version
COPY --from=changes /out /

FROM source AS builder
# Its own warnings stop the build of OpenPLi, and lib/gdi/sdl.cpp gives three.
ENV PYTHON_VERSION=3.14 SDL_CXXFLAGS=-Wno-error
COPY --from=recipes compile.sh /

FROM libraries AS runner
COPY --from=locales /usr/lib/locale /usr/lib/locale
RUN mkdir -p /home/root/.config /etc/enigma2 /etc/init.d /media/hdd
COPY --from=recipes openpli/enigma.info /usr/lib/enigma.info
COPY --from=recipes openpli/settings /etc/enigma2/settings
COPY probe.py /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/plugin.py
RUN touch /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/__init__.py
COPY ask.py place.py start.sh /opt/dvb-testfarm/
# SDL 1.2 puts its first, small window in the middle and does not move it when it grows.
ENV DISPLAY=:7 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 ENIGMA_DEBUG_LVL=4 ENIGMA_DEBUG_TIME=1 \
    SDL_VIDEO_WINDOW_POS=0,0
WORKDIR /root
CMD ["bash", "/opt/dvb-testfarm/start.sh"]
