#!/usr/bin/env python3
"""pqsb_opt.py: the "fast, unproven" PQSB locks of orenyomtov/pqsb-optimization, for the desktop app.

FAST, UNPROVEN: these scripts differ from the paper's; no Lean proof covers them; nothing here is audited.

    pqsb_opt.py info                                    one JSON line: what this build can do
    pqsb_opt.py demo --kind segwit|legacy --backend cpu|gpu|coop [--threads N]
                                                        upstream's own compile + solve + verify demo; no coins

The wallet flow (see WALLET below for what is enabled, and why the rest is not):

    pqsb_opt.py new --kind legacy|segwit --out VAULT.json --network regtest [--profile P]
                                                        a vault: its secrets (mode 600); for SegWit its P2WSH address
    pqsb_opt.py fundtx VAULT.json --input TXID:N --input-sats S --value V --change ADDR --fee F
                                                        Legacy: an unsigned transaction that pays the bare script
    pqsb_opt.py spend VAULT.json --to ADDR --fee SATS [--backend cpu|gpu|coop] [--threads N] [--low-fee]
                     Legacy:  --funding FUND.hex | --funding-hex HEX  [--output N]
                     SegWit:  --outpoint TXID:N --amount SATS
                                                        searches, checks, records the spend in the vault, prints its hex
    pqsb_opt.py show VAULT.json                         one JSON line: the vault, and its spend if there is one
    pqsb_opt.py list --dir DIR                          one JSON line: every vault file of DIR

A vault is spent ONCE. `spend` refuses a vault that has its spend; `show` gives that spend again. To raise a fee, spend
the output of the spend with a child transaction: never sign a vault twice.

`spend` writes nothing unless upstream's verifier (signatures, the script in upstream's Python interpreter, its negative
controls) and Bitcoin Core's consensus library (qsb_verify) both accept the transaction, and the consensus library
refuses tampered copies.

Standard library only. The solvers and upstream's compilers are in segwit/ and bare_legacy/ beside this file.
"""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SEGWIT, LEGACY = os.path.join(HERE, 'segwit'), os.path.join(HERE, 'bare_legacy')
LABEL = 'FAST, UNPROVEN: scripts differ from the paper; no Lean proof; unaudited.'
# What of the wallet flow is on. A (kind, backend) pair is listed only once `new` + `spend` with it has, on a build
# machine: passed Bitcoin Core's consensus library (qsb_verify), had tampered copies refused by it, and refused a second
# spend. engine/opt/selfcheck.py reruns exactly that. Everything else runs only on regtest with --unverified-wallet-test.
WALLET = {
    'legacy': dict(backends=['cpu'], reason='the GPU solver (legacy_solver) has not been built or run by this project'),
    'segwit': dict(backends=[], reason='no SegWit solver of the fast locks has run on a build machine (endpoint '
                                       'protection stops segwit_cpu_solver at launch; no Metal Toolchain for the GPU '
                                       'solver), so no spend of this flow has met the consensus library'),
}
# The networks the wallet flow signs for. Mainnet is off: no spend of these locks has been put to a Bitcoin node (mempool,
# block), only to the consensus library's script check.
NETWORKS = ['regtest']
MAINNET_OFF = ('mainnet is not enabled for the fast locks: their spends have passed the consensus library\'s script check '
               'but have never been given to a Bitcoin node, and no proof covers their scripts. Use the Lean-checked '
               'locks of the main wallet for coins.')
