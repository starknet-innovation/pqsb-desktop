# PQSB Desktop

A desktop client for [Practical Quantum Safe Bitcoin](https://github.com/EspressoSystems/PQSB) (PQSB): make a vault,
fund it, and grind its spend on the fastest solver your machine has. Built with Tauri; macOS, Linux and Windows.

**Experimental, unaudited software. Do not trust it with coins you cannot afford to lose. Try regtest first.**

## What it is

The app does not reimplement PQSB. It runs Espresso Systems' own implementation, pinned by commit, inside a native
shell:

* **Vaults** is upstream's builder page, unchanged, served to the window over an in-process channel: no local web
  server, no listening port. Every check upstream makes (damaged vaults, one spend per vault, fee questions, the
  consensus library on every spend) stays in force.
* **Backend** picks the solver for this hardware and lets you measure and override it.
* **Proofs** says, level by level, what the Lean proofs cover and what they do not.
* **Fast locks** runs the locks of [pqsb-optimization](https://github.com/orenyomtov/pqsb-optimization), labelled as
  what they are: faster and unproven. Its demo, and a regtest-only create, fund and spend for the Legacy lock on the
  CPU (see [`engine/opt/README.md`](engine/opt/README.md) for what is switched off and why).
* **About** gives the commits and how to rebuild the archive you are running to the same hash.

```
ui/                 the shell: static HTML, CSS and JS, no Node, no bundler
src-tauri/          the Tauri app: the pqsb:// scheme, the commands, the window
crates/pqsb-core/   hardware detection, backend choice, the engine process, Lean coverage; and pqsbctl
engine/             the bridge to upstream's backend, the solver filter, the staging script; opt/ for the fast locks
lean/               the binding of the app's parameter sets to upstream's theorems
repro/              reproducible release builds
vendor/             EspressoSystems/PQSB and orenyomtov/pqsb-optimization, as submodules
```

## The best backend for the hardware

The solver has one build per kind of hardware. The app ships every build its platform can have, finds out at start
what this machine can run, and never offers the rest.

| build | runs on | in the release archives |
|---|---|---|
| `search_metal` | Apple silicon, on the GPU through Metal | macOS |
| `search_armsha_cpu` | 64-bit ARM, with the SHA-256 instructions | macOS |
| `search_shani_cpu` | x86-64 with the SHA extensions | Linux, Windows |
| `search_cpu` | any CPU | all |
| `search` | NVIDIA GPUs, through CUDA | no: see below |

Before anything is measured: an NVIDIA GPU searches alone; Apple silicon runs its GPU and CPU cores at once
(upstream's `--hybrid`); otherwise the best CPU build. **Benchmark** on the Backend tab measures each build and both
together on this machine and keeps the fastest. On the M3 Max this was developed on: 183 million tries a second on
Metal, 142 million on the CPU, 295 million with both.

**CUDA.** The CUDA build is supported by the app and by `engine/build-engine.sh` (it is built when `nvcc` is on the
PATH, and chosen when an NVIDIA GPU is found), but it is not in the reproducible archives and has not been run by this
project: there was no NVIDIA hardware to test on. Native Windows has no CUDA build at all, as upstream; use the Linux
build under WSL2.

## What is proven, and what is not

Upstream's Lean 4 development (`vendor/PQSB/pqsb-lean`, 558 theorems, no `sorry`, standard axioms only) proves the
paper's counting and forgery bounds. [`lean/`](lean/README.md) binds each parameter set the app offers to the theorem
about exactly those numbers, so a change of a length, a cap or a commitment count breaks the build. For the six SegWit
levels upstream has no theorem for, `lean/` proves the bound itself, from upstream's general counting lemma.

| lock | levels | forgery bound |
|---|---|---|
| SegWit PQSB | 64, 72, 80, 88 | Lean-checked |
| SegWit PQSB | 77, 79, 85, 87, 93, 95 | Lean-checked in this repository, not reviewed upstream (see below) |
| Legacy PQSB | 92, 100, 108, 116, 124, 132, 140 | Lean-checked |
| Fast locks | all | none |

The six levels proved here are weaker than upstream's in two ways: their pool rule is generated from upstream's code
and held against it on test vectors, not proved equal to it, and no theorem counts the arrangements a spend leaves.
For the fast locks, Lean checks only arithmetic: the paper's formula at the SegWit profile's numerals gives 79.99
bits, not the 80.00 that repository states. That says nothing about its scripts, which no proof covers.

Not proven, for any level: the Bitcoin scripts, the Script interpreter's semantics, the solvers, the Python that makes
and spends a lock, and this app. Nothing here has been audited.

## Build and run

```sh
git clone --recurse-submodules <this repository> && cd pqsb-desktop
engine/build-engine.sh                 # the solvers, the consensus verifier, upstream's Python -> target/engine
cargo build --release -p pqsb-desktop  # the app, with the interface built in
target/release/pqsb-desktop            # uses target/engine and the python3 on your PATH (3.12 or later)
```

Needs Rust (the version in `rust-toolchain.toml`), a C++ compiler, and on Linux the WebKitGTK 4.1 development
packages. `target/release/pqsbctl hw | backend | benchmark | coverage` does the same from a terminal.
`pqsb-desktop --selftest` starts the engine and checks the channel to it without opening a window.

Release archives carry their own pinned Python runtime and are built with [`repro/build.sh`](repro/README.md), which
anyone can run to get the same SHA-256.

## License

MIT for this repository. The submodules keep their own licenses; see `vendor/PQSB/LICENSE` for the parts of upstream
that are not MIT (the paper and the explorer).
