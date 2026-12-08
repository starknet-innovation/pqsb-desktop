#!/usr/bin/env python3
"""selfcheck.py: the regtest round trip that lets a (lock, backend) pair into pqsb_opt.py's WALLET table.

    python3 selfcheck.py [--kind legacy|segwit] [--backend cpu|gpu|coop] [--profile P ...] [--threads N]

For each profile it runs pqsb_opt.py as the app does, in a throwaway folder, on regtest, with made-up coins:

    new      a vault from OS randomness; the file is mode 600 and is not written over
    fundtx   (Legacy) the unsigned funding transaction; its output is the vault's bare script
    spend    searches a spend of that output; pqsb_opt.py itself checks it (upstream's verifier, the consensus library,
             tampered copies)
    then, independently of pqsb_opt.py's own verdict, gives the recorded transaction to Bitcoin Core's consensus library
    (qsb_verify) again from here, with a tampered copy that must fail
    spend    a second time: must refuse (exit 4), and the vault file must be unchanged
    a damaged copy of the vault must be refused; mainnet must be refused

Exit 0 only if every step passed. This checks script validity under consensus rules. It does not give anything to a
Bitcoin node: relay, mempool and block acceptance are not covered.

A pair that is not in WALLET runs with --unverified-wallet-test; passing here is what allows adding it.
"""
import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pqsb_opt as O  # noqa: E402

TO = O.segwit_address('bcrt', 0, hashlib.sha256(b'pqsb-opt selfcheck: a made-up receiver').digest()[:20])
CHANGE = O.segwit_address('bcrt', 0, hashlib.sha256(b'pqsb-opt selfcheck: made-up change').digest()[:20])


def run(*args, ok=(0,)):
    r = subprocess.run([sys.executable, '-B', os.path.join(HERE, 'pqsb_opt.py'), *map(str, args)], capture_output=True, text=True)
    if r.returncode not in ok:
        raise SystemExit(f'FAIL: pqsb_opt.py {" ".join(map(str, args))[:200]}\n  exit {r.returncode}, wanted {ok}\n  {r.stdout[-600:]}\n  {r.stderr[-600:]}')
    return r


def verdict(spk, sats, tx_hex):
    out = subprocess.run([O.verifier()], input=f'{spk.hex()} {sats} {tx_hex} 0\n', capture_output=True, text=True, check=True).stdout.strip()
    assert out in ('0', '1'), out
    return out == '1'