FORMAT = 'pqsb-opt-segwit-1'
FORMAT_LEGACY = 'pqsb-opt-legacy-1'
PROFILE = 'cs-flat120-h8'
LEGACY_LEVEL = {'k5-124b-cs': 124, 'k4-124b-cs': 124, 'k5-125b-cs': 125}       # bits, by upstream's own argument
LEGACY_DEFAULT = 'k5-124b-cs'
HRP = {'main': 'bc', 'regtest': 'bcrt'}
SPEND_VBYTES = 1300                     # a little over upstream's 1,272 vB: for the fee floor asked before the search
LOCKTIME_START, SEQUENCE_START = 0x20000000, 0xFFFF0000      # as upstream's demo starts its search
START_B0 = {'coop': 37, 'gpu': 73, 'cpu': 113}               # as upstream's demo
LEGACY_SEQ_START, LEGACY_B0 = 0x00100000, {'gpu': 0x42, 'cpu': 0x57}      # as upstream's Legacy demo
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
        reason = ('segwit_cpu_solver is missing though it was built: endpoint protection removes it when it is first '
                  'launched (seen with CrowdStrike Falcon). Legacy only')
    else:
        reason = 'CPU solvers only: the GPU solvers need Xcode with its Metal Toolchain at build time' \
            if 'gpu' not in b['segwit'] else 'ok'
    return dict(available=bool(kinds), backends=sorted(set(b['segwit']) | set(b['legacy']), key='cpu gpu coop'.split().index),
                kinds=kinds, reason=reason, commit=build_info().get('commit', ''), backends_by_kind=b,
                wallet=[k for k in ('legacy', 'segwit') if wallet_backends(k) and verifier()],
                wallet_detail={k: dict(backends=wallet_backends(k), reason=WALLET[k]['reason']) for k in WALLET},
                networks=NETWORKS, profiles=list(LEGACY_LEVEL), verifier=bool(verifier()), label=LABEL)


def wallet_backends(kind):
    """The backends of this build whose wallet flow has been checked against the consensus library."""
    return [b for b in backends(kind) if b in WALLET[kind]['backends']]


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


def legacy_compiler():
    if not os.path.isfile(os.path.join(LEGACY, 'legacy_compiler.py')):
        die('the fast locks are not built here: run engine/opt/build-opt.sh', 2)
    if LEGACY not in sys.path: sys.path.insert(0, LEGACY)
    import legacy_compiler
    return legacy_compiler


def legacy_rebuild(profile, s_main, xs, key):
    """Upstream's vault object from what the file keeps: the scalars, the secrets and the co-signing key. Upstream has
    no stored form; its constructor is deterministic in these."""
    L = legacy_compiler()
    cfg = L.LEGACY_PROFILES[profile]
    kw = dict(name=profile, scalars_main=s_main, secrets_=xs, key=key, cosig=cfg['cosig'], max_script_limit=cfg['limit'],
              target_remW=cfg['target_remW'], target_remV=cfg['target_remV'])
    if cfg['family'] == 'k5': return L.LegacyK5Vault(order_mode=cfg['order_mode'], **kw)
    return L.LegacyK4Vault(**kw)


def read_vault(path):
    """(doc, vault) of a vault file; ValueError says what is wrong with it."""
    try:
        with open(path) as f: doc = json.load(f)
    except OSError as e: raise ValueError(f'{path}: {e.strerror}')
    except ValueError: raise ValueError(f'{path}: not a vault file')
    if not isinstance(doc, dict) or doc.get('network') not in HRP or doc.get('format') not in (FORMAT, FORMAT_LEGACY):
        raise ValueError(f'{path}: not a fast vault of this tool')
    try:
        if doc['format'] == FORMAT:
            vault = unpack(doc['vault'])
            addr = segwit_address(HRP[doc['network']], 0, hashlib.sha256(vault['script']).digest())
            if addr != doc.get('address'): raise ValueError('its address is not its script\'s')
        else:
            if doc['profile'] not in LEGACY_LEVEL: raise ValueError('unknown profile')
            sec = doc['secrets']
            vault = legacy_rebuild(doc['profile'], [int(x, 16) for x in sec['s_main']], [bytes.fromhex(x) for x in sec['x']],
                                   int(sec['key'], 16))
            if vault.script.hex() != doc['script'] or hashlib.sha256(vault.script).hexdigest() != doc['script_sha256']:
                raise ValueError('its secrets do not give its script')
            vault.spent_by = doc.get('spent_by')
    except (KeyError, TypeError, ValueError, AssertionError) as e:
        raise ValueError(f'{path}: the file is damaged ({e or type(e).__name__}): do not pay it')
    return doc, vault


def load(path):
    try: return read_vault(path)
    except ValueError as e: die(str(e))


