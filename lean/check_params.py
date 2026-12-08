#!/usr/bin/env python3
"""Ties the parameter sets the app offers to the Lean theorems that cover them.

    python3 lean/check_params.py            check: exit 1 on any drift
    python3 lean/check_params.py --write    regenerate lean/PQSBDesktop/Bindings.lean

Three things must agree:

  1. upstream's code, vendor/PQSB/.../qsb2 (p2wsh_tags.LEVELS, legacy_four.LEVELS): what the app builds;
  2. lean/coverage.json: what the app tells the user about each level;
  3. lean/PQSBDesktop/Bindings.lean: Lean statements that carry the code's numerals and are proved by
     upstream's theorems. It is generated here from (1) and (2), so `lake build` in lean/ fails if the
     code's numerals are not the ones the theorems are about.
  4. lean/PQSBDesktop/Layouts.lean: for the SegWit layouts upstream's Lean project has no theorem for (status
     "lean-local"), the layout's pool rule, vectors of upstream's `run` for the kernel to check it on, the numeric
     target and the level's theorem, proved in this repository from upstream's general lemma. Generated here from
     `p2wsh_tags.events`, so the order of the picks, the numbers above the pool and the joins are the code's.

The check: every level of the code is in coverage.json and the other way round; a level marked "lean"
has the layout the theorems are about; its note states the code's numerals; Bindings.lean and Layouts.lean are
exactly what (1) and (2) generate; and the pool rule written to Layouts.lean, run here in Python, gives what
upstream's `run` gives on random draws. Standard library only.
"""
import json
import os
import random
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, 'vendor', 'PQSB', 'pqai-btc-everything', 'implementation-app')
COVERAGE = os.path.join(HERE, 'coverage.json')
BINDINGS = os.path.join(HERE, 'PQSBDesktop', 'Bindings.lean')
LAYOUTS = os.path.join(HERE, 'PQSBDesktop', 'Layouts.lean')
OPTIMIZED = os.path.join(HERE, 'PQSBDesktop', 'Optimized.lean')
OPT = os.path.join(ROOT, 'vendor', 'pqsb-optimization')
OPT_PROFILE = 'cs-flat120-h8'
# Where upstream's formula lands for that profile, in thousandths of a bit: 2^-79.990 < bound < 2^-79.989, found by
# evaluating it in Lean. Not 80.000: see optimized() below. If the profile changes, the build fails and this is redone.
OPT_MILLIBITS = 79989
OPT_THEOREMS = ['PQSBDesktop.opt_segwit_formula', 'PQSBDesktop.opt_segwit_model_bound']

sys.dont_write_bytecode = True
sys.path.insert(0, APP)
from qsb2 import legacy_four, p2wsh_tags  # noqa: E402

GROUPS = p2wsh_tags.GROUPS

# The layout pqsb-lean's MultiPins113.lean is about (upstream docs/tags.md, "What is proved"): 113 commitments,
# 8 positions, 3 tags, schedule AllBlCllllf with joins 422, and a disclosure that leaves one arrangement.
TAG113 = dict(commitments=113, positions=8, schedule='AllBlCllllf', joins='422', cap=1)
SEGWIT_THEOREM = {64: 'PQSB.tag113_forgery_64', 72: 'PQSB.tag113_forgery_72',
                  80: 'PQSB.tag113_forgery_80', 88: 'PQSB.tag113_forgery_88'}
# Legacy: the theorem that certifies the level's target, how to take the level's part of it, and the product of
# accNum over the four lengths as that theorem writes it.
LEGACY_THEOREM = {
    92: ('PQSB.legacy_curve_targets', '.1', 'accNum 57 ^ 4'),
    100: ('PQSB.legacy_curve_targets', '.2.1', 'accNum 56 * accNum 57 ^ 3'),
    108: ('PQSB.legacy_curve_targets', '.2.2.1', 'accNum 56 ^ 2 * accNum 57 ^ 2'),
    116: ('PQSB.legacy_curve_targets', '.2.2.2', 'accNum 56 ^ 3 * accNum 57'),
    124: ('PQSB.legacy_target_124', '', 'accNum 56 ^ 4'),
    132: ('PQSB.legacy_target_132', '', 'accNum 55 * accNum 56 ^ 3'),
    140: ('PQSB.legacy_target_140', '', 'accNum 56 ^ 2 * accNum 55 ^ 2'),
}
LEGACY_GENERAL = 'PQSB.legacy_search_bound'


