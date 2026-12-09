"""Losslessly assemble compatible recording segments into one tagged MP4."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import math
import re
import shutil
from pathlib import Path
from typing import Iterable
from shared.media_validation import validate_media_file


_COVER_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".avif")
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


def _merge_progress(path: Path, process) -> tuple:
    try:
        stat = path.stat()
        file_progress = (stat.st_size, stat.st_mtime_ns)
    except OSError:
        file_progress = (0, 0)
    try:
        import psutil
    except ImportError:
        return file_progress
    try:
        io = psutil.Process(process.pid).io_counters()
        # faststart relocates existing data without necessarily growing the file.
        return (*file_progress, io.read_bytes, io.write_bytes)
    except (OSError, psutil.Error):
        return file_progress


def run_ffmpeg_with_progress(command: list[str], output: Path, stall_seconds: float = 300):
    """Bound inactivity, not total duration. Only stop this owned child."""
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=errors, creationflags=_NO_WINDOW)
        last_progress = _merge_progress(output, process)
        last_change = time.monotonic()
        try:
            while process.poll() is None:
                progress = _merge_progress(output, process)
                now = time.monotonic()
                if progress != last_progress:
                    last_progress, last_change = progress, now
                elif now - last_change >= stall_seconds:
                    raise subprocess.TimeoutExpired(command[0], stall_seconds)
                time.sleep(1)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        errors.seek(0, os.SEEK_END)
        errors.seek(max(0, errors.tell() - 4096))
        return subprocess.CompletedProcess(command, process.returncode, stderr=errors.read())


def segment_files(output_pattern: str | Path, suffix: str | None = None) -> list[Path]:
    """Return only the numbered files belonging to one FFmpeg segment pattern."""
    pattern = Path(output_pattern)
    stem_prefix = pattern.stem.rsplit("_", 1)[0]
    wanted_suffix = (suffix or pattern.suffix).lower()
    prefix = stem_prefix + "_"
    if not pattern.parent.is_dir():
        return []
    parts = [path for path in pattern.parent.iterdir()
             if path.is_file() and path.suffix.lower() == wanted_suffix
             and path.stem.startswith(prefix) and path.stem[len(prefix):].isascii()
             and path.stem[len(prefix):].isdigit()]
    return sorted(parts, key=lambda path: int(path.stem[len(prefix):]))


def resolve_cover(cover_base: str | Path | None) -> Path | None:
    if not cover_base:
        return None
    base = Path(cover_base)
    if base.suffix.lower() in _COVER_SUFFIXES and base.exists() and base.stat().st_size > 0:
        return base
    for suffix in _COVER_SUFFIXES:
        candidate = base.with_suffix(suffix)
        if candidate.exists() and candidate.stat().st_size > 0:
            return candidate
    return None


def _concat_line(path: Path) -> str:
    escaped = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{escaped}'\n"


def _probe_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        creationflags=_NO_WINDOW,
        encoding='utf-8', errors='replace',
    )
    if result.returncode != 0:
        raise ValueError(f'{path.name}: ffprobe rc={result.returncode}: {result.stderr.strip()[-500:]}')
    try:
        duration = float(json.loads(result.stdout)["format"]["duration"])
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError('invalid duration')
        return duration
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        raise ValueError(f'{path.name}: ffprobe 未返回有效时长: {result.stdout.strip()[-300:]}')


def _merge_compatible_segments(
    segments: Iterable[str | Path],
    output_path: str | Path,
    *,
    title: str = "",
    artist: str = "",
    cover_path: str | Path | None = None,
) -> tuple[bool, str]:
    """Concat compatible FLV/MP4 segments without re-encoding and optionally attach cover art."""
    inputs = [Path(path) for path in segments]
    if not inputs or any(not path.exists() or path.stat().st_size <= 0 for path in inputs):
        return False, "分段文件缺失或为空"

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".partial.mp4")
    concat_file = output.with_suffix(".concat.txt")
    for stale in (temporary, concat_file):
        try:
            stale.unlink()
        except FileNotFoundError:
            pass

    concat_file.write_text("".join(_concat_line(path) for path in inputs), encoding="utf-8")
    cover = resolve_cover(cover_path)
    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        "-f", "concat", "-safe", "0", "-i", str(concat_file),
    ]
    if cover:
        command.extend(["-i", str(cover)])
    command.extend(["-map", "0:v:0", "-map", "0:a:0?", "-c:v:0", "copy", "-c:a", "copy"])
    if cover:
        command.extend([
            "-map", "1:v:0", "-c:v:1", "mjpeg", "-disposition:v:1", "attached_pic",
            "-metadata:s:v:1", "title=直播封面",
            "-metadata:s:v:1", "comment=Cover (front)",
        ])
    if title:
        command.extend(["-metadata", f"title={title}"])
    if artist:
        command.extend(["-metadata", f"artist={artist}"])
    command.extend(["-movflags", "+faststart", "-avoid_negative_ts", "make_zero", str(temporary)])

    try:
        try:
            result = run_ffmpeg_with_progress(command, temporary)
        except subprocess.TimeoutExpired:
            return False, 'FFmpeg 合并连续300秒无文件或磁盘读写进展，已停止本次合并，源文件保留'
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"FFmpeg 合并异常: {type(exc).__name__}: {exc}"
        if result.returncode != 0:
            detail = result.stderr.decode(errors="ignore").strip()[-500:]
            suffix = f": {detail}" if detail else "（进程可能被外部终止）"
            return False, f"FFmpeg 合并失败(rc={result.returncode}){suffix}"

        try:
            merged_duration = _probe_duration(temporary)
            source_duration = sum(_probe_duration(path) for path in inputs)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return False, f'打包时长验收失败: {type(exc).__name__}: {exc}'
        if merged_duration <= 0:
            return False, "合并文件无法读取时长"
        duration_tolerance = max(2.0, source_duration * 0.02)
        if source_duration > 0 and abs(merged_duration - source_duration) > duration_tolerance:
            return False, f"合并时长异常: {merged_duration:.1f}/{source_duration:.1f} 秒"

        joins, elapsed = [], 0.0
        for path in inputs[:-1]:
            elapsed += _probe_duration(path)
            joins.extend((max(0, elapsed - .5), elapsed + .1))
        valid, detail = validate_media_file(temporary, sample_times=joins)
        if not valid:
            return False, f'成品抽查失败，原始分段保留: {detail}'

        os.replace(temporary, output)
        return True, str(output)
    finally:
        try:
            concat_file.unlink()
        except FileNotFoundError:
            pass
        # A failed/interrupted remux is not a playable recording.  Never leave
        # it beside completed files where Explorer or the dashboard can mistake
        # it for the final video.  The original source segments are preserved.
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


# Backward-compatible name used by the Douyin recorder.
def merge_segments_to_mp4(segments, output_path, *, title='', artist='', cover_path=None,
                          partial_output_path=None, reserve_bytes=0):
    """Repair FLV duration headers and short codec switches before lossless assembly."""
    inputs = [Path(path) for path in segments]
    if not inputs or any(not path.is_file() or path.stat().st_size <= 0 for path in inputs):
        return False, '分段文件缺失或为空'
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        source_bytes = sum(path.stat().st_size for path in inputs)
        if reserve_bytes and shutil.disk_usage(output.parent).free < reserve_bytes + source_bytes:
            return False, '打包空间不足：已保留录制空间，等待释放后重试'
        profiles = []
        for path in inputs:
            probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=codec_name,width,height,pix_fmt,profile', '-of', 'json', str(path)],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30,
                creationflags=_NO_WINDOW)
            if probe.returncode:
                raise ValueError(f'{path.name}: 无法识别视频编码')
            stream = json.loads(probe.stdout)['streams'][0]
            profiles.append((stream['codec_name'], stream['width'], stream['height'],
                             stream.get('pix_fmt'), stream.get('profile')))
        reference = profiles[max(range(len(inputs)), key=lambda index: inputs[index].stat().st_size)]
        repair_needed = any(profile != reference for profile in profiles)
        durations = []
        for path in inputs:
            try:
                durations.append(_probe_duration(path))
            except ValueError:
                durations.append(None)
                repair_needed = True
        recovery_allowed = partial_output_path is not None and all(path.suffix.lower() == '.flv' for path in inputs)
        if not repair_needed:
            direct = _merge_compatible_segments(inputs, output, title=title, artist=artist, cover_path=cover_path)
            if direct[0] or not recovery_allowed or not direct[1].startswith(('合并时长异常:', '成品抽查失败')):
                return direct
        if reserve_bytes and shutil.disk_usage(output.parent).free < reserve_bytes + source_bytes * 2:
            return False, '打包空间不足：分段修复需要额外空间，等待释放后重试'
        with tempfile.TemporaryDirectory(prefix='.pack-repair-', dir=output.parent) as workspace:
            prepared = []
            trimmed = False
            for index, (path, profile) in enumerate(zip(inputs, profiles)):
                incompatible = profile != reference
                # Concat interprets packet timestamps in the first input's
                # time base. Do not mix repaired MP4 (1/15360) with FLV (1/1000).
                # Remux every segment to one explicit time base when repairing.
                target = Path(workspace) / f'{index}.mp4'
                command = ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'warning', '-i', str(path),
                           '-map', '0:v:0', '-map', '0:a:0?', '-c:a', 'copy']
                if incompatible:
                    encoder = {'h264': 'libx264', 'hevc': 'libx265'}.get(reference[0])
                    if not encoder:
                        raise ValueError(f'不支持自动统一视频编码: {reference[0]}')
                    command += ['-c:v', encoder, '-threads', '2', '-preset', 'fast', '-crf', '18',
                                '-vf', f'scale={reference[1]}:{reference[2]}', '-pix_fmt', reference[3] or 'yuv420p']
                    if encoder == 'libx265':
                        command += ['-x265-params', 'pools=2:frame-threads=2']
                else:
                    command += ['-c:v', 'copy']
                command += ['-video_track_timescale', '90000', '-avoid_negative_ts', 'make_zero', str(target)]
                result = run_ffmpeg_with_progress(command, target)
                if result.returncode:
                    raise ValueError(f'{path.name}: 分段修复失败: {result.stderr.decode(errors="replace")[-300:]}')
                duration = _probe_duration(target)
                original_duration = durations[index]
                if recovery_allowed:
                    if original_duration is not None and abs(duration - original_duration) > 2:
                        raise ValueError(f'{path.name}: 单段转封装后时长无法确认，保留原片')
                    valid, detail = validate_media_file(target)
                    if not valid:
                        tail = re.search(r': ([\d.]+)s附近(?:解码异常|无可解码媒体)$', detail)
                        if original_duration is None or not tail or float(tail.group(1)) < duration - 5.01 or duration <= 6:
                            raise ValueError(f'{path.name}: 单段存在非尾部异常，保留原片')
                        cut = target.with_name(f'{index}-tail.mp4')
                        for seconds in (2, 3, 5):
                            if reserve_bytes and shutil.disk_usage(output.parent).free < reserve_bytes + target.stat().st_size:
                                return False, '打包空间不足：裁尾修复需要额外空间，等待释放后重试'
                            trim_command = ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'warning',
                                            '-i', str(target), '-t', str(duration - seconds),
                                            '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy',
                                            '-video_track_timescale', '90000', str(cut)]
                            trim_result = run_ffmpeg_with_progress(trim_command, cut)
                            if trim_result.returncode != 0:
                                continue
                            loss = original_duration - _probe_duration(cut)
                            if 0 < loss <= 5 and validate_media_file(cut)[0]:
                                os.replace(cut, target)
                                trimmed = True
                                break
                        else:
                            raise ValueError(f'{path.name}: 小范围裁尾后仍未通过验收')
                prepared.append(target)
            final = Path(partial_output_path) if trimmed else output
            return _merge_compatible_segments(prepared, final, title=title, artist=artist, cover_path=cover_path)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as exc:
        return False, f'分段兼容修复失败，源文件保留: {exc}'


merge_mp4_segments = merge_segments_to_mp4
