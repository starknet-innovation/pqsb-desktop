#!/usr/bin/env python3
"""PQSB Desktop bridge: upstream's builder backend (tools/pqsb_app.py) over stdin/stdout, with no listening socket.

Launch:
    cd ENGINE/app && PYTHONPATH=ENGINE/hook:ENGINE/app PYTHONDONTWRITEBYTECODE=1 python -u ENGINE/bridge/pqsb_bridge.py

Protocol, one JSON object a line:
    out, once   {"ready": true, "token": T, "explorer_key": K, "explainer_key": K, "hybrid": bool, "solver": name}
    in          {"id": n, "method": "GET" | "POST", "path": "/api/state", "body": object | null}
    out         {"id": n, "status": int, "content_type": str, "csp": str, "body": str}

The routes, the answers and the mapping of exceptions to statuses are those of pqsb_app.Handler. Its Host and token
checks are left out: they guard a socket, and there is none. Only protocol lines reach stdout; everything else that
this process or its children print goes to stderr.

Environment:
    PQSB_FRAME_ANCESTORS  replaces 'none' in the app page's frame-ancestors, so that the desktop shell alone may frame it
    PQSB_HYBRID           1: spends search with a GPU build and a CPU build at once (--hybrid); segwit or legacy: that
                          mode only. Ignored, with a note on stderr, where the two builds are not both there
    PQSB_HOME             the vaults folder (default ~/pqsb)
    PQSB_SOLVERS          see hook/sitecustomize.py
"""
import atexit
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlparse

# ---------------------------------------------------------------- stdout belongs to the protocol
_PROTO = os.fdopen(os.dup(1), 'w', encoding='utf-8', newline='\n')
os.dup2(2, 1)                                   # fd 1 of this process and of its children: stderr
sys.stdout = sys.stderr
_OUT_LOCK = threading.Lock()


def emit(obj):
    line = json.dumps(obj, separators=(',', ':'))
    with _OUT_LOCK:
        _PROTO.write(line + '\n')
        _PROTO.flush()


HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get('PQSB_ENGINE_APP') or os.path.join(os.path.dirname(HERE), 'app')
sys.path.insert(0, os.path.join(APP, 'tools'))
sys.path.insert(0, APP)
import pqsb_app as A  # noqa: E402
from qsb2 import hybrid  # noqa: E402

# ---------------------------------------------------------------- settings from the environment
FRAME = os.environ.get('PQSB_FRAME_ANCESTORS', '').strip()
APP_CSP = A.APP_CSP.replace("frame-ancestors 'none'", f'frame-ancestors {FRAME}') if FRAME else A.APP_CSP


def _hybrid_modes():
    want = os.environ.get('PQSB_HYBRID', '').strip().lower()
    modes = {'1': ('segwit', 'legacy'), 'true': ('segwit', 'legacy'), 'segwit': ('segwit',), 'legacy': ('legacy',)}.get(want, ())
    if not modes: return ()
    try: hybrid.pair()
    except SystemExit as e:
        print(f'bridge: PQSB_HYBRID ignored: {e}', file=sys.stderr, flush=True)
        return ()
    return modes


HYBRID = _hybrid_modes()
_run_job = A.run_job
_SPENDS = {('p2wsh', 'spend'): 'segwit', ('legacy', 'spend'): 'legacy'}


def run_job(kind, args, env_extra=None, done=None):
    """pqsb_app.run_job, with --hybrid on the spends it was asked for. qsb2 takes --hybrid on p2wsh spend and on
    legacy spend, beside the arguments api_spend passes (it names no --solver and no --python)."""
    args = list(args)
    mode = _SPENDS.get(tuple(str(a) for a in args[:2]))
    if kind == 'spend' and mode in HYBRID and '--hybrid' not in args: args.append('--hybrid')
    return _run_job(kind, args, env_extra=env_extra, done=done)


A.run_job = run_job


def start_state():
    """What pqsb_app.main does before it serves."""
    home = os.environ.get('PQSB_HOME', '').strip()
    if home:
        home = os.path.abspath(os.path.expanduser(home))
        A.STATE.update(home=home, folder=os.path.join(home, 'vault-01'))
    A.STATE['bitcoin_bin'] = A.STATE['bitcoin_bin'] or str(A.saved().get('bitcoin_bin') or '')
    A.open_latest()


# ---------------------------------------------------------------- the routes, as pqsb_app.Handler answers them
JSON_KIND, HTML, TEXT = 'application/json', 'text/html', 'text/plain'


def _json(status, obj):
    return status, JSON_KIND, APP_CSP, json.dumps(obj)