def kind_of(doc):
    return 'segwit' if doc['format'] == FORMAT else 'legacy'


# ---------------------------------------------------------------- transactions, read back
def _varint(b, i):
    n = b[i]
    if n < 0xfd: return n, i + 1
    w = {0xfd: 2, 0xfe: 4, 0xff: 8}[n]
    return int.from_bytes(b[i + 1:i + 1 + w], 'little'), i + 1 + w


def _ser_varint(n):
    return bytes([n]) if n < 0xfd else b'\xfd' + struct.pack('<H', n) if n <= 0xffff else b'\xfe' + struct.pack('<I', n)


def parse_tx(raw):
    """A serialized transaction (with or without witness): its txid, inputs (txid, n, scriptSig, sequence), outputs
    (sats, script), version and locktime. ValueError if it is not one, whole."""
    try:
        version = struct.unpack_from('<i', raw, 0)[0]; i = 4
        wit = raw[4:6] == b'\x00\x01'
        if wit: i = 6
        body = i
        n, i = _varint(raw, i); ins = []
        for _ in range(n):
            txid = raw[i:i + 32][::-1].hex(); vout = struct.unpack_from('<I', raw, i + 32)[0]; i += 36
            ln, i = _varint(raw, i); ssig = raw[i:i + ln]; i += ln
            assert len(ssig) == ln
            ins.append((txid, vout, ssig, struct.unpack_from('<I', raw, i)[0])); i += 4
        n, i = _varint(raw, i); outs = []
        for _ in range(n):
            sats = struct.unpack_from('<q', raw, i)[0]; i += 8
            ln, i = _varint(raw, i); spk = raw[i:i + ln]; i += ln
            assert len(spk) == ln and sats >= 0
            outs.append((sats, spk))
        body_end = i
        items = [0] * len(ins)
        if wit:
            for k in range(len(ins)):
                n, i = _varint(raw, i); items[k] = n
                for _ in range(n):
                    ln, i = _varint(raw, i); i += ln
        locktime = struct.unpack_from('<I', raw, i)[0]
        if i + 4 != len(raw) or not ins or not outs: raise ValueError
    except (struct.error, IndexError, KeyError, AssertionError, ValueError):
        raise ValueError('not a whole serialized transaction')
    plain = raw[:4] + raw[body:body_end] + raw[-4:]
    return dict(txid=hashlib.sha256(hashlib.sha256(plain).digest()).digest()[::-1].hex(), version=version, inputs=ins,
                outputs=outs, locktime=locktime, witness=wit,
                unsigned=[k for k, x in enumerate(ins) if not x[2] and not items[k]])




def compiler():
    if not os.path.isfile(os.path.join(SEGWIT, 'segwit_compiler.py')):
        die('the fast locks are not built here: run engine/opt/build-opt.sh', 2)
    sys.path.insert(0, SEGWIT)
    import segwit_compiler
    return segwit_compiler


def gate(a, kind, network, backend=None):
    """Refuses what has not been checked: a network outside NETWORKS (exit 3), and a kind or backend whose spends have
    not met the consensus library on a build machine (exit 7) unless --unverified-wallet-test, on regtest."""
    if network not in NETWORKS: die(MAINNET_OFF, 3)
    ok = wallet_backends(kind) if backend is None else ([backend] if backend in WALLET[kind]['backends'] else [])
    if not ok:
        if not getattr(a, 'unverified_wallet_test', False):
            what = f'the {kind} lock' + (f' with the {backend} backend' if backend else '')
            die(f'the wallet flow of {what} is not enabled: {WALLET[kind]["reason"]}. '
                f'Use `demo`, or the Lean-checked locks of the main wallet.', 7)
        if network != 'regtest': die('--unverified-wallet-test is for regtest only', 7)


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


# ---------------------------------------------------------------- the SegWit lock
def new_segwit(a):
    gate(a, 'segwit', a.network)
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


def spend_segwit(a, doc, vault, lock_fd):
    network = doc['network']
    gate(a, 'segwit', network)
    if not a.outpoint or a.amount is None: die('a SegWit vault is spent with --outpoint TXID:N and --amount SATS')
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
    gate(a, 'segwit', network, backend)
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