def code_levels():
    """{(lock, level): parameters} as upstream's code has them."""
    out = {}
    for level, (limits, n, schedule, joins, cap) in p2wsh_tags.LEVELS.items():
        out['segwit', level] = dict(lengths=list(limits), commitments=n, positions=len(limits), schedule=schedule,
                                    joins=joins, cap=cap)
    for level, (d, t, k, scalars) in legacy_four.LEVELS.items():
        out['legacy', level] = dict(lengths=list(d), t=list(t), list=k, scalars=list(scalars))
    return out


def run_lengths(lengths):
    """'56,59x7' for [56, 59, 59, ...]: the note's spelling of a vector of lengths."""
    out, i = [], 0
    while i < len(lengths):
        j = i
        while j < len(lengths) and lengths[j] == lengths[i]: j += 1
        out.append(f'{lengths[i]}x{j - i}' if j - i > 2 else ','.join(str(lengths[i]) for _ in range(j - i)))
        i = j
    return ','.join(out)


def vec(lengths):
    return '![' + ', '.join(str(x) for x in lengths) + ']'


def segwit_block(level, p, theorem):
    h, n, cap = p['positions'], p['commitments'], p['cap']
    return f'''/-- SegWit PQSB, level {level}: the lengths of `T` at the {h} positions, as `qsb2/p2wsh_tags.py` has them. -/
def segwitD{level} : Fin {h} → ℕ := {vec(p['lengths'])}

open scoped Classical in
/-- **SegWit PQSB, level {level}.** {n} commitments, {h} positions, 3 tags, a disclosure that leaves at most {cap}
arrangement(s), lengths `segwitD{level}`: a forger's chance a try is under `2^(-{level - 1}.999)`. -/
theorem segwit_level_{level} (C : CurveData secpQ E) (hr : C.r.val = secpR)
    (hc : C.c = secpP - secpQ) (s : Fin {n} → ZMod secpQ)
    (y0 y1 : Fin {h} → Fin 256 → ZMod secpQ) (G Tg : Finset (Fin {n}))
    (hA : tagArrangementCount {n} G Tg ≤ {cap}) :
    (((univ.filter fun z : Fin ({h} + 1) → ZMod secpQ =>
        ∃ f : Fin {h} → Fin {n}, ∃ g : Fin 3 → Fin {n}, IsTagArrangement {n} G Tg f g ∧
          ∀ i, RelaxedAccepts C (segwitD{level} i) (s (f i)) (y0 i) (y1 i)
            (z i.succ) (z i.castSucc)).card : ℚ)
        / (secpQ : ℚ) ^ {h + 1}) ^ 1000 * 2 ^ {level * 1000 - 1} < 1 :=
  {theorem} C hr hc s y0 y1 G Tg hA
'''


def legacy_block(level, p, theorem, part, product):
    k = len(p['lengths'])
    shown = ' * '.join(f'accNum {x}' for x in p['lengths'])
    return f'''/-- Legacy PQSB, level {level}: the lengths of `T` in the {k} components, as `qsb2/legacy_four.py` has them. -/
def legacyD{level} : Fin {k} → ℕ := {vec(p['lengths'])}

set_option exponentiation.threshold 1024 in
/-- **Legacy PQSB, level {level}.** With lengths `legacyD{level}`, the target `-log₂ ∏ᵢ (p_Dᵢ + Δ_Dᵢ)` lies in
`({level - 1}.999, {level}.001)` bits. -/
theorem legacy_level_{level} :
    (∏ i, accNum (legacyD{level} i)) ^ 1000 * 2 ^ {level * 1000 - 1} < (secpQ ^ {2 * k}) ^ 1000
    ∧ (secpQ ^ {2 * k}) ^ 1000 < (∏ i, accNum (legacyD{level} i)) ^ 1000 * 2 ^ {level * 1000 + 1} := by
  have h : ∏ i, accNum (legacyD{level} i) = {product} := by
    rw [Fin.prod_univ_four]
    show {shown} = {product}
    ring
  rw [h]
  exact {theorem}{part}
'''


# ---------------------------------------------------------------- layouts proved here ("lean-local")

def local_theorem(level):
    return f'PQSBDesktop.segwit_forgery_{level}'


def layout_of(p):
    return p['schedule'], p['joins'], p['commitments'], p['positions']


def layout_name(layout):
    return f'{layout[0]}_{layout[1]}'


def rule(sched, joins):
    """The pool rule of a layout, from upstream's `events`: (steps, checks, positions).
    steps: ('T', group) or ('E', position, numbers above the pool), in the order the script picks.
    checks: for each group (group, join digit, the positions of its copies, numbers above the pool at its tag)."""
    ev, cp, h = p2wsh_tags.events(sched, joins)
    steps, above_tag, above_pos = [], {}, {}
    for typ, g, _j, above, pos in ev:
        if typ == 'T': steps.append(('T', g)); above_tag[g] = above
        else: steps.append(('E', pos, above)); above_pos[pos] = above
    checks = [(g, joins[g], list(cp[g]), above_tag[g]) for g in sorted(cp)]
    return steps, checks, h, above_pos


