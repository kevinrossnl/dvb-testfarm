# openATV enigma2, not modified, built for the pc. It draws on a virtual screen.
#
# docs/pc.md explains the two targets:
#   pc       the build itself, for one commit (E2_COMMIT)
#   version  only the Python files that differ between a build and another commit
#
# Everything from outside is pinned: the build environment by its digest, Ubuntu
# packages by the date of the archive, the rest by commit or version.

FROM ghcr.io/openatv/enigma2-buildenv/enigma2-buildenv@sha256:40dc3c3de508a5956413fce413d415fcae9aae02fded8c7e83889ce756c29b4c AS environment
USER root
ENV DEBIAN_FRONTEND=noninteractive

# The history, without the content of the files. Git fetches that when needed.
FROM environment AS source
RUN git clone --quiet --no-checkout --filter=blob:none https://github.com/openatv/enigma2.git /src

FROM source AS changes
COPY changes.py /
COPY --from=change . /change/
ARG REVISION
ARG BASES
RUN python3 /changes.py /src /out /change "$REVISION" $BASES

FROM scratch AS version
COPY --from=changes /out /

FROM environment AS runtime
ARG UBUNTU_DATE=20261222T000000Z
RUN apt-get update --snapshot "$UBUNTU_DATE" \
 && apt-get install --snapshot "$UBUNTU_DATE" -y --no-install-recommends \
      gstreamer1.0-plugins-good libsdl2-dev python3-pip tzdata xvfb \
 && rm -rf /var/lib/apt/lists/*
# enigma2 uses Python 3.13, but the pip of Ubuntu 24.04 belongs to 3.12.
COPY requirements.txt /tmp/
RUN python3 -m pip install --break-system-packages --no-cache-dir --no-deps --only-binary=:all: \
      --python-version 3.13 --target /usr/local/lib/python3.13/dist-packages \
      -r /tmp/requirements.txt

# The SWIG of an image: openembedded-core 4.5.1, for OE-Alliance 6.0. That of Ubuntu 24.04
# is 4.2.0, and what it makes crashes on a file name that is not UTF-8. SWIG 4.3 dropped a
# name that enigma2 uses. An image adds it to enigma2; here SWIG gets it back, so that the
# source stays as it is.
FROM environment AS swig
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

FROM runtime AS build
COPY --from=swig /swig /
COPY --from=source /src /src
WORKDIR /src
ARG E2_COMMIT
RUN { git cat-file -e "$E2_COMMIT" 2>/dev/null || git fetch --quiet origin "$E2_COMMIT"; } \
 && git checkout --quiet --detach "$E2_COMMIT"
ENV CC=gcc-14 CXX=g++-14
ARG JOBS
RUN autoreconf -i \
 && LIBS="-L/usr/lib/x86_64-linux-gnu -lpython3.13" CPPFLAGS="-I/usr/include/python3.13" \
    ./configure PYTHON=python3.13 --prefix=/usr --libdir=/usr/lib --sysconfdir=/etc \
      --localstatedir=/var --with-libsdl=yes --with-boxtype=nobox --with-gstversion=1.0 \
      --with-textlcd ac_cv_prog_c_openmp=-fopenmp \
 && make -j"${JOBS:-$(nproc)}" \
 && make install DESTDIR=/built \
 && test -z "$(git status --porcelain --untracked-files=no)"

FROM source AS skin
ARG SKIN_COMMIT=f66393bb9f11d41ca6560718df7afb1ba9f09562
RUN git init --quiet /skin && cd /skin \
 && git fetch --quiet --depth 1 https://github.com/openatv/MetrixHD.git "$SKIN_COMMIT" \
 && git checkout --quiet FETCH_HEAD

# The locale of every translation. Without it enigma2 falls back to one that only
# knows ASCII, and crashes on a file with another letter. (glibc has none for ku_KU.)
FROM runtime AS locales
RUN apt-get update --snapshot "$UBUNTU_DATE" \
 && apt-get install --snapshot "$UBUNTU_DATE" -y --no-install-recommends locales \
 && for locale in ar_EG bg_BG ca_AD cs_CZ da_DK de_DE el_GR en_AU en_GB en_US es_ES et_EE \
      fa_IR fi_FI fr_FR fy_NL he_IL hr_HR hu_HU id_ID is_IS it_IT lt_LT lv_LV nb_NO nl_NL \
      nn_NO pl_PL pt_BR pt_PT ro_RO ru_RU sk_SK sl_SI sq_AL sr_RS sv_SE ta_IN th_TH tr_TR \
      uk_UA vi_VN zh_CN zh_HK; do localedef -i $locale -f UTF-8 $locale.UTF-8 || exit 1; done

FROM runtime AS pc
COPY --from=locales /usr/lib/locale /usr/lib/locale
COPY --from=build /built /
COPY --from=skin /skin/usr /usr
COPY --from=skin /skin/etc /etc
# What the image of a receiver has around enigma2: folders, a list of languages,
# a description of the model and the settings.
RUN ldconfig && mkdir -p /etc/enigma2 /media/hdd /var/lib/opkg/info \
 && for language in $(cd /usr/share/enigma2/po && ls -d */ | tr -d / | tr A-Z_ a-z-); do \
      touch "/var/lib/opkg/info/enigma2-locale-$language.control"; done
COPY enigma.info /usr/lib/enigma.info
COPY settings /etc/enigma2/settings
COPY probe.py /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/plugin.py
RUN touch /usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/__init__.py
COPY ask.py place.py start.sh /opt/dvb-testfarm/
ENV DISPLAY=:7 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 ENIGMA_DEBUG_LVL=4 ENIGMA_DEBUG_TIME=1
WORKDIR /root
ENTRYPOINT []
CMD ["bash", "/opt/dvb-testfarm/start.sh"]
