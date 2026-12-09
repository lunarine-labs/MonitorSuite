import tempfile
import unittest
from pathlib import Path
from shared.watchdog_alert_queue import stage_alert, refill_alerts


class WatchdogAlertQueueTests(unittest.TestCase):
    def test_overflow_preserves_oldest_and_coalesces_same_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'overflow.sqlite3'
            state = dict(pending_alerts=[], last_alert_keys={})
            for n in range(21):
                stage_alert(state, f'alert {n}', str(n), path)
            stage_alert(state, 'updated alert 20', '20', path)
            self.assertEqual(len(state['pending_alerts']), 20)
            self.assertEqual(state['pending_alerts'][0]['key'], '0')
            self.assertEqual(state['alert_overflow_pending'], 1)
            self.assertEqual(state['alert_overflow_total'], 2)
            state['pending_alerts'].pop(0)
            refill_alerts(state, path, lambda _: True)
            self.assertEqual(state['pending_alerts'][-1]['key'], '20')
            self.assertEqual(state['pending_alerts'][-1]['occurrences'], 2)
            self.assertEqual(state['alert_overflow_pending'], 0)

    def test_failed_json_save_keeps_spool_and_does_not_deliver_unsaved_transfer(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'overflow.sqlite3'
            state = dict(pending_alerts=[], last_alert_keys={})
            stage_alert(state, 'only copy', 'key', path, limit=0)
            refill_alerts(state, path, lambda _: False)
            self.assertEqual(state['pending_alerts'], [])
            refill_alerts(state, path, lambda _: True)
            self.assertEqual(state['pending_alerts'][0]['text'], 'only copy')