def model_run(n, sched, joins, es, ts):
    """The rule as Layouts.lean states it, run in Python: the witness numbers, or None."""
    steps, checks, h, above_pos = rule(sched, joins)
    pool, r, t = list(range(n)), {}, {}
    for st in steps:
        e = ts[st[1]] if st[0] == 'T' else es[st[1]]
        if e not in pool: return None
        (t if st[0] == 'T' else r)[st[1]] = pool.index(e); pool.remove(e)
    w = [r[q] + above_pos[q] for q in range(h)]
    for g, kind, cps, above in checks:
        v = [w[q] for q in cps]
        joined = abs(v[0] - v[1]) if kind == '2' else v[0] + v[1] - v[2] if kind == '3' else v[0] - v[1] + v[2]
        if t[g] != joined - above: return None
    return w


def upstream_run(n, sched, joins, es, ts):
    got = p2wsh_tags.run(n, sched, joins, list(es), dict(enumerate(ts)))
    return list(got[0]) if got and got[1] else None


def vectors(layout, accepted=6):
    """(openings by position, tags by group, witness numbers or None) for the kernel: `accepted` draws upstream's
    solve_tags finds tags for, each followed by a changed copy upstream's run refuses."""
    sched, joins, n, h = layout
    rng, out = random.Random(1000 * n + h), []
    while len(out) < 2 * accepted:
        es = rng.sample(range(n), h)
        got = p2wsh_tags.solve_tags(n, sched, joins, es)
        if not got: continue
        ts = [got[0][g] for g in range(len(joins))]
        w = upstream_run(n, sched, joins, es, ts)
        assert w == list(got[1])
        out.append((es, ts, w))
        k = len(out) // 2 % 3                                 # a refused neighbour: two tags, two openings, a tag
        if k == 0: es2, ts2 = es, [ts[1], ts[0]] + ts[2:]
        elif k == 1: es2, ts2 = [es[1], es[0]] + es[2:], ts
        else: es2, ts2 = es, [next(x for x in range(n) if x not in es and x not in ts)] + ts[1:]
        if upstream_run(n, sched, joins, es2, ts2) is not None:      # the change happens to be accepted: say so
            out.append((es2, ts2, upstream_run(n, sched, joins, es2, ts2)))
        else:
            out.append((es2, ts2, None))
    return out


def model_agrees(layout, draws=500):
    """The rule of Layouts.lean against upstream's run: on draws with the signer's tags, and on changed copies."""
    sched, joins, n, h = layout
    rng, c = random.Random(7), len(joins)
    for _ in range(draws):
        es = rng.sample(range(n), h)
        got = p2wsh_tags.solve_tags(n, sched, joins, es)
        ts = [got[0][g] for g in range(c)] if got and rng.random() < 0.7 else rng.sample(range(n), c)
        if rng.random() < 0.3:
            i, j = rng.sample(range(h), 2); es[i], es[j] = es[j], es[i]
        if rng.random() < 0.1: ts[rng.randrange(c)] = es[rng.randrange(h)]
        if model_run(n, sched, joins, es, ts) != upstream_run(n, sched, joins, es, ts): return False
    return True


