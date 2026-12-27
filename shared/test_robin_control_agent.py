from __future__ import annotations

import subprocess
import json
import tempfile
from datetime import datetime, timezone
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import robin_control_agent as agent


class RobinControlRecordingGuardTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell regression')
    def test_restart_reads_chinese_heartbeat_as_utf8(self):
        with tempfile.TemporaryDirectory() as directory:
            health = Path(directory) / 'apps/douyin-recorder/logs/dlr_health.json'
            health.parent.mkdir(parents=True)
            health.write_text(json.dumps({'pid': 42, 'last_heartbeat_ts': 123.5,
                                         'title': '什么情况！！', 'anchor': '示例主播'},
                                        ensure_ascii=False), encoding='utf-8')
            restart = str(agent.RESTART_SCRIPT).replace("'", "''")
            root = directory.replace("'", "''")
            script = f"""
$ast=[System.Management.Automation.Language.Parser]::ParseFile('{restart}',[ref]$null,[ref]$null)
$fn=$ast.Find({{param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-ServiceHeartbeat'}},$true)
Invoke-Expression $fn.Extent.Text
$ServiceId='douyin_live'; $suiteRoot='{root}'; $spec=@{{}}
Get-ServiceHeartbeat | ConvertTo-Json -Compress
"""
            result = agent._powershell(script)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['ProcessId'], 42)

    def test_failed_local_ack_is_retried_next_poll(self):
        state = {'actionId': 'audit-action', 'occurredAt': datetime.now(timezone.utc).isoformat()}
        with (mock.patch.object(agent, 'LOCAL_ACK_REQUEST') as local_file,
              mock.patch.object(agent, '_last_cloud_ack_id', ''),
              mock.patch.object(agent, '_request', return_value={'state': state}),
              mock.patch.object(agent, '_local_post', side_effect=[OSError('offline'), None]) as post):
            local_file.exists.return_value = False
            with self.assertRaises(OSError):
                agent._sync_notification_actions()
            self.assertEqual(agent._last_cloud_ack_id, '')
            agent._sync_notification_actions()
            agent._sync_notification_actions()
            self.assertEqual(post.call_count, 2)
            self.assertEqual(agent._last_cloud_ack_id, 'audit-action')

    def test_agent_restart_does_not_replay_a_completed_web_ack(self):
        with tempfile.TemporaryDirectory() as temp:
            request = Path(temp) / "ack.json"
            cutoff = "2026-12-05T12:34:00Z"
            request.write_text(json.dumps({"actionId": "fixture", "occurredAt": cutoff}), encoding="utf-8")
            with (mock.patch.object(agent, "LOCAL_ACK_REQUEST", request),
                  mock.patch.object(agent, "_last_local_ack_id", ""),
                  mock.patch.object(agent, "_request", return_value={"acknowledged": True}) as send):
                agent._sync_notification_actions()
                agent._last_local_ack_id = ""
                agent._sync_notification_actions()
                writes = [call for call in send.call_args_list if call.args[0] == "POST"]
                self.assertEqual(len(writes), 1)
                self.assertEqual(writes[0].args[2]["through"], cutoff)

    def test_consuming_one_local_command_preserves_the_next(self):
        with tempfile.TemporaryDirectory() as temp:
            slot = Path(temp) / "command.json"
            def publish(command_id):
                slot.write_text(json.dumps({"commandId": command_id, "action": "resume_all"}), encoding="utf-8")
            def execute(action):
                publish("second")
                return True, "ok"
            publish("first")
            with (mock.patch.object(agent, "CONTROL_COMMAND_FILE", slot),
                  mock.patch.object(agent, "_run_local_control", side_effect=execute),
                  mock.patch.object(agent, "_write_control_state"),
                  mock.patch.object(agent, "_task_states", return_value={"fixture": "Running"})):
                agent._poll_local_control()
            self.assertEqual(json.loads(slot.read_text())["commandId"], "second")

    def test_result_retry_does_not_repeat_action(self):
        with tempfile.TemporaryDirectory() as temp:
            command = {"id": "fixture", "action": "restart_bili_dynamic"}
            responses = [{"commands": [command]}, {}, OSError("offline"),
                         {"completed": True}, {"commands": []}]
            with (mock.patch.object(agent, "RESULT_DIR", Path(temp)),
                  mock.patch.object(agent, "_request", side_effect=responses),
                  mock.patch.object(agent, "_run_action", return_value=(True, "ok")) as run):
                with self.assertRaises(OSError):
                    agent._poll_commands()
                self.assertTrue((Path(temp) / "fixture.json").exists())
                agent._poll_commands()
                self.assertFalse((Path(temp) / "fixture.json").exists())
                run.assert_called_once()

    def test_local_action_and_remote_action_cannot_overlap(self):
        with tempfile.TemporaryDirectory() as temp:
            command = {"id": "fixture", "action": "resume_all"}
            with (agent._control_busy, mock.patch.object(agent, "RESULT_DIR", Path(temp)),
                  mock.patch.object(agent, "_request", return_value={"commands": [command]}) as request,
                  mock.patch.object(agent, "_run_action") as run):
                agent._poll_commands()
                self.assertEqual(request.call_count, 1)
                run.assert_not_called()

    def test_scheduler_timeout_or_malformed_output_does_not_imply_idle_or_paused(self):
        names = agent.MAIN_TASKS + agent.WATCHDOG_TASKS
        for result in (subprocess.TimeoutExpired('powershell', 12),
                       subprocess.CompletedProcess([], 0, stdout='{bad json'),
                       subprocess.CompletedProcess([], 1, stdout='[]')):
            with (self.subTest(result=result), mock.patch.object(agent, '_com_task_rows', side_effect=ImportError),
                  mock.patch.object(agent, '_powershell', side_effect=[result]) as ps):
                tasks = agent._task_states()
                self.assertEqual(tasks, {name: 'Unknown' for name in names})
                self.assertEqual(agent._control_mode(tasks), 'mixed')
                self.assertEqual(ps.call_args.kwargs['timeout'], 12)
                self.assertIn('Schedule.Service', ps.call_args.args[0])

    def test_scheduler_maps_states_and_treats_ambiguous_responses_as_unknown(self):
        names = agent.MAIN_TASKS + agent.WATCHDOG_TASKS
        rows = [dict(name=name, state=n) for name, n in zip(names, (4, 3, 2, 1, -1, 4))]
        rows.extend([dict(name='foreign', state=4), dict(name=names[-1], state=4)])
        with mock.patch.object(agent, '_com_task_rows', return_value=rows):
            tasks = agent._task_states()
            self.assertEqual(list(tasks.values()), ['Running','Ready','Queued','Disabled','Missing','Unknown'])
            self.assertEqual(agent._control_mode(tasks), 'mixed')

    def test_slow_scheduler_never_creates_two_workers_or_reuses_old_results(self):
        import threading
        release = threading.Event()
        def block(names):
            release.wait(3)
            return [dict(name=n, state=4) for n in names]
        with mock.patch.object(agent, '_com_task_rows', side_effect=block) as read:
            try:
                self.assertEqual(agent._control_mode(agent._task_states(timeout=.05)), 'mixed')
                self.assertEqual(agent._control_mode(agent._task_states(timeout=.05)), 'mixed')
                read.assert_called_once()
            finally:
                release.set()
            self.assertEqual(agent._control_mode(agent._task_states()), 'active')
            self.assertEqual(read.call_count, 2)

    def test_heartbeat_failure_does_not_starve_notifications_and_retries_independently(self):
        due, errors = {}, {}
        with (mock.patch.object(agent.time, 'monotonic', return_value=10) as clock,
              mock.patch.object(agent, '_heartbeat', side_effect=[OSError('unavailable'), None]) as heartbeat,
              mock.patch.object(agent, '_poll_commands') as commands,
              mock.patch.object(agent, '_sync_notification_actions') as sync):
            agent._run_due(due, errors)
            self.assertIn('heartbeat', errors)
            clock.return_value = 15
            agent._run_due(due, errors)
            heartbeat.assert_called_once()
            commands.assert_called_once()
            self.assertEqual(sync.call_count, 2)
            self.assertIn('heartbeat', errors)
            clock.return_value = 40
            agent._run_due(due, errors)
            self.assertFalse(errors)
            self.assertEqual(heartbeat.call_count, 2)
            self.assertEqual(sync.call_count, 3)

    def test_live_restart_is_blocked_before_task_control(self) -> None:
        with (
            mock.patch.object(agent, "_recording_guard", return_value=(False, "正在录制")) as guard,
            mock.patch.object(agent, "_powershell") as powershell,
        ):
            success, message = agent._run_action("restart_bili_live")

        self.assertFalse(success)
        self.assertEqual(message, "正在录制")
        guard.assert_called_once_with("bili_live")
        powershell.assert_not_called()

    def test_dynamic_restart_does_not_check_unrelated_recording(self) -> None:
        completed = subprocess.CompletedProcess([], 0, stdout='{"ok":true,"verifiedPid":123}', stderr="")
        with (
            mock.patch.object(agent, "_recording_guard") as guard,
            mock.patch.object(agent, "_powershell", return_value=completed) as powershell,
        ):
            success, _ = agent._run_action("restart_bili_dynamic")

        self.assertTrue(success)
        guard.assert_not_called()
        powershell.assert_called_once()
        env = powershell.call_args.kwargs["env"]
        self.assertEqual(env["MONITORSUITE_CONTROL_SCRIPT"], str(agent.RESTART_SCRIPT))
        self.assertEqual(env["MONITORSUITE_CONTROL_ARGUMENT"], "bili_dynamic")
        self.assertNotIn(str(agent.RESTART_SCRIPT), powershell.call_args.args[0])

    def test_recording_state_changes_after_preview(self):
        with mock.patch.object(agent, '_recording_guard', return_value=(True, 'idle')):
            for code, reason in ((73, '录制已开始'), (74, '无法确认录制空闲')):
                completed = subprocess.CompletedProcess([], code, stdout='', stderr='private path')
                with mock.patch.object(agent, '_powershell', return_value=completed):
                    ok, message = agent._run_action('restart_bili_live')
                self.assertFalse(ok)
                self.assertIn(reason, message)
                self.assertNotIn(completed.stderr, message)

    def test_task_command_success_without_heartbeat_confirmation_is_failure(self):
        completed = subprocess.CompletedProcess([], 0, stdout='', stderr='')
        with mock.patch.object(agent, '_recording_guard', return_value=(True, 'idle')), \
             mock.patch.object(agent, '_powershell', return_value=completed):
            ok, message = agent._run_action('restart_douyin')
        self.assertFalse(ok)
        self.assertIn('心跳', message)


if __name__ == "__main__":
    unittest.main()
