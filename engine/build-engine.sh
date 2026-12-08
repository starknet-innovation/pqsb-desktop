#!/bin/sh
# Stages the runtime engine of PQSB Desktop: upstream's Python (qsb2, the builder's backend), the solver builds for the
# target, Bitcoin Core's consensus verifier, the bridge and the solver hook. Nothing is written into vendor/.
#
#   engine/build-engine.sh [OUT_DIR]            default: target/engine
#
#   OUT/app/qsb2, tools, mainnet                           upstream's MIT-licensed sources, unchanged (no explorer)
#   OUT/app/solver/search_*                                the solver builds, binaries only
#   OUT/app/verifier/target/release/qsb_verify[.exe]       where qsb2/check.py looks for it
#   OUT/bridge, OUT/hook                                   engine/bridge, engine/hook
#   OUT/manifest.json                                      the upstream commits and the builds made
#
# Environment:
#   TARGET             a target triple to build for instead of the host, e.g. x86_64-w64-mingw32 (with CXX set to its
#                      compiler); the Rust target is derived from it, or taken from CARGO_BUILD_TARGET
#   CXX                the C++ compiler; default c++ (x86_64-w64-mingw32-g++ for that TARGET)
#   NVCC               the CUDA compiler; default nvcc if on the PATH. PQSB_NO_CUDA=1 skips the CUDA build
#   SOURCE_DATE_EPOCH  the time given to every staged file; default 315532800 (1980-01-01)
#   BUILD_DIR          intermediate files; default OUT.build
#
# The same sources, toolchain and flags give the same bytes: paths are mapped away, files carry one fixed time, no
# build writes the date. The solver commands are those of upstream's solver/build.sh, with two differences: on x86-64
# search_shani_cpu is always built (the app decides when it starts whether this CPU can run it), and no .metallib is
# built (search_metal compiles its kernels from the source built into it, so Xcode's metal compiler is not needed).
set -eu

R=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:-"$R/target/engine"}
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
BUILD=${BUILD_DIR:-"$OUT.build"}
SRC="$R/vendor/PQSB/pqai-btc-everything/implementation-app"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-315532800}"
export ZERO_AR_DATE=1 LC_ALL=C TZ=UTC

[ -f "$SRC/solver/search.cu" ] || { echo "vendor/PQSB is empty: git submodule update --init" >&2; exit 1; }

# ---------------------------------------------------------------- the target
if [ -n "${TARGET:-}" ]; then
    case "$TARGET" in
        *mingw*|*windows*) T_OS=windows ;; *darwin*|*apple*) T_OS=darwin ;; *linux*) T_OS=linux ;;
        *) echo "TARGET $TARGET: not known" >&2; exit 1 ;;
    esac
    T_ARCH=${TARGET%%-*}
else
    case "$(uname -s)" in Darwin) T_OS=darwin ;; Linux) T_OS=linux ;; *) echo "build on macOS or Linux (Windows: TARGET=x86_64-w64-mingw32)" >&2; exit 1 ;; esac
    T_ARCH=$(uname -m)
fi
case "$T_ARCH" in arm64|aarch64) T_ARCH=aarch64 ;; x86_64|amd64) T_ARCH=x86_64 ;; *) echo "architecture $T_ARCH: not supported" >&2; exit 1 ;; esac
EXE=; [ "$T_OS" = windows ] && EXE=.exe
if [ -z "${CXX:-}" ]; then
    if [ "$T_OS" = windows ]; then CXX=x86_64-w64-mingw32-g++; else CXX=c++; fi
fi
if [ -z "${CARGO_BUILD_TARGET:-}" ] && [ -n "${TARGET:-}" ]; then
    case "$T_OS-$T_ARCH" in
        windows-x86_64) CARGO_BUILD_TARGET=x86_64-pc-windows-gnu ;;
        linux-x86_64) CARGO_BUILD_TARGET=x86_64-unknown-linux-gnu ;;
        linux-aarch64) CARGO_BUILD_TARGET=aarch64-unknown-linux-gnu ;;
        darwin-aarch64) CARGO_BUILD_TARGET=aarch64-apple-darwin ;;
        darwin-x86_64) CARGO_BUILD_TARGET=x86_64-apple-darwin ;;
    esac