def layout_block(layout):
    sched, joins, n, h = layout
    c, name = len(joins), layout_name(layout)
    steps, checks, _, above_pos = rule(sched, joins)
    lines, prev = [], 'pool'
    for st in steps:
        var = f't{st[1]}' if st[0] == 'T' else f'r{st[1]}'
        arg = f'ts {st[1]}' if st[0] == 'T' else f'es {st[1]}'
        lines.append(f'  (takeEntry {prev} ({arg})).bind fun {var} =>')
        prev = f'{var}.2'
    w = lambda q: f'((r{q}.1 + {above_pos[q]} : ℕ) : ℤ)'
    conds, said = [], []
    for g, kind, cps, above in checks:
        if kind == '2': joined = f'((({w(cps[0])} - {w(cps[1])}).natAbs : ℕ) : ℤ)'; text = f'|w{cps[0]} - w{cps[1]}|'
        elif kind == '3': joined = f'{w(cps[0])} + {w(cps[1])} - {w(cps[2])}'; text = f'w{cps[0]} + w{cps[1]} - w{cps[2]}'
        else: joined = f'{w(cps[0])} - {w(cps[1])} + {w(cps[2])}'; text = f'w{cps[0]} - w{cps[1]} + w{cps[2]}'
        conds.append(f'((t{g}.1 : ℤ) = {joined} - {above})')
        said.append(f'group {GROUPS[g]} over positions {", ".join(str(q) for q in cps)}: its tag is at pool depth `{text} - {above}`')
    order = ', '.join((f'tag {GROUPS[st[1]]}' if st[0] == 'T' else f'position {st[1]}') for st in steps)
    out = f"""/-! ### Layout `{sched} {joins}`: {n} commitments, {h} positions, {c} tags -/

/-- **The pool rule of `{sched} {joins}` as a check** (`run` of `p2wsh_tags.py`), generated from
`p2wsh_tags.events`. Positions and groups are numbered from 0. The pool loses, in this order: {order}.
The witness number of position `i` is `w_i = j_i + u_i`, with `j_i` the pool depth of its commitment when it is taken
and `u = ({', '.join(str(above_pos[q]) for q in range(h))})` the numbers above the pool at that moment.
{chr(10).join('* ' + x + ';' for x in said)[:-1]}.
Returns the witness numbers by position, or `none` when an entry is not in the pool when it is wanted or a join
misses its tag. -/
def poolRun_{name} {{α : Type*}} [DecidableEq α] (pool : List α) (es : Fin {h} → α) (ts : Fin {c} → α) :
    Option (List ℕ) :=
{chr(10).join(lines)}
  if {(' ∧' + chr(10) + '      ').join(conds)} then
    some [{', '.join(f'r{q}.1 + {above_pos[q]}' for q in range(h))}]
  else none

/-- The check of `{sched} {joins}` accepts the openings `es` (by position) and the tags `ts` (by group) on the
full pool `C_1, …, C_N`. -/
def Accepts_{name} (N : ℕ) (es : Fin {h} → Fin N) (ts : Fin {c} → Fin N) : Prop :=
  (poolRun_{name} (List.finRange N) es ts).isSome

"""
    for i, (es, ts, w) in enumerate(vectors(layout), 1):
        what = (f'upstream\'s `run` accepts, with witness numbers `{tuple(w)}`' if w is not None
                else 'upstream\'s `run` refuses')
        want = f'some [{", ".join(str(x) for x in w)}]' if w is not None else 'none'
        out += f"""/-- Vector {i}: {what}. -/
theorem vec_{name}_{i:02d} :
    poolRun_{name} (List.finRange {n}) (![{', '.join(str(x) for x in es)}] : Fin {h} → Fin {n})
      ![{', '.join(str(x) for x in ts)}] = {want} := by decide +kernel

"""
    return out


def target_block(level, p):
    h, cap = p['positions'], p['cap']
    return f"""/-- SegWit PQSB, level {level}: the lengths of `T` at the {h} positions, as `qsb2/p2wsh_tags.py` has them. -/
def layoutD{level} : Fin {h} → ℕ := {vec(p['lengths'])}

set_option maxRecDepth 100000 in
/-- **The {level}.00-bit forgery target.** With `{cap}` arrangements and lengths `layoutD{level}`, the bound lies in
`(2^(-{level}.000), 2^(-{level - 1}.999))`. -/
theorem layout_target_{level} :
    arrNum {cap} layoutD{level} ^ 1000 * 2 ^ {level * 1000 - 1} < (secpQ ^ {h + 1}) ^ 1000
    ∧ (secpQ ^ {h + 1}) ^ 1000 < arrNum {cap} layoutD{level} ^ 1000 * 2 ^ {level * 1000} := by decide +kernel
"""


def level_block(level, p):
    h, n, cap, c = p['positions'], p['commitments'], p['cap'], len(p['joins'])
    name = layout_name(layout_of(p))
    return f"""open scoped Classical in
/-- **SegWit PQSB, level {level}.** {n} commitments, {h} positions, {c} tags, schedule `{p['schedule']} {p['joins']}`,
lengths `layoutD{level}`: after any disclosure that leaves at most {cap} arrangement(s) under the layout's pool rule,
a forger's chance a try is under `2^(-{level - 1}.999)`, counted over uniform digests. -/
theorem segwit_forgery_{level} (C : CurveData secpQ E) (hr : C.r.val = secpR)
    (hc : C.c = secpP - secpQ) (s : Fin {n} → ZMod secpQ)
    (y0 y1 : Fin {h} → Fin 256 → ZMod secpQ) (G Tg : Finset (Fin {n}))
    (hA : arrCount (Accepts_{name} {n}) G Tg ≤ {cap}) :
    (((univ.filter fun z : Fin ({h} + 1) → ZMod secpQ =>
        ∃ f : Fin {h} → Fin {n}, ∃ g : Fin {c} → Fin {n}, IsArr (Accepts_{name} {n}) G Tg f g ∧
          ∀ i, RelaxedAccepts C (layoutD{level} i) (s (f i)) (y0 i) (y1 i)
            (z i.succ) (z i.castSucc)).card : ℚ)
        / (secpQ : ℚ) ^ {h + 1}) ^ 1000 * 2 ^ {level * 1000 - 1} < 1 :=
  layout_forgery_lt C hr hc _ layoutD{level} (by decide) s y0 y1 G Tg {cap} hA {h + 1} rfl 1000 {level * 1000 - 1}
    layout_target_{level}.1
"""


