"""Move only verified, completed Bilibili originals to an independent archive."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared.recording_packager import _probe_duration
from shared.media_validation import validate_media_file


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def file_signature(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def verified_copy(source, target):
    checksum = digest(source)
    if not target.exists():
        with tempfile.NamedTemporaryFile(prefix=target.name + '.', suffix='.partial',
                                         dir=target.parent, delete=False) as dst:
            temporary = Path(dst.name)
            try:
                with source.open("rb") as src:
                    shutil.copyfileobj(src, dst, length=4 * 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            except BaseException:
                dst.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            if digest(temporary) != checksum:
                raise ValueError("复制后校验不一致")
            temporary.rename(target)
        finally:
            temporary.unlink(missing_ok=True)
    if target.is_symlink() or digest(target) != checksum:
        raise ValueError("归档副本和原路径不一致")
    return checksum


def replace_manifest(manifest, session):
    temporary = manifest.with_suffix(".archive.tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(session, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(manifest)


def archive_session(record_dir, manifest, archive_root, minimum_age, apply=False, move_finished_mp4=False):
    before = manifest.read_bytes()
    session = json.loads(before)
    package = session.get("package") or {}
    if session.get("status") != "completed" or package.get("status") != "completed" or package.get("missing_segments"):
        return "跳过：未验收为完整成品", 0
    if session.get("session_id") != manifest.stem or not re.fullmatch(r"[0-9A-Za-z_-]+", manifest.stem):
        return "跳过：会话编号无效", 0
    ended = datetime.fromisoformat(session["ended_at"])
    if (datetime.now().astimezone() - ended).total_seconds() < minimum_age * 86400:
        return "跳过：仍在原片保留期内", 0
    original_archive = package.get("source_archive")
    destination = archive_root / manifest.stem
    output = Path(package.get("output_path") or "").resolve()
    archived_output = package.get("finished_mp4_archive") or {}
    on_record_disk = output.parent == record_dir
    known_archived = output.parent == destination and archived_output.get("path") == str(output)
    if (not on_record_disk and not known_archived) or output.suffix.lower() != ".mp4" or not output.is_file():
        return "跳过：无法在已核准目录找到成品", 0
    if move_finished_mp4:
        output_source = output if on_record_disk else Path(archived_output["original_path"])
        if output_source.parent != record_dir or output_source.suffix.lower() != ".mp4" or not output_source.is_file():
            return "成品已迁移或旧副本不存在", 0
        size = output_source.stat().st_size
        if not apply:
            return "待迁移完整 MP4，原始 FLV 留在原盘", size
        if record_dir.anchor.casefold() == archive_root.anchor.casefold() or shutil.disk_usage(archive_root).free < size + 5 * 1024 ** 3:
            return "跳过：独立归档卷不可用或空间不足", 0
        target = destination / output_source.name
        signature = file_signature(output_source)
        if not validate_media_file(output_source)[0]:
            return "跳过：成品未通过播放抽查", 0
        destination.mkdir(parents=True, exist_ok=True)
        if destination.resolve() != destination:
            return "跳过：归档目标是链接", 0
        checksum = verified_copy(output_source, target)
        if manifest.read_bytes() != before or file_signature(output_source) != signature:
            return "跳过：迁移期间成品或清单发生变化，保留两份", 0
        package["output_path"] = str(target)
        package["finished_mp4_archive"] = {"original_path": str(output_source), "path": str(target), "sha256": checksum}
        replace_manifest(manifest, session)
        output_source.unlink()
        return "完整 MP4 已移到独立盘，原始 FLV 仍在", size
    sources = []
    for segment in session.get("segments") or []:
        raw = Path(segment["path"])
        source = raw.resolve()
        stats = segment.get("integrity") or {}
        if package.get("empty_end_attempt") == str(raw) and stats.get("byte_size") == 0:
            continue
        if source.parent != record_dir or source.suffix.lower() != ".flv" or raw.is_symlink():
            return "跳过：原片路径不在录制目录", 0
        if not source.is_file():
            if original_archive and (destination / source.name).is_file():
                continue
            return "跳过：有原片缺失", 0
        if stats.get("status") != "ok" or source.stat().st_size != stats.get("byte_size"):
            return "跳过：原片大小与清单不一致", 0
        sources.append(source)
    if not sources:
        return "原片已归档或无可归档文件", 0
    total = sum(source.stat().st_size for source in sources)
    if not apply:
        return "待验收并归档", total
    if record_dir.anchor.casefold() == archive_root.anchor.casefold() or shutil.disk_usage(archive_root).free < total + 5 * 1024 ** 3:
        return "跳过：独立归档卷不可用或空间不足", 0
    if not original_archive:
        expected = sum(_probe_duration(source) for source in sources)
        if abs(_probe_duration(output) - expected) > 2:
            return "跳过：成品和原片总时长不一致", 0
        signature = file_signature(output)
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0
        checked = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "4", "-i", str(output),
             "-map", "0:V:0", "-map", "0:a?", "-enc_time_base:v", "-1", "-f", "null", "-"],
            capture_output=True, timeout=7200, creationflags=flags,
        )
        if checked.returncode or checked.stderr or file_signature(output) != signature:
            return "跳过：成品未通过完整解码或验收期间发生变化", 0
    else:
        if Path(original_archive["directory"]).resolve() != destination or tuple(original_archive["output_signature"]) != file_signature(output):
            return "跳过：成品或归档位置与已校验记录不同", 0
        signature = file_signature(output)
    destination.mkdir(parents=True, exist_ok=True)
    if destination.resolve() != destination:
        return "跳过：归档目标是链接", 0

    archived = dict((original_archive or {}).get("files") or {})
    source_signatures = {}
    for source in sources:
        source_signatures[source] = file_signature(source)
        target = destination / source.name
        archived[source.name] = verified_copy(source, target)

    if (manifest.read_bytes() != before or file_signature(output) != signature
            or any(file_signature(source) != source_signatures[source] for source in sources)):
        return "跳过：归档期间有文件发生变化，保留原片", 0
    package["source_archive"] = {
        "directory": str(destination), "files": archived, "output_signature": signature,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    replace_manifest(manifest, session)
    for source in sources:
        source.unlink()
    return "验收通过，原片已移到归档盘", total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record-dir", type=Path, required=True)
    parser.add_argument("--archive-dir", type=Path, required=True)
    parser.add_argument("--minimum-days", type=int, default=7)
    parser.add_argument("--session", action="append")
    parser.add_argument("--move-finished-mp4", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    record = args.record_dir.resolve(strict=True)
    archive = args.archive_dir.resolve(strict=True)
    for manifest in sorted((record / ".sessions").glob("*.json")):
        if not args.session or manifest.stem in args.session:
            try:
                message, size = archive_session(record, manifest, archive, max(7, args.minimum_days),
                                                args.apply, args.move_finished_mp4)
            except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
                message, size = f"归档未完成（{type(exc).__name__}），请保留并核对现有副本", 0
            print(f"{manifest.stem}  {message}  {size / 1024 ** 3:.2f} GiB", flush=True)


if __name__ == "__main__":
    main()