# ---------------------------------------------------------------- the Legacy (direct to miner) lock
def new_legacy(a):
    gate(a, 'legacy', a.network)
    L = legacy_compiler()
    if not backends('legacy'): die('no solver is built here: a vault made now could not be spent from this machine', 2)
    if not verifier(): die('Bitcoin Core\'s consensus library (qsb_verify) is not built: no vault is made without it', 2)
    if os.path.exists(a.out): die(f'{a.out} exists: a vault is never written over')
    profile = a.profile or LEGACY_DEFAULT
    vault = L.generate_legacy_vault(profile)                              # secrets from the OS
    again = legacy_rebuild(profile, vault.s_main, vault.x, vault.key)
    assert again.script == vault.script and again.pub == vault.pub, 'the vault does not survive its file'
    doc = dict(format=FORMAT_LEGACY, label=LABEL, network=a.network, profile=profile, level=LEGACY_LEVEL[profile],
               script=vault.script.hex(), script_sha256=hashlib.sha256(vault.script).hexdigest(),
               upstream_commit=build_info().get('commit', ''), spent_by=None, spend_hex=None, spend=None,
               secrets=dict(s_main=[f'{x:x}' for x in vault.s_main], x=[x.hex() for x in vault.x], key=f'{vault.key:064x}'))
    try: write_private(a.out, doc, new=True)
    except FileExistsError: die(f'{a.out} exists: a vault is never written over')
    read_vault(a.out)                                                     # and it reads back as itself
    print(LABEL)
    print(f'{a.out}: Legacy vault, profile {profile} ({LEGACY_LEVEL[profile]} bits by upstream\'s argument), script '
          f'{len(vault.script):,} bytes, {vault.ops()} operations, {a.network}')
    print('Back up this file before you fund it: without it the coins cannot be spent.')
    print('The output to fund is the whole script as a bare scriptPubKey. Nonstandard: its funding and its spend go to a '
          'miner directly. `fundtx` writes the unsigned funding transaction.')
    return 0


def fundtx(a):
    doc, vault = load(a.file)
    if kind_of(doc) != 'legacy': die('a SegWit vault is funded by paying its address: `show` gives it')
    gate(a, 'legacy', doc['network'])
    if doc.get('spent_by'): die('this vault has its spend: never fund a spent vault, its secrets are out', 4)
    try:
        txid, n = a.input.split(':'); n = int(n)
        if len(bytes.fromhex(txid)) != 32 or not 0 <= n < 1 << 32: raise ValueError
    except ValueError: die('--input is TXID:N, the txid as 64 hex characters')
    if a.input_sats <= 0 or a.value <= 0 or a.fee < 0: die('--input-sats and --value are in satoshi, above 0, and --fee is not below 0')
    change = a.input_sats - a.value - a.fee
    if change < 0: die('the input does not cover the value and the fee')
    outs = [(a.value, vault.script)]
    if change >= 330:
        try: outs.append((change, script_of_address(a.change, doc['network'])))
        except ValueError as e: die(f'--change: {e}')
    else: change = 0
    raw = (struct.pack('<i', 2) + b'\x01' + bytes.fromhex(txid)[::-1] + struct.pack('<I', n) + b'\x00' +
           struct.pack('<I', 0xfffffffd) + _ser_varint(len(outs)) +
           b''.join(struct.pack('<q', v) + _ser_varint(len(s)) + s for v, s in outs) + struct.pack('<I', 0))
    back = parse_tx(raw)
    assert back['inputs'] == [(txid.lower(), n, b'', 0xfffffffd)] and back['outputs'] == outs
    print(raw.hex())
    print(f'unsigned: {a.value:,} sats to the lock, change {change:,}, fee {a.fee:,}; about {len(raw) + 110:,} bytes once '
          f'signed. Sign it with your node (signrawtransactionwithwallet) and give it to a miner directly: it is '
          f'nonstandard. Fund a vault once.', file=sys.stderr)
    return 0