fi

CARGO_HOME_DIR=${CARGO_HOME:-"$HOME/.cargo"}
RUSTUP_HOME_DIR=${RUSTUP_HOME:-"$HOME/.rustup"}
# No path of this machine in a binary: __FILE__, debug info and panic messages name mapped paths.
MAP="-ffile-prefix-map=$SRC=/pqsb/app -ffile-prefix-map=$BUILD=/pqsb/build -ffile-prefix-map=$R=/pqsb -ffile-prefix-map=$CARGO_HOME_DIR=/cargo"
CXXSTD="-O2 -std=gnu++17"
LINK=
[ "$T_OS" = windows ] && LINK="-static"                # no libstdc++/winpthread DLLs to carry beside the .exe
[ "$T_OS" = linux ] && LINK="-Wl,--build-id=none"
# mingw-w64 has no aligned_alloc (cpu_wide.h asks for one buffer and never frees it): its own call stands in. NOT YET
# TRIED: no Windows build of the solver has been compiled or run.
WIN=
[ "$T_OS" = windows ] && WIN="-include malloc.h -Daligned_alloc(a,s)=_aligned_malloc((s),(a))"

rm -rf "$OUT/app" "$OUT/bridge" "$OUT/hook" "$OUT/manifest.json" "$BUILD/solver" "$BUILD/verifier-src"
mkdir -p "$OUT/app/solver" "$OUT/app/verifier/target/release" "$BUILD/solver"

# ---------------------------------------------------------------- the solver
S="$SRC/solver"; B="$BUILD/solver"; O="$OUT/app/solver"
BUILT=
host() {                                                # host NAME FLAGS...: a CPU build of search.cu
    name=$1; shift
    # shellcheck disable=SC2086
    "$CXX" $CXXSTD $MAP $WIN -x c++ -DQSB_HOST_BUILD "$@" -pthread $LINK -o "$O/$name$EXE" "$S/search.cu"
    BUILT="$BUILT $name"; echo "built $name"
}
host search_cpu
case "$T_ARCH" in
    aarch64) host search_armsha_cpu -DQSB_ARM_SHA ;;
    x86_64) host search_shani_cpu -DQSB_X86_SHA -msha -msse4.1 ;;
