# The build environment of the Linux and Windows artifacts. Every input is pinned (repro/pins.env), and the image is
# always linux/amd64, so the same compilers run whatever the host is: a Mac, a Windows PC with Docker, a Linux box.
ARG BASE_IMAGE
FROM --platform=linux/amd64 ${BASE_IMAGE}

ARG DEBIAN_SNAPSHOT
ARG RUSTUP_VERSION
ARG RUSTUP_SHA256
ARG RUST_VERSION

ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 TZ=UTC

# Debian's packages as they were at the snapshot, never as they are today.
RUN rm -f /etc/apt/sources.list.d/* \
 && printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/%s bookworm main\ndeb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/%s bookworm-security main\n' \
      "$DEBIAN_SNAPSHOT" "$DEBIAN_SNAPSHOT" > /etc/apt/sources.list \
 && apt-get -o Acquire::Retries=5 update \
 && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
      ca-certificates curl git xz-utils python3 pkg-config build-essential \
      libwebkit2gtk-4.1-dev libgtk-3-dev libsoup-3.0-dev libjavascriptcoregtk-4.1-dev librsvg2-dev libssl-dev \
      g++-mingw-w64-x86-64-posix gcc-mingw-w64-x86-64-posix \
 && update-alternatives --set x86_64-w64-mingw32-g++ /usr/bin/x86_64-w64-mingw32-g++-posix \
 && update-alternatives --set x86_64-w64-mingw32-gcc /usr/bin/x86_64-w64-mingw32-gcc-posix \
 && rm -rf /var/lib/apt/lists/*
# (Plain http, because the slim image has no CA bundle yet: apt still verifies every package against the snapshot's
#  signed Release file.)

ENV RUSTUP_HOME=/rustup CARGO_HOME=/cargo PATH=/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN curl -fsSL -o /tmp/rustup-init "https://static.rust-lang.org/rustup/archive/${RUSTUP_VERSION}/x86_64-unknown-linux-gnu/rustup-init" \
 && echo "${RUSTUP_SHA256}  /tmp/rustup-init" | sha256sum -c - \
 && chmod +x /tmp/rustup-init \
 && /tmp/rustup-init -y --no-modify-path --profile minimal --default-toolchain "${RUST_VERSION}" \
      -t x86_64-unknown-linux-gnu -t x86_64-pc-windows-gnu \
 && rm /tmp/rustup-init && chmod -R a+rX /rustup /cargo

WORKDIR /src