def funding_output(raw, script, output=None):
    """(txid, n, sats) of the output of the funding transaction that the spend takes. A transaction that pays the lock
    more than once is refused unless --output names one: a lock is spent once, so the others stay locked for good."""
    t = parse_tx(raw)
    hits = [(i, v) for i, (v, spk) in enumerate(t['outputs']) if spk == script]
    if not hits: raise ValueError('no output of the funding transaction pays this vault')
    if output is None:
        if len(hits) > 1:
            raise ValueError('the funding transaction pays this vault more than once: one of those outputs can be spent and '
                             'the rest stay locked for good. Name the one to spend with --output N')
        return t['txid'], hits[0][0], hits[0][1]
    pick = [h for h in hits if h[0] == output]
    if not pick: raise ValueError(f'output {output} of the funding transaction does not pay this vault')
    return t['txid'], pick[0][0], pick[0][1]


def solve_legacy(L, vault, tx, backend, threads, profile):
    spec = L.pack_legacy_spec(vault, tx, seq_start=LEGACY_SEQ_START, b0=LEGACY_B0[backend])
    with tempfile.TemporaryDirectory(prefix='pqsb_leg_') as td:          # mode 700: the job holds secrets
        bp, out = os.path.join(td, 'batch.bin'), os.path.join(td, 'result.json')
        with open(bp, 'wb') as f: f.write(struct.pack('<I', 1) + spec)
        if backend == 'cpu':
            cmd = [os.path.join(LEGACY, 'legacy_cpu_solver'), '--batch', bp, '--out', out, '--threads', str(threads)]
        else:                                                            # as upstream's demo calls it
            cfg = L.LEGACY_PROFILES[profile]
            cmd = [os.path.join(LEGACY, 'legacy_solver'), '--metallib', os.path.join(LEGACY, 'legacy_hyper.metallib'),
                   '--mode', 'solve', '--batch', bp, '--out', out, '--band-stop', str(cfg['band_stop']),
                   '--cpu-assist', '0', '--defb', '-1']
            cmd += ['--t3-thresh', str(cfg['t3_thresh'])] if cfg['family'] == 'k5' else \
                   ['--v4-max', str(cfg['v4_max']), '--cut0-pct', str(cfg['cut0_pct'])]
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0: die(f'the solver stopped (exit {r.returncode}): {r.stderr.strip()[-400:]}. Nothing was signed.')
        try:
            with open(out) as f: return json.load(f)['spends'][0]
        except (OSError, ValueError, KeyError, IndexError):
            die('the search ended without a spend. Nothing was signed or written: run it again.', 5)