def layouts(cov, code):
    """The text of Layouts.lean for the levels coverage.json marks "lean-local"."""
    local = [(e['level'], code['segwit', e['level']]) for e in cov['levels'] if e['status'] == 'lean-local']
    seen = []
    for _, p in local:
        if layout_of(p) not in seen: seen.append(layout_of(p))
    head = f"""/-
GENERATED by `lean/check_params.py --write` from upstream's code (`qsb2/p2wsh_tags.py`) and
`lean/coverage.json`. Do not edit: `check_params.py` fails if this file is not what it generates.

The SegWit layouts that `pqsb-lean` has no theorem for. For each: the pool rule, written out from
`p2wsh_tags.events`; vectors on which the kernel checks that the rule gives what upstream's `run` gives; and for
each level the numeric target and the forgery bound, by `PQSBDesktop.layout_forgery_lt` (`Tagged.lean`), which
rests on `PQSB.relaxed_alpha_assign`.

Not in this file, and in `pqsb-lean` for its own layout: the rule as a function of the witness numbers (what the
script's `OP_ROLL`s do), and the count of arrangements of a given spend.

vendor/PQSB at {cov['pqsb_commit']}
-/
import PQSB
import PQSBDesktop.Tagged

set_option exponentiation.threshold 600
set_option linter.concreteInstances false

namespace PQSBDesktop

open PQSB Finset

"""
    body = ''.join(layout_block(l) for l in seen)
    body += '/-! ### The numeric targets -/\n\n' + '\n'.join(target_block(level, p) for level, p in local) + '\n'
    body += """/-! ### The levels -/

section Model

variable [Fact secpQ.Prime] {E : Type*} [AddCommGroup E] [Module (ZMod secpQ) E]

""" + '\n'.join(level_block(level, p) for level, p in local) + """
end Model

end PQSBDesktop
"""
    return head + body


# ---------------------------------------------------------------- the optimized locks: arithmetic only

def opt_profile():
    """The SegWit profile of vendor/pqsb-optimization that engine/opt/pqsb_opt.py uses, read from its compiler."""
    sys.path.insert(0, os.path.join(OPT, 'segwit'))
    try:
        import segwit_compiler
    finally:
        sys.path.pop(0)
    p = segwit_compiler.SEGWIT_PROFILES[OPT_PROFILE]
    return dict(h=p['h'], n=p['P'], mu=p['mu'], lengths=list(p['Ds']), pins=sum(1 for x in p['spec'] if x == ('tag',)))


