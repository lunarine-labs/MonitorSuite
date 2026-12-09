from unittest.mock import Mock, patch

import bili_dynamic_watch as watch


def _process(command, cwd):
    process = Mock()
    process.cmdline.return_value = command
    process.cwd.return_value = str(cwd)
    return process


def test_reused_unrelated_pid_does_not_block_start(tmp_path):
    lock_path = tmp_path / "bili_watch.lock"
    lock_path.write_text("12345", encoding="utf-8")
    unrelated = _process(["python.exe", "other_script.py"], tmp_path)

    with patch.object(watch.psutil, "Process", return_value=unrelated), \
         patch.object(watch.os, "getpid", return_value=67890), \
         patch.object(watch.time, "sleep", return_value=None):
        lock = watch._SingleInstance(lock_path)
        assert lock.acquire() is True

    assert lock_path.read_text(encoding="utf-8") == "67890"


def test_real_monitor_pid_still_blocks_duplicate(tmp_path):
    lock_path = tmp_path / "bili_watch.lock"
    lock_path.write_text("12345", encoding="utf-8")
    script = watch.Path(watch.__file__).resolve()
    monitor = _process(["pythonw.exe", str(script)], script.parent)

    with patch.object(watch.psutil, "Process", return_value=monitor), \
         patch.object(watch.os, "getpid", return_value=67890):
        lock = watch._SingleInstance(lock_path)
        assert lock.acquire() is False

    assert lock_path.read_text(encoding="utf-8") == "12345"


def test_release_does_not_delete_another_instance_lock(tmp_path):
    lock_path = tmp_path / "bili_watch.lock"
    lock = watch._SingleInstance(lock_path)
    lock.pid = 12345
    lock_path.write_text("67890", encoding="utf-8")

    lock.release()

    assert lock_path.read_text(encoding="utf-8") == "67890"
