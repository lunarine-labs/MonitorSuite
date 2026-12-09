"""Bounded media QA shared by capture validation and final packaging."""
import json
import math
import os
import subprocess
from pathlib import Path

FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


def _number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def validate_media_file(path, require_video=True, sample_times=(), thorough=True):
    """Check track ends and decode start/middle/tail plus requested joins.

    This is sampling, not a promise of frame-by-frame completeness. Explicit
    audio-only recordings validate audio, never demand a video track.
    """
    path = Path(path)
    try:
        probe = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries',
             'format=duration:stream=codec_type,duration,start_time:stream_disposition=attached_pic',
             '-of', 'json', str(path)], capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=30, creationflags=FLAGS)
        if probe.returncode:
            return False, f'{path.name}: ffprobe 无法读取媒体'
        info = json.loads(probe.stdout)
        streams = [s for s in info.get('streams', []) if not s.get('disposition', {}).get('attached_pic')]
        expected = 'video' if require_video else 'audio'
        selected = next((s for s in streams if s.get('codec_type') == expected), None)
        if not selected:
            return False, f'{path.name}: 缺少{expected}流'
        duration = _number(info.get('format', {}).get('duration'))
        if duration is None or duration <= 0:
            return False, f'{path.name}: 无有效媒体时长'
        if require_video and thorough:
            ends = {}
            for stream in streams:
                length = _number(stream.get('duration'))
                if length is not None:
                    ends[stream['codec_type']] = (_number(stream.get('start_time')) or 0) + length
            tolerance = max(2.0, min(5.0, duration * .005))
            if 'video' in ends and 'audio' in ends and abs(ends['video'] - ends['audio']) > tolerance:
                return False, f'{path.name}: 音视频结束时间异常，视频{ends["video"]:.2f}s/音频{ends["audio"]:.2f}s'
        times = sorted(set([0.0, max(0.0, duration / 2 - .5), max(0.0, duration - 1.0)] +
                           [max(0.0, min(duration - .1, float(t))) for t in sample_times]))
        if not thorough:
            times = [0.0]
        for point in times:
            # TS has no MP4-style seek index. Decode a bounded pre-roll rather
            # than starting on a dependent B-frame and reporting false damage.
            fast_seek = max(0.0, point - 10) if point > 30 else 0.0
            command = ['ffmpeg', '-hide_banner', '-v', 'error', '-threads', '2']
            if fast_seek:
                command += ['-ss', str(fast_seek)]
            command += ['-i', str(path), '-ss', str(point - fast_seek), '-t', '1', '-map',
                       '0:v:0' if require_video else '0:a:0',
                       '-an' if require_video else '-vn']
            if require_video:
                # The null muxer's default encoder time base can round VFR
                # timestamps onto the same tick and emit false DTS errors.
                # Preserve the input precision; real decoder errors still fail.
                command += ['-enc_time_base:v', 'demux']
            command += ['-progress', 'pipe:1', '-f', 'null', '-']
            decoded = subprocess.run(command, capture_output=True, timeout=45, creationflags=FLAGS)
            # FFmpeg sometimes exits zero despite decoder errors: stderr matters.
            errors = decoded.stderr.decode(errors='replace').strip()
            if fast_seek:
                # Missing pre-seek reference pictures are expected before the
                # next keyframe; all other decoder errors still fail validation.
                errors = '\n'.join(line for line in errors.splitlines()
                                   if 'co located POCs unavailable' not in line
                                   and 'Last message repeated' not in line).strip()
            if decoded.returncode or errors:
                return False, f'{path.name}: {point:.2f}s附近解码异常'
            progress = decoded.stdout.decode(errors='replace').splitlines()
            if require_video:
                frames = [int(row.split('=', 1)[1]) for row in progress if row.startswith('frame=')]
                produced = bool(frames and max(frames) > 0)
            else:
                values = [_number(row.split('=', 1)[1]) for row in progress if row.startswith('out_time_us=')]
                produced = any(value is not None and value > 0 for value in values)
            if not produced:
                return False, f'{path.name}: {point:.2f}s附近无可解码媒体'
        return True, f'{path.name}: 轨道与{len(times)}处解码抽查通过'
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        return False, f'{path.name}: 媒体验收失败({type(exc).__name__})'