def optimized(cov, o):
    h, n, mu, c, e = o['h'], o['n'], o['mu'], o['pins'], OPT_MILLIBITS
    lo, hi = f'{(e + 1) // 1000}.{(e + 1) % 1000:03d}', f'{e // 1000}.{e % 1000:03d}'
    return f"""/-
GENERATED by `lean/check_params.py --write` from `vendor/pqsb-optimization/segwit/segwit_compiler.py`
(profile `{OPT_PROFILE}`). Do not edit.

The optimized SegWit lock of orenyomtov/pqsb-optimization changes the script: one shared `CHECKMULTISIG`,
{c} pins checked after the lookups, {n} commitments. **No theorem here is about that script.** Two statements are
true of its numerals, and this file proves only these:

* `opt_segwit_formula`: the paper's formula `A ∏ p_i + ∑_l (h)_l (∏_(j<l) p_j) Δ_l` (`PQSB.arrNum`), at the profile's
  lengths in the order the profile lists them and with `A = {mu}`, lies between `2^(-{lo})` and `2^(-{hi})`.
  The profile is described as 80.00 bits. The first term alone is under `2^(-79.999)` (`opt_segwit_main`); the
  second, the exceptional term, is about `2^(-87.1)` here, because a 58-byte position comes first, where that term
  weighs most. With the shortest position first, as in upstream's levels, the same lengths give `2^(-80.000)` to
  `2^(-79.999)` (`opt_segwit_sorted`).
* `opt_segwit_model_bound`: in the paper's model (each position checks the relaxed predicate on two neighbouring
  digests of one chain, the digests uniform), for {n} commitments, {h} positions, {c} pins and these lengths, a
  disclosure that leaves at most {mu} arrangement(s) under a check `acc` gives a forger a chance under
  `2^(-{hi})` a try. `acc` is any check at all: the pins of the optimized script are not modelled.

Not proved, and needed before either says anything about the optimized lock: that its script, with the shared
`CHECKMULTISIG`, checks what the paper's model checks (the same predicate on the same chain of digests, the positions
in this order), and that a spend it accepts leaves at most {mu} arrangement(s).

vendor/pqsb-optimization at {cov['optimized']['commit']}
-/
import PQSB
import PQSBDesktop.Tagged

set_option exponentiation.threshold 600
set_option linter.concreteInstances false

namespace PQSBDesktop

open PQSB Finset

/-- The lengths of `T` at the {h} positions of profile `{OPT_PROFILE}`, in the profile's order. -/
def optSegwitD : Fin {h} → ℕ := {vec(o['lengths'])}

/-- The same lengths, shortest first. -/
def optSegwitDSorted : Fin {h} → ℕ := {vec(sorted(o['lengths']))}

set_option maxRecDepth 100000 in
/-- **The paper's formula at the optimized profile's lengths**, `A = {mu}`: in `(2^(-{lo}), 2^(-{hi}))`. -/
theorem opt_segwit_formula :
    arrNum {mu} optSegwitD ^ 1000 * 2 ^ {e} < (secpQ ^ {h + 1}) ^ 1000
    ∧ (secpQ ^ {h + 1}) ^ 1000 < arrNum {mu} optSegwitD ^ 1000 * 2 ^ {e + 1} := by decide +kernel

set_option maxRecDepth 100000 in
/-- The first term alone, `A ∏ p_i`: under `2^(-79.999)`. -/
theorem opt_segwit_main :
    arrMain {mu} optSegwitD ^ 1000 * 2 ^ 79999 < (secpQ ^ {h + 1}) ^ 1000 := by decide +kernel

set_option maxRecDepth 100000 in
/-- The same lengths with the shortest position first: in `(2^(-80.000), 2^(-79.999))`. -/
theorem opt_segwit_sorted :
    arrNum {mu} optSegwitDSorted ^ 1000 * 2 ^ 79999 < (secpQ ^ {h + 1}) ^ 1000
    ∧ (secpQ ^ {h + 1}) ^ 1000 < arrNum {mu} optSegwitDSorted ^ 1000 * 2 ^ 80000 := by decide +kernel

section Model

variable [Fact secpQ.Prime] {{E : Type*}} [AddCommGroup E] [Module (ZMod secpQ) E]

open scoped Classical in
/-- **The paper's model at the optimized profile's numerals**, for any check `acc` of orders and aims. See the
head of this file for what this does not say. -/
theorem opt_segwit_model_bound (C : CurveData secpQ E) (hr : C.r.val = secpR)
    (hc : C.c = secpP - secpQ) (acc : (Fin {h} → Fin {n}) → (Fin {c} → Fin {n}) → Prop)
    (s : Fin {n} → ZMod secpQ) (y0 y1 : Fin {h} → Fin 256 → ZMod secpQ) (G Tg : Finset (Fin {n}))
    (hA : arrCount acc G Tg ≤ {mu}) :
    (((univ.filter fun z : Fin ({h} + 1) → ZMod secpQ =>
        ∃ f : Fin {h} → Fin {n}, ∃ g : Fin {c} → Fin {n}, IsArr acc G Tg f g ∧
          ∀ i, RelaxedAccepts C (optSegwitD i) (s (f i)) (y0 i) (y1 i)
            (z i.succ) (z i.castSucc)).card : ℚ)
        / (secpQ : ℚ) ^ {h + 1}) ^ 1000 * 2 ^ {e} < 1 :=
  layout_forgery_lt C hr hc acc optSegwitD (by decide) s y0 y1 G Tg {mu} hA {h + 1} rfl 1000 {e}
    opt_segwit_formula.1

end Model

end PQSBDesktop
"""


