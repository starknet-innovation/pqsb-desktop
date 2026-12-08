# Fast locks (experimental)

**FAST, UNPROVEN: scripts differ from the paper; no Lean proof; unaudited.**

These are the locks of [orenyomtov/pqsb-optimization](https://github.com/orenyomtov/pqsb-optimization), pinned as
`vendor/pqsb-optimization`. They sign faster than the paper's locks because they change the scripts (120 commitments,
4 pins, one shared CHECKMULTISIG) and the way secrets are laid out. `pqsb-lean` proves nothing about them, and
upstream ships them as demos, not as a wallet. The app shows them under this label and keeps them apart from the
Lean-checked locks of the main wallet.

## What is here

| file | what it does |
|---|---|
| `build-opt.sh [OUT]` | builds the solvers and copies upstream's Python into `OUT` (default `target/engine/opt`) |
| `pqsb_opt.py` | the one entry point the app calls; standard library only; copied to `OUT/pqsb_opt.py` |
| `selfcheck.py` | the regtest round trip that a lock and backend must pass before the wallet flow offers them |

```sh
engine/opt/build-opt.sh
python3 target/engine/opt/pqsb_opt.py info
python3 target/engine/opt/pqsb_opt.py demo --kind legacy --backend cpu
python3 target/engine/opt/selfcheck.py              # Legacy, CPU, all three profiles
```

### The contract with the app

* `info` prints one JSON line:
  `{"available", "backends", "kinds", "reason", "commit", "backends_by_kind", "wallet", "wallet_detail", "networks",
  "profiles", "verifier", "label"}`. `wallet` lists the kinds whose wallet flow is on in this build; `wallet_detail`
  gives, per kind, the backends that are on and the reason the rest are not.
* `demo --kind segwit|legacy --backend cpu|gpu|coop [--threads N]` runs upstream's own demo script unchanged: it makes
  a throwaway vault, searches a spend of a made-up coin, and verifies it. Lines for a person on stdout; exit code 0
  only if upstream's verification passed. No coins are involved. `coop` is SegWit only.
* `new`, `fundtx`, `spend`, `show`, `list`: the wallet flow, below.
* Exit codes: 0 done; 1 a refusal that says what to fix; 2 not built here; 3 a network that is not enabled (mainnet);
  4 the vault has its spend; 5 no spend written; 6 the consensus library refused; 7 that lock or backend is not enabled.

## Platforms

| platform | what is built |
|---|---|
| macOS, Apple silicon, Xcode with its Metal Toolchain | CPU and GPU solvers of both locks, and SegWit's `coop` (GPU and CPU at once) |
| macOS, Apple silicon, Command Line Tools or Xcode without the Metal Toolchain | CPU solvers only |
| Linux, Windows, Intel Macs | nothing: `build-opt.sh` writes `OUT/UNAVAILABLE` and exits 0, and `info` says `"available": false` |

Upstream's solvers are ARMv8 (`-march=armv8-a+crypto`) and Metal. A port to x86-64 or CUDA is upstream work.

**libsecp256k1.** Upstream links whatever Homebrew has, dynamically: the binary then runs only where Homebrew has the
same library at the same path, and its bytes depend on the version installed that day. `build-opt.sh` instead fetches
`bitcoin-core/secp256k1` at a pinned commit (v0.7.1, `1a53f496…`), checks the commit, and links it statically. The
solvers then depend on `libc++` and `libSystem` only, and two builds into different folders gave the same SHA-256 for
both CPU solvers. `SECP256K1_SRC` names a checkout to use instead of fetching.

**The `.metallib` files** come from Apple's `metal` compiler, so their bytes hold for one Xcode version: the
reproducible build has to pin it.

## The wallet flow

What is on is a table in `pqsb_opt.py` (`WALLET`, `NETWORKS`). A lock and backend are listed only after
`selfcheck.py` passed with them on a build machine.

| lock | backend | wallet flow | why |
|---|---|---|---|
| Legacy (`k5-124b-cs`, `k4-124b-cs`, `k5-125b-cs`) | CPU | **on, regtest only** | `selfcheck.py` passes: see below |
| Legacy | GPU | off | `legacy_solver` was never built here (no Metal Toolchain) |
| SegWit | CPU | off | `segwit_cpu_solver` is stopped at launch on the build machine: see "The SegWit solver" |
| SegWit | GPU, coop | off | `segwit_solver` was never built here (no Metal Toolchain) |
| any | any, on mainnet | off | no spend of these locks has been given to a Bitcoin node |

Off means `info` does not offer it and `new` and `spend` refuse (exit 7, or 3 for mainnet).
`--unverified-wallet-test` runs an unlisted lock or backend on regtest, for `selfcheck.py` and whoever does that check.

### Legacy (direct to miner)

A Legacy vault is a bare script of about 10,000 bytes: it has no address, and both its funding and its spend are
nonstandard transactions that a miner has to take directly.

