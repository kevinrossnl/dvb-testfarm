# AutoBouquetsMaker for enigma2 on the pc, not modified, at one commit (REVISION).
#
# The result is a folder with everything in its place in the installation. See
# ../openwebif/Dockerfile and docs/pc.md. To read something it needs a tuner, such
# as those in ../pretend-tuner.

# The build environment of enigma2, see ../Dockerfile: the same Python.
FROM ghcr.io/openatv/enigma2-buildenv/enigma2-buildenv@sha256:40dc3c3de508a5956413fce413d415fcae9aae02fded8c7e83889ce756c29b4c AS environment
USER root

FROM environment AS source
RUN git clone --quiet --no-checkout --filter=blob:none https://github.com/oe-alliance/AutoBouquetsMaker.git /src

# On a receiver this is a package of its own.
FROM environment AS six
ARG WHEEL=https://files.pythonhosted.org/packages/b7/ce/149a00dd41f10bc29e5921b496af8b574d8413afcd5e30dfa0ed46c2cc5e/six-1.17.0-py2.py3-none-any.whl
ARG WHEEL_SHA256=4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274
RUN curl --fail --silent --show-error --location --output /six.zip "$WHEEL" \
 && echo "$WHEEL_SHA256  /six.zip" | sha256sum --check --quiet \
 && python3.13 -m zipfile -e /six.zip /six

FROM source AS build
WORKDIR /src
ARG REVISION=bd9786c8990d4a4ad73d6198297dbfd4b31045e7
# Fetch first: the copy we have can be older than the commit.
RUN { git cat-file -e "${REVISION%%[~^]*}^{commit}" 2>/dev/null || git fetch --quiet origin; } \
 && git checkout --quiet --detach "$REVISION" \
 && mkdir -p /out/opt/dvb-testfarm/autobouquetsmaker \
 && git rev-parse HEAD >/out/opt/dvb-testfarm/autobouquetsmaker/commit
# What `make install` of the project does, without the translations.
RUN set -e; plugin=/out/usr/lib/enigma2/python/Plugins/SystemPlugins/AutoBouquetsMaker \
 && mkdir -p "$plugin" && cp -r AutoBouquetsMaker/src/. "$plugin" && find "$plugin" -name Makefile.am -delete \
 && cp -r AutoBouquetsMaker/providers AutoBouquetsMaker/custom AutoBouquetsMaker/images "$plugin" \
 && gcc-14 -O2 -w -shared -fPIC $(python3.13-config --includes) \
      -o "$plugin/scanner/dvbreader.so" AutoBouquetsMaker/lib/dvbreader.c
COPY --from=six /six /out/usr/local/lib/python3.13/dist-packages

FROM scratch
COPY --from=build /out /
