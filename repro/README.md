# Reproducible builds

A release archive of PQSB Desktop can be rebuilt by anyone, from the source at the release's commit, to the same
SHA-256.

```sh
git clone --recurse-submodules <this repository> && cd pqsb-desktop && git checkout <release tag>

repro/build.sh linux       # PQSB-Desktop-<v>-linux-x86_64.tar.gz     needs Docker; any host OS
repro/build.sh windows     # PQSB-Desktop-<v>-windows-x86_64.zip      needs Docker; any host OS
repro/build.sh macos       # PQSB-Desktop-<v>-macos-arm64.tar.gz      needs an Apple-silicon Mac

repro/build.sh verify linux    # builds twice from scratch in two directories and compares
```

Each build writes the archive, `<archive>.sha256`, and `<archive>.tree.txt` (one line per file: mode, SHA-256, path)
into `dist/`. Compare the `.sha256` with the published one. If it differs, `diff` the two `.tree.txt` files to see
which file differs.

## Which artifact can be rebuilt where

| artifact | rebuilt on | how it is pinned |
|---|---|---|
| Linux x86-64 | macOS, Windows or Linux, with Docker | a `linux/amd64` container: base image by digest, Debian packages by snapshot date, Rust by version, Python runtime by SHA-256 |
| Windows x86-64 | macOS, Windows or Linux, with Docker | the same container, cross-compiling with its mingw-w64 |
| macOS arm64 | an Apple-silicon Mac | Rust by version, Python runtime by SHA-256, Apple clang by exact version (checked before the build) |

The macOS archive cannot be rebuilt on Windows or Linux: Apple's SDK and linker may not be put in a container. On a Mac
whose Apple clang is not the pinned one the build stops; `PQSB_ALLOW_TOOLCHAIN_DRIFT=1` builds anyway, and the hash
may then differ.

## What is pinned

Everything is in [`pins.env`](pins.env), [`../rust-toolchain.toml`](../rust-toolchain.toml), `Cargo.lock` (the app and
upstream's verifier each have one, and both builds run `--locked`), and the two submodules, which git pins by commit:

* `vendor/PQSB`: Espresso Systems' implementation, solvers, verifier and Lean proofs.
* `vendor/pqsb-optimization`: the optimised locks.

## What keeps the bytes the same

* **No paths.** `--remap-path-prefix` for Rust and `-ffile-prefix-map` for C and C++ rewrite the source, work, cargo
  and rustup directories, so a build in `/Users/a/x` equals one in `/home/b/y`.
* **One place for the app.** The app is built from a copy of its sources at a fixed path
  (`/private/tmp/pqsb-desktop-build` on macOS, `/build` in the container; one build at a time per machine). Cargo
  derives symbol names from a package's absolute path, and Apple's linker computes the binary's `LC_UUID` before those
  symbols are stripped: built in two directories, the macOS binaries differed in that UUID alone.
* **No times.** `SOURCE_DATE_EPOCH` is the commit's time; archive entries carry it, with owner 0 and modes 0755/0644.
  Nothing in the app reads the build time.
* **No build-machine probing.** The solver's CPU builds are compiled for every instruction set the target can have
  (`search_cpu`, and `search_shani_cpu` on x86-64 whether or not the build machine has the SHA extensions); the app
  chooses at run time, from the hardware it finds. Upstream's own `build.sh` probes the build machine instead.
* **No Metal compiler.** `search_metal` carries its kernels as source and compiles them when it starts, as upstream
  does where Xcode is absent. No `.metallib` is shipped, so Xcode's Metal toolchain is not an input.
* **No Node, no bundler.** The interface is static files embedded by the Rust build.
* **One packer.** `pack.py` writes the archive; on macOS it runs under the pinned Python runtime, so the compressed
  bytes do not depend on the Python the builder happens to have.

## What is not covered

* **Signing.** The archives are unsigned (Mach-O files carry only the linker's ad-hoc signature, which is a function
  of their bytes). A notarised `.dmg` or a signed installer wraps these bytes and cannot itself be reproduced without
  the signing key; verify such a package by unpacking it and comparing the tree hash (`pack.py --tree DIR`).
* **System libraries.** The Linux build links the system's WebKitGTK 4.1 at run time, the Windows build uses the
  system's WebView2, and macOS its WebKit. They are not in the archive.
* **CUDA.** The archives carry no CUDA build of the solver: `nvcc` and its runtime are not redistributable inputs the
  container pins. On a machine with an NVIDIA GPU, see "CUDA" in the top-level README.
* **The optimised locks' solvers** are not in the release archives (see `engine/opt/README.md`).

## What has been checked

* **macOS arm64, Linux x86-64, Windows x86-64:** `repro/build.sh verify <target>` passed for each: two builds from
  scratch gave the same SHA-256. For Linux and Windows both builds ran in the pinned container on an Apple-silicon
  Mac; a rebuild on an x86-64 host, where the container runs natively instead of under emulation, has not been tried.
* **Running the result:** the macOS app and the Linux app (inside the container) pass `pqsb-desktop --selftest` on
  their bundled engine and Python, and the Linux engine finds a regtest spend. The Windows archive has been built and
  inspected but never run on Windows.
