"""Preserve the legacy Redux watchdog while using a managed native executable."""
import subprocess
import sys


def main(executable, arguments):
    seconds = 180
    if arguments[:1] == ['--watchdog-seconds']:
        try:
            seconds = int(arguments[1])
            if seconds < 1:
                raise ValueError
        except (IndexError, ValueError):
            print('Positive --watchdog-seconds required',file=sys.stderr)
            return 2
        arguments = arguments[2:]
    try:
        return subprocess.run([executable,*arguments],timeout=seconds).returncode
    except subprocess.TimeoutExpired:
        print('Redux watchdog expired. Inspect the partial output and logs.',file=sys.stderr)
        return 124


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1],sys.argv[2:]))
