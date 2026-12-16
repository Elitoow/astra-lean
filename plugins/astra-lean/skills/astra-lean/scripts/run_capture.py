#!/usr/bin/env python3
"""Opt-in, non-interactive command capture: full raw log + bounded diagnostic preview."""
import argparse
import subprocess
import sys
from pathlib import Path
from log_preview import preview


def run_capture(log, command, cwd=None):
    if not command or not all(isinstance(x, str) and x for x in command):
        raise ValueError('An explicit executable and arguments are required')
    path = Path(log).expanduser()
    # Exclusive creation: never replace evidence or follow a final symlink.
    with path.open('xb') as f:
        try:
            result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL,
                                    stdout=f, stderr=subprocess.STDOUT, shell=False, check=False)
        except OSError:
            print('Command could not start; no successful result. Raw file retained.', file=sys.stderr)
            return 127
    code = result.returncode
    print(f'COMMAND EXIT STATUS: {code}; full combined raw log: {path}')
    try:
        preview(path)
    except (OSError, UnicodeError):
        print('Preview unavailable; inspect raw file. Exit status preserved.', file=sys.stderr)
    return code if code >= 0 else 128-code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', required=True, help='New, private local file (must not already exist)')
    parser.add_argument('--cwd', help='Working directory; default current directory')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    a = parser.parse_args()
    if not a.command or a.command[0] != '--' or len(a.command) < 2:
        parser.error('Use -- followed by executable and separate arguments')
    try:
        return run_capture(a.log, a.command[1:], a.cwd)
    except (OSError, ValueError) as exc:
        print(f'Capture not started: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
