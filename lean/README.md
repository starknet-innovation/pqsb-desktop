# Lean: what is proven, and for which parameter sets

The app's cryptography is upstream's ([EspressoSystems/PQSB](https://github.com/EspressoSystems/PQSB), pinned in
`vendor/PQSB`). Its mathematics is machine-checked in Lean 4 in `vendor/PQSB/pqsb-lean`. This folder pins those proofs,
re-checks them, ties each parameter set the app offers to the theorem that covers it, and proves the bound for the
layouts upstream has no theorem for, so the app can say per level whether its forgery bound is machine-checked and
by whom.

| file | what it is |
|---|---|
| `coverage.json` | per lock and level: `lean`, `lean-local` or `none`, the theorems, and why. The app embeds it and shows it. |
| `check_params.py` | checks `coverage.json` against upstream's code, and generates the three files marked "generated" |
| `PQSBDesktop/Bindings.lean` | generated: Lean statements carrying the code's numerals, proved by upstream's theorems |
| `PQSBDesktop/Tagged.lean` | by hand: upstream's bound for a lock with tags, with the number of positions and the pool rule as parameters |
| `PQSBDesktop/Layouts.lean` | generated: the two SegWit layouts upstream has no theorem for: pool rule, vectors, targets, the six levels |
| `PQSBDesktop/Optimized.lean` | generated: the arithmetic of the optimized SegWit profile. Not a statement about its script |
| `PQSBDesktop/Audit.lean` | `#assert_std_axioms`: fails the build on any axiom beyond `propext`, `Classical.choice`, `Quot.sound` |

## Coverage

| lock | levels | status | theorem |
|---|---|---|---|
| SegWit PQSB | 64, 72, 80, 88 | **lean** | `PQSB.tag113_forgery_64`, `_72`, `_80`, `_88` |
| SegWit PQSB | 77, 85, 93 | **lean-local** | `PQSBDesktop.segwit_forgery_77`, `_85`, `_93` (82 commitments, 9 positions, cap 4, `AllBlClllllf 424`) |
| SegWit PQSB | 79, 87, 95 | **lean-local** | `PQSBDesktop.segwit_forgery_79`, `_87`, `_95` (113 commitments, 8 positions, cap 2, `AlBllCllllf 224`) |
| Legacy PQSB | 92, 100, 108, 116 | **lean** | `PQSB.legacy_curve_targets`, `PQSB.legacy_search_bound` |
| Legacy PQSB | 124, 132, 140 | **lean** | `PQSB.legacy_target_124`, `_132`, `_140`, `PQSB.legacy_search_bound` |
| optimized locks (`vendor/pqsb-optimization`) | all | none | changed scripts, no Lean proof; arithmetic only, see below |

`lean` is a theorem of upstream's project. `lean-local` is a theorem of this repository, proved from upstream's
general lemma; upstream has not reviewed it, and upstream's `docs/tags.md` still lists these layouts as not proved.

## What "lean" means here

* **SegWit 64, 72, 80, 88.** For 113 commitments, 8 positions, 3 tags and the level's lengths: any disclosure that
  leaves one arrangement gives a forger a chance under `2^-(level - 0.001)` a try, counted over uniform digests
  (`segwit_level_N` in `Bindings.lean`, proved by `PQSB.tag113_forgery_N`). The arrangement count is over the pool
  rule of `MultiPins113.lean`, which upstream states is the layout `AllBlCllllf 422` of these levels and cross-checks
  against `p2wsh_tags.py` on 21 vectors.
* **SegWit 77, 79, 85, 87, 93, 95 (`lean-local`).** The same statement for the level's own layout, lengths and cap:
  any disclosure that leaves at most the cap (4 at 77, 85, 93; 2 at 79, 87, 95) of arrangements gives a forger a
  chance under `2^-(level - 0.001)` a try (`PQSBDesktop.segwit_forgery_N`). How it is obtained:
  * Upstream's proof of `relaxed_alpha_tagged` uses the pool rule only to name the orders a forger may try; the
    counting is `PQSB.relaxed_alpha_assign`, which holds for any set of injective orders and any number of
    positions. `Tagged.lean` restates the bound with the rule as a parameter (`layout_forgery_lt`).
  * `Layouts.lean` gives the rule of each layout (`poolRun_AlBllCllllf_224`, `poolRun_AllBlClllllf_424`), written
    out by `check_params.py` from upstream's `p2wsh_tags.events`: the order of the picks, the numbers above the
    pool, the joins. For upstream's own layout the same generator gives the constants of `MultiPins113.lean`
    (checked by `check_params.py`).
  * The numeric targets (`layout_target_N`) are decided in the kernel, as upstream's are: the bound lies in
    `(2^-N.000, 2^-(N-1).999)`.

  What `lean-local` has less of than `lean`:
  * The rule is held against upstream's `run` on 12 vectors a layout in the kernel (6 accepted with their witness
    numbers, 6 refused), and in Python on 500 draws each time `check_params.py` runs (3,000 once, when this was
    written). Upstream holds its rule against `run`, `solve_tags` and `arrangements` on 21 vectors, with the counts.
    Here no count of arrangements of a spend is checked in Lean.
  * Upstream proves that its rule as a check equals the rule as a function of the witness numbers (what the
    script's `OP_ROLL`s do). Not done here.
  * As for every level, the theorem bounds a forger once the spend leaves at most the cap; that the Python signer
    refuses a spend over the cap is tested upstream, not proved.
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
* anything about the scripts of the optimized locks (next section).

`Bindings.lean` binds numerals, not behaviour: it shows that the lengths, commitments, positions and cap in upstream's
level tables are the ones the theorems are about. It does not show that the code builds a script with those
parameters.

## The optimized locks

`vendor/pqsb-optimization` changes the scripts: one shared `CHECKMULTISIG` for 14 of the 32 signature checks, four
pins checked after the lookups, 120 commitments, and for Legacy a script with filters before the heavy checks. The
theorems of `pqsb-lean` are about a model in which each position checks its own predicate on two neighbouring
digests of one chain. Whether the shared `CHECKMULTISIG` keeps that shape is a question about the script, and no
Lean file models either script. So the optimized locks stay `none`.

Two things are true of the SegWit profile's numerals (`cs-flat120-h8`: 120 commitments, 8 positions, 4 pins, one
arrangement, lengths 58, 59, 57, 59, 59, 59, 59, 59) and are proved in `Optimized.lean`:

