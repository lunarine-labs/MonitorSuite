"""Policies shared by the clean source gate and the Windows packager."""
from hashlib import sha256
from io import BytesIO
import json
import re
import subprocess
import tarfile
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ("windows/community-source.txt", "windows/windows-release.txt")
REQUIRED = {
    "LICENSE", "LICENSE-MIT.txt", "NOTICE.md", "README.md", "README.en.md", "RELEASE.md",
    "Start-MonitorSuite.cmd", "Install-MonitorSuite.cmd", "Stop-MonitorSuite.cmd",
    "Check-Status.cmd", "Uninstall-MonitorSuite.cmd", "Login-Bilibili.cmd",
    "windows/MonitorSuite.ps1", "windows/Run-Task.ps1",
    "dashboard/package.json", "dashboard/package-lock.json", "dashboard/.openai/hosting.json",
    "dashboard/app/page.tsx", "dashboard/app/v2/page.tsx",
    "dashboard/runtime/web-server.mjs", "dashboard/runtime/monitor-server.mjs",
    "dashboard/runtime/hub-supervisor.mjs", "dashboard/runtime/annual-report-store.mjs",
    "dashboard/runtime/monitor-sources.json", "dashboard/public/robin-pet-line.png",
    "dashboard/release-assets/background-music.flac", "dashboard/.env.example",
    "apps/bili-dynamic/config.yaml.example", "apps/bili-dynamic/bili_dynamic_watch.py",
    "apps/bili-dynamic/watchdog.py", "apps/bili-live/bili_live_monitor.py",
    "apps/bili-live/live_monitor_watchdog.py", "apps/douyin-recorder/start_headless.py",
    "apps/douyin-recorder/dlr_watchdog.py", "apps/douyin-recorder/src/javascript/taobao-sign.js",
    "apps/twitch-live/twitch_monitor.py", "apps/twitch-live/twitch_watchdog.py",
    "apps/twitch-live/config.example.json", "shared/robin_control_agent.py",
    "shared/check-recording-idle.ps1", "tools/login_bilibili_qr.py",
    "shared/community-tasks.ps1", "shared/media_runtime.py", "dashboard/app/signal-sync.ts",
    "apps/douyin-recorder/LICENSE", "apps/douyin-recorder/src/javascript/LICENSE-CryptoJS.txt",
    "dashboard/public/fonts/OFL-VT323.txt", "dashboard/public/fonts/OFL-GreatVibes.txt",
    "extensions/edge-live-guard/install.ps1", "extensions/edge-live-guard/native_host.py",
    "extensions/edge-live-guard/native-host.cmd",
} | {f"apps/{app}/requirements.txt" for app in ("bili-dynamic", "bili-live", "douyin-recorder", "twitch-live")}
EXCLUDED = {
    *(f"apps/bili-dynamic/{name}" for name in (
        "grab.js", "login.js", "config.js", "utils.js", "package.json", "package-lock.json",
        "migrate_sessions.py",
    )),
    "dashboard/scripts/decrypt-ncm.mjs", "apps/bili-dynamic/config.yaml",
    "apps/bili-live/config.json", "apps/twitch-live/config.json",
}
PRIVATE_PREFIXES = ("apps/bili-dynamic/annual_report/", "apps/codex-reset-watch/")
PRIVATE_DIRS = {".git", ".runtime", ".venv", "node_modules", ".browser-data", ".auth", "private-assets",
                "__pycache__", "data", "logs", "var", "recordings", "downloads", "backups", "dependencies"}
PRIVATE_FILES = {".auth-state.json", "runtime.json", "cookies.json", "config_report.yaml",
                 "config_report.local.yaml", "vinext-server.json", "url_config.ini", "storage-state.json"}
WINDOWS_RESERVED = re.compile(r"(?i)(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)")
SECRET = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_[a-zA-Z0-9_]{35,}|"
    rb"gh[pousr]_[a-zA-Z0-9]{30,}|sk-(?:proj-)?[a-zA-Z0-9_-]{24,}|AKIA[A-Z0-9]{16}|"
    rb"xox[baprs]-[a-zA-Z0-9-]{24,}|eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}|"
    rb"https?://(?:open\.feishu\.cn/open-apis/bot/v2/hook/[\w-]{20,}|"
    rb"discord\.com/api/webhooks/\d+/[\w-]{20,}|hooks\.slack\.com/services/T\w+/B\w+/\w+)|"
    rb"(?:SESSDATA|ttwid|sessionid|WBPSESS)=[a-zA-Z0-9%_-]{26,}", re.IGNORECASE)
PERSONAL_PATH = re.compile(
    rb"(?<![A-Za-z0-9])(?:[a-z]:[/\\]+(?:Users|Documents and Settings)[/\\]+|"
    rb"(?<![A-Za-z0-9:/._-])/(?:home|Users)/(?!\{)|[a-z]:[/\\]+MonitorSuite[/\\]|S-1-5-21-(?:\d+-){2,}\d+)",
    re.IGNORECASE)
PRIVATE_HOST = re.compile(rb"https?://[^\s\"'<>/]+\.(?:trycloudflare\.com|workers\.dev|pages\.dev|vercel\.app)", re.IGNORECASE)
EMAIL = re.compile(rb"\b[A-Za-z0-9_.+%-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")
SAFE_EMAIL_DOMAINS = {b"example.com", b"example.invalid", b"example.test", b"example.hk",
                      b"users.noreply.github.com"}
