# VDR as Debian has it, not modified, for lists of channels. docs/vdr.md explains it.
#
# The plugin satip is there because VDR ends when it has no tuner at all. It is switched off:
# it looks for no server, and nothing is tuned.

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
RUN apt-get install -y --no-install-recommends busybox vdr vdr-plugin-satip \
 && rm -rf /var/lib/apt/lists/*
# No channels of Debian, and VDR changes none by itself. Everything belongs to root, who has
# no special rights in this container and so could not write files of another user.
RUN mkdir -p /opt/dvb-testfarm /tmp/video /tmp/cache \
 && printf 'UpdateChannels = 0\nsatip.OperatingMode = 0\n' >/var/lib/vdr/setup.conf \
 && : >/var/lib/vdr/channels.conf \
 && chown -R root:root /etc/vdr /var/lib/vdr
ENV LANG=C.UTF-8
COPY vdr.py /opt/dvb-testfarm/
CMD ["python3", "/opt/dvb-testfarm/vdr.py", "serve"]
