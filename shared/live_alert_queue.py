"""Persist live notifications per channel before doing network I/O."""
import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .robin_relay_outbox import RelayOutbox


class _LiveStore(RelayOutbox):
    def defer(self, key, delay):
        with self._connect() as conn:
            conn.execute("UPDATE relay_outbox SET available_at=? WHERE event_id=? AND status='pending'",
                         (time.time() + delay, key))

    def resolve_end(self, session_id, channel):
        """Only the worker for this channel decides between an end and a recap."""
        start = session_id + ':' + channel
        end = session_id + ':end:' + channel
        with self._connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT payload_json FROM relay_outbox WHERE event_id=?', (end,)).fetchone()
            if row is None:
                return None
            payload = json.loads(row[0])
            cancelled = conn.execute(
                "UPDATE relay_outbox SET status='delivered', delivered_at=? WHERE event_id=? AND status='pending'",
                (time.time(), start))
            if cancelled.rowcount:
                payload['kind'] = 'missed'
                payload['title'] = payload['missed_title']
                conn.execute('UPDATE relay_outbox SET payload_json=? WHERE event_id=?',
                             (json.dumps(payload, ensure_ascii=False), end))
            return payload


class LiveAlertQueue:
    def __init__(self, path, deliver, warn, *, inspect_start=None, trace=None):
        self.path = Path(path)
        self.deliver = deliver
        self.warn = warn
        self.store = None
        self.deferred = {}
        self.lock = threading.Lock()
        self.inspect_start = inspect_start
        self.trace = trace
        self.wakes = {lane: threading.Event() for lane in (False, True)}
        self.lane_locks = {lane: threading.Lock() for lane in self.wakes}
        self.stopping = threading.Event()
        self.workers = []

    def _database(self):
        if self.store is None:
            self.store = _LiveStore(self.path)
        return self.store

    def submit(self, event_id, payload, channels):
        """A replay of the same event only adds channels still missing."""
        durable = True
        with self.lock:
            for channel in channels:
                key = event_id + ':' + channel
                item = dict(payload, channel=channel, event_id=event_id)
                if self.trace:
                    self.trace(item, 'notification_queue_submit')
                try:
                    self._database().enqueue(key, item)
                except Exception as exc:
                    self.deferred[key] = item
                    self.warn(f'开播提醒写入队列失败，等待重试: {type(exc).__name__}')
                    try:
                        folder = self.path.with_suffix('.pending')
                        folder.mkdir(parents=True, exist_ok=True)
                        target = folder / (hashlib.sha256(key.encode()).hexdigest() + '.json')
                        tmp = target.with_suffix('.tmp')
                        with tmp.open('w', encoding='utf-8') as handle:
                            json.dump([key, item], handle, ensure_ascii=False)
                            handle.flush()
                            os.fsync(handle.fileno())
                        os.replace(tmp, target)
                    except OSError as error:
                        durable = False
                        self.warn(f'备用文件也无法写入，已保留内存待办: {type(error).__name__}')
        for wake in self.wakes.values():
            wake.set()
        return durable

    def finish_session(self, session_id, payload, channels):
        self.submit(session_id + ':end', dict(payload, kind='end', session_id=session_id), channels)

    def _restore(self):
        with self.lock:
            store = self._database()
            for key, item in list(self.deferred.items()):
                store.enqueue(key, item)
                del self.deferred[key]
            for path in self.path.with_suffix('.pending').glob('*.json'):
                try:
                    key, item = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError) as exc:
                    self.warn(f'备用提醒读取失败，保留 {path.name}: {type(exc).__name__}')
                    continue
                store.enqueue(key, item)
                path.unlink()
        return store

    def _flush_lane(self, robin_lane):
        # Serial per lane, including a start already in flight when an end arrives.
        with self.lane_locks[robin_lane]:
            store = self._restore()
            waiting_for_check = False
            for row in store.due(robin_lane=robin_lane):
                item = row['payload']
                if item.get('session_id'):
                    item = store.resolve_end(item['session_id'], item['channel'])
                elif self.inspect_start and item.get('kind', 'start') == 'start':
                    event_id, channel = item['event_id'], item['channel']
                    if store.get(event_id + ':end:' + channel):
                        store.resolve_end(event_id, channel)
                        continue
                    observation = self.inspect_start(item)
                    if observation is False:
                        store.mark_delivered(row['event_id'])
                        continue
                    if observation is None:
                        # Wait for the first authoritative check after a restart.
                        # Yield the front of the queue to other rooms meanwhile.
                        waiting_for_check = True
                        store.defer(row['event_id'], 2)
                        continue
                    if isinstance(observation, dict):
                        self.finish_session(event_id, observation, [channel])
                        store.resolve_end(event_id, channel)
                        continue
                try:
                    if self.trace:
                        self.trace(item, 'notification_attempt')
                    accepted = self.deliver(item)
                except Exception as exc:
                    self.warn(f'直播提醒投递失败: {type(exc).__name__}')
                    accepted = False
                if accepted:
                    store.mark_delivered(row['event_id'])
                    if self.trace:
                        self.trace(item, 'notification_accepted')
                else:
                    store.mark_failed(row['event_id'], '通道尚未确认')
            if not robin_lane:
                store.prune_delivered()
            return waiting_for_check

    def flush(self):
        """Run one pass on both lanes (also used by offline recovery tests)."""
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self._flush_lane, self.wakes))

    def _run(self, lane):
        wake = self.wakes[lane]
        while not self.stopping.is_set():
            wake.clear()
            waiting = False
            try:
                waiting = self._flush_lane(lane)
            except Exception as exc:
                self.warn(f'直播提醒队列稍后重试: {type(exc).__name__}')
            wake.wait(2 if waiting else 15)

    def start(self):
        if self.workers:
            return
        for lane, name in ((True, 'robin'), (False, 'other')):
            worker = threading.Thread(target=self._run, args=(lane,), name='live-alert-' + name, daemon=True)
            self.workers.append(worker)
            worker.start()

    def stop(self):
        self.stopping.set()
        for wake in self.wakes.values():
            wake.set()
        for worker in self.workers:
            worker.join()
