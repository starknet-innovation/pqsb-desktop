#!/bin/sh
# Builds the "fast, unproven" locks of vendor/pqsb-optimization into OUT (default: target/engine/opt).
#
#   engine/opt/build-opt.sh [OUT]
#
# macOS on Apple silicon only: upstream's solvers are ARMv8 + Metal. Elsewhere this writes OUT/UNAVAILABLE and exits 0,
# and the app reports the fast locks as unavailable.
#
#   CPU solvers   always (segwit_cpu_solver, legacy_cpu_solver)
#   GPU solvers   only where the Metal compiler works (full Xcode with its Metal Toolchain): *_solver and *.metallib
#
# libsecp256k1 is not taken from Homebrew: it is built from source at a pinned commit and linked statically, so the
# binaries depend on nothing outside the system and the same sources give the same binaries.
#   SECP256K1_SRC=/path   use this checkout instead of fetching (its HEAD must be the pinned commit)
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
R=$(cd "$HERE/../.." && pwd)
SRC="$R/vendor/pqsb-optimization"
OUT=${1:-"$R/target/engine/opt"}
WORK="$R/target/opt-build"

SECP_URL=https://github.com/bitcoin-core/secp256k1
SECP_TAG=v0.7.1
SECP_COMMIT=1a53f4961f337b4d166c25fce72ef0dc88806618

mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
rm -rf "$OUT/segwit" "$OUT/bare_legacy" "$OUT/UNAVAILABLE" "$OUT/build.json"
cp "$HERE/pqsb_opt.py" "$OUT/pqsb_opt.py"
cp "$HERE/selfcheck.py" "$OUT/selfcheck.py"
cp "$HERE/README.md" "$OUT/README.md" 2>/dev/null || true

if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then
    echo "fast locks need macOS on Apple silicon (upstream's solvers are ARMv8 + Metal); this is $(uname -s) $(uname -m)" > "$OUT/UNAVAILABLE"
    echo "fast locks: not built on $(uname -s) $(uname -m)"
    exit 0
fi
[ -f "$SRC/segwit/segwit_compiler.py" ] || { echo "missing $SRC: git submodule update --init" >&2; exit 1; }

export ZERO_AR_DATE=1 SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-0} LC_ALL=C TZ=UTC
MAP="-ffile-prefix-map=$R=. -ffile-prefix-map=$WORK=build"

# ---- libsecp256k1, static, at the pinned commit
SECP=${SECP256K1_SRC:-"$WORK/secp256k1"}
if [ -z "${SECP256K1_SRC:-}" ] && [ "$(git -C "$SECP" rev-parse HEAD 2>/dev/null || true)" != "$SECP_COMMIT" ]; then
    rm -rf "$SECP"; mkdir -p "$SECP"
    git -C "$SECP" init -q
    git -C "$SECP" fetch -q --depth 1 "$SECP_URL" "$SECP_COMMIT"
    git -C "$SECP" checkout -q FETCH_HEAD
fi
got=$(git -C "$SECP" rev-parse HEAD)
[ "$got" = "$SECP_COMMIT" ] || { echo "secp256k1 is at $got, not the pinned $SECP_COMMIT ($SECP_TAG)" >&2; exit 1; }
[ -z "$(git -C "$SECP" status --porcelain)" ] || { echo "secp256k1 checkout is modified" >&2; exit 1; }

SB="$WORK/secp-obj"
rm -rf "$SB"; mkdir -p "$SB"
# One translation unit each, as upstream's own build has it; the precomputed tables are in the tree. No modules: the
# solvers use only the core ECDSA and key functions.
SECP_FLAGS="-O2 -std=c99 -fvisibility=hidden -DSECP256K1_STATIC -I$SECP -I$SECP/include -I$SECP/src $MAP -ffile-prefix-map=$SECP=secp256k1"
for f in secp256k1 precomputed_ecmult precomputed_ecmult_gen; do
    # shellcheck disable=SC2086
    clang $SECP_FLAGS -c "$SECP/src/$f.c" -o "$SB/$f.o"
done
rm -f "$SB/libsecp256k1.a"
ar rcs "$SB/libsecp256k1.a" "$SB/secp256k1.o" "$SB/precomputed_ecmult.o" "$SB/precomputed_ecmult_gen.o"

CXXFLAGS="-O3 -std=c++17 -march=armv8-a+crypto -Wall -Wextra -Werror -DSECP256K1_STATIC -I$SECP/include $MAP"
LIBS="$SB/libsecp256k1.a -pthread"

gpu=0
if xcrun -sdk macosx metal -v >/dev/null 2>&1 && xcrun -f metallib >/dev/null 2>&1; then gpu=1; fi

build_dir() {  # name, cpu source, gpu source, metal source, python files...
    d=$1; cpu=$2; gsrc=$3; metal=$4; shift 4
    mkdir -p "$OUT/$d"
    for py in "$@"; do cp "$SRC/$d/$py" "$OUT/$d/$py"; done
    # shellcheck disable=SC2086
    clang++ $CXXFLAGS "$SRC/$d/$cpu.cpp" $LIBS -o "$OUT/$d/$cpu"
    echo "built $d/$cpu"
    if [ "$gpu" = 1 ]; then
        xcrun -sdk macosx metal -O3 -Wall -Wextra -Werror -c "$SRC/$d/$metal.metal" -o "$WORK/$metal.air"
        xcrun -sdk macosx metallib "$WORK/$metal.air" -o "$OUT/$d/$metal.metallib"
        rm -f "$WORK/$metal.air"
        # shellcheck disable=SC2086
        clang++ $CXXFLAGS -fobjc-arc -framework Foundation -framework Metal "$SRC/$d/$gsrc.mm" $LIBS -o "$OUT/$d/$gsrc"
        echo "built $d/$gsrc and $d/$metal.metallib"
    fi
}
build_dir segwit segwit_cpu_solver segwit_solver segwit_rocket segwit_compiler.py demo_segwit.py
build_dir bare_legacy legacy_cpu_solver legacy_solver legacy_hyper legacy_compiler.py demo_legacy.py
[ "$gpu" = 1 ] || echo "the Metal compiler does not run here (needs Xcode with its Metal Toolchain: xcodebuild -downloadComponent MetalToolchain): GPU solvers skipped, CPU only"

cp "$SRC/LICENSE" "$OUT/LICENSE.pqsb-optimization"
cp "$SECP/COPYING" "$OUT/LICENSE.secp256k1"
printf '{"commit": "%s", "secp256k1": "%s", "gpu": %s}\n' "$(git -C "$SRC" rev-parse HEAD)" "$SECP_COMMIT" \
    "$([ "$gpu" = 1 ] && echo true || echo false)" > "$OUT/build.json"
echo "fast locks: $OUT"