# Preserve the upstream font author's attribution, including contact metadata.
FONT_DIGESTS = {'VT323-Regular.ttf': 'cf4de751ada78ceac033dbe16a687742939995b77bc2a052ae17a4957958594d', 'signoff-greatvibes.ttf': '8d509802186f1b51572531ecf313e8098f9a5bfdfaca93f0c9b34467f9982d15'}
THIRD_PARTY_NOTICE_NAMES = {"license", "licence", "copying", "notice", "thirdpartynotices", "third-party-notices"}


def checked_path(name):
    segments = name.split("/")
    if any(not part or part in (".", "..") or part[-1] in ". " or WINDOWS_RESERVED.match(part)
           or re.search(r'[<>:"\\|?*\x00-\x1f]', part) for part in segments):
        raise ValueError(f"invalid archive path: {name!r}")
    return PurePosixPath(name)


def check_paths(paths):
    seen = set()
    for name in paths:
        checked_path(name)
        folded = name.casefold()
        if folded in seen:
            raise ValueError(f"duplicate or case collision: {name}")
        seen.add(folded)


def check_source_path(name):
    path = checked_path(name)
    if (name in EXCLUDED or name.startswith(PRIVATE_PREFIXES)
            or PRIVATE_DIRS.intersection(part.casefold() for part in path.parts[:-1])
            or path.name.casefold() in PRIVATE_FILES
            or (path.name.startswith(".env") and path.name != ".env.example")
            or path.suffix.casefold() in {".log", ".sqlite", ".sqlite3", ".db", ".ncm", ".key", ".pfx", ".pem",
                                          ".zip", ".7z", ".rar", ".exe", ".dll"}):
        raise ValueError(f"out-of-scope source path: {name}")


def scan(name, data):
    findings = []
    for label, pattern in (("possible credential", SECRET), ("personal path or SID", PERSONAL_PATH),
                           ("deployment hostname", PRIVATE_HOST)):
        # /api/admin/users and Bilibili's public /users endpoint are normal route paths.
        filtered = re.sub(rb"/(?:api/admin|api/v\d+|user|v\d+)/users/", b"/public-route/", data) if label == "personal path or SID" else data
        if pattern.search(filtered):
            findings.append(label)
    if name.endswith((".png", ".jpg", ".jpeg", ".webp")):
        # Embedded EXIF, XMP and IPTC require a separate metadata review before release.
        if re.search(rb"Exif\x00\x00|eXIf|EXIF|XML:com\.adobe\.xmp|http://ns\.adobe\.com/xap/|Photoshop 3\.0\x00", data):
            findings.append("image metadata")
    else:
        scope = name.removeprefix("MonitorSuite/")
        font = scope.removeprefix("dashboard/public/fonts/") if scope.startswith("dashboard/public/fonts/") else scope.removeprefix("dashboard/dist/client/fonts/")
        is_notice = (PurePosixPath(name).name.lower().split(".")[0] in THIRD_PARTY_NOTICE_NAMES
                     or "/fonts/OFL-" in name or scope.startswith("third-party-notices/npm/")
                     or (font in FONT_DIGESTS and sha256(data).hexdigest() == FONT_DIGESTS[font]))
        if not is_notice and any(m.group().lower().split(b"@")[1] not in SAFE_EMAIL_DOMAINS
                                 and not re.fullmatch(rb"\d+[wh]\.(?:webp|png|jpg)", m.group().lower().split(b"@")[1])
                                 for m in EMAIL.finditer(data)):
            findings.append("email requires review")
    if findings:
        raise ValueError(f"{name}: {', '.join(findings)}")


def check_windows_path(name):
    # Windows extraction is case-insensitive. Match the exclusions the same way.
    name = name.casefold()
    path = checked_path(name)
    if (name.startswith(("services/", ".github/"))
            or name in {"tools/run_offline_tests.py", "windows/build_release.py", "windows/release_policy.py"}
            or name in {"apps/douyin-recorder/demo.py", "apps/douyin-recorder/index.html"}
            or {"test", "tests", "fixtures", "examples"}.intersection(path.parts)
            or path.name.startswith(("test_", "test-")) or ".test." in path.name):
        raise ValueError(f"Windows manifest includes a repository-only file: {name}")


def inventory():
    """Return policy-checked files from the current committed tree."""
    archive_bytes = subprocess.check_output(["git", "archive", "--format=tar", "HEAD"], cwd=ROOT)
    with tarfile.open(fileobj=BytesIO(archive_bytes)) as archive:
        entries = archive.getmembers()
        if any(not (member.isfile() or member.isdir()) for member in entries):
            raise ValueError("Git tree contains an unsupported file type")
        files = {member.name: archive.extractfile(member).read() for member in entries if member.isfile()}
    tracked = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "-z", "HEAD"], cwd=ROOT)
    if set(tracked.decode("utf-8").split("\0")[:-1]) != set(files):
        raise ValueError("Git tree differs from its archive inventory")
    check_paths(files)
    public, windows = [files[name].decode("utf-8").splitlines() for name in MANIFESTS]
    check_paths(public)
    check_paths(windows)
    if set(files) != set(public):
        raise ValueError(f"public source differs from the manifest: missing={sorted(set(public) - files.keys())}, "
                         f"extra={sorted(files.keys() - set(public))}")
    if not set(windows).issubset(public) or not REQUIRED.issubset(windows):
        raise ValueError(f"invalid Windows manifest: missing={sorted(REQUIRED - set(windows))}, "
                         f"unapproved={sorted(set(windows) - set(public))}")
    for name in windows:
        check_windows_path(name)
    if json.loads(files["dashboard/.openai/hosting.json"]) != {"d1": None, "r2": None}:
        raise ValueError("Community Dashboard hosting bindings must be unset")
    for name, data in files.items():
        check_source_path(name)
        if name not in ("windows/release_policy.py", "windows/test_release_policy.py"):
            scan(name, data)
    return files, windows
