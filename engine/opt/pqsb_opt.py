#!/usr/bin/env python3
"""pqsb_opt.py: the "fast, unproven" PQSB locks of orenyomtov/pqsb-optimization, for the desktop app.

FAST, UNPROVEN: these scripts differ from the paper's; no Lean proof covers them; nothing here is audited.

    pqsb_opt.py info                                    one JSON line: what this build can do
    pqsb_opt.py demo --kind segwit|legacy --backend cpu|gpu|coop [--threads N]
                                                        upstream's own compile + solve + verify demo; no coins

NOT ENABLED (WALLET_VERIFIED below): a wallet flow for the SegWit lock. Its code is here, but no spend it made has yet
passed Bitcoin Core's consensus library on a build machine, so `info` does not offer it and it runs only on regtest
with --unverified-wallet-test, for whoever does that check:

    pqsb_opt.py new --out VAULT.json --network regtest|main [--i-understand-unproven]
                                                        a SegWit vault: its secrets (mode 600) and its P2WSH address
    pqsb_opt.py spend VAULT.json --outpoint TXID:N --amount SATS --to ADDR --fee SATS
                     [--backend cpu|gpu|coop] [--threads N] [--low-fee] [--i-understand-unproven]
                                                        searches, checks, records the spend in the vault, prints its hex
    pqsb_opt.py show VAULT.json                         one JSON line: address, network, and the spend if there is one

A vault is spent ONCE. `spend` refuses a vault that has its spend; `show` gives that spend again. To raise a fee, spend
the output of the spend with a child transaction: never sign a vault twice.

`spend` writes nothing unless upstream's verifier (signatures, arrangement count, script, relay limits) and Bitcoin
Core's consensus library (qsb_verify) both accept the transaction, and the consensus library refuses a tampered copy.

Standard library only. The solvers and upstream's compilers are in segwit/ and bare_legacy/ beside this file.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SEGWIT, LEGACY = os.path.join(HERE, 'segwit'), os.path.join(HERE, 'bare_legacy')
LABEL = 'FAST, UNPROVEN: scripts differ from the paper; no Lean proof; unaudited.'
# Set to True only once `new` + `spend` on regtest has passed qsb_verify, refused a tampered copy and refused a second
# spend, on a machine that can run segwit_cpu_solver or segwit_solver. See README.md, "The wallet flow".
WALLET_VERIFIED = False
FORMAT = 'pqsb-opt-segwit-1'
PROFILE = 'cs-flat120-h8'
HRP = {'main': 'bc', 'regtest': 'bcrt'}
SPEND_VBYTES = 1300                     # a little over upstream's 1,272 vB: for the fee floor asked before the search
LOCKTIME_START, SEQUENCE_START = 0x20000000, 0xFFFF0000      # as upstream's demo starts its search
START_B0 = {'coop': 37, 'gpu': 73, 'cpu': 113}               # as upstream's demo
FINAL_BEFORE = 1_600_000_000            # a time-based locktime under this is long past: the spend is final


def die(msg, code=1):
    print(f'error: {msg}', file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------- what is built
def build_info():
    try:
        with open(os.path.join(HERE, 'build.json')) as f: return json.load(f)
    except (OSError, ValueError):
        return {}


def have(d, *names):
    return all(os.path.isfile(os.path.join(d, n)) for n in names)


def backends(kind):
    d = SEGWIT if kind == 'segwit' else LEGACY
    cpu = 'segwit_cpu_solver' if kind == 'segwit' else 'legacy_cpu_solver'
    gpu = ('segwit_solver', 'segwit_rocket.metallib') if kind == 'segwit' else ('legacy_solver', 'legacy_hyper.metallib')
    got = ['cpu'] if have(d, cpu) else []
    if have(d, *gpu): got += ['gpu'] + (['coop'] if kind == 'segwit' else [])
    return got


def info():
    note = os.path.join(HERE, 'UNAVAILABLE')
    b = {k: backends(k) for k in ('segwit', 'legacy')}
    kinds = [k for k in ('segwit', 'legacy') if b[k]]
    if os.path.exists(note):
        with open(note) as f: reason = f.read().strip()
    elif not kinds:
        reason = 'the solvers are not built: run engine/opt/build-opt.sh on an Apple silicon Mac'
    elif not b['segwit'] and os.path.isdir(SEGWIT):
        reason = ('segwit_cpu_solver is missing though it was built: endpoint protection may have removed it '
                  '(seen with CrowdStrike Falcon). Legacy demo only')
    else:
        reason = 'CPU solvers only: the GPU solvers need Xcode with its Metal Toolchain at build time' \
            if 'gpu' not in b['segwit'] else 'ok'
    return dict(available=bool(kinds), backends=sorted(set(b['segwit']) | set(b['legacy']), key='cpu gpu coop'.split().index),
                kinds=kinds, reason=reason, commit=build_info().get('commit', ''), backends_by_kind=b,
                wallet=['segwit'] if b['segwit'] and WALLET_VERIFIED else [], verifier=bool(verifier()), label=LABEL)


# ---------------------------------------------------------------- demo: upstream's own scripts, unchanged
def demo(a):
    if a.backend not in backends(a.kind):
        die(f'{a.kind}: the {a.backend} backend is not built here (built: {", ".join(backends(a.kind)) or "none"})', 2)
    print(LABEL, flush=True)
    d, script = (SEGWIT, 'demo_segwit.py') if a.kind == 'segwit' else (LEGACY, 'demo_legacy.py')
    cmd = [sys.executable, '-u', '-B', script, '--backend', a.backend, '--threads', str(a.threads)]
    code = subprocess.call(cmd, cwd=d, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    print('demo: upstream verification passed' if code == 0 else f'demo: FAILED (exit {code})', flush=True)
    return code


# ---------------------------------------------------------------- bech32 (BIP 173, BIP 350)
CHARSET = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'
BECH32, BECH32M = 1, 0x2bc830a3


def _polymod(values):
    gen = (0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3)
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 0x1ffffff) << 5 ^ v
        for i in range(5): chk ^= gen[i] if (b >> i) & 1 else 0
    return chk


def _expand(hrp):
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _bits(data, frm, to, pad):
    acc = bits = 0; out = []
    for v in data:
        if v < 0 or v >> frm: return None
        acc = (acc << frm) | v; bits += frm
        while bits >= to:
            bits -= to; out.append((acc >> bits) & ((1 << to) - 1))
    if pad:
        if bits: out.append((acc << (to - bits)) & ((1 << to) - 1))
    elif bits >= frm or (acc << (to - bits)) & ((1 << to) - 1):
        return None
    return out


def segwit_address(hrp, version, program):
    data = [version] + _bits(program, 8, 5, True)
    const = BECH32 if version == 0 else BECH32M
    pm = _polymod(_expand(hrp) + data + [0] * 6) ^ const
    return hrp + '1' + ''.join(CHARSET[d] for d in data + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def script_of_address(addr, network):
    """The scriptPubKey of a SegWit address (P2WPKH, P2WSH, P2TR) of this network; ValueError says what is wrong."""
    hrp = HRP[network]
    if addr != addr.lower() and addr != addr.upper(): raise ValueError('the address mixes upper and lower case')
    addr = addr.lower()
    pos = addr.rfind('1')
    if pos < 1 or len(addr) > 90 or len(addr) - pos < 8: raise ValueError('not a SegWit (bech32) address')
    if addr[:pos] != hrp:
        raise ValueError(f'the address is not of this vault\'s network ({network}: it must start with {hrp}1)')
    if any(c not in CHARSET for c in addr[pos + 1:]): raise ValueError('the address has a character bech32 does not use')
    data = [CHARSET.index(c) for c in addr[pos + 1:]]
    const = _polymod(_expand(hrp) + data)
    if const not in (BECH32, BECH32M): raise ValueError('the address\'s checksum is wrong: check every character')
    version, prog = data[0], _bits(data[1:-6], 5, 8, False)
    if prog is None or version > 16 or not 2 <= len(prog) <= 40: raise ValueError('not a valid SegWit address')
    if (version == 0) != (const == BECH32): raise ValueError('the address\'s checksum is of the wrong kind for its version')
    if version == 0 and len(prog) not in (20, 32): raise ValueError('not a valid SegWit v0 address')
    if version > 1 or (version == 1 and len(prog) != 32):
        raise ValueError('only P2WPKH, P2WSH and Taproot addresses are paid here')
    return bytes([0x50 + version if version else 0, len(prog)]) + bytes(prog)


def p2wsh_script(script):
    return b'\x00\x20' + hashlib.sha256(script).digest()


# ---------------------------------------------------------------- the vault file
def pack(v):
    """Upstream's vault dict as JSON, losing nothing: bytes, tuples and ints as they are."""
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)): return v
    if isinstance(v, (bytes, bytearray)): return {'__b': bytes(v).hex()}
    if isinstance(v, tuple): return {'__t': [pack(x) for x in v]}
    if isinstance(v, list): return [pack(x) for x in v]
    if isinstance(v, dict): return {'__d': [[pack(k), pack(x)] for k, x in v.items()]}
    raise TypeError(f'a vault value of type {type(v).__name__} cannot be stored')


