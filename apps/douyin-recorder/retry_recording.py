"""Request a failed finalization retry; the running recorder owns all media work."""
import argparse
import json
from pathlib import Path
import re


def request_retry(directory, job_id):
    if not re.fullmatch(r'[0-9a-f]{32}', job_id):
        raise ValueError('会话编号必须是32位小写十六进制编号')
    directory = Path(directory)
    job = json.loads((directory / (job_id + '.json')).read_text(encoding='utf-8'))
    if job.get('id') != job_id or job.get('status') != 'failed' or job.get('attempts', 0) < 6:
        raise ValueError('只允许重试已达到六次上限的收尾失败会话')
    (directory / (job_id + '.retry')).touch(exist_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session_id')
    args = parser.parse_args()
    try:
        request_retry(Path(__file__).resolve().parent / 'logs' / 'recording_sessions', args.session_id)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'未提交重试：{exc}\n')
    print('已提交；录制器运行时将在约30秒内接收，磁盘空间不足则继续等待。')
