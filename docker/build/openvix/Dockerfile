# OpenViX enigma2, not modified, built for the pc. The steps are those of its own
# workflow, .github/workflows/enigma2.yml, on the same Ubuntu.
#
#   version  as in docker/pc/Dockerfile
#   builder  compiles any commit, see compile.sh
#   runner   what goes around such a build
#
# The source of OpenViX contains no skin. This uses the one of openATV, changed
# until OpenViX can read it. It is good enough to start, not to judge a picture.

FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09 AS packages
ENV DEBIAN_FRONTEND=noninteractive
ARG UBUNTU_DATE=20261222T000000Z
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates \
 && apt-get update --snapshot "$UBUNTU_DATE" \
 && apt-get install --snapshot "$UBUNTU_DATE" -y --no-install-recommends \
      autoconf automake build-essential ccache fonts-dejavu-core g++-13 gcc-13 gettext git \
      gstreamer1.0-plugins-good libavahi-client-dev libegl-dev libfreetype6-dev libfribidi-dev \
      libgif-dev libgles-dev libgstreamer-plugins-base1.0-dev libgstreamer1.0-dev \
      libjpeg-turbo8-dev libsdl1.2-dev libssl-dev libtool libwebp-dev libxml2-dev locales mm-common pkg-config \
      python-is-python3 python3-dev python3-pip python3-setuptools swig tzdata xvfb zlib1g-dev \
 && rm -rf /var/lib/apt/lists/*
ENV CC=gcc-13 CXX=g++-13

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
    get libdvbsi https://github.com/oe-alliance/libdvbsi.git f3c40ea6daa94a3bfeeee1ef9381c68629a68b81; make_it; \
    get libsigc https://github.com/TwolDE2/libsigc--3.0.git 5b999f4d35d01deb25ca63c1b094ec7f396761ec; make_it; \
    get tuxtxt https://github.com/OpenPLi/tuxtxt.git 1402795d660955757d87967b8ff1e3790625f9c1; \
    cd libtuxtxt; make_it --with-boxtype=generic DVB_API_VERSION=5; \
    cd ../tuxtxt; make_it --with-boxtype=generic DVB_API_VERSION=5; \
    mkdir -p /usr/share/fonts; cp /usr/local/share/fonts/tuxtxt.ttf /usr/share/fonts/; \
    cp /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf /usr/share/fonts/; \
    ldconfig; rm -rf /tmp/*
COPY requirements.txt /tmp/
COPY --from=recipes openvix/requirements.txt /tmp/more.txt
RUN python3 -m pip install --break-system-packages --ignore-installed --no-cache-dir --no-deps \
      -r /tmp/requirements.txt -r /tmp/more.txt

FROM libraries AS source
RUN git clone --quiet --no-checkout --filter=blob:none https://github.com/OpenViX/enigma2.git /src

FROM source AS changes
COPY changes.py /
COPY --from=change . /change/
ARG REVISION
ARG BASES
RUN python3 /changes.py /src /out /change "$REVISION" $BASES

FROM scratch AS version
COPY --from=changes /out /

# The SWIG of an image: openembedded-core 4.5.1, for OE-Alliance 6.0. That of Ubuntu 24.04
# is 4.2.0, and what it makes crashes on a file name that is not UTF-8. SWIG 4.3 dropped a
# name that enigma2 uses. An image adds it to enigma2; here SWIG gets it back, so that the
# source stays as it is.
FROM packages AS swig
ARG UBUNTU_DATE=20261222T000000Z
ARG SWIG_COMMIT=88649f559942c29a228fa783dd01581e217bcb20
RUN apt-get update --snapshot "$UBUNTU_DATE" \
 && apt-get install --snapshot "$UBUNTU_DATE" -y --no-install-recommends bison libpcre2-dev \
 && git init --quiet /tmp/swig && cd /tmp/swig \
 && git fetch --quiet --depth 1 https://github.com/swig/swig.git "$SWIG_COMMIT" \
 && git checkout --quiet FETCH_HEAD \
 && ./autogen.sh && ./configure --prefix=/usr/local --without-alllang \
 && make -j4 && make install DESTDIR=/swig \
 && echo '#define t_output_helper(result, obj) SWIG_Python_AppendOutput(result, obj, 1)' \
      >>"$(echo /swig/usr/local/share/swig/*/python/pyrun.swg)"

FROM source AS builder
COPY --from=swig /swig /
ENV PYTHON_VERSION=3.12 CONFIGURE=--with-gstversion=1.0
COPY --from=recipes compile.sh /

FROM packages AS skin
ARG SKIN_COMMIT=f66393bb9f11d41ca6560718df7afb1ba9f09562
RUN git init --quiet /skin && cd /skin \
 && git fetch --quiet --depth 1 https://github.com/openatv/MetrixHD.git "$SKIN_COMMIT" \
 && git checkout --quiet FETCH_HEAD \
 && rm -rf usr/lib/enigma2/python/Plugins/Extensions/MyMetrixLite
COPY --from=recipes openvix/adapt_skin.py /
RUN python3 /adapt_skin.py /skin/usr/share/enigma2/MetrixHD/skinfiles

FROM libraries AS runner
COPY --from=locales /usr/lib/locale /usr/lib/locale
COPY --from=skin /skin/usr /usr
COPY --from=skin /skin/etc /etc
RUN mkdir -p /home/root/.config /etc/enigma2 /etc/init.d /etc/tuxbox/config /media/hdd
COPY --from=recipes openvix/enigma.info /usr/lib/enigma.info
COPY --from=recipes openvix/settings openvix/skin_user.xml /etc/enigma2/
COPY probe.py /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/plugin.py
RUN touch /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/__init__.py
COPY ask.py start.sh /opt/dvb-testfarm/
COPY place.py /opt/dvb-testfarm/place_files.py
COPY --from=recipes openvix/place.py openvix/RcModel.py /opt/dvb-testfarm/
# SDL 1.2 puts its first, small window in the middle and does not move it when it grows.
ENV DISPLAY=:7 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 ENIGMA_DEBUG_LVL=4 ENIGMA_DEBUG_TIME=1 \
    SDL_VIDEO_WINDOW_POS=0,0
WORKDIR /root
CMD ["bash", "/opt/dvb-testfarm/start.sh"]