def unpack(v):
    if isinstance(v, list): return [unpack(x) for x in v]
    if isinstance(v, dict):
        if set(v) == {'__b'}: return bytes.fromhex(v['__b'])
        if set(v) == {'__t'}: return tuple(unpack(x) for x in v['__t'])
        if set(v) == {'__d'}: return {unpack(k): unpack(x) for k, x in v['__d']}
        raise ValueError('not a vault of this tool')
    return v


def write_private(path, doc, new=False):
    """The vault file, mode 600, written whole and synced before it takes the name: never half a vault."""
    d = os.path.dirname(os.path.abspath(path))
    if new and os.path.exists(path): raise FileExistsError(path)
    fd, tmp = tempfile.mkstemp(prefix='.vault-', dir=d)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(doc, f); f.write('\n'); f.flush(); os.fsync(f.fileno())
        if new: os.link(tmp, path); os.unlink(tmp)          # fails if the name was taken meanwhile
        else: os.replace(tmp, path)
        dfd = os.open(d, os.O_RDONLY)
        try: os.fsync(dfd)
        finally: os.close(dfd)
    except BaseException:
        if os.path.exists(tmp): os.unlink(tmp)
        raise


def load(path):
    try:
        with open(path) as f: doc = json.load(f)
    except OSError as e: die(f'{path}: {e.strerror}')
    except ValueError: die(f'{path}: not a vault file')
    if not isinstance(doc, dict) or doc.get('format') != FORMAT or doc.get('network') not in HRP:
        die(f'{path}: not a fast SegWit vault of this tool ({FORMAT})')
    vault = unpack(doc['vault'])
    addr = segwit_address(HRP[doc['network']], 0, hashlib.sha256(vault['script']).digest())
    if addr != doc.get('address'): die(f'{path}: its address is not its script\'s: the file is damaged, do not pay it')
    return doc, vault


