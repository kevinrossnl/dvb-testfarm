# SPDX-License-Identifier: GPL-2.0-or-later
# ofgwrite, the program that writes an image to a receiver, on a disk that only
# pretends. docs/flash.md explains how it works.

FROM debian:trixie-slim AS build
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        ca-certificates gcc git libc6-dev libssl-dev make \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
# In front of the clone, so that a commit that is newer than the last build is found.
ARG REVISION
RUN git clone --quiet https://github.com/oe-alliance/ofgwrite.git .
ENV FLAGS="-O2 -w -Wno-error=implicit-function-declaration -U_FORTIFY_SOURCE -I./include -I./busybox/include -D_FILE_OFFSET_BITS=64 -D_GNU_SOURCE"
COPY on_a_pc.h pretend.c /recipe/
# The source is not changed. Two things differ from a build for a receiver:
# on_a_pc.h goes past the check that stops the program on a pc, and the program
# is linked with shared libraries, so that pretend.so can stand in between.
RUN git checkout --quiet --detach "${REVISION}^{commit}" \
    && git rev-parse HEAD >/commit \
    && make ofgwrite.o CFLAGS="${FLAGS} -I. -include /recipe/on_a_pc.h" \
    && make CFLAGS="${FLAGS}" \
        LDFLAGS="-Llib -lmtd -lssl -lcrypto -latomic" \
    && git diff --exit-code \
    && gcc -O2 -Wall -Wextra -Werror -shared -fPIC -o /pretend.so /recipe/pretend.c -ldl

FROM debian:trixie-slim
RUN apt-get update \
    && apt-get install --yes --no-install-recommends libatomic1 libssl3t64 python3-minimal \
        libpython3-stdlib \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /commit /pretend.so /src/ofgwrite_bin /opt/dvb-testfarm/
COPY flash.py /opt/dvb-testfarm/
USER 65534:65534
CMD ["python3", "-I", "/opt/dvb-testfarm/flash.py", "wait"]
