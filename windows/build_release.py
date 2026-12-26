"""Build and verify a Windows release from the approved committed inventories."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
import zipfile

from release_policy import ROOT, THIRD_PARTY_NOTICE_NAMES, check_paths, inventory, scan


CLIENT_TYPES = {".js", ".mjs", ".css", ".png", ".jpg", ".webp", ".svg", ".woff2", ".woff", ".ttf", ".mp3", ".flac", ".txt"}


def stage_files(staging, files, allowed):
    for name in allowed:
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[name])


def regular_files(root):
    """Fail on unreadable paths, including Windows paths that is_file silently skips."""
    def propagate(error):
        raise error

    for parent, dirs, names in os.walk(root, onerror=propagate):
        dirs.sort()
        for name in dirs:
            folder = Path(parent) / name
            if folder.is_symlink() or (os.name == "nt" and folder.is_junction()):
                raise ValueError(f"unexpected directory link: {folder}")
        for name in sorted(names):
            file = Path(parent) / name
            if stat.S_ISREG(file.stat(follow_symlinks=False).st_mode):
                yield file
            elif root.name != "node_modules":
                raise ValueError(f"non-regular generated file: {file}")


def generated_files(build):
    dashboard = build / "dashboard"
    dist = dashboard / "dist"
    for file in regular_files(dist):
        relative = file.relative_to(dist)
        if relative.parts[0] == "server" and file.suffix in {".js", ".mjs", ".css"} and not any(part.startswith(".") for part in relative.parts):
            yield "dashboard/dist/" + relative.as_posix(), file
        elif relative.parts[0] == "client" and file.suffix in CLIENT_TYPES and not any(part.startswith(".") for part in relative.parts):
            yield "dashboard/dist/" + relative.as_posix(), file
    modules = dashboard / "node_modules"
    for file in regular_files(modules):
        if file.name.lower().split(".")[0] in THIRD_PARTY_NOTICE_NAMES:
            yield "third-party-notices/npm/" + file.relative_to(modules).as_posix(), file


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_archive(zip_path, expected):
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        check_paths(names)
        if set(names) != set(expected):
            raise ValueError("ZIP members differ from the staging manifest")
        for entry in archive.infolist():
            if entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError(f"non-regular ZIP entry: {entry.filename}")
            data = archive.read(entry)
            if sha(data) != expected[entry.filename]:
                raise ValueError(f"ZIP content mismatch: {entry.filename}")
            scan(entry.filename, data)


def make_zip(destination):
    if destination.exists():
        raise SystemExit(f"Output already exists: {destination.name}")
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT).strip():
        raise SystemExit("Commit the intended source files before building the release.")
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise SystemExit("Install Node.js 24+ to build the Windows package.")

    files, runtime = inventory()
    environment = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("VITE_", "NEXT_PUBLIC_", "MONITORSUITE_", "CLOUDFLARE_", "WRANGLER_", "HUB_"))}
    environment["WRANGLER_SEND_METRICS"] = "false"
    # npm files can exceed MAX_PATH in a nested TEMP directory. Use
    # extended paths for Python I/O (including TemporaryDirectory cleanup),
    # but give npm.cmd a normal drive path as its working directory.
    parent = Path(tempfile.gettempdir()).resolve()
    extended = os.name == "nt" and len(parent.drive) == 2
    prefix = "\\\\?\\" if extended else ""
    with tempfile.TemporaryDirectory(prefix="ms-build-", dir=prefix + str(parent)) as work:
        build = Path(work) / "build"
        staging = Path(work) / "staging"
        stage_files(build, files, [name for name in files if name.startswith("dashboard/")])
        dashboard = build / "dashboard"
        npm_cwd = str(dashboard).removeprefix(prefix)
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=npm_cwd, env=environment, check=True)
        subprocess.run([npm, "run", "build"], cwd=npm_cwd, env=environment, check=True)
        stage_files(staging, files, runtime)
        for name, file in generated_files(build):
            target = staging / name
            if target.exists() or file.is_symlink():
                raise ValueError(f"invalid generated file: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
        if not (staging / "dashboard/dist/server/index.js").is_file():
            raise SystemExit("Web build did not produce its server entrypoint.")

        manifest = {}
        members = sorted(regular_files(staging))
        check_paths([file.relative_to(staging).as_posix() for file in members])
        candidate = Path(work) / "candidate.zip"
        with zipfile.ZipFile(candidate, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for file in members:
                name = "MonitorSuite/" + file.relative_to(staging).as_posix()
                manifest[name] = sha(file.read_bytes())
                archive.write(file, name)
        verify_archive(candidate, manifest)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with candidate.open("rb") as source, destination.open("xb") as target:
            shutil.copyfileobj(source, target)
        verify_archive(destination, manifest)
        with destination.open("rb") as package:
            print(f"{destination.name}  SHA-256 {hashlib.file_digest(package, 'sha256').hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--check-source", action="store_true")
    args = parser.parse_args()
    if args.check_source and args.output is None:
        files, runtime = inventory()
        print(f"Approved source: {len(files)}; approved Windows source inputs: {len(runtime)}")
    elif not args.check_source and args.output is not None:
        make_zip(args.output.resolve())
    else:
        parser.error("specify either an output path or --check-source")