def compiler():
    if not os.path.isfile(os.path.join(SEGWIT, 'segwit_compiler.py')):
        die('the fast locks are not built here: run engine/opt/build-opt.sh', 2)
    sys.path.insert(0, SEGWIT)
    import segwit_compiler
    return segwit_compiler


def unproven(a, network):
    if not WALLET_VERIFIED:
        if not getattr(a, 'unverified_wallet_test', False):
            die('the wallet flow of the fast locks is not enabled: no spend it made has yet passed Bitcoin Core\'s '
                'consensus library on a build machine. Use `demo`, or the Lean-checked locks of the main wallet.', 7)
        if network != 'regtest': die('--unverified-wallet-test is for regtest only', 7)
    if network == 'main' and not a.i_understand_unproven:
        die('mainnet with a fast lock: ' + LABEL + ' Coins sent to it can be lost for good. '
            'Add --i-understand-unproven to go on, or use --network regtest.', 3)


# ---------------------------------------------------------------- Bitcoin Core's consensus library
def verifier():
    name = 'qsb_verify' + ('.exe' if os.name == 'nt' else '')
    for p in (os.environ.get('PQSB_VERIFIER'),
              os.path.join(HERE, '..', 'app', 'verifier', 'target', 'release', name),
              os.path.join(HERE, '..', '..', '..', 'vendor', 'PQSB', 'pqai-btc-everything', 'implementation-app',
                           'verifier', 'target', 'release', name),
              os.path.join(HERE, '..', '..', 'vendor', 'PQSB', 'pqai-btc-everything', 'implementation-app',
                           'verifier', 'target', 'release', name)):
        if p and os.path.isfile(p): return os.path.abspath(p)
    return None


def consensus(spk, sats, tx_hex):
    """Whether input 0 of the transaction passes Bitcoin Core's script verification with every consensus flag before
    Taproot (qsb_verify of EspressoSystems/PQSB). No relay rule: upstream's own VM checks those."""
    v = verifier()
    if not v: die('Bitcoin Core\'s consensus library (qsb_verify) is not built: nothing is signed without it', 2)
    out = subprocess.run([v], input=f'{spk.hex()} {sats} {tx_hex} 0\n', capture_output=True, text=True, check=True).stdout.strip()
    if out not in ('0', '1'): die('the consensus verifier gave no verdict')
    return out == '1'