* `new --kind legacy --network regtest --out VAULT.json [--profile P]` makes a vault with upstream's
  `generate_legacy_vault` (secrets from the OS). Upstream has no stored form for it; the file keeps the scalars, the
  secrets and the co-signing key, from which upstream's constructor gives the same script again. That is checked
  before the file is written, and each time it is read: a file whose secrets do not give its script is refused.
  Mode 600, never written over.
* `fundtx VAULT.json --input TXID:N --input-sats S --value V --change ADDR --fee F` prints an unsigned transaction
  that pays the script. Sign it with your node (`signrawtransactionwithwallet`).
* `spend VAULT.json --funding FUND.hex | --funding-hex HEX --to ADDR --fee SATS [--output N]` takes a file lock,
  refuses a vault that has its spend, finds the output of the funding transaction that pays the script (and refuses
  if there are several and none is named), searches, and then writes nothing unless all of these hold:
  upstream's `verify_solved_legacy_tx` accepts (every signature, the script in upstream's interpreter, and its three
  tampered copies refused); the transaction, read back from its bytes by this file's own parser, spends the coin named
  and pays what was asked; it is version 1 with a locktime long past; **Bitcoin Core's consensus library**
  (`qsb_verify`, from EspressoSystems/PQSB) accepts it against the script; and that library **refuses** three
  tampered copies (one bit of the co-signature, one satoshi less paid, one more item on the stack). Then the vault
  records its spend (written whole, synced) before the hex is printed. A fee under 1 sat per byte is refused before
  the search unless `--low-fee`.
* `show VAULT.json` gives the vault and its recorded spend; `list --dir DIR` does so for a folder. Neither prints a
  secret.

**What was checked** (`selfcheck.py`, on an M3 Max, CPU solver, regtest, made-up coins): for each of the three
profiles, `new` → `fundtx` → `spend`; the recorded spend given again to `qsb_verify` from outside `pqsb_opt.py`
(accepted), with a tampered copy and a wrong script (both refused); a second `spend` and a `fundtx` of the spent
vault refused with the file unchanged; a vault file with one secret changed refused; mainnet refused.

**What was not checked.** Nothing was given to a Bitcoin node: there was no `bitcoind` on the build machine. The
consensus library checks the script; it does not check relay, the mempool or a block. The funding transaction in the
check is unsigned with a made-up input. That is why the flow is regtest only. Before any other network is added to
`NETWORKS`: fund a vault on a regtest node, mine the funding, and mine the spend there (`generateblock`).

In the app, the Fast locks tab has this flow for Legacy vaults: the app passes `--network regtest` and
`--backend cpu` itself, keeps the files in `fast-vaults` in its config folder (mode 700), and names a vault, never a
path.

### SegWit (public mempool): written, not enabled

`new --kind segwit` and `spend --outpoint TXID:N --amount SATS` are in `pqsb_opt.py` and refuse. `new`, the address
encoder (against `qsb2`'s own on 600 random scripts, and the BIP 173 and BIP 350 vectors) and the refusals were
checked; **no spend was**, because no SegWit solver of these locks has run on a build machine. To check one where a
SegWit solver runs:

```sh
python3 target/engine/opt/selfcheck.py --kind segwit --backend cpu      # or gpu, coop
```

Only after it passes, add the backend to `WALLET['segwit']['backends']`.

### The SegWit solver on the build machine

`segwit_cpu_solver` is killed when launched on the Mac this was built on, and its file is removed. What was seen:

* `codesign --verify` passes: an ad-hoc, linker-signed arm64 binary, as `legacy_cpu_solver` is (which runs). It links
  `libc++` and `libSystem` only.
* Run with no arguments (it would print its usage and allocate nothing): exit 137, SIGKILL, 14 ms after `exec`, and
  the file is gone within the same second. So it is not memory, and not the signature.
* The kernel log has `ASP: Sleep interrupted: ref …, signal 0x100` (signal 9 arrived while Gatekeeper's first-launch
  scan was still waiting), then `Security policy would not allow process`; `syspolicyd` then fails to open the file
  ("no such file"). Gatekeeper's scan of `legacy_cpu_solver` gave the same `evaluateScanResult: 2` and let it run, and
  Gatekeeper does not delete files.
* The machine runs an endpoint-security sensor (`com.crowdstrike.falcon.Agent`), active in the log in the same
  millisecond. The kill and the removal are its prevention action. Its own verdict is not readable without
  administrator rights (`falconctl stats`), so the rule it matched is not known.

This is a control of whoever manages the machine. Nothing here works around it: the SegWit CPU solver needs a machine
without that prevention, or an allowance from its administrators.

## Rules that hold for every PQSB vault, and more so here

* **One spend per vault.** A spend shows some of the vault's secrets. A second, different spend shows more, and a
  forger's work falls with each. Never sign a vault twice, and never from an old backup of its file.
* **To raise a fee, add a child transaction** that spends the output of the spend (CPFP). Do not replace the spend
  (RBF): a replacement is a second signature. This is upstream's own rule.
* **Back up the vault file before paying its address.** Without it the coins cannot be spent.
* Upstream's 80 bits are its own argument for a changed script; the paper's proofs and `pqsb-lean` do not cover it.
