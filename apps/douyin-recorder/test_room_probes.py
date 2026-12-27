import unittest
from unittest.mock import patch

from src.recording_runtime import RoomProbes, room_key


class RoomProbeTests(unittest.TestCase):
    def test_activity_is_independent_and_deleted_targets_disappear(self):
        tracker = RoomProbes()
        a, b = room_key('a'), room_key('b')
        with patch('time.time', return_value=100):
            tracker.configure(['a', 'b'])
            tracker.observe('a', True)
            tracker.observe('b', True)
        with patch('time.time', return_value=1100):
            tracker.configure(['a', 'b'])
            tracker.observe('b', True, media=True)
            state = tracker.snapshot()
            self.assertEqual(state[b]['last_success_ts'], 100)
            self.assertTrue(state[a]['stale'])
            self.assertFalse(state[b]['stale'])
            tracker.observe('a', True)
            self.assertFalse(tracker.snapshot()[a]['stale'])
            for _ in range(5):
                tracker.observe('a', False)
                tracker.observe('b', True)
            self.assertTrue(tracker.snapshot()[a]['stale'])
            tracker.configure(['b'])
            tracker.observe('a', False)
            self.assertEqual(list(tracker.snapshot()), [b])
