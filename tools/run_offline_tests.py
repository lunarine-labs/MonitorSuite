"""Run one Python suite and fail on non-loopback requests, including worker threads.

Run with the module's interpreter in an isolated source copy. The audit hook
covers this Python process, not native tools or separately launched processes.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SUITES = {name: ROOT / 'apps' / name for name in
          ('bili-live', 'bili-dynamic', 'douyin-recorder', 'twitch-live')}
SUITES['douyin-recorder-tests'] = SUITES['douyin-recorder']
SUITES.update(shared=ROOT / 'shared', tools=ROOT / 'tools', edge=ROOT / 'extensions' / 'edge-live-guard')


def is_local(host):
    if isinstance(host, bytes):
        host = host.decode('ascii', 'replace')
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class LoopbackOnly:
    def __init__(self):
        self.attempts = []

    def __call__(self, event, args):
        if event == 'urllib.Request':
            address = urlsplit(args[0])
            if address.scheme not in ('http', 'https', 'ftp'):
                return
            host = address.hostname
        elif event in ('socket.connect', 'socket.sendto', 'socket.sendmsg'):
            dest = args[1]
            if not isinstance(dest, tuple):
                return  # local IPC or a previously connected socket
            host = dest[0]
        elif event in ('socket.gethostbyname', 'socket.getaddrinfo', 'socket.gethostbyaddr'):
            host = args[0]
            if host is None and event == 'socket.getaddrinfo':
                return
        else:
            return
        if is_local(host):
            return
        # A notification worker may catch errors and return normally. Record
        # the call site without storing the URL, address, credentials or body.
        frame = sys._getframe(1)
        while frame.f_back and ROOT not in Path(frame.f_code.co_filename).parents:
            frame = frame.f_back
        self.attempts.append((event, Path(frame.f_code.co_filename).name, frame.f_lineno))
        raise OSError("Offline test blocked a non-loopback connection")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', choices=SUITES)
    parser.add_argument('--pattern', default='test_*.py')
    opts = parser.parse_args()
    work = SUITES[opts.suite]
    os.chdir(work)
    sys.path[:0] = [str(work), str(ROOT), str(work.parent)]
    sys.dont_write_bytecode = True
    guard = LoopbackOnly()
    sys.addaudithook(guard)
    with tempfile.TemporaryDirectory(prefix='monitor-tests-') as temp:
        for name in ('APPDATA', 'LOCALAPPDATA'):
            value = Path(temp) / name
            value.mkdir()
            os.environ[name] = str(value)
        os.environ.update(CI='1', NO_PROXY='localhost,127.0.0.1,::1', PYTHONDONTWRITEBYTECODE='1')
        if opts.suite == 'bili-dynamic':
            import pytest
            failed = bool(pytest.main(['-q', 'tests', '-o', f'python_files={opts.pattern}']))
        else:
            start = 'tests' if opts.suite == 'douyin-recorder-tests' else '.'
            tests = unittest.defaultTestLoader.discover(start, pattern=opts.pattern)
            result = unittest.TextTestRunner(verbosity=2).run(tests)
            failed = not result.testsRun or not result.wasSuccessful()
    for event, filename, lineno in guard.attempts[:10]:
        print(f'Blocked {event} at {filename}:{lineno}', file=sys.stderr)
    print(f'Non-loopback attempts: {len(guard.attempts)}')
    return int(failed or bool(guard.attempts))


if __name__ == '__main__':
    raise SystemExit(main())
