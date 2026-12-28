# The IMDb plugin of the enigma2-plugins for enigma2 on the pc, not modified, at one
# commit (REVISION). It works like ../openwebif/Dockerfile. Used by replays/t21.

FROM ghcr.io/openatv/enigma2-buildenv/enigma2-buildenv@sha256:40dc3c3de508a5956413fce413d415fcae9aae02fded8c7e83889ce756c29b4c AS environment
USER root

FROM environment AS source
RUN git clone --quiet --no-checkout --filter=blob:none https://github.com/oe-alliance/enigma2-plugins.git /src

FROM source AS build
WORKDIR /src
ARG REVISION=01976a1e5d7904ed0c71d762503088966ba767e1
RUN { git cat-file -e "${REVISION%%[~^]*}^{commit}" 2>/dev/null || git fetch --quiet origin; } \
 && mkdir -p /out/opt/dvb-testfarm/imdb /out/usr/lib/enigma2/python/Plugins/Extensions/IMDb \
 && git rev-parse "$REVISION^{commit}" >/out/opt/dvb-testfarm/imdb/commit \
 && git archive "$REVISION" imdb/src | tar --extract --strip-components=2 \
      --directory /out/usr/lib/enigma2/python/Plugins/Extensions/IMDb --exclude=Makefile.am

FROM scratch
COPY --from=build /out /
