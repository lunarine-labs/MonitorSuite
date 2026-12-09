"""Encrypted, independent source/config/history backup; never starts restored services.

Run with the recorder's bundled Python (PyCryptodome is already installed).
The recovery kit contains its own minimal Python, so decryption does not need E:.
DPAPI deliberately binds the key to the current Windows user/profile; this is
not a portable credential backup after reinstalling Windows.
"""
import argparse
import ast
import base64
import ctypes
from contextlib import closing
from ctypes import wintypes
import datetime as dt
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import zipfile

from Crypto.Cipher import AES

MAGIC = b'MSBACK01'
CHUNK = 1024 * 1024
MAX_ARCHIVE = 256 * CHUNK
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def run(args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True,
                          creationflags=NO_WINDOW, **kwargs).stdout


def dpapi(data, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_byte))]
    buffer = (ctypes.c_byte * len(data)).from_buffer_copy(data)
    source, target = Blob(len(data), buffer), Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    func = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    func.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    func.restype = wintypes.BOOL
    if not func(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


class ArchiveBuffer(io.BytesIO):
    """No plaintext scratch file; refuse archives beyond the recovery memory budget."""
    def write(self, value):
        if self.tell() + len(value) > MAX_ARCHIVE:
            raise ValueError('Backup exceeds the 256 MiB compressed archive limit')
        return super().write(value)


def encrypt_stream(src, destination):
    key, nonce = os.urandom(32), os.urandom(12)
    header = json.dumps(dict(version=1, protection='windows-current-user',
        key=base64.b64encode(dpapi(key)).decode(), nonce=base64.b64encode(nonce).decode())).encode()
    prefix = MAGIC + struct.pack('<I', len(header)) + header
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    cipher.update(prefix)
    with open(destination, 'xb') as dst:
        dst.write(prefix)
        while chunk := src.read(CHUNK):
            dst.write(cipher.encrypt(chunk))
        dst.write(cipher.digest())
        dst.flush()
        os.fsync(dst.fileno())


def encrypt(source, destination):
    with open(source, 'rb') as src:
        encrypt_stream(src, destination)


def read_authenticated_archive(source):
    dst = ArchiveBuffer()
    with open(source, 'rb') as src:
        prefix = src.read(12)
        if prefix[:8] != MAGIC or len(prefix) != 12:
            raise ValueError('Not a MonitorSuite backup')
        size = struct.unpack('<I', prefix[8:])[0]
        if size > 65536:
            raise ValueError('Invalid backup header')
        header = src.read(size)
        meta = json.loads(header)
        key = dpapi(base64.b64decode(meta['key']), decrypt=True)
        cipher = AES.new(key, AES.MODE_GCM, nonce=base64.b64decode(meta['nonce']))
        cipher.update(prefix + header)
        remaining = os.fstat(src.fileno()).st_size - len(prefix) - size - 16
        if remaining < 0 or len(header) != size:
            raise ValueError('Truncated backup')
        if remaining > MAX_ARCHIVE:
            raise ValueError('Backup exceeds the 256 MiB compressed archive limit')
        while remaining:
            chunk = src.read(min(CHUNK, remaining))
            if not chunk:
                raise ValueError('Truncated backup')
            dst.write(cipher.decrypt(chunk))
            remaining -= len(chunk)
        cipher.verify(src.read(16))  # Authenticate BEFORE extracting anything.
    dst.seek(0)
    return dst


def decrypt(source, destination):
    with read_authenticated_archive(source) as src, open(destination, 'xb') as dst:
        shutil.copyfileobj(src, dst, CHUNK)


def source_files(root):
    raw = run(['git', '-C', str(root), 'ls-files', '-c', '-o', '--exclude-standard', '-z'])
    excluded = {'node_modules', '.runtime', '.venv', '__pycache__', 'var', 'logs',
                'backups', 'recordings', '直播录制', '.git-metadata-backup', '.wrangler',
                'dist', '.next', '.vinext'}
    for name in sorted(set(raw.decode('utf-8').split('\0')) - {''}):
        file = root / name
        if not excluded.intersection(Path(name).parts) and file.is_file() and not file.is_symlink():
            yield file, 'suite/' + name


def state_files(root):
    # Explicitly include ignored settings, DPAPI stores, outboxes and histories.
    # Do not include PID locks, commands awaiting execution, raw recordings or logs.
    patterns = [
        '.env*', 'dashboard/.env*', 'apps/*/config.json', 'apps/*/config.yaml',
        'apps/*/secrets.dpapi.json', 'apps/douyin-recorder/config/*.ini',
        'apps/douyin-recorder/dlr_watchdog_state.json', 'apps/douyin-recorder/*.overflow.sqlite3',
        'apps/bili-dynamic/data/*.json', 'apps/bili-dynamic/data/*.jsonl',
        'apps/bili-dynamic/data/*.db', 'apps/bili-dynamic/data/*.sqlite3',
        'apps/twitch-live/data/*.json', 'apps/twitch-live/data/*.jsonl',
        'apps/douyin-recorder/logs/*.json', 'apps/douyin-recorder/logs/*.jsonl',
        'apps/douyin-recorder/logs/*.sqlite3',
        'apps/douyin-recorder/logs/recording_sessions/**/*.json',
        'apps/douyin-recorder/logs/*.pending/*.json',
        'services/robin-relay/.secrets/*', 'var/*.sqlite3', 'var/monitor-control-state.json',
        'dashboard/var/*.json', 'dashboard/var/*.sqlite', 'dashboard/var/hub/*.db',
        'dashboard/var/annual-reports/**/*.json', 'dashboard/private-assets/**/*',
        '直播录制/**/.sessions/*.json', 'recordings/**/.sessions/*.json',
    ]
    for pattern in patterns:
        for file in root.glob(pattern):
            if file.is_file() and not file.is_symlink() and file.name not in ('dlr_main_lease.json', 'notification-ack-request.json'):
                yield file, 'suite/' + file.relative_to(root).as_posix()
    appdata = Path(os.environ['APPDATA']) / 'monitorsuite_community_bili_live'
    for pattern in ('*.json', '*.jsonl', '*.sqlite3', '*.pending/*.json', 'events.log'):
        for file in appdata.glob(pattern):
            if file.is_file():
                yield file, 'appdata/monitorsuite_community_bili_live/' + file.relative_to(appdata).as_posix()


def archive_file(archive, file, name, temp=None):
    if file.suffix in ('.db', '.sqlite', '.sqlite3'):
        with closing(sqlite3.connect(file.resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as source, \
                closing(sqlite3.connect(':memory:')) as target:
            source.backup(target)
            archive.writestr(name, target.serialize())
    else:
        archive.write(file, name)


def export_tasks(root):
    # Export definitions only; never change task state. Include tasks whose fixed
    # action points into this suite, including Robin/dashboard watchdogs.
    escaped = str(root).replace("'", "''")
    script = ("$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "$items=@(Get-ScheduledTask | Where-Object { "
              f"($_.Actions | Where-Object {{ ($_.Execute+' '+$_.Arguments+' '+$_.WorkingDirectory).Contains('{escaped}') }}) "
              "} | ForEach-Object { @{name=$_.TaskName;path=$_.TaskPath;state=[string]$_.State;"
              "xml=(Export-ScheduledTask -TaskName $_.TaskName -TaskPath $_.TaskPath)} });"
              "ConvertTo-Json -InputObject $items -Depth 4 -Compress")
    return json.loads(run(['powershell.exe', '-NoProfile', '-Command', script], timeout=90).decode('utf-8-sig'))


def recovery_kit(root, output):
    runtime = root / 'apps/douyin-recorder/.runtime'
    kit = output / 'recovery'
    kit.mkdir()
    shutil.copy2(__file__, kit / 'backup_monitor_suite.py')
    target = kit / 'python'
    target.mkdir()
    for file in runtime.iterdir():
        if file.is_file() and file.suffix in ('.exe', '.dll', '.pyd', '.zip', '._pth'):
            shutil.copy2(file, target / file.name)
    shutil.copytree(runtime / 'Lib/site-packages/Crypto', target / 'Lib/site-packages/Crypto',
                    ignore=shutil.ignore_patterns('__pycache__', 'SelfTest'))
    return kit


def backup(root, destination):
    root, destination = root.resolve(), destination.resolve()
    if destination == root or root in destination.parents:
        raise ValueError('Backup destination must be outside the suite')
    output = destination / dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    output.mkdir(parents=True, exist_ok=False)
    archive_path = output / 'MonitorSuite.msbackup'
    with ArchiveBuffer() as plain:
        bundle = run(['git', '-C', str(root), 'bundle', 'create', '-', '--all'], timeout=120)
        files = dict((name, file) for file, name in (*source_files(root), *state_files(root)))
        tasks = export_tasks(root)
        manifest = dict(created_at=dt.datetime.now().astimezone().isoformat(),
            original_root=str(root), protection='windows-current-user', files=sorted(files),
            tasks=[dict(name=t['name'], path=t['path'], state=t['state']) for t in tasks],
            excluded='raw recordings, dependencies, general logs, transient PID locks and command queues',
            cross_file_consistency='online file-by-file snapshot; each SQLite database uses its backup API')
        with zipfile.ZipFile(plain, 'w', zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            archive.writestr('git/history.bundle', bundle)
            for name, file in files.items():
                archive_file(archive, file, name)
            archive.writestr('git/worktree-status.txt', run(['git', '-C', str(root), 'status', '--porcelain=v1', '-uall']))
            archive.writestr('tasks/definitions.json', json.dumps(tasks, ensure_ascii=False))
            archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        plain.seek(0)
        encrypt_stream(plain, archive_path)
    kit = recovery_kit(root, output)
    # Run verification FROM THE F: RECOVERY KIT, not the original runtime.
    result = json.loads(run([str(kit / 'python/python.exe'), '-B', str(kit / 'backup_monitor_suite.py'),
                             'verify', str(archive_path)], timeout=180).decode('utf-8'))
    (output / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return dict(path=str(archive_path), recovery=str(kit), **result)


def restore(archive_path, destination):
    destination = destination.resolve()
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('Restore destination must be empty; existing files are never overwritten')
    with read_authenticated_archive(archive_path) as plain, zipfile.ZipFile(plain) as archive:
        for item in archive.infolist():
            relative = PurePosixPath(item.filename)
            if relative.is_absolute() or '..' in relative.parts or '\\' in item.filename or ':' in item.filename:
                raise ValueError('Unsafe archive path')
            target = (destination / item.filename).resolve()
            if destination not in target.parents:
                raise ValueError('Unsafe restore target')
        if archive.testzip():
            raise ValueError('Archive integrity check failed')
        destination.mkdir(parents=True, exist_ok=True)
        archive.extractall(destination)
    return destination


def verify(archive_path):
    with read_authenticated_archive(archive_path) as plain, zipfile.ZipFile(plain) as archive:
        if archive.testzip():
            raise ValueError('Archive integrity check failed')
        manifest = json.loads(archive.read('manifest.json'))
        names = set(archive.namelist())
        for name in manifest['files']:
            if name not in names:
                raise ValueError('Missing restored file: ' + name)
        databases = 0
        for file in manifest['files']:
            if PurePosixPath(file).suffix in ('.db', '.sqlite', '.sqlite3'):
                with closing(sqlite3.connect(':memory:')) as db:
                    image = archive.read(file)
                    if image:
                        # An online snapshot may retain WAL header flags; a
                        # deserialized in-memory database has no WAL sidecar.
                        db.deserialize(image[:18] + b'\1\1' + image[20:])
                    if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise ValueError('Restored database check failed')
                databases += 1
        for entry in ('apps/bili-live/bili_live_monitor.py', 'apps/bili-dynamic/bili_dynamic_watch.py',
                      'apps/douyin-recorder/main.py'):
            ast.parse(archive.read('suite/' + entry).decode('utf-8-sig'))
        for entry in ('apps/bili-live/config.json', 'dashboard/runtime/monitor-sources.json'):
            json.loads(archive.read('suite/' + entry).decode('utf-8-sig'))
        with tempfile.TemporaryDirectory(prefix='monitorsuite-git-check-') as folder:
            run(['git', 'init', '-q', folder])
            run(['git', '-C', folder, 'bundle', 'verify', '-'], input=archive.read('git/history.bundle'))
        return dict(verified=True, restored_files=len(manifest['files']), databases_checked=databases,
                    task_definitions=len(manifest['tasks']), git_bundle_verified=True,
                    services_started=False, protection=manifest['protection'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    create = sub.add_parser('backup')
    create.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    create.add_argument('--destination', type=Path, required=True)
    check = sub.add_parser('verify')
    check.add_argument('archive', type=Path)
    extract = sub.add_parser('restore')
    extract.add_argument('archive', type=Path)
    extract.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'backup':
            result = backup(args.root, args.destination)
        elif args.action == 'verify':
            result = verify(args.archive)
        else:
            result = dict(restored_to=str(restore(args.archive, args.destination)), services_started=False)
        print(json.dumps(result, ensure_ascii=True))
    except Exception as error:
        # Do not leak plaintext credentials or subprocess output through errors.
        print(json.dumps(dict(ok=False, error=type(error).__name__,
            message='Backup/restore failed; no running service was changed. Check destination, current Windows account and source files.')))
        raise SystemExit(1)