# ---------------------------------------------------------------- new, show, spend
def new(a):
    unproven(a, a.network)
    c = compiler()
    if not backends('segwit'): die('no solver is built here: a vault made now could not be spent from this machine', 2)
    if not verifier(): die('Bitcoin Core\'s consensus library (qsb_verify) is not built: no vault is made without it', 2)
    if os.path.exists(a.out): die(f'{a.out} exists: a vault is never written over')
    vault = c.compile_segwit_vault(PROFILE)
    assert unpack(json.loads(json.dumps(pack(vault)))) == vault, 'the vault does not survive its file'
    address = segwit_address(HRP[a.network], 0, hashlib.sha256(vault['script']).digest())
    assert script_of_address(address, a.network) == p2wsh_script(vault['script'])
    doc = dict(format=FORMAT, label=LABEL, network=a.network, profile=PROFILE, level=80, address=address,
               upstream_commit=build_info().get('commit', ''), spent_by=None, spend_hex=None, spend=None, vault=pack(vault))
    try: write_private(a.out, doc, new=True)
    except FileExistsError: die(f'{a.out} exists: a vault is never written over')
    print(LABEL)
    print(f'{a.out}: {vault["P"]} commitments, {vault["h"]} positions, {vault["script_len"]:,} bytes, {vault["ops"]} operations, '
          f'profile {PROFILE} (80 bits by upstream\'s argument), {a.network}')
    print('Back up this file before you pay the address: without it the coins cannot be spent.')
    print(f'fund once: {address}')
    return 0


def show(a):
    doc, vault = load(a.file)
    print(json.dumps(dict(address=doc['address'], network=doc['network'], profile=doc['profile'], level=doc.get('level'),
                          spent_by=doc.get('spent_by'), spend_hex=doc.get('spend_hex'), spend=doc.get('spend'), label=LABEL)))
    return 0


def solve(c, vault, tx, sats, backend, threads):
    spec = c.pack_solve_spec(vault, tx, sats, coop_threads=threads if backend == 'coop' else 0, start_b0=START_B0[backend])
    with tempfile.TemporaryDirectory(prefix='pqsb_sw_') as td:           # mode 700: the job holds secrets
        sp, out = os.path.join(td, 'spend.spec'), os.path.join(td, 'spend.json')
        with open(sp, 'wb') as f: f.write(spec)
        if backend == 'cpu':
            cmd = [os.path.join(SEGWIT, 'segwit_cpu_solver'), 'solve', sp, out, str(threads)]
        else:
            cmd = [os.path.join(SEGWIT, 'segwit_solver'), 'solve', os.path.join(SEGWIT, 'segwit_rocket.metallib'), sp, out]
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0: die(f'the solver stopped (exit {r.returncode}): {r.stderr.strip()[-400:]}. Nothing was signed.')
        with open(out) as f: return json.load(f)


