# Lean: what is proven, and for which parameter sets

The app's cryptography is upstream's ([EspressoSystems/PQSB](https://github.com/EspressoSystems/PQSB), pinned in
`vendor/PQSB`). Its mathematics is machine-checked in Lean 4 in `vendor/PQSB/pqsb-lean`. This folder pins those proofs,
re-checks them, and ties each parameter set the app offers to the theorem that covers it, so the app can say per
level whether its forgery bound is machine-checked.

| file | what it is |
|---|---|
| `coverage.json` | per lock and level: `lean` or `none`, the theorems, and why. The app embeds it and shows it. |
| `check_params.py` | checks `coverage.json` against upstream's code, and generates `PQSBDesktop/Bindings.lean` |
| `PQSBDesktop/Bindings.lean` | generated: Lean statements carrying the code's numerals, proved by upstream's theorems |
| `PQSBDesktop/Audit.lean` | `#assert_std_axioms`: fails the build on any axiom beyond `propext`, `Classical.choice`, `Quot.sound` |

## Coverage

| lock | levels | status | theorem |
|---|---|---|---|
| SegWit PQSB | 64, 72, 80, 88 | **lean** | `PQSB.tag113_forgery_64`, `_72`, `_80`, `_88` |
| SegWit PQSB | 77, 85, 93 | none | 82 commitments, 9 positions, cap 4: no theorem for this layout |
| SegWit PQSB | 79, 87, 95 | none | schedule `AlBllCllllf 224`, cap 2: the Lean pool rule is for `AllBlCllllf 422` only |
| Legacy PQSB | 92, 100, 108, 116 | **lean** | `PQSB.legacy_curve_targets`, `PQSB.legacy_search_bound` |
| Legacy PQSB | 124, 132, 140 | **lean** | `PQSB.legacy_target_124`, `_132`, `_140`, `PQSB.legacy_search_bound` |
| optimized locks (`vendor/pqsb-optimization`) | all | none | changed scripts, no Lean proof |

`PQSB.tag113_forgery_95` exists and has level 95's lengths and cap, but for the pool rule of the other schedule, so
level 95 is marked `none`.

## What "lean" means here

* **SegWit 64, 72, 80, 88.** For 113 commitments, 8 positions, 3 tags and the level's lengths: any disclosure that
  leaves one arrangement gives a forger a chance under `2^-(level - 0.001)` a try, counted over uniform digests
  (`segwit_level_N` in `Bindings.lean`, proved by `PQSB.tag113_forgery_N`). The arrangement count is over the pool
  rule of `MultiPins113.lean`, which upstream states is the layout `AllBlCllllf 422` of these levels and cross-checks
  against `p2wsh_tags.py` on 21 vectors.
* **Legacy, all seven levels.** The target `-log2 prod (p_D + Delta_D)` for the level's four lengths lies within
  0.001 of the level (`legacy_level_N`), and `PQSB.legacy_search_bound` gives the term `(Q+1) prod (p_D + Delta_D)`
  for any lengths.

## What is not proven

Stated by upstream (`pqsb-lean/README.md`, `docs/tags.md`, `docs/security.md`) and unchanged by this folder:

* the Bitcoin scripts themselves, and any semantics of the Script interpreter (stack soundness, `CHECKMULTISIG`,
  `CODESEPARATOR`, `OP_ROLL` reaching outside the pool);
* for Legacy PQSB, that every accepted spend selects the disclosed entries (an argument, tried by tests);
* Theorem 2 as a whole: only its last term, the search bound, is in `pqsb-lean`. Theorem 1 is in
  `vendor/PQSB/Paper/introspection-lean`, a separate project that this folder does not bind (it needs another
  dependency, VCVio; CI builds it on its own);
* secp256k1's group order, its primality and `r = xcoord(G/2)` are hypotheses of the theorems, not results;
* the signer's expected tries and the part of solutions kept (computed and simulated upstream);
* the solvers (C++, CUDA, Metal), the Python that makes and spends a lock, the consensus verifier, and this app;
* anything about the optimized locks.

`Bindings.lean` binds numerals, not behaviour: it shows that the lengths, commitments, positions and cap in upstream's
level tables are the ones the theorems are about. It does not show that the code builds a script with those
parameters.

## Re-running

```sh
(cd vendor/PQSB/pqsb-lean && lake exe cache get && lake build)   # upstream's proofs
(cd lean && lake exe cache get && lake build)                    # the bindings and the axiom audit
python3 lean/check_params.py                                     # coverage.json and Bindings.lean against the code
```

Lean and Mathlib are pinned by `lean-toolchain` (4.36.0) and `lake-manifest.json` (Mathlib `v4.36.0`, the commit
upstream pins). After `vendor/PQSB` moves: update `pqsb_commit` in `coverage.json`, run
`python3 lean/check_params.py --write`, then build. A level whose numerals changed stops compiling.