* `opt_segwit_formula`: the paper's formula at these lengths, in the order the profile lists them, lies in
  `(2^-79.990, 2^-79.989)`. That repository states 80.00 bits. The first term alone is under `2^-79.999`
  (`opt_segwit_main`); the rest is the exceptional term, about `2^-87.1` here because a 58-byte position comes
  first, where it weighs most. With the shortest position first the same lengths give `(2^-80.000, 2^-79.999)`
  (`opt_segwit_sorted`). A hundredth of a bit, and only if the script chains its positions in the listed order,
  which this folder has not checked.
* `opt_segwit_model_bound`: in the paper's model, with these numerals and any check of orders and aims that
  leaves one arrangement, a forger's chance a try is under `2^-79.989`.

Neither says the optimized script is in the paper's model. Nothing is checked for the optimized Legacy profiles
(`k5-124b-cs`, `k4-124b-cs`, `k5-125b-cs`).

## Re-running

```sh
(cd vendor/PQSB/pqsb-lean && lake exe cache get && lake build)   # upstream's proofs
(cd lean && lake exe cache get && lake build)                    # the bindings and the axiom audit
python3 lean/check_params.py                                     # coverage.json and the generated files against the code
```

Lean and Mathlib are pinned by `lean-toolchain` (4.36.0) and `lake-manifest.json` (Mathlib `v4.36.0`, the commit
upstream pins). After `vendor/PQSB` moves: update `pqsb_commit` in `coverage.json`, run
`python3 lean/check_params.py --write`, then build. A level whose numerals changed stops compiling. A `lean-local`
level whose layout changed gets a new rule, new vectors and a new target; if the target no longer holds, the build
fails, and the level goes back to `none`. `check_params.py` takes about a minute: it runs upstream's tag solver.