def round_trip(kind, backend, profile, threads, td):
    extra = [] if backend in O.WALLET[kind]['backends'] else ['--unverified-wallet-test']
    name = f'{kind}-{profile or "default"}-{backend}'
    v = os.path.join(td, name + '.json')
    run('new', '--kind', kind, '--network', 'main', '--out', v, *(['--profile', profile] if profile else []), ok=(3,))
    assert not os.path.exists(v), 'a refused `new` wrote a file'
    run('new', '--kind', kind, '--network', 'regtest', '--out', v, *(['--profile', profile] if profile else []), *extra)
    assert stat.S_IMODE(os.stat(v).st_mode) == 0o600, 'the vault file is not mode 600'
    run('new', '--kind', kind, '--network', 'regtest', '--out', v, *extra, ok=(1,))        # never written over
    doc, vault = O.read_vault(v)
    before = open(v, 'rb').read()

    coin = hashlib.sha256(f'pqsb-opt selfcheck coin {name}'.encode()).hexdigest()         # made up: there is no such coin
    if kind == 'legacy':
        spk, value = vault.script, 2_000_000
        fund = run('fundtx', v, '--input', coin + ':1', '--input-sats', 2_100_000, '--value', value, '--change', CHANGE,
                   '--fee', 20_000, *extra).stdout.split()[0]
        ft = O.parse_tx(bytes.fromhex(fund))
        assert ft['outputs'][0] == (value, spk) and ft['outputs'][1][0] == 80_000, 'fundtx does not pay the script'
        # The funding is "signed" as it is: with a SegWit input its txid does not change when the wallet signs it.
        f = os.path.join(td, name + '.fund.hex')
        open(f, 'w').write(fund + '\n')
        outpoint = f'{ft["txid"]}:0'
        spend_args = ['spend', v, '--funding', f, '--allow-unsigned-funding', '--to', TO, '--fee', 20_000, '--backend', backend, '--threads', threads, *extra]
    else:
        spk, value = O.p2wsh_script(vault['script']), 2_000_000
        outpoint = coin + ':0'
        spend_args = ['spend', v, '--outpoint', outpoint, '--amount', value, '--to', TO, '--fee', 20_000, '--backend', backend,
                      '--threads', threads, *extra]

    r = run(*spend_args)
    assert 'consensus library: accepted' in r.stdout, r.stdout
    doc2, _ = O.read_vault(v)
    tx_hex = doc2['spend_hex']
    assert r.stdout.strip().splitlines()[-1] == tx_hex and open(v[:-5] + '.spend.hex').read().strip() == tx_hex
    t = O.parse_tx(bytes.fromhex(tx_hex))
    assert t['txid'] == doc2['spent_by'] and f'{t["inputs"][0][0]}:{t["inputs"][0][1]}' == outpoint and len(t['inputs']) == 1
    assert t['outputs'][0] == (value - 20_000, O.script_of_address(TO, 'regtest'))
    assert 500_000_000 <= t['locktime'] < O.FINAL_BEFORE and t['inputs'][0][3] != 0xFFFFFFFF
    # Independently of pqsb_opt.py's verdict: the consensus library, asked from here.
    assert verdict(spk, value, tx_hex), 'the consensus library refuses the recorded spend'
    raw = bytearray(bytes.fromhex(tx_hex))
    raw[45] ^= 1 if kind == 'legacy' else 0                                # Legacy: a byte inside the scriptSig
    if kind == 'segwit': raw[len(raw) - 5 - len(vault['script']) - 40] ^= 1
    assert not verdict(spk, value, bytes(raw).hex()), 'the consensus library accepts a tampered spend'
    assert not verdict(hashlib.sha256(spk).digest(), value, tx_hex), 'the consensus library accepts the spend for another script'

    spent = open(v, 'rb').read()
    assert spent != before
    run(*spend_args, ok=(4,))                                              # one spend per vault
    if kind == 'legacy': run('fundtx', v, '--input', coin + ':1', '--input-sats', 2_100_000, '--value', value, '--change', CHANGE, '--fee', 20_000, *extra, ok=(4,))
    assert open(v, 'rb').read() == spent, 'a refused second spend changed the vault'
    shown = json.loads(run('show', v).stdout)
    assert shown['spent_by'] == doc2['spent_by'] and shown['spend_hex'] == tx_hex

    # A damaged vault is refused: one secret of the unspent file changed.
    d = json.loads(before)
    if kind == 'legacy': d['secrets']['x'][3] = d['secrets']['x'][3][:-1] + ('0' if d['secrets']['x'][3][-1] != '0' else '1')
    else: d['address'] = d['address'][:-1] + ('q' if d['address'][-1] != 'q' else 'p')
    bad = os.path.join(td, name + '.damaged.json')
    json.dump(d, open(bad, 'w'))
    run('show', bad, ok=(1,))
    b = len(bytes.fromhex(tx_hex))
    print(f'PASS {kind} {profile or O.PROFILE} {backend}: spend {doc2["spent_by"]}, {b:,} bytes; consensus library accepted it '
          f'and refused 2 tampered copies; second spend refused; damaged vault refused', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--kind', choices=['legacy', 'segwit'], default='legacy')
    ap.add_argument('--backend', choices=['cpu', 'gpu', 'coop'], default='cpu')
    ap.add_argument('--profile', action='append')
    ap.add_argument('--threads', type=int, default=8)
    a = ap.parse_args()
    if not O.verifier(): raise SystemExit('FAIL: qsb_verify is not built (or set PQSB_VERIFIER)')
    if a.backend not in O.backends(a.kind): raise SystemExit(f'FAIL: the {a.kind} {a.backend} solver is not built here')
    profiles = a.profile or (list(O.LEGACY_LEVEL) if a.kind == 'legacy' else [None])
    with tempfile.TemporaryDirectory(prefix='pqsb_opt_check_') as td:
        for p in profiles: round_trip(a.kind, a.backend, p, a.threads, td)
    listed = a.backend in O.WALLET[a.kind]['backends']
    print(f'selfcheck: all passed ({a.kind}, {a.backend}; {"enabled in WALLET" if listed else "NOT in WALLET: this run is what allows adding it"})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
