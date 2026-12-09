# -*- coding: utf-8 -*-
"""Headless launcher for DouyinLiveRecorder.
Redirects stdout/stderr to log file so pythonw.exe doesn't crash on print()."""
import sys
import os
import atexit
import json
import time
import uuid

script_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, script_dir)

log_dir = os.path.join(script_dir, 'logs')
os.makedirs(log_dir, exist_ok=True)
main_lock_path = os.path.join(log_dir, 'dlr_main.lock')
main_lease_path = os.path.join(log_dir, 'dlr_main_lease.json')
main_lock_handle = open(main_lock_path, 'a+b')
main_lock_handle.seek(0, os.SEEK_END)
if main_lock_handle.tell() == 0:
    main_lock_handle.write(b'\0')
    main_lock_handle.flush()
main_lock_handle.seek(0)
try:
    if os.name == 'nt':
        import msvcrt
        msvcrt.locking(main_lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(main_lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    main_lock_handle.close()
    raise SystemExit(0)


def release_main_lock():
    try:
        main_lock_handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(main_lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(main_lock_handle.fileno(), fcntl.LOCK_UN)
    except (OSError, ValueError):
        pass
    try:
        main_lock_handle.close()
    except OSError:
        pass


atexit.register(release_main_lock)
instance_id = uuid.uuid4().hex
process_started_at = time.time()
lease_tmp_path = f'{main_lease_path}.{os.getpid()}.tmp'
with open(lease_tmp_path, 'w', encoding='utf-8') as lease_file:
    json.dump({
        'instance_id': instance_id,
        'pid': os.getpid(),
        'process_started_at': process_started_at,
    }, lease_file, ensure_ascii=False, indent=2)
    lease_file.flush()
    os.fsync(lease_file.fileno())
os.replace(lease_tmp_path, main_lease_path)
os.environ['DLR_MAIN_LOCK_HELD'] = '1'
os.environ['DLR_INSTANCE_ID'] = instance_id
os.environ['DLR_PROCESS_STARTED_AT'] = repr(process_started_at)

# Keep print/stdout output separate from Loguru's rotating streamget.log. On
# Windows, holding that same file open prevented Loguru from rotating it.
log_path = os.path.join(log_dir, 'streamget.stdout.log')

# This log had no rotation at all. Together with main.display_info() reprinting a
# full screen every 5s it grew ~15MB/day, and a full disk trips the "space below
# limit -> sys.exit(-1)" branch that the watchdog then restarts into a loop.
# display_info() now only prints on change; roll the file here so old runs expire.
_MAX_LOG_BYTES = 5 * 1024 * 1024
try:
    if os.path.exists(log_path) and os.path.getsize(log_path) > _MAX_LOG_BYTES:
        for _index in range(2, 0, -1):
            _older = f'{log_path}.{_index}'
            if os.path.exists(_older):
                os.replace(_older, f'{log_path}.{_index + 1}')
        os.replace(log_path, f'{log_path}.1')
except OSError:
    pass

# Open log file and redirect
log_f = open(log_path, 'a', encoding='utf-8', buffering=1)
sys.stdout = log_f
sys.stderr = log_f
os.environ['DLR_HEADLESS'] = '1'

# Now import and run main
from main import *