esac
if [ "$T_OS" = darwin ] && [ "$T_ARCH" = aarch64 ]; then
    inline() { awk -v dir="$(dirname "$1")" 'function inc(f,  line) {
            while ((getline line < f) > 0) {
                if (line ~ /^#include "[^"]+"/) { split(line, p, "\""); inc(dir "/" p[2]) } else print line
            }
            close(f)
        } BEGIN { inc(ARGV[1]); exit }' "$1"; }
    { printf 'static const char QSB_METAL_SRC[] = R"QSBMETAL('; inline "$S/search.metal"; printf ')QSBMETAL";\n'; } > "$B/search_metal_src.inc"
    # shellcheck disable=SC2086
    "$CXX" $CXXSTD $MAP -x c++ -I "$S" -c -o "$B/search_metal_host.o" "$S/search_metal.cpp"
    # shellcheck disable=SC2086
    "$CXX" $CXXSTD $MAP -fobjc-arc -I "$S" -I "$B" -c -o "$B/metal_runtime.o" "$S/metal_runtime.mm"
    (cd "$B" && "$CXX" -o "$O/search_metal" search_metal_host.o metal_runtime.o -framework Metal -framework Foundation)
    BUILT="$BUILT search_metal"; echo "built search_metal"
fi
NVCC=${NVCC:-nvcc}
if [ -z "${PQSB_NO_CUDA:-}" ] && [ "$T_OS" != darwin ] && command -v "$NVCC" >/dev/null 2>&1; then
    "$NVCC" -O3 -o "$O/search$EXE" "$S/search.cu"
    BUILT="$BUILT search"; echo "built search (CUDA)"
else
    echo "no CUDA build: nvcc not found, or not for this target"
fi

# ---------------------------------------------------------------- the consensus verifier
VT="$BUILD/verifier-target"
# The Rust toolchain the repository pins, whatever directory cargo runs in (the verifier's copy may lie outside it).
if [ -z "${RUSTUP_TOOLCHAIN:-}" ] && [ -f "$R/rust-toolchain.toml" ]; then
    RUSTUP_TOOLCHAIN=$(sed -n 's/^channel *= *"\(.*\)"/\1/p' "$R/rust-toolchain.toml" | head -n 1)
    [ -n "$RUSTUP_TOOLCHAIN" ] && export RUSTUP_TOOLCHAIN
fi
# The standard library's sources are named /rustc/<commit>/..., with or without the rust-src component installed.
SYSROOT=$(rustc --print sysroot)
RUSTC_COMMIT=$(rustc -vV | sed -n 's/^commit-hash: //p')
REMAP="--remap-path-prefix=$SRC=/pqsb/app --remap-path-prefix=$BUILD=/pqsb/build --remap-path-prefix=$R=/pqsb --remap-path-prefix=$CARGO_HOME_DIR=/cargo --remap-path-prefix=$RUSTUP_HOME_DIR=/rustup --remap-path-prefix=$SYSROOT/lib/rustlib/src/rust=/rustc/$RUSTC_COMMIT"
# A copy that is its own workspace: vendor/ is not written to, and the app's workspace above it is not picked up.
VS="$BUILD/verifier-src"
rm -rf "$VS"; mkdir -p "$VS"
cp -R "$SRC/verifier/src" "$VS/src"
cp "$SRC/verifier/Cargo.lock" "$VS/Cargo.lock"
{ cat "$SRC/verifier/Cargo.toml"; printf '\n[workspace]\n'; } > "$VS/Cargo.toml"
(
    cd "$VS"
    export CARGO_TARGET_DIR="$VT"
    export RUSTFLAGS="${RUSTFLAGS:-} $REMAP -C strip=symbols -C codegen-units=1"
    export CFLAGS="${CFLAGS:-} $MAP" CXXFLAGS="${CXXFLAGS:-} $MAP"
    export CARGO_INCREMENTAL=0
    if [ "$T_OS" = windows ]; then
        # Bitcoin Core's sources and its secp256k1 are compiled into one static library: no dllimport, and no
        # libstdc++ or winpthread DLL beside the .exe.
        export CFLAGS="$CFLAGS -DSECP256K1_STATIC" CXXFLAGS="$CXXFLAGS -DSECP256K1_STATIC"
        # The bitcoinconsensus crate builds secp256k1 without its ElligatorSwift module, and pubkey.cpp names one of
        # its functions in EllSwiftPubKey::Decode (BIP324 transport, never reached by script verification). ELF and
        # Mach-O linkers drop that unused function; the PE linker keeps it and wants the symbol. A stand-in that
        # aborts if it is ever called satisfies it.
        printf '#include <stdlib.h>\nint secp256k1_ellswift_decode(const void *c, void *p, const unsigned char *e) { (void)c; (void)p; (void)e; abort(); }\n' > "$BUILD/ellswift_stub.c"
        "${CC:-x86_64-w64-mingw32-gcc}" -O2 $MAP -c -o "$BUILD/ellswift_stub.o" "$BUILD/ellswift_stub.c"
        export RUSTFLAGS="$RUSTFLAGS -C target-feature=+crt-static -C link-arg=-static -C link-arg=$BUILD/ellswift_stub.o"
    fi
    if [ -n "${CARGO_BUILD_TARGET:-}" ]; then
        export CARGO_BUILD_TARGET
        cargo build --release --locked
    else
        cargo build --release --locked
    fi
)
if [ -n "${CARGO_BUILD_TARGET:-}" ]; then VBIN="$VT/$CARGO_BUILD_TARGET/release/qsb_verify$EXE"; else VBIN="$VT/release/qsb_verify$EXE"; fi
cp "$VBIN" "$OUT/app/verifier/target/release/qsb_verify$EXE"
if [ "$T_OS" = windows ]; then
    # The verifier links the C++ runtime of the pinned mingw-w64 dynamically: its DLLs go beside it.
    for dll in libstdc++-6.dll libgcc_s_seh-1.dll libwinpthread-1.dll; do
        f=$("$CXX" -print-file-name="$dll")
        [ -f "$f" ] || f=$(find /usr/x86_64-w64-mingw32 /usr/lib/gcc/x86_64-w64-mingw32 -name "$dll" 2>/dev/null | grep -v win32 | sort | head -n 1)
        [ -n "$f" ] && [ -f "$f" ] && cp "$f" "$OUT/app/verifier/target/release/$dll"
    done
fi
echo "built qsb_verify"

# ---------------------------------------------------------------- upstream's Python, the bridge, the hook
for d in qsb2 mainnet; do
    mkdir -p "$OUT/app/$d"
    (cd "$SRC/$d" && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' | sort) | while read -r f; do
        mkdir -p "$OUT/app/$d/$(dirname "$f")"; cp "$SRC/$d/$f" "$OUT/app/$d/$f"
    done
done
mkdir -p "$OUT/app/tools" "$OUT/bridge" "$OUT/hook"
cp "$SRC/tools/pqsb_app.py" "$SRC/tools/pqsb_cli.py" "$SRC/tools/explainer.html" "$OUT/app/tools/"
# Upstream's LICENSE leaves its explorer out of the MIT grant (explorer/, qsb2/scan.py, qsb2/rpc.py, qsb2/esplora.py):
# those files are not staged. qsb2/cli.py imports scan for its `scan` command only, so a stand-in of ours takes its
# place; the bridge answers the Explorer tab with a note.
rm -f "$OUT/app/qsb2/scan.py" "$OUT/app/qsb2/rpc.py" "$OUT/app/qsb2/esplora.py"
cp "$R/engine/standin/scan.py" "$OUT/app/qsb2/scan.py"
cp "$R/vendor/PQSB/LICENSE" "$OUT/app/LICENSE"
cp "$R/engine/bridge/pqsb_bridge.py" "$OUT/bridge/"
cp "$R/engine/hook/sitecustomize.py" "$OUT/hook/"

# ---------------------------------------------------------------- the manifest
commit() { git -C "$1" rev-parse HEAD 2>/dev/null || echo unknown; }
{
    printf '{\n'
    printf ' "target": "%s-%s",\n' "$T_OS" "$T_ARCH"
    printf ' "upstream": {\n'
    printf '  "EspressoSystems/PQSB": "%s",\n' "${PQSB_UPSTREAM_COMMIT:-$(commit "$R/vendor/PQSB")}"
    printf '  "orenyomtov/pqsb-optimization": "%s"\n' "${PQSB_OPT_COMMIT:-$(commit "$R/vendor/pqsb-optimization")}"
    printf ' },\n'
    printf ' "solvers": ['
    sep=; for n in $BUILT; do printf '%s"%s"' "$sep" "$n"; sep=', '; done
    printf '],\n'
    printf ' "verifier": "qsb_verify%s"\n' "$EXE"
    printf '}\n'
} > "$OUT/manifest.json"

# ---------------------------------------------------------------- one mode and one time for every file
find "$OUT/app" "$OUT/bridge" "$OUT/hook" "$OUT/manifest.json" -type d -exec chmod 755 {} +
find "$OUT/app" "$OUT/bridge" "$OUT/hook" "$OUT/manifest.json" -type f -exec chmod 644 {} +
chmod 755 "$OUT"/app/solver/* "$OUT"/app/verifier/target/release/*
STAMP=$(date -u -r "$SOURCE_DATE_EPOCH" +%Y%m%d%H%M.%S 2>/dev/null || date -u -d "@$SOURCE_DATE_EPOCH" +%Y%m%d%H%M.%S)
find "$OUT/app" "$OUT/bridge" "$OUT/hook" "$OUT/manifest.json" -exec touch -h -t "$STAMP" {} +
echo "engine staged in $OUT:$BUILT qsb_verify"
