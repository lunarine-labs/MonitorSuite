"""Per-destination Feishu retries. Credentials stay in live configuration."""
import hashlib
import threading
import uuid

from shared.robin_relay_outbox import RelayOutbox


class FeishuOutbox:
    def __init__(self, path, credentials, sender, robin, warn=print, *, trace=None):
        self.store = RelayOutbox(path)
        self.credentials = credentials
        self.sender = sender
        self.robin = robin
        self.warn = warn
        self.trace = trace
        self.wake = threading.Event()
        self.worker = None

    def targets(self):
        cfg = dict(self.credentials())
        webhooks = [url.strip() for url in cfg.get('webhook_url', '').replace('，', ',').split(',') if url.strip()]
        if webhooks:
            destinations = [dict(cfg, webhook_url=url) for url in webhooks]
        elif cfg.get('app_id') and cfg.get('app_secret') and cfg.get('chat_id'):
            destinations = [dict(cfg, webhook_url='')]
        else:
            destinations = []
        return {hashlib.sha256((item.get('webhook_url') or
                                item['app_id'] + ':' + item['chat_id']).encode()).hexdigest(): item
                for item in destinations}

    def enqueue_target(self, event_id, target, title, content):
        self.store.enqueue(event_id + ':' + target[:12],
                           {'title': title, 'content': content, 'target': target})
        self.wake.set()
        return True

    def enqueue(self, title, content, *, event_id=None, event_type=None, publish_robin=True):
        event_id = event_id or 'douyin-feishu:' + uuid.uuid4().hex
        targets = self.targets()
        if not targets:
            self.warn('飞书未配置，通知未进入飞书队列')
        for target in targets:
            self.enqueue_target(event_id, target, title, content)
        # Retry Feishu independently: never create a fresh Robin alert for each retry.
        robin_accepted = None
        if publish_robin:
            robin_accepted = self.robin(title, content, 'douyin-live', event_id=event_id,
                                        event_type=event_type)
        self.wake.set()
        return bool(targets) or bool(robin_accepted)

    def flush(self):
        targets = self.targets()
        for row in self.store.due(max_attempts=12):
            payload = row['payload']
            try:
                cfg = targets.get(payload['target'])
                if not cfg:
                    raise RuntimeError('原通知目标已移除或尚未配置，未转发给其他目标')
                result = self.sender(**cfg, title=payload['title'], content=payload['content'], publish_robin=False)
                if not result.get('success') or result.get('error'):
                    raise RuntimeError('飞书未确认发送成功')
                self.store.mark_delivered(row['event_id'])
                if self.trace:
                    self.trace(row['event_id'].rsplit(':', 1)[0], 'notification_remote_ack',
                               channel='FEISHU')
            except Exception as exc:
                # Do not persist request exceptions containing credential URLs.
                self.store.mark_failed(row['event_id'], type(exc).__name__ + ': 飞书投递未确认',
                                       base_delay=60, max_delay=900)
                self.warn(f"飞书通知投递失败（第 {row['attempts'] + 1}/12 次），消息保留在本地队列")
        self.store.prune_delivered()

    def start(self):
        if self.worker and self.worker.is_alive():
            return

        def loop():
            while True:
                self.wake.clear()
                try:
                    self.flush()
                except Exception as exc:
                    self.warn(f'飞书队列暂不可用，将重试: {type(exc).__name__}')
                self.wake.wait(30)

        self.worker = threading.Thread(target=loop, daemon=True, name='feishu-outbox')
        self.worker.start()
