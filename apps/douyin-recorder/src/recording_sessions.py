"""Persistent capture/finalization jobs, independent of dashboard room state.

One manifest per FFmpeg attempt. Only completed jobs may delete source media;
pending jobs survive restarts and are handled by one bounded-concurrency worker.
"""
from __future__ import annotations

import copy
import json
import os
import threading
import time
import uuid
from pathlib import Path

from .recording_runtime import atomic_write_json, output_files


def file_signature(path):
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns]


def package_metadata(result):
    """Only paths returned by a successful, verified media finalizer qualify."""
    if not isinstance(result, (str, Path)):
        return {}
    output = Path(result)
    signature = file_signature(output)
    if not output.is_file() or output.is_symlink() or signature[0] <= 0:
        raise OSError('验收后成品不可用，保留原始分段')
    return dict(output_path=str(output), output_signature=signature,
                output_bytes=signature[0], output_role='package',
                tail_recovered=output.stem.endswith(('_尾部恢复', '_尾部恢复_最多裁去5秒')))


def cleanup_verified_sources(job):
    """Match both sides of a completed package before honoring delete_origin."""
    if (job.get('retain_source') or not job.get('delete_origin') or not job.get('package_requested')
            or job.get('save_type') != 'TS' or job.get('status') != 'completed'):
        return
    originals = job.get('_cleanup_inputs')
    if not originals or not job.get('output_path') or not job.get('output_signature'):
        return
    output = Path(job['output_path'])
    sources = output_files(job['output_pattern'])
    if output.suffix.lower() != '.mp4' or {str(p) for p in sources} != set(originals):
        raise OSError('分段集发生变化，已取消清理')

    def unchanged(path, signature):
        return path.is_file() and not path.is_symlink() and signature[0] > 0 and file_signature(path) == signature

    if not all(p.suffix.lower() == '.ts' and unchanged(p, originals[str(p)]) for p in sources):
        raise OSError('分段发生变化，已取消清理')
    for path in sources:
        if not unchanged(output, job['output_signature']) or not unchanged(path, originals[str(path)]):
            raise OSError('成品或分段发生变化，已停止清理')
        path.unlink()


def prepared_output(source, entry):
    """Reuse only the exact input/output pair previously accepted by media QA."""
    try:
        target = Path(entry['output'])
        if (entry.get('status') == 'ready' and entry['source_signature'] == file_signature(source)
                and entry['output_signature'] == file_signature(target)):
            return str(target)
    except (OSError, KeyError, TypeError):
        pass
    return None


