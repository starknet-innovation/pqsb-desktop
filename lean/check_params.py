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

The check: every level of the code is in coverage.json and the other way round; a level marked "lean"
has the layout the theorems are about; its note states the code's numerals; and Bindings.lean is exactly
what (1) and (2) generate. Standard library only.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, 'vendor', 'PQSB', 'pqai-btc-everything', 'implementation-app')
COVERAGE = os.path.join(HERE, 'coverage.json')
BINDINGS = os.path.join(HERE, 'PQSBDesktop', 'Bindings.lean')

sys.dont_write_bytecode = True
sys.path.insert(0, APP)
from qsb2 import legacy_four, p2wsh_tags  # noqa: E402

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


def bindings(cov, code):
    """The text of Bindings.lean for the levels coverage.json marks "lean"."""
    blocks, ours, theirs = [], [], []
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
        if e['status'] not in ('lean', 'none'): bad.append(f'{name}: status {e["status"]!r}'); continue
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
    text = bindings(cov, code)
    if '--write' in sys.argv[1:]:
        with open(BINDINGS, 'w') as f: f.write(text)
        print(f'wrote {os.path.relpath(BINDINGS, ROOT)}')
    else:
        try:
            with open(BINDINGS) as f: have = f.read()
        except OSError:
            have = None
        if have != text:
            print('DRIFT lean/PQSBDesktop/Bindings.lean is not what the code and coverage.json generate: '
                  'run lean/check_params.py --write, then lake build in lean/')
            return 1
    n = sum(e['status'] == 'lean' for e in cov['levels'])
    print(f'ok: {len(code)} levels in the code and in coverage.json, {n} bound to Lean theorems, {len(code) - n} marked not covered')
    for e in cov['levels']:
        print(f'  {e["lock"]:6} {e["level"]:3}  {e["status"]:4}  {", ".join(e["theorems"])}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
