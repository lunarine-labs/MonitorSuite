import sys
from pathlib import Path
import tempfile
import unittest
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2])]
from src.feishu_outbox import FeishuOutbox
from src.recording_runtime import RoomEventStore
from shared.live_alert_queue import LiveAlertQueue
from test_recording_lifecycle import main_function


class FeishuRetryTests(unittest.TestCase):
    def test_reboot_retries_only_failed_destination_and_no_repeat_robin(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'outbox.db'
            credentials = lambda: {'webhook_url': 'https://example.invalid/one,https://example.invalid/two'}
            sender = mock.Mock(side_effect=[{'success': ['ok'], 'error': []}, {'success': [], 'error': ['failed']}])
            robin = mock.Mock()
            queue = FeishuOutbox(path, credentials, sender, robin, warn=lambda _: None)
            self.assertTrue(queue.enqueue('test', 'body'))
            queue.flush()
            self.assertEqual(queue.store.pending_count(), 1)
            with queue.store._connect() as conn:
                conn.execute('UPDATE relay_outbox SET available_at=0')
            sender.reset_mock(side_effect=True)
            sender.return_value = {'success': ['ok'], 'error': []}
            restarted = FeishuOutbox(path, credentials, sender, robin)
            restarted.flush()
            self.assertEqual(restarted.store.pending_count(), 0)
            sender.assert_called_once()
            self.assertEqual(sender.call_args.kwargs['webhook_url'], 'https://example.invalid/two')
            self.assertFalse(sender.call_args.kwargs['publish_robin'])
            robin.assert_called_once()

    def test_live_start_survives_enqueue_error_and_restart_per_channel(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / 'starts.db'
            rooms = RoomEventStore(root / 'rooms.json', root / 'events.jsonl')
            url = 'https://live.douyin.com/test'
            rooms.update(url, '主播', active=True)
            target = mock.Mock()
            target.targets.return_value = {'original': {}}
            delivery = mock.Mock(return_value=True)
            queue = LiveAlertQueue(db, delivery, lambda _: None)
            env = dict(PUSH_CHANNELS=('FEISHU',), live_status_push='FEISHU', feishu_outbox=target,
                       room_event_store=rooms, live_alerts=queue)
            submit = main_function('enqueue_live_start', env)
            with mock.patch.object(queue, '_database', side_effect=OSError('disk busy')):
                submit(url, 'fixture', '开播', 'body')
            event = rooms.live_event_id(url)
            queue = LiveAlertQueue(db, delivery, lambda _: None)
            queue.flush()
            self.assertEqual([call.args[0]['event_id'] for call in delivery.call_args_list], [event, event])
            self.assertEqual({call.args[0]['channel'] for call in delivery.call_args_list},
                             {'Robin', 'FEISHU:original'})
            restored = RoomEventStore(root / 'rooms.json', root / 'events.jsonl')
            restored.update(url, '主播', active=True)
            env.update(room_event_store=restored, live_alerts=queue)
            submit(url, 'fixture', '开播', 'body')
            queue.flush()
            self.assertEqual(delivery.call_count, 2)
            restored.update(url, '主播', active=False)
            restored.update(url, '主播', active=True)
            self.assertNotEqual(restored.live_event_id(url), event)

    def test_removed_target_not_redirected_and_exhausted_jobs_do_not_block_new(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = {'webhook_url': 'https://example.invalid/old'}
            sender = mock.Mock(return_value={'success': ['ok'], 'error': []})
            queue = FeishuOutbox(Path(temp) / 'outbox.db', lambda: cfg, sender, mock.Mock(), warn=lambda _: None)
            queue.enqueue('old', 'body')
            cfg['webhook_url'] = 'https://example.invalid/new'
            queue.flush()
            sender.assert_not_called()
            with queue.store._connect() as conn:
                conn.execute('UPDATE relay_outbox SET attempts=12, available_at=0')
            queue.enqueue('new', 'body')
            queue.flush()
            sender.assert_called_once()
            self.assertEqual(sender.call_args.kwargs['title'], 'new')


if __name__ == '__main__':
    unittest.main()
