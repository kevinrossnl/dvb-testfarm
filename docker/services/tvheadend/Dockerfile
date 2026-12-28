# TVHeadend as LinuxServer.io packs it, not modified. docs/tvheadend.md explains it.
#
# Debian and Ubuntu have no package of TVHeadend. This image is pinned by its digest: version
# 4.3-2897~g8837853a6. Its own start script is not used, because that needs rights that a
# container of a test does not get.

FROM lscr.io/linuxserver/tvheadend@sha256:989fd717b2b143b8861ab60c31053c1d3542368532af1d429e996fa61e4fc04b
COPY tvheadend.py /opt/dvb-testfarm/
ENTRYPOINT []
CMD ["python3", "/opt/dvb-testfarm/tvheadend.py", "serve"]
