#!/bin/sh
# Reproducible release builds. From a clean checkout at the same commit, everyone gets the same bytes.
#
#   repro/build.sh linux      Linux x86-64 archive      } built in the pinned container: needs only Docker,
#   repro/build.sh windows    Windows x86-64 archive    } on any host (macOS, Windows, Linux)
#   repro/build.sh macos      macOS arm64 archive: built natively, on an Apple-silicon Mac with the pinned Apple clang
#   repro/build.sh verify T   builds T twice from scratch, in two different directories, and compares the hashes
#
# Archives, .sha256 and .tree.txt land in dist/ (or $PQSB_DIST). See repro/README.md.
set -eu
SRC="$(cd "$(dirname "$0")/.." && pwd)"
. "$SRC/repro/pins.env"
DIST="${PQSB_DIST:-$SRC/dist}"
WORK="${PQSB_WORK:-$SRC/target/repro}"

git_of() { git -C "$1" rev-parse HEAD; }
export PQSB_COMMIT="${PQSB_COMMIT:-$(git_of "$SRC")}"
export PQSB_UPSTREAM_COMMIT="${PQSB_UPSTREAM_COMMIT:-$(git_of "$SRC/vendor/PQSB")}"
export PQSB_OPT_COMMIT="${PQSB_OPT_COMMIT:-$(git_of "$SRC/vendor/pqsb-optimization")}"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$SRC" log -1 --format=%ct)}"
RUST_VERSION="$(sed -n 's/^channel = "\(.*\)"/\1/p' "$SRC/rust-toolchain.toml")"

dirty() {
    if [ -n "$(git -C "$SRC" status --porcelain --untracked-files=no)" ]; then
        echo "warning: the tree has uncommitted changes; the hashes will not match a release of $PQSB_COMMIT" >&2
    fi
}

image() {
    TAG="pqsb-desktop-build:$(cat "$SRC/repro/Dockerfile" "$SRC/repro/pins.env" "$SRC/rust-toolchain.toml" | shasum -a 256 | cut -c1-16)"
    if ! docker image inspect "$TAG" >/dev/null 2>&1; then
        docker build --platform linux/amd64 -t "$TAG" -f "$SRC/repro/Dockerfile" \
            --build-arg BASE_IMAGE="$BASE_IMAGE" --build-arg DEBIAN_SNAPSHOT="$DEBIAN_SNAPSHOT" \
            --build-arg RUSTUP_VERSION="$RUSTUP_VERSION" --build-arg RUSTUP_SHA256="$RUSTUP_SHA256_x86_64_unknown_linux_gnu" \
            --build-arg RUST_VERSION="$RUST_VERSION" "$SRC/repro" >&2
    fi
    echo "$TAG"
}

in_container() {      # in_container TARGET WORKDIR DISTDIR
    TAG="$(image)"
    mkdir -p "$2" "$3"
    # The source is read-only at /src; the work directory is a volume of the container's own.
    docker run --rm --platform linux/amd64 \
        -v "$SRC":/src:ro -v "$2":/work -v "$3":/out \
        -e SOURCE_DATE_EPOCH -e PQSB_COMMIT -e PQSB_UPSTREAM_COMMIT -e PQSB_OPT_COMMIT -e HOME=/work/home \
        "$TAG" sh /src/repro/stage.sh "$1" /work /out
}

macos() {             # macos WORKDIR DISTDIR
    [ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] || { echo "the macOS archive is built on an Apple-silicon Mac" >&2; exit 2; }
    HAVE="$(clang --version | head -1)"
    if [ "$HAVE" != "$MACOS_CLANG_VERSION" ] && [ "${PQSB_ALLOW_TOOLCHAIN_DRIFT:-0}" != 1 ]; then
        echo "this Mac has '$HAVE'; the release is built with '$MACOS_CLANG_VERSION'." >&2
        echo "Install that Xcode / Command Line Tools, or set PQSB_ALLOW_TOOLCHAIN_DRIFT=1 for a build whose hash may differ." >&2
        exit 2
    fi
    sh "$SRC/repro/stage.sh" aarch64-apple-darwin "$1" "$2"
}

one() {               # one NAME WORKDIR DISTDIR
    case "$1" in
        linux) in_container x86_64-unknown-linux-gnu "$2" "$3" ;;
        windows) in_container x86_64-pc-windows-gnu "$2" "$3" ;;
        macos) macos "$2" "$3" ;;
        *) echo "linux, windows or macos" >&2; exit 2 ;;
    esac
}

case "${1:-}" in
    linux|windows|macos) dirty; one "$1" "$WORK/$1" "$DIST" ;;
    verify)
        T="${2:?verify linux|windows|macos}"; dirty
        A="$WORK/verify-a-$T"; B="$WORK/verify-b-$T/nested/elsewhere"
        rm -rf "$WORK/verify-a-$T" "$WORK/verify-b-$T"
        one "$T" "$A/work" "$A/out"
        one "$T" "$B/work" "$B/out"
        HA="$(cat "$A"/out/*.sha256 | cut -d' ' -f1)"; HB="$(cat "$B"/out/*.sha256 | cut -d' ' -f1)"
        echo "first build   $HA"; echo "second build  $HB"
        if [ "$HA" = "$HB" ]; then echo "reproducible: the two builds are identical"; else
            echo "NOT reproducible. Files that differ:"; diff "$A"/out/*.tree.txt "$B"/out/*.tree.txt || true; exit 1
        fi
        ;;
    *) sed -n '2,10p' "$0"; exit 2 ;;
esac