def bindings(cov, code):
    """The text of Bindings.lean for the levels coverage.json marks "lean"."""
    blocks, ours, theirs = [], [], []
    local = [t for e in cov['levels'] if e['status'] == 'lean-local' for t in e['theorems']]
    for e in cov['levels']:
        if e['status'] != 'lean': continue
        lock, level = e['lock'], e['level']
        p = code[lock, level]
        if lock == 'segwit':
            blocks.append(segwit_block(level, p, SEGWIT_THEOREM[level]))
            ours.append(f'PQSBDesktop.segwit_level_{level}')
        else:
            theorem, part, product = LEGACY_THEOREM[level]
            blocks.append(legacy_block(level, p, theorem, part, product))
            ours.append(f'PQSBDesktop.legacy_level_{level}')
        for t in e['theorems']:
            if t not in theirs: theirs.append(t)
    head = f'''/-
GENERATED by `lean/check_params.py --write` from upstream's code (`qsb2/p2wsh_tags.py`,
`qsb2/legacy_four.py`) and `lean/coverage.json`. Do not edit: `check_params.py` fails if this file is
not what it generates.

Each statement below carries the numerals of a parameter set the app offers and is proved by the
theorem of `pqsb-lean` that `coverage.json` names for it. If the code's numerals stop being the ones
that theorem is about, this file no longer compiles.

vendor/PQSB at {cov['pqsb_commit']}
-/
import PQSB
import PQSBDesktop.Audit
import PQSBDesktop.Layouts
import PQSBDesktop.Optimized

set_option linter.concreteInstances false

namespace PQSBDesktop

open PQSB Finset

section Model

variable [Fact secpQ.Prime] {{E : Type*}} [AddCommGroup E] [Module (ZMod secpQ) E]

'''
    seg = [b for b in blocks if b.startswith('/-- SegWit')]
    leg = [b for b in blocks if b.startswith('/-- Legacy')]
    tail = f'''
/-- The general bound the legacy targets are the exponent of (Section 6.2.2): present, with this type. -/
example := @{LEGACY_GENERAL}

end PQSBDesktop

/-! ### Axioms

Every binding, and every theorem of `pqsb-lean` that `coverage.json` names, depends on at most
`propext`, `Classical.choice` and `Quot.sound`. -/

#assert_std_axioms
  {(chr(10) + '  ').join(ours)}

#assert_std_axioms
  {(chr(10) + '  ').join(theirs)}
''' + (f'''
/-! The levels proved in this repository (`Layouts.lean`), the general bound they rest on, and upstream's lemma under
it. -/

#assert_std_axioms
  PQSBDesktop.layout_forgery_lt
  PQSB.relaxed_alpha_assign
  {(chr(10) + '  ').join(local)}
''' if local else '') + f'''
/-! The arithmetic of the optimized SegWit profile (`Optimized.lean`). Not a statement about its script. -/

#assert_std_axioms
  {(chr(10) + '  ').join(OPT_THEOREMS)}
'''
    return head + '\n'.join(seg) + '\nend Model\n\n' + '\n'.join(leg) + tail


def problems(cov, code):
    bad = []
    listed = {(e['lock'], e['level']): e for e in cov['levels']}
    if len(listed) != len(cov['levels']): bad.append('coverage.json lists a level twice')
    for key in sorted(set(code) - set(listed)): bad.append(f'{key[0]} {key[1]}: in the code, not in coverage.json')
    for key in sorted(set(listed) - set(code)): bad.append(f'{key[0]} {key[1]}: in coverage.json, not in the code')
    for key, e in sorted(listed.items()):
        if key not in code: continue
        lock, level = key
        p, name = code[key], f'{lock} {level}'
        if e['status'] not in ('lean', 'lean-local', 'none'): bad.append(f'{name}: status {e["status"]!r}'); continue
        if e['status'] == 'lean-local':
            if lock != 'segwit': bad.append(f'{name}: "lean-local" is for SegWit layouts only'); continue
            if all(p[k] == v for k, v in TAG113.items()) and level in SEGWIT_THEOREM:
                bad.append(f'{name}: upstream proves this level ({SEGWIT_THEOREM[level]}): mark it "lean"')
            if e['theorems'] != [local_theorem(level)]: bad.append(f'{name}: theorems {e["theorems"]}, expected {[local_theorem(level)]}')
            note = (f'N={p["commitments"]}, h={p["positions"]}, cap {p["cap"]}, lengths {run_lengths(p["lengths"])}, '
                    f'schedule {p["schedule"]} {p["joins"]}')
            if not e['note'].startswith(note): bad.append(f'{name}: the note must start with {note!r} (the code\'s numerals)')
            continue
        if e['status'] == 'none':
            if e['theorems']: bad.append(f'{name}: not covered, yet it names theorems')
            if lock == 'segwit' and level in SEGWIT_THEOREM and all(p[k] == v for k, v in TAG113.items()):
                bad.append(f'{name}: has the layout of {SEGWIT_THEOREM[level]} but is marked "none"')
            continue
        if lock == 'segwit':
            for k, v in TAG113.items():
                if p[k] != v: bad.append(f'{name}: marked "lean", but its {k} is {p[k]!r}; the theorems are about {v!r}')
            if level not in SEGWIT_THEOREM: bad.append(f'{name}: marked "lean", but no theorem is known for it'); continue
            want = [SEGWIT_THEOREM[level]]
            note = f'N={p["commitments"]}, h={p["positions"]}, cap {p["cap"]}, lengths {run_lengths(p["lengths"])}'
        else:
            if level not in LEGACY_THEOREM: bad.append(f'{name}: marked "lean", but no theorem is known for it'); continue
            want = [LEGACY_THEOREM[level][0], LEGACY_GENERAL]
            note = 'D=' + ','.join(str(x) for x in p['lengths'])
        if sorted(e['theorems']) != sorted(want): bad.append(f'{name}: theorems {e["theorems"]}, expected {want}')
        if not e['note'].startswith(note): bad.append(f'{name}: the note must start with {note!r} (the code\'s numerals)')
    return bad