def spend_legacy(a, doc, vault):
    network = doc['network']
    gate(a, 'legacy', network)
    L = legacy_compiler()
    if (a.funding is None) == (a.funding_hex is None): die('a Legacy vault is spent with --funding FILE or --funding-hex HEX: its signed funding transaction')
    try:
        if a.funding_hex is not None: text = a.funding_hex
        else:
            with open(a.funding) as f: text = f.read()
        fund = bytes.fromhex(text.strip())
        fid, vout, amount = funding_output(fund, vault.script, a.output)
        # An input with neither a scriptSig nor a witness is not signed. Signing a non-SegWit input changes the
        # transaction's id: a spend made for this id would then point at an output that never exists, and the vault
        # signs only once.
        if parse_tx(fund)['unsigned'] and not a.allow_unsigned_funding:
            die('the funding transaction is not signed (an input has no signature). Sign it first: its id can change '
                'when it is signed, and this vault can be spent only once.')
    except OSError as e: die(f'--funding: {e.strerror}')
    except ValueError as e: die(f'the funding transaction: {e or "not hex"}')
    try: to = script_of_address(a.to, network)
    except ValueError as e: die(f'--to: {e}')
    if a.fee <= 0: die('--fee is in satoshi, above 0')
    worst = vault.max_scriptsig_bytes() + 60 + len(to)
    if a.fee < worst and not a.low_fee:
        die(f'a fee of {a.fee:,} sats is under 1 sat per byte for a spend of up to {worst:,} bytes, and a vault is spent '
            f'once. --low-fee signs it all the same.')
    pays = amount - a.fee
    if pays < 546: die(f'{amount:,} sats less a fee of {a.fee:,} leaves {pays:,}: too little to pay out')
    backend = a.backend or 'cpu'
    if backend not in backends('legacy'): die(f'the {backend} backend is not built here', 2)
    gate(a, 'legacy', network, backend)

    print(LABEL, flush=True)
    print(f'funding {fid}:{vout}, {amount:,} sats; paying {pays:,}, fee {a.fee:,}', flush=True)
    tpl = L.LegacyTx(fid, vout, LEGACY_SEQ_START, LOCKTIME_START, [(pays, to)])
    rec = solve_legacy(L, vault, tpl, backend, a.threads, doc['profile'])
    print(f'found by the {backend} solver in {rec.get("wall_ms", 0) / 1000:.2f} s', flush=True)
    try: ver = L.verify_solved_legacy_tx(vault, tpl, rec, mark_spent=False)   # the script in upstream's VM, and its 3 negative controls
    except (AssertionError, RuntimeError, KeyError) as e: die(f'upstream\'s verifier refused the spend ({e}). Nothing was written.', 5)
    seq, lt = rec['seq'], rec['lt'] if 'lt' in rec else rec['locktime']
    tx = L.LegacyTx(fid, vout, seq, lt, [(pays, to)])
    tx.script_sig = ssig = vault.script_sig(tx, rec['picks'], rec['subs'])
    raw = tx.serialize(); tx_hex = raw.hex()
    # What is written is what was asked for, read back from the bytes by this file's own parser.
    back = parse_tx(raw)
    assert back['txid'] == ver['txid'] == tx.txid(), 'the transaction verified is not the transaction written'
    assert back['inputs'] == [(fid, vout, ssig, seq)] and back['outputs'] == [(pays, to)] and not back['witness']
    assert back['version'] == 1, 'version 1: the sequence found is then no relative lock (BIP 68)'
    if seq == 0xFFFFFFFF or not 500_000_000 <= lt < FINAL_BEFORE: die(f'the locktime found, {lt}, is not long past: not written', 5)
    if len(raw) > a.fee and not a.low_fee: die(f'the spend is {len(raw):,} bytes: the fee is under 1 sat per byte. Not written.', 5)
    spk = vault.script                                                   # bare: the scriptPubKey is the script
    if not consensus(spk, amount, tx_hex):
        die('Bitcoin Core\'s consensus library REFUSED the spend. Nothing was written; the vault is not spent.', 6)
    def variant(ssig2, outs):
        t = L.LegacyTx(fid, vout, seq, lt, outs); t.script_sig = ssig2
        return t.serialize().hex()
    flip = bytearray(ssig); flip[-2] ^= 1                                # one bit of the co-signature
    tampered = [variant(bytes(flip), [(pays, to)]), variant(ssig, [(pays - 1, to)]), variant(b'\x51' + ssig, [(pays, to)])]
    if any(consensus(spk, amount, t) for t in tampered):
        die('the consensus library accepted a tampered spend: its verdict cannot be trusted. Nothing was written.', 6)

    doc.update(spent_by=ver['txid'], spend_hex=tx_hex,
               spend=dict(outpoint=f'{fid}:{vout}', amount=amount, to=a.to, fee=a.fee, bytes=len(raw), backend=backend))
    write_private(a.file, doc)                                           # the vault knows its spend before anyone else does
    out = a.file[:-5] + '.spend.hex' if a.file.endswith('.json') else a.file + '.spend.hex'
    with open(out, 'w') as f: f.write(tx_hex + '\n')
    print(f'upstream verifier: accepted ({ver["ecdsa_verified"]} ECDSA, {ver["vm_ops"]} operations, peak stack {ver["peak_stack"]}, '
          f'its 3 tampered copies refused); consensus library: accepted, and refused 3 tampered copies; '
          f'{len(raw):,} bytes, {a.fee / len(raw):.2f} sat/byte')
    print(f'{out}: spend {ver["txid"]}. Nonstandard: give it to a miner directly. This vault is now spent: never sign it again.')
    print(tx_hex)
    return 0


