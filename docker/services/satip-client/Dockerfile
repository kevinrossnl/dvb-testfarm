# satip-client of oe-alliance at one commit, not modified, with a driver that only
# pretends to be a virtual tuner. docs/services.md explains it.

FROM debian:trixie-slim@sha256:a72b4433de1cf7d6bae0c4cee74d0547f58601a643b3375f070c51600d63b6b2 AS debian
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_DATE=20261221T000000Z
# The archive of a date needs https, and https needs certificates first.
RUN apt-get update -qq && apt-get install -qq -y --no-install-recommends ca-certificates \
 && sed -i \
      -e "s|http://deb.debian.org/debian-security|https://snapshot.debian.org/archive/debian-security/$DEBIAN_DATE|" \
      -e "s|http://deb.debian.org/debian|https://snapshot.debian.org/archive/debian/$DEBIAN_DATE|" \
      /etc/apt/sources.list.d/debian.sources \
 && printf 'Acquire::Check-Valid-Until "false";\nAcquire::Retries "3";\n' >/etc/apt/apt.conf.d/snapshot \
 && apt-get update -qq \
 && apt-get install -y --no-install-recommends python3

FROM debian AS build
RUN apt-get install -y --no-install-recommends autoconf automake g++ gcc git libc6-dev make
COPY vtuner.c /
RUN gcc -O2 -shared -fPIC -o /vtuner.so /vtuner.c
RUN git clone --quiet https://github.com/oe-alliance/satip-client.git /src
WORKDIR /src
ARG REVISION
RUN { git rev-parse --quiet --verify "$REVISION^{commit}" || git fetch --quiet origin; } >/dev/null \
 && git checkout --quiet --detach "$REVISION^{commit}" && git rev-parse HEAD >/commit
# configure compares with ==, which only bash knows. A sf8008 is a receiver with
# a HiSilicon processor.
RUN autoreconf -i && CONFIG_SHELL=/bin/bash bash ./configure --prefix=/usr --with-boxtype=sf8008 \
 && make -j2 && test -z "$(git status --porcelain --untracked-files=no)"

FROM debian
COPY --from=build /src/satipclient /usr/bin/
COPY --from=build /vtuner.so /commit /opt/dvb-testfarm/
COPY driver.py start.sh /opt/dvb-testfarm/
RUN mkdir -p /dev/misc
CMD ["bash", "/opt/dvb-testfarm/start.sh"]