def main():
    with open(COVERAGE) as f: cov = json.load(f)
    code = code_levels()
    bad = problems(cov, code)
    try:
        head = subprocess.run(['git', '-C', os.path.join(ROOT, 'vendor', 'PQSB'), 'rev-parse', 'HEAD'],
                              capture_output=True, text=True).stdout.strip()
    except OSError:
        head = ''
    if head and head != cov.get('pqsb_commit'):
        bad.append(f'coverage.json is for vendor/PQSB at {cov.get("pqsb_commit")}, the checkout is at {head}')
    if bad:
        for b in bad: print('DRIFT ' + b)
        return 1
    seen = []
    for e in cov['levels']:
        if e['status'] == 'lean-local' and layout_of(code['segwit', e['level']]) not in seen:
            seen.append(layout_of(code['segwit', e['level']]))
    # the generator itself, on the layout upstream wrote by hand: MultiPins113.lean's u, joins and order
    if rule(TAG113['schedule'], TAG113['joins']) != (
            [('T', 0), ('E', 0, 2), ('E', 1, 1), ('T', 1), ('E', 2, 2), ('T', 2), ('E', 3, 3), ('E', 4, 2), ('E', 5, 1),
             ('E', 6, 0), ('E', 7, 0)],
            [(0, '4', [6, 1, 0], 3), (1, '2', [5, 2], 3), (2, '2', [4, 3], 4)], 8,
            {0: 2, 1: 1, 2: 2, 3: 3, 4: 2, 5: 1, 6: 0, 7: 0}):
        print('DRIFT the pool rule read from p2wsh_tags.events for AllBlCllllf 422 is not the one of MultiPins113.lean')
        return 1
    for layout in seen + [(TAG113['schedule'], TAG113['joins'], TAG113['commitments'], TAG113['positions'])]:
        if not model_agrees(layout):
            print(f'DRIFT the pool rule generated for {layout} does not give what p2wsh_tags.run gives')
            return 1
    o, oc = opt_profile(), cov['optimized']
    if oc.get('status') != 'none': print('DRIFT the optimized locks have no theorem about their scripts: status "none"'); return 1
    if oc.get('formula', {}).get('theorems') != OPT_THEOREMS: print(f'DRIFT optimized.formula.theorems must be {OPT_THEOREMS}'); return 1
    want = f'profile {OPT_PROFILE}: {o["n"]} commitments, {o["h"]} positions, {o["pins"]} pins, {o["mu"]} arrangement, lengths {",".join(str(x) for x in o["lengths"])}'
    if not oc['formula'].get('note', '').startswith(want): print(f'DRIFT optimized.formula.note must start with {want!r}'); return 1
    try:
        ohead = subprocess.run(['git', '-C', OPT, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    except OSError:
        ohead = ''
    if ohead and ohead != oc.get('commit'):
        print(f'DRIFT coverage.json is for vendor/pqsb-optimization at {oc.get("commit")}, the checkout is at {ohead}'); return 1
    for path, text in ((BINDINGS, bindings(cov, code)), (LAYOUTS, layouts(cov, code)), (OPTIMIZED, optimized(cov, o))):
        if '--write' in sys.argv[1:]:
            with open(path, 'w') as f: f.write(text)
            print(f'wrote {os.path.relpath(path, ROOT)}')
            continue
        try:
            with open(path) as f: have = f.read()
        except OSError:
            have = None
        if have != text:
            print(f'DRIFT {os.path.relpath(path, ROOT)} is not what the code and coverage.json generate: '
                  'run lean/check_params.py --write, then lake build in lean/')
            return 1
    n = sum(e['status'] == 'lean' for e in cov['levels'])
    m = sum(e['status'] == 'lean-local' for e in cov['levels'])
    print(f'ok: {len(code)} levels in the code and in coverage.json, {n} bound to upstream\'s Lean theorems, '
          f'{m} proved in this repository, {len(code) - n - m} marked not covered')
    for e in cov['levels']:
        print(f'  {e["lock"]:6} {e["level"]:3}  {e["status"]:10}  {", ".join(e["theorems"])}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