def spend(a):
    import fcntl
    doc, vault = load(a.file)
    network = doc['network']
    lock_fd = os.open(a.file + '.signing.lock', os.O_CREAT | os.O_RDWR, 0o600)
    try: fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: die('another signer holds this vault: wait for it. A vault is spent once.')
    doc, vault = load(a.file)                                            # again, now that the vault is ours
    if doc.get('spent_by') or doc.get('spend_hex') or vault.get('spent_by'):
        die(f'this vault has its spend, {doc.get("spent_by") or vault.get("spent_by")}: a vault is spent once. '
            f'`show` gives that transaction again. To raise its fee, spend its output with a child transaction.', 4)
    unproven(a, network)
    try:
        txid, n = a.outpoint.split(':'); n = int(n)
        if len(bytes.fromhex(txid)) != 32 or not 0 <= n < 1 << 32: raise ValueError
    except ValueError: die('--outpoint is TXID:N, the txid as 64 hex characters')
    try: to = script_of_address(a.to, network)
    except ValueError as e: die(f'--to: {e}')
    if a.fee < 0 or a.amount <= 0: die('--amount and --fee are in satoshi, and positive')
    if a.fee < SPEND_VBYTES and not a.low_fee:
        die(f'a fee of {a.fee:,} sats is under 1 sat/vB for a spend of about {SPEND_VBYTES - 28:,} vB: many nodes relay nothing '
            f'below that, and a vault is spent once. --low-fee signs it all the same.')
    pays = a.amount - a.fee
    if pays < 546: die(f'{a.amount:,} sats less a fee of {a.fee:,} leaves {pays:,}: too little to pay out')
    backend = a.backend or ('coop' if 'coop' in backends('segwit') else 'cpu')
    if backend not in backends('segwit'): die(f'the {backend} backend is not built here', 2)
    c = compiler()
    spk = p2wsh_script(vault['script'])

    print(LABEL, flush=True)
    tx = c.SegWitTx(version=2, locktime=LOCKTIME_START, txid_hex=txid.lower(), vout=n, sequence=SEQUENCE_START,
                    outputs=[(pays, to)])
    sol = solve(c, vault, tx, a.amount, backend, a.threads)
    if not sol.get('found'):
        die('the search ended without a spend. Nothing was signed or written: run it again.', 5)
    print(f'found by the {backend} solver in {sol.get("wall_s", 0):.2f} s', flush=True)
    try: ver = c.verify_solved_tx(tx, a.amount, vault, sol)             # sets the sequence, locktime and witness of tx
    except AssertionError as e: die(f'upstream\'s verifier refused the spend ({e}). Nothing was written.', 5)
    raw = tx.serialize()
    tx_hex = raw.hex()
    # What is written is what was asked for, read back from the transaction itself.
    assert tx.txid_hex == txid.lower() and tx.vout == n and len(tx.outputs) == 2
    assert tx.outputs[0] == (pays, to) and tx.outputs[1][0] == 0 and tx.outputs[1][1][:2] == b'\x6a\x20'
    assert tx.sequence & 0x80000000 and tx.sequence != 0xFFFFFFFF, 'the sequence must leave the locktime in force'
    if not 500_000_000 <= tx.locktime < FINAL_BEFORE: die(f'the locktime found, {tx.locktime}, is not long past: not written', 5)
    if ver['vsize'] > a.fee and not a.low_fee: die(f'the spend is {ver["vsize"]:,} vB: the fee is under 1 sat/vB. Not written.', 5)
    if not consensus(spk, a.amount, tx_hex):
        die('Bitcoin Core\'s consensus library REFUSED the spend. Nothing was written; the vault is not spent.', 6)
    bad = bytearray(raw); bad[len(raw) - 5 - len(vault['script']) - 40] ^= 1          # one bit of the witness
    if consensus(spk, a.amount, bytes(bad).hex()) or consensus(spk, a.amount + 1, tx_hex):
        die('the consensus library accepted a tampered spend: its verdict cannot be trusted. Nothing was written.', 6)

    vault['spent_by'] = ver['txid']
    doc.update(spent_by=ver['txid'], spend_hex=tx_hex, vault=pack(vault),
               spend=dict(outpoint=f'{txid.lower()}:{n}', amount=a.amount, to=a.to, fee=a.fee, vsize=ver['vsize']))
    write_private(a.file, doc)                                           # the vault knows its spend before anyone else does
    out = a.file[:-5] + '.spend.hex' if a.file.endswith('.json') else a.file + '.spend.hex'
    with open(out, 'w') as f: f.write(tx_hex + '\n')
    print(f'upstream verifier: accepted ({ver["ecdsa_verified"]} ECDSA, {ver["arr_val"]} arrangement(s), {ver["vm_ops"]} operations, '
          f'{ver["witness_items"]} witness items, relay limits hold); consensus library: accepted, and refused a tampered copy; '
          f'vsize {ver["vsize"]:,}, {a.fee / ver["vsize"]:.2f} sat/vB')
    print(f'{out}: spend {ver["txid"]}. Broadcast it from your own node. This vault is now spent: never sign it again.')
    print(tx_hex)
    return 0


def main():
    ap = argparse.ArgumentParser(description=LABEL)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('info')
    s = sub.add_parser('demo'); s.add_argument('--kind', choices=['segwit', 'legacy'], required=True)
    s.add_argument('--backend', choices=['cpu', 'gpu', 'coop'], default='cpu'); s.add_argument('--threads', type=int, default=8)
    s = sub.add_parser('new'); s.add_argument('--out', required=True); s.add_argument('--network', choices=sorted(HRP), required=True)
    s.add_argument('--i-understand-unproven', action='store_true'); s.add_argument('--unverified-wallet-test', action='store_true')
    s = sub.add_parser('show'); s.add_argument('file')
    s = sub.add_parser('spend'); s.add_argument('file'); s.add_argument('--outpoint', required=True)
    s.add_argument('--amount', type=int, required=True); s.add_argument('--to', required=True)
    s.add_argument('--fee', type=int, required=True); s.add_argument('--backend', choices=['cpu', 'gpu', 'coop'])
    s.add_argument('--threads', type=int, default=8); s.add_argument('--low-fee', action='store_true')
    s.add_argument('--i-understand-unproven', action='store_true'); s.add_argument('--unverified-wallet-test', action='store_true')
    a = ap.parse_args()
    if a.cmd == 'info': print(json.dumps(info())); return 0
    if getattr(a, 'threads', 1) < 1: die('--threads is at least 1')
    return dict(demo=demo, new=new, show=show, spend=spend)[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
