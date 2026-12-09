"""Read live stage journals and Robin acknowledgements without changing runtime files."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3


def read_trace(path):
    for suffix in ('.3', '.2', '.1', ''):
        try:
            with path.with_name(path.name + suffix).open(encoding='utf-8') as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                        if isinstance(row, dict) and {'event', 'stage', 'ts'} <= row.keys():
                            yield row
                    except ValueError:
                        continue
        except FileNotFoundError:
            continue


def relay_ack(path, event):
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1) as conn:
            row = conn.execute("SELECT delivered_at FROM relay_outbox WHERE event_id=? AND status='delivered'",
                               (event,)).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description='查看开播、通知和写入各阶段时间')
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--event', help='按完整事件 ID 查看，旁路观测可用 bili-shadow:<房间号>')
    parser.add_argument('--root', type=Path, default=root, help='运行中的 MonitorSuite 目录')
    parser.add_argument('--bili-state', type=Path, default=Path(os.environ.get('APPDATA', '.')) /
                        'monitorsuite_community_bili_live', help='B 站心跳和时间日志所在目录')
    args = parser.parse_args()
    events = defaultdict(list)
    for trace_path in (args.bili_state / 'live_timings.jsonl',
                       args.root / 'apps/douyin-recorder/logs/live_timings.jsonl'):
        for row in read_trace(trace_path):
            if not args.event or args.event == row['event']:
                events[row['event']].append(row)
    ranked = sorted(events, key=lambda key: max(row['ts'] for row in events[key]), reverse=True)
    if not ranked:
        print('没有可用的时间记录。')
    for event in ranked[:max(1, args.limit)]:
        rows = events[event]
        if any(row.get('channel') == 'Robin' and row['stage'] == 'notification_handoff' for row in rows):
            ack = relay_ack(args.root / 'var/robin-relay-outbox.sqlite3', event)
            if ack is not None:
                rows.append(dict(stage='notification_remote_ack', ts=ack, channel='Robin'))
        rows.sort(key=lambda row: row['ts'])
        detected = next((row for row in rows if row['stage'] == 'detected'), None)
        base = detected['ts'] if detected else rows[0]['ts']
        print(f'\n{event}')
        if detected and detected.get('platform_start_ts') is not None:
            print(f'平台开播 → 首次检测 {base - detected["platform_start_ts"]:.2f} 秒')
        for row in rows:
            detail = ' '.join(f'{k}={v}' for k, v in row.items()
                              if k not in ('ts', 'stage', 'platform', 'event', 'platform_start_ts'))
            stamp = datetime.fromtimestamp(row['ts']).astimezone().isoformat(timespec='milliseconds')
            print(f'{stamp}  {row["ts"] - base:+8.2f}s  {row["stage"]}  {detail}')


if __name__ == '__main__':
    main()
