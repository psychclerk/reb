#!/usr/bin/env python3
"""reb - run Rebol-like dialect scripts on the PyLua interpreter.

Usage:
  python reb.py <script.reb>     Run a reb dialect script
  python reb.py -e "<code>"      Run a one-liner (must include the Rebol [] header)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reb import RebolError, run_file, run_source


def main(argv):
    if len(argv) == 2 and argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    if len(argv) == 3 and argv[1] == "-e":
        code = argv[2]
        if "rebol" not in code.lower()[:20]:
            code = f"Rebol []\n{code}"
        try:
            run_source(code)
        except RebolError as e:
            print(f"** Error: {e}", file=sys.stderr)
            return 1
        return 0
    if len(argv) == 2 and argv[1].endswith(".reb"):
        path = argv[1]
        if not os.path.isfile(path):
            print(f"** Error: script not found: {path}", file=sys.stderr)
            return 1
        script = os.path.abspath(path)
        # run from the script's own folder so relative paths (databases,
        # output files) land next to the .reb file, not next to reb.py
        os.chdir(os.path.dirname(script))
        try:
            run_file(script)
        except RebolError as e:
            print(f"** Error: {e}", file=sys.stderr)
            return 1
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
