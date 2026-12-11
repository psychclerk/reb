#!/usr/bin/env python3
"""reb - run Rebol-like dialect scripts (standalone; no pylua required).

Usage:
  python reb.py <script.reb>        Run a reb dialect script
  python reb.py --jit <script.reb>  Compile to Python first (cached as
                                    <script>.jit.py); imported .pylua
                                    modules are pre-compiled via pyluacompiler
  python reb.py -e "<code>"         Run a one-liner (must include the Rebol [] header)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reb import RebolError, run_file, run_source


def main(argv):
    args = list(argv[1:])
    jit = "--jit" in args
    while "--jit" in args:
        args.remove("--jit")
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args else 2
    if len(args) == 2 and args[0] == "-e":
        code = args[1]
        if "rebol" not in code.lower()[:20]:
            code = f"Rebol []\n{code}"
        try:
            run_source(code)
        except RebolError as e:
            print(f"** Error: {e}", file=sys.stderr)
            return 1
        return 0
    if len(args) == 1 and args[0].endswith(".reb"):
        path = args[0]
        if not os.path.isfile(path):
            print(f"** Error: script not found: {path}", file=sys.stderr)
            return 1
        script = os.path.abspath(path)
        # run from the script's own folder so relative paths (databases,
        # output files) land next to the .reb file, not next to reb.py
        os.chdir(os.path.dirname(script))
        try:
            if jit:
                from reb.compiler import run_jit
                run_jit(script)
            else:
                run_file(script)
        except RebolError as e:
            print(f"** Error: {e}", file=sys.stderr)
            return 1
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
