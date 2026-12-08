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

```sh
engine/opt/build-opt.sh
python3 target/engine/opt/pqsb_opt.py info
python3 target/engine/opt/pqsb_opt.py demo --kind legacy --backend cpu
```

### The contract with the app

* `info` prints one JSON line:
  `{"available": bool, "backends": ["cpu","gpu","coop"], "kinds": ["segwit","legacy"], "reason": str, "commit": str,
  "backends_by_kind": {...}, "wallet": [...], "verifier": bool, "label": str}`.
  `wallet` lists the kinds with a wallet flow enabled: today none.
* `demo --kind segwit|legacy --backend cpu|gpu|coop [--threads N]` runs upstream's own demo script unchanged: it makes
  a throwaway vault, searches a spend of a made-up coin, and verifies it (every signature, the arrangement count, the
  script in upstream's Python interpreter, the relay limits, and two tampered copies that must fail). Lines for a
  person on stdout; exit code 0 only if upstream's verification passed. No coins are involved. `coop` is SegWit only.
* Exit codes: 0 done; 1 a refusal that says what to fix; 2 not built here; 3 mainnet without the flag; 4 the vault has
  its spend; 5 no spend written; 6 the consensus library refused; 7 the wallet flow is not enabled.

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

## The wallet flow: written, not enabled

`pqsb_opt.py` holds a wallet flow for the SegWit lock (`new`, `spend`, `show`), and it is switched off
(`WALLET_VERIFIED = False`): `info` does not offer it, and `new` and `spend` refuse.

What it does when enabled:

* `new --out VAULT.json --network regtest|main` compiles a vault with upstream's `compile_segwit_vault` (secrets from
  the OS), checks that it survives its file byte for byte, and writes it once, mode 600, never over a file. The
  address is the P2WSH address of the vault's script (bech32, BIP 173). `--network main` needs
  `--i-understand-unproven`.
* `spend VAULT.json --outpoint TXID:N --amount SATS --to ADDR --fee SATS` takes a file lock, refuses a vault that has
  its spend, builds the transaction to your address, searches, and then writes nothing unless all of these hold:
  upstream's `verify_solved_tx` accepts; the transaction read back pays what was asked from the coin that was named;
  its locktime is long past; **Bitcoin Core's consensus library** (`qsb_verify`, from EspressoSystems/PQSB) accepts
  it against the vault's scriptPubKey and amount; and that library **refuses** a copy with one witness bit flipped
  and a copy with the amount off by one. Then the vault records its spend (written whole, synced) before the hex is
  printed. A fee under 1 sat/vB is refused before the search unless `--low-fee`.
* `show VAULT.json` gives the address, and the recorded spend again.

What was checked: `new` (file mode 600, no overwrite, address equal to `qsb2`'s own encoder on 600 random scripts and
to the BIP 173 and BIP 350 vectors), the refusals (mainnet without the flag, wrong network's address, low fee), and
the gating.

What was **not** checked: a spend. On the machine this was written on, endpoint protection (CrowdStrike Falcon)
killed `segwit_cpu_solver` when it was first run and removed the file, and the GPU solver could not be built (no
Metal Toolchain). So no spend of this flow has met the consensus library, and it stays off. To enable it, on a
machine that runs a SegWit solver:

```sh
export PQSB_VERIFIER=/path/to/qsb_verify
python3 pqsb_opt.py new --out V.json --network regtest --unverified-wallet-test
python3 pqsb_opt.py spend V.json --outpoint <txid>:<n> --amount <sats> --to bcrt1... --fee 3000 --unverified-wallet-test
python3 pqsb_opt.py spend V.json ... --unverified-wallet-test      # must refuse: exit 4
```

The first `spend` must end with "consensus library: accepted, and refused a tampered copy". Then fund a vault on a
regtest node and broadcast its spend there, since `qsb_verify` applies no relay rule. Only after that set
`WALLET_VERIFIED = True`.

The Legacy (direct to miner) lock is demo only: its vault is an object with no stored form upstream, and a bare
script has no address, so a wallet needs a funding transaction as well. Not attempted before SegWit's flow is checked.

## Rules that hold for every PQSB vault, and more so here

* **One spend per vault.** A spend shows some of the vault's secrets. A second, different spend shows more, and a
  forger's work falls with each. Never sign a vault twice, and never from an old backup of its file.
* **To raise a fee, add a child transaction** that spends the output of the spend (CPFP). Do not replace the spend
  (RBF): a replacement is a second signature. This is upstream's own rule.
* **Back up the vault file before paying its address.** Without it the coins cannot be spent.
* Upstream's 80 bits are its own argument for a changed script; the paper's proofs and `pqsb-lean` do not cover it.
