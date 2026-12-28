# The skin Umbra of openATV for enigma2 on the pc, not modified, at one commit
# (REVISION). It works like ../openwebif/Dockerfile. Used by replays/t21.

FROM ghcr.io/openatv/enigma2-buildenv/enigma2-buildenv@sha256:40dc3c3de508a5956413fce413d415fcae9aae02fded8c7e83889ce756c29b4c AS environment
USER root

FROM environment AS source
RUN git clone --quiet --no-checkout --filter=blob:none https://github.com/openatv/UMBRA.git /src

FROM source AS build
WORKDIR /src
ARG REVISION=43028e3b156db9c74f1c1aea899736bac350298a
RUN { git cat-file -e "${REVISION%%[~^]*}^{commit}" 2>/dev/null || git fetch --quiet origin; } \
 && mkdir -p /out/opt/dvb-testfarm/umbra \
 && git rev-parse "$REVISION^{commit}" >/out/opt/dvb-testfarm/umbra/commit \
 && git archive "$REVISION" usr | tar --extract --directory /out

FROM scratch
COPY --from=build /out /
