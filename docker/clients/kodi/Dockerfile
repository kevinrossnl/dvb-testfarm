# Kodi as Debian has it, not modified, with its client for TVHeadend. docs/tvheadend.md
# explains it.
#
# Kodi needs a screen: Xvfb pretends one, and Mesa draws without a graphics card.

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
RUN apt-get install -y --no-install-recommends kodi kodi-pvr-hts libgl1-mesa-dri xvfb \
 && rm -rf /var/lib/apt/lists/*
ENV LANG=C.UTF-8 HOME=/tmp/kodi
COPY kodi.py /opt/dvb-testfarm/
CMD ["python3", "/opt/dvb-testfarm/kodi.py", "serve"]
