# OpenWebif for enigma2 on the pc, not modified, at one commit (REVISION).
#
# The result is a folder with everything in its place in the installation. It is
# copied into the container before enigma2 starts, so enigma2 itself does not
# have to be built again. Next to it, `commit` says which commit it is.

# The build environment of enigma2, see ../Dockerfile: the same Python.
FROM ghcr.io/openatv/enigma2-buildenv/enigma2-buildenv@sha256:40dc3c3de508a5956413fce413d415fcae9aae02fded8c7e83889ce756c29b4c AS environment
USER root

# The history, without the content of the files. Git fetches that when needed.
FROM environment AS source
RUN git clone --quiet --no-checkout --filter=blob:none https://github.com/oe-alliance/OpenWebif.git /src

# Cheetah makes the pages. On a receiver it is a package of its own.
FROM environment AS cheetah
ARG WHEEL=https://files.pythonhosted.org/packages/04/1e/eeac3163475c7620621ab582375403a90c5c9d0b0704eab328ca62724383/ct3-3.4.0.post5-cp313-cp313-manylinux_2_5_x86_64.manylinux1_x86_64.whl
ARG WHEEL_SHA256=a85e6d708344ebe93e846d2855d73e0db73b6a8c7aabdc2f4daf27b56abf44b9
RUN curl --fail --silent --show-error --location --output /cheetah.zip "$WHEEL" \
 && echo "$WHEEL_SHA256  /cheetah.zip" | sha256sum --check --quiet \
 && python3.13 -m zipfile -e /cheetah.zip /cheetah

FROM source AS build
COPY --from=cheetah /cheetah /out/usr/local/lib/python3.13/dist-packages
WORKDIR /src
ARG REVISION=6e7dd1bee66f638d6a145ca2c028c58b96d0e13a
# Fetch first: the copy we have can be older than the commit.
RUN { git cat-file -e "${REVISION%%[~^]*}^{commit}" 2>/dev/null || git fetch --quiet origin; } \
 && git checkout --quiet --detach "$REVISION" \
 && mkdir -p /out/opt/dvb-testfarm/openwebif \
 && git rev-parse HEAD >/out/opt/dvb-testfarm/openwebif/commit
# The same steps as CI/create_ipk.sh of OpenWebif, which makes the package.
RUN set -e; plugin=/out/usr/lib/enigma2/python/Plugins/Extensions/OpenWebif \
 && mkdir -p "$(dirname "$plugin")" && cp -r plugin "$plugin" \
 && for file in locale/*.po; do \
      folder="$plugin/locale/$(basename "$file" .po)/LC_MESSAGES"; \
      mkdir -p "$folder" && msgfmt -o "$folder/OpenWebif.mo" "$file"; done \
 && PYTHONPATH=/out/usr/local/lib/python3.13/dist-packages \
    python3.13 -c 'from Cheetah.CheetahWrapper import _cheetah; _cheetah()' \
      compile -R --nobackup "$plugin" >/dev/null

FROM scratch
COPY --from=build /out /
