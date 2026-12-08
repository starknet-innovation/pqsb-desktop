"""PQSB Desktop: limits which solver builds upstream's qsb2 may pick.

Python imports this module at startup when ENGINE/hook is on PYTHONPATH, so it applies to the bridge and to every
`python -m qsb2` child that upstream starts.

PQSB_SOLVERS  comma-separated names of the solver builds this machine may use, e.g. "search_metal,search_armsha_cpu".
              A build whose name starts with "search" and is not listed is treated as not built. An empty value allows
              none (Legacy PQSB then searches in Python). Unset: nothing is changed.

The desktop app sets it from the hardware it detected: a bundle can hold builds this machine cannot run (the CUDA
build without an NVIDIA GPU, the SHA-extension build on a CPU without them).
"""
import os


def _install():
    allowed = os.environ.get('PQSB_SOLVERS')
    if allowed is None:
        return
    try:
        from qsb2 import check
    except Exception:                                   # noqa: BLE001  not an engine process: leave it alone
        return
    if getattr(check.binary_in, '_pqsb_filtered', False):
        return
    names = {n.strip() for n in allowed.split(',') if n.strip()}
    original = check.binary_in

    def binary_in(directory, name):
        if str(name).startswith('search') and name not in names:
            return None
        return original(directory, name)

    binary_in._pqsb_filtered = True
    binary_in.__doc__ = original.__doc__
    check.binary_in = binary_in


_install()
