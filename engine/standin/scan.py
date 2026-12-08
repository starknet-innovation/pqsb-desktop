"""Stand-in for upstream's qsb2/scan.py, the explorer's scanner.

Upstream's LICENSE leaves the explorer (this module, rpc.py, esplora.py and explorer/) out of its MIT grant, so PQSB
Desktop does not ship it. qsb2/cli.py imports `scan` for its `scan` command only; this keeps the import working and
says so if the command is run. Written for PQSB Desktop; MIT.
"""
import sys


def add_arguments(parser):
    pass


def cmd_scan(args):
    sys.exit('the explorer scanner is not part of PQSB Desktop: see EspressoSystems/PQSB')
