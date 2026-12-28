# The services a test can start. docs/services.md explains them.
#
#   python   web, https and satip: Python only, and openssl, which comes with ca-certificates
#   storage  smb and nfs
#
# Everything from outside is pinned: Debian by its digest and by the date of the
# archive.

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
 && apt-get install -y --no-install-recommends python3 \
 && mkdir -p /opt/dvb-testfarm/files

FROM debian AS python
COPY https.py run.py satip.py ts.py web.py /opt/dvb-testfarm/

FROM debian AS storage
RUN apt-get install -y --no-install-recommends \
      libnfs-utils nfs-ganesha nfs-ganesha-mem samba smbclient \
 && rm -rf /var/lib/apt/lists/*
COPY nfs.py run.py smb.py /opt/dvb-testfarm/
