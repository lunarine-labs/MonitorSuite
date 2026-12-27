"""Choose one local FFmpeg distribution per recorder, without modifying the user's PATH."""
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time


def _inspect_media_tools(preferred, *, run=subprocess.run, timeout=5):
    ext = ".exe" if os.name == "nt" else ""
    names = ("ffmpeg", "ffprobe")
    folders = [Path(preferred)]
    for name in names:
        found = shutil.which(name)
        if found:
            folders.append(Path(found).parent)
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        folders.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WinGet/Links")
    for folder in dict.fromkeys(folders):
        tools = {name: folder / (name + ext) for name in names}
        if not all(path.is_file() for path in tools.values()):
            continue
        def read(command):
            return run(command, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.decode("utf8", "replace")
        try:
            versions = [read([str(exe), "-version"]).splitlines()[0].split() for exe in tools.values()]
            if any(words[:2] != [name, "version"] for name, words in zip(names, versions)):
                continue
            version = versions[0][2]
            if version != versions[1][2]:
                continue
            protocols = set(read([str(tools['ffmpeg']), "-hide_banner", "-protocols"]).split())
            if not {"https", "http", "file"} <= protocols:
                continue
        except subprocess.TimeoutExpired:
            # Resource contention may delay every tool on this machine. Don't
            # multiply the timeout by the number of PATH entries on startup.
            return dict(paired=False, reason="probe_timeout")
        except (OSError, subprocess.SubprocessError, IndexError):
            continue
        return dict(paired=True, version=version, **{key: str(path.resolve()) for key, path in tools.items()})
    return dict(paired=False, reason="unverified")


def _activate(selected):
    if selected.get("paired"):
        # Read PATH again after an asynchronous probe, preserving other additions.
        folder = Path(selected["ffmpeg"]).parent
        inherited = os.environ.get("PATH", "")
        os.environ["PATH"] = os.pathsep.join([str(folder)] + [
            part for part in inherited.split(os.pathsep) if os.path.normcase(part) != os.path.normcase(str(folder))
        ])
    return selected


def configure_media_tools(preferred, *, run=subprocess.run):
    return _activate(_inspect_media_tools(preferred, run=run))


class MediaTools:
    """Probe once on startup; retry a failed probe off the heartbeat thread."""
    def __init__(self, preferred, *, run=subprocess.run):
        self._preferred = preferred
        self._run = run
        self._selected = configure_media_tools(preferred, run=run)
        self._lock = threading.Lock()
        self._probe = None
        self._result = None
        self._retry_after = 0.0

    def _check(self):
        try:
            result = _inspect_media_tools(self._preferred, run=self._run, timeout=15)
        except Exception:
            result = dict(paired=False, reason="probe_failed")
        with self._lock:
            self._result = result

    def snapshot(self, *, busy):
        with self._lock:
            if not busy and self._result is not None:
                self._selected = _activate(self._result)
                self._result = None
            if (not busy and not self._selected.get("paired") and time.monotonic() >= self._retry_after
                    and (self._probe is None or not self._probe.is_alive())):
                self._retry_after = time.monotonic() + 60
                self._probe = threading.Thread(target=self._check, name="media-probe", daemon=True)
                try:
                    self._probe.start()
                except RuntimeError:
                    self._probe = None
            return dict(self._selected)