# ---------------------------------------------------------------- new, show, list, spend
def new(a):
    if os.path.dirname(a.out) and not os.path.isdir(os.path.dirname(a.out)): die(f'{os.path.dirname(a.out)}: no such folder')
    return new_legacy(a) if a.kind == 'legacy' else new_segwit(a)


def summary(doc, vault):
    k = kind_of(doc)
    d = dict(kind=k, network=doc['network'], profile=doc['profile'], level=doc.get('level'), spent_by=doc.get('spent_by'),
             spend_hex=doc.get('spend_hex'), spend=doc.get('spend'), label=LABEL)
    if k == 'segwit': d.update(address=doc['address'])
    else: d.update(script_bytes=len(vault.script), script_sha256=doc['script_sha256'])
    return d


def show(a):
    print(json.dumps(summary(*load(a.file))))
    return 0


def list_vaults(a):
    got = []
    for n in sorted(os.listdir(a.dir)) if os.path.isdir(a.dir) else []:
        if not n.endswith('.json'): continue
        try: got.append(dict(summary(*read_vault(os.path.join(a.dir, n))), name=n[:-5]))
        except ValueError as e: got.append(dict(name=n[:-5], error=str(e)))
    print(json.dumps(got))
    return 0


def spend(a):
    import fcntl
    load(a.file)
    lock_fd = os.open(a.file + '.signing.lock', os.O_CREAT | os.O_RDWR, 0o600)
    try: fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: die('another signer holds this vault: wait for it. A vault is spent once.')
    doc, vault = load(a.file)                                            # again, now that the vault is ours
    if doc.get('spent_by') or doc.get('spend_hex'):
        die(f'this vault has its spend, {doc.get("spent_by")}: a vault is spent once. '
            f'`show` gives that transaction again. To raise its fee, spend its output with a child transaction.', 4)
    if a.threads < 1: die('--threads is at least 1')
    return spend_legacy(a, doc, vault) if kind_of(doc) == 'legacy' else spend_segwit(a, doc, vault, lock_fd)


def main():
    ap = argparse.ArgumentParser(description=LABEL)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('info')
    s = sub.add_parser('demo'); s.add_argument('--kind', choices=['segwit', 'legacy'], required=True)
    s.add_argument('--backend', choices=['cpu', 'gpu', 'coop'], default='cpu'); s.add_argument('--threads', type=int, default=8)
    s = sub.add_parser('new'); s.add_argument('--out', required=True); s.add_argument('--network', choices=sorted(HRP), required=True)
    s.add_argument('--kind', choices=['segwit', 'legacy'], required=True); s.add_argument('--profile', choices=list(LEGACY_LEVEL))
    s.add_argument('--unverified-wallet-test', action='store_true')
    s = sub.add_parser('fundtx'); s.add_argument('file'); s.add_argument('--input', required=True)
    s.add_argument('--input-sats', type=int, required=True); s.add_argument('--value', type=int, required=True)
    s.add_argument('--change', required=True); s.add_argument('--fee', type=int, required=True)
    s.add_argument('--unverified-wallet-test', action='store_true')
    s = sub.add_parser('show'); s.add_argument('file')
    s = sub.add_parser('list'); s.add_argument('--dir', required=True)
    s = sub.add_parser('spend'); s.add_argument('file'); s.add_argument('--to', required=True)
    s.add_argument('--fee', type=int, required=True); s.add_argument('--backend', choices=['cpu', 'gpu', 'coop'])
    s.add_argument('--funding'); s.add_argument('--funding-hex'); s.add_argument('--output', type=int)
    s.add_argument('--allow-unsigned-funding', action='store_true', help=argparse.SUPPRESS)   # selfcheck.py only
    s.add_argument('--outpoint'); s.add_argument('--amount', type=int)
    s.add_argument('--threads', type=int, default=8); s.add_argument('--low-fee', action='store_true')
    s.add_argument('--unverified-wallet-test', action='store_true')
    a = ap.parse_args()
    if a.cmd == 'info': print(json.dumps(info())); return 0
    if getattr(a, 'threads', 1) < 1: die('--threads is at least 1')
    return dict(demo=demo, new=new, fundtx=fundtx, show=show, list=list_vaults, spend=spend)[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