NO_EXPLORER = ('<!doctype html><meta charset="utf-8"><body style="font:15px system-ui;margin:2rem;max-width:40rem">'
               '<h3>The explorer is not part of PQSB Desktop</h3><p>Upstream publishes its explorer without a license, '
               'so it is not redistributed here. It is online at quantum.espressosys.com, and in a checkout of '
               'EspressoSystems/PQSB.</p></body>')


def do_get(u):
    if u.path == '/':
        page = (A.PAGE.replace('__TOKEN__', A.TOKEN).replace('__EXPLORER_KEY__', A.EXPLORER_KEY)
                .replace('__EXPLAINER_KEY__', A.EXPLAINER_KEY))
        return 200, HTML, APP_CSP, page
    if u.path == '/explorer':
        if parse_qs(u.query).get('k', [''])[0] != A.EXPLORER_KEY:
            return 403, TEXT, APP_CSP, 'Open the Explorer tab of the builder.'
        if not os.path.exists(A.EXPLORER_PAGE):      # upstream's explorer is not MIT-licensed: not shipped
            return 200, HTML, A.EXPLORER_CSP, NO_EXPLORER
        page = A.explorer_page()
        return 200, HTML, A.EXPLORER_CSP, page.decode() if isinstance(page, bytes) else page
    if u.path == '/explainer':
        if parse_qs(u.query).get('k', [''])[0] != A.EXPLAINER_KEY:
            return 403, TEXT, APP_CSP, 'Open the How it works tab of the builder.'
        with open(A.EXPLAINER_PAGE, 'rb') as f: return 200, HTML, A.EXPLAINER_CSP, f.read().decode()
    if u.path == '/api/state':
        try:
            with A.VAULT_LOCK: snapshot = A.state()
        except Exception as e:                                            # noqa: BLE001
            return _json(500, {'error': f'{type(e).__name__}: {e}'})
        return _json(200, snapshot)
    return _json(404, {'error': 'not found'})


def do_post(u, body):
    fn = A.ROUTES.get(u.path)
    if not fn: return _json(404, {'error': 'not found'})
    try:
        got = A.dispatch(fn, {} if body is None else body)
        if isinstance(got, str): return _json(409, {'error': got})
        return _json(200, dict(ok=True, **(got or {})))
    except A.Confirm as e:
        return _json(409, {'error': str(e), 'confirm': e.key, 'value': e.value})
    except A.FieldError as e:
        return _json(400, {'error': str(e), 'field': e.field})
    except (ValueError, json.JSONDecodeError) as e:
        return _json(400, {'error': str(e)})
    except RuntimeError as e:
        return _json(400, {'error': f'the regtest node refused it: {e}'})
    except OSError as e:
        return _json(400, {'error': f'the regtest node did not answer ({e}): stop it and start it again'})
    except Exception as e:                                                # noqa: BLE001
        return _json(500, {'error': f'{type(e).__name__}: {e}'})


def answer(req):
    rid = req.get('id') if isinstance(req, dict) else None
    try:
        if not isinstance(req, dict): raise ValueError('expected a JSON object')
        u = urlparse(str(req.get('path', '')))
        method = str(req.get('method', 'GET')).upper()
        if method == 'GET': status, kind, csp, body = do_get(u)
        elif method == 'POST': status, kind, csp, body = do_post(u, req.get('body'))
        else: status, kind, csp, body = _json(405, {'error': 'method'})
    except BaseException as e:                                            # noqa: BLE001  a request is always answered
        status, kind, csp, body = _json(500, {'error': f'{type(e).__name__}: {e}'})
    emit(dict(id=rid, status=status, content_type=kind, csp=csp, body=body))


def main():
    start_state()
    atexit.register(A.stop_node)
    emit(dict(ready=True, token=A.TOKEN, explorer_key=A.EXPLORER_KEY, explainer_key=A.EXPLAINER_KEY,
              hybrid=list(HYBRID), solver=A.build_name() or None, verifier=os.path.exists(A.check.VERIFIER),
              home=A.STATE['home']))
    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='req')
    stdin = open(0, 'r', encoding='utf-8', newline='\n', closefd=False)
    try:
        for line in stdin:
            line = line.strip()
            if not line: continue
            try: req = json.loads(line)
            except ValueError:
                emit(dict(id=None, status=400, content_type=JSON_KIND, csp=APP_CSP, body=json.dumps({'error': 'not JSON'})))
                continue
            pool.submit(answer, req)
    except KeyboardInterrupt:
        pass
    pool.shutdown(wait=True)                      # stdin closed: the answers under way are written, then the node stops
    A.stop_node()


if __name__ == '__main__':
    main()