class RecordingSessions:
    def __init__(self, directory, warn=lambda message: None, on_failed=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.warn = warn
        self.on_failed = on_failed
        self.lock = threading.RLock()
        self.jobs = {}
        self.wake = threading.Event()
        self.worker = None
        self.inherited_writers = set()
        self.deferred_finishes = {}
        for path in self.directory.glob('*.json'):
            try:
                job = json.loads(path.read_text(encoding='utf-8'))
                if job.get('id') == path.stem and job.get('output_pattern'):
                    self.jobs[job['id']] = job
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                warn(f'录制会话读取失败，保留原文件 {path.name}: {exc}')

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(list(self.jobs.values()))

    def update(self, job_id, **changes):
        with self.lock:
            job = dict(self.jobs[job_id], **changes, updated_at=time.time())
            atomic_write_json(self.directory / f'{job_id}.json', job)
            self.jobs[job_id] = job
            return copy.deepcopy(job)

    def begin(self, output_pattern, save_type, **metadata):
        job_id = uuid.uuid4().hex
        job = dict(metadata, id=job_id, output_pattern=str(output_pattern),
                   save_type=save_type, status='recording', owner_pid=os.getpid(),
                   writer_pid=0, writer_created=0, attempts=0, created_at=time.time())
        with self.lock:
            atomic_write_json(self.directory / f'{job_id}.json', job)
            self.jobs[job_id] = job
        return job_id

    def finish(self, job_id, reason='ended', *, defer_on_error=False, **metadata):
        interrupted = reason in ('interrupted', 'legacy_interrupted', 'stalled', 'network_error', 'ffmpeg_error', 'timestamp_error')
        changes = dict(metadata, status='pending', stop_reason=reason, next_attempt=0)
        with self.lock:
            job = self.jobs[job_id]
            if job.get('package_requested') and '%' in job['output_pattern']:
                known = list(job.get('prepared_segments') or {})
                try:
                    known.extend(output_files(job['output_pattern']))
                except OSError as exc:
                    interrupted = True
                    self.warn(f'结束时无法核对分段清单，保留原片: {type(exc).__name__}')
                numbers = [Path(path).stem.rsplit('_', 1)[-1] for path in known]
                changes['last_segment'] = max([job.get('last_segment', -1)] +
                                              [int(n) for n in numbers if n.isascii() and n.isdigit()])
            if interrupted:
                changes['retain_source'] = True
            self._save_capture_outcome(job_id, changes, defer_on_error)
        self.wake.set()

    def fail_capture(self, job_id, detail, **metadata):
        changes = dict(metadata, status='failed', last_error=detail,
                       retain_source=True, stop_reason='media_invalid')
        with self.lock:
            self._save_capture_outcome(job_id, changes, True)
        self.wake.set()

    def _save_capture_outcome(self, job_id, changes, defer_on_error):
        try:
            self.update(job_id, **changes)
        except OSError as exc:
            if not defer_on_error:
                raise
            # The writer is closed. Preserve the intended transition until disk I/O recovers.
            self.deferred_finishes[job_id] = dict(changes, retain_source=True)
            self.warn(f'录制收尾状态暂未写入，将自动重试（保留源文件）: {type(exc).__name__}')

    def import_legacy(self, rooms):
        """Adopt pre-manifest interrupted rooms once; never rescan arbitrary media."""
        known = {job['output_pattern'] for job in self.snapshot()}
        imported = 0
        for room in rooms:
            pattern = room.get('recording_output_pattern')
            if not room.get('recording') or not pattern or pattern in known:
                continue
            job_id = self.begin(pattern, room.get('recording_save_type', ''),
                                anchor_name=room.get('anchor_name', '抖音主播'),
                                room_url=room.get('url', ''),
                                title=room.get('recording_live_title', ''),
                                cover_base=room.get('recording_cover_base', ''),
                                package_requested=room.get('recording_package_requested', False),
                                delete_origin=room.get('recording_delete_origin', False))
            self.finish(job_id, 'legacy_interrupted')
            known.add(pattern)
            imported += 1
        return imported

    def recover(self, writer_alive):
        recovered = 0
        for job in self.snapshot():
            if job['status'] not in ('recording', 'processing'):
                continue
            if writer_alive(job):
                self.inherited_writers.add(job['id'])
            else:
                self.finish(job['id'], 'interrupted')
                recovered += 1
        return recovered

    def run_pending(self, finalize, can_finalize=lambda job: True, cleanup=lambda job: None):
        with self.lock:
            for job_id, changes in list(self.deferred_finishes.items()):
                try:
                    self.update(job_id, **changes)
                except OSError:
                    continue
                del self.deferred_finishes[job_id]
        for job_id in tuple(self.inherited_writers):
            job = self.jobs[job_id]
            if job['status'] not in ('recording', 'processing'):
                self.inherited_writers.discard(job_id)
            elif not writer_alive(job):
                self.finish(job_id, 'interrupted')
                self.inherited_writers.discard(job_id)
        for job in self.snapshot():
            if job['status'] == 'processing' and job['id'] not in self.inherited_writers:
                # A previous pass may have lost the result write. This is the
                # only finalizer; no conversion from that pass is still running.
                try:
                    self.finish(job['id'], 'interrupted')
                except OSError:
                    continue
                job = self.jobs[job['id']]
            retry = self.directory / (job['id'] + '.retry')
            if job['status'] == 'failed' and job.get('attempts', 0) >= 6 and retry.exists():
                job = self.update(job['id'], status='pending', attempts=0,
                                  next_attempt=0, failure_notified=False,
                                  retry_generation=job.get('retry_generation', 0) + 1)
                retry.unlink(missing_ok=True)
            elif retry.exists():
                retry.unlink(missing_ok=True)  # Never retry an active/completed capture.
            if job['status'] == 'failed':
                self._notify_failure(job)
            if job['status'] != 'pending' or time.time() < job.get('next_attempt', 0):
                continue
            try:
                if not can_finalize(job):
                    continue  # Low disk is not a failed attempt; wait for space.
                job = self.update(job['id'], status='processing', attempts=job.get('attempts', 0) + 1)
                # Capture exactly which closed files entered this attempt. Never
                # let cleanup discover and delete new segments after publication.
                originals = {}
                if (job.get('delete_origin') and job.get('package_requested')
                        and job.get('save_type') == 'TS' and not job.get('retain_source')):
                    originals = {str(path): file_signature(path) for path in output_files(job['output_pattern'])}
                result = finalize(job)
                if not result:
                    raise RuntimeError('媒体验收或打包失败，原始文件保留')
                # Persist completion BEFORE removing anything. Reboot during
                # cleanup may leave redundant raw files, never a lost recording.
                metadata = package_metadata(result)
                job = self.update(job['id'], status='completed', last_error='', completed_at=time.time(), **metadata)
            except Exception as exc:
                attempts = job.get('attempts', 0)
                job = self.update(job['id'], status='pending' if attempts < 6 else 'failed',
                            next_attempt=time.time() + min(300 * 2 ** min(attempts, 4), 3600),
                            last_error=str(exc)[:500])
                outcome = '将自动重试' if attempts < 6 else '已停止自动重试，原始文件保留，请人工处理或提交重试'
                self.warn(f"[{job.get('anchor_name', '抖音主播')}] 录制收尾失败，{outcome}: {exc}")
                self._notify_failure(job)
                continue
            try:
                cleanup(dict(job, _cleanup_inputs=originals))
            except OSError as exc:
                self.warn(f'录制已完成，清理原始分段失败（保留文件）: {exc}')

    def prepare_closed_segments(self, convert, can_finalize=lambda job: True):
        """One closed segment per worker tick; never touch the newest/open TS.

        Shares the finalizer thread, so live capture never waits for remux/QA and
        a session's final merge cannot race its own background conversion.
        """
        for job in self.snapshot():
            if (job['status'] != 'recording' or job['save_type'].upper() != 'TS'
                    or not job.get('package_requested') or '%' not in job['output_pattern']):
                continue
            sources = output_files(job['output_pattern'])
            if sources:
                latest = int(sources[-1].stem.rsplit('_', 1)[1])
                if latest > job.get('last_segment', -1):
                    with self.lock:
                        latest = max(latest, self.jobs[job['id']].get('last_segment', -1))
                        self.update(job['id'], last_segment=latest)
            if not can_finalize(job):
                continue
            entries = dict(job.get('prepared_segments') or {})
            for source in sources[:-1]:
                key = str(source)
                entry = entries.get(key, {})
                if prepared_output(source, entry) or time.time() < entry.get('next_attempt', 0):
                    continue
                try:
                    before = file_signature(source)
                    output = convert(str(source))
                    if not output or file_signature(source) != before:
                        raise RuntimeError('分段验收失败或源文件仍在变化')
                    entries[key] = dict(status='ready', output=output, source_signature=before,
                                        output_signature=file_signature(output))
                except Exception:
                    # Keep going on later ticks; one bad segment must not starve
                    # all following segments or repeatedly hammer FFmpeg.
                    entries[key] = dict(status='failed', next_attempt=time.time() + 600)
                    self.warn(f'[{job.get("anchor_name", "抖音主播")}] 已关闭分段暂未通过验收，原片保留: {source.name}')
                self.update(job['id'], prepared_segments=entries)
                return

    def _notify_failure(self, job):
        if (job['status'] != 'failed' or job.get('attempts', 0) < 6
                or job.get('failure_notified') or self.on_failed is None):
            return
        try:
            self.on_failed(copy.deepcopy(job))
            self.update(job['id'], failure_notified=True)
        except Exception as exc:
            self.warn(f'收尾失败通知入队失败，将重试: {type(exc).__name__}')

    def start(self, finalize, can_finalize=lambda job: True, cleanup=lambda job: None, prepare=None):
        if self.worker and self.worker.is_alive():
            return

        def loop():
            while True:
                self.wake.clear()
                try:
                    self.run_pending(finalize, can_finalize, cleanup)
                    if prepare:
                        self.prepare_closed_segments(prepare, can_finalize)
                except Exception as exc:
                    self.warn(f'录制收尾队列异常，将自动重试: {exc}')
                self.wake.wait(30)

        self.worker = threading.Thread(target=loop, daemon=True, name='recording-finalizer')
        self.worker.start()


def writer_alive(job):
    import psutil
    try:
        pid = int(job.get('writer_pid') or 0)
        if pid <= 0:
            return False
        process = psutil.Process(pid)
        return (abs(process.create_time() - float(job.get('writer_created') or 0)) < 1
                and str(job['output_pattern']) in process.cmdline())
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True  # Cannot establish ownership: do not touch its output.
    except (ValueError, TypeError):
        return False
