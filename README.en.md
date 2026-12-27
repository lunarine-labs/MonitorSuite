# MonitorSuite

[简体中文](README.md) · English

MonitorSuite is a Windows dashboard for monitoring creator activity and live streams on your own computer. It brings Bilibili posts and live streams, Douyin recording, notifications, and activity history into one place. Optional modules include Twitch monitoring, annual recaps, Hub subscriptions, Robin Relay, and an Edge integration.

The current Windows pre-release is `v1.0.0-beta.6`. Bilibili checks that media is actually being written. Douyin reports failures per room. Normal restarts are blocked during recording, while finalizing files, or when recording status is uncertain.

Project-owned material in this release is distributed under [MITNC-1.0 (No Claude)](LICENSE). See the [license and third-party notices](NOTICE.md) for previous releases and third-party components.

[Download for Windows (ZIP)](https://github.com/lunarine-labs/MonitorSuite/releases/download/v1.0.0-beta.6/MonitorSuite-Windows-v1.0.0-beta.6.zip) · [SHA-256 checksum](https://github.com/lunarine-labs/MonitorSuite/releases/download/v1.0.0-beta.6/SHA256SUMS.txt) · [Release notes and verification scope (Chinese)](https://github.com/lunarine-labs/MonitorSuite/releases/tag/v1.0.0-beta.6)

![MonitorSuite V1 project preview in light mode](docs/screenshots/project-preview-v1-light.png)

![MonitorSuite V1 monitoring status in light mode](docs/screenshots/dashboard-v1-light.png)

[See the Add Monitor screen](docs/screenshots/add-monitors.png). The previews show the public build with sample data.

## Windows quick start

1. Extract the whole ZIP into a writable folder you can keep in place.
2. Run **Start-MonitorSuite.cmd**. The installer uses an existing copy or a project-local copy of Node.js 24+, Python 3.12, and FFmpeg with ffprobe. The first run needs internet access to download project dependencies. [Preparing the dependencies (Chinese)](docs/windows.md)
3. Open the [local dashboard](http://127.0.0.1:13000/) and use **Add Monitor** to enter a Bilibili UID, a Bilibili live room ID, or a Douyin stream URL. Enable full-session recording where needed. After saving a Bilibili live room, follow the dashboard prompt to restart that monitor.
4. Start with public Bilibili content. If a target requires login, run **Login-Bilibili.cmd** and scan the code with your own Bilibili app. Configure your own webhook or credentials for optional notification channels.

The ZIP includes a prebuilt dashboard. The system starts with an empty target list and builds its history from your own activity. You can also open the [v2 dashboard](http://127.0.0.1:13000/v2).

| Command | Purpose |
| --- | --- |
| `Start-MonitorSuite.cmd` | Start the dashboard and background monitors. Closing the browser leaves monitoring running. |
| `Install-MonitorSuite.cmd` | Install or repair project dependencies while retaining existing settings. |
| `Check-Status.cmd` | Inspect MonitorSuite's Windows tasks. Logs are under `var/windows/`. |
| `Stop-MonitorSuite.cmd` | Stop monitoring and the dashboard. Normal shutdown checks whether recording is in progress. |
| `Uninstall-MonitorSuite.cmd` | Remove this installation's tasks and its optional Edge bridge registration. |

Background tasks run on demand under the current Windows user. Run the start command again after signing in or rebooting. The dashboard and API use loopback ports 13000 and 19527. Hub defaults to port 19530. Back up settings, history, and recordings before deleting the installation folder. Bilibili Live keeps its default state and recordings under `%APPDATA%\monitorsuite_community_bili_live`.

## Verification and known limits

- The release was tested from a fresh extraction with a standard Windows account. The test covered installation, both dashboards, adding Bilibili monitoring targets, stopping, restarting, and uninstalling. It checked that the system environment, installed Node.js, and global npm packages were unchanged.
- A synthetic stream was recorded into a custom directory and fully decoded. A signed notification was received by a local test endpoint. End-to-end delivery through live notification providers has yet to be verified. Live platform stream capture has not yet been verified.
- The Bilibili game-news feed may reject requests from the current network. The dashboard reports an upstream failure, retains cached news when available, and offers a retry.
- The first health check can show a warning while background processes are starting. The state refreshes once those processes are ready.

MonitorSuite is maintained by Lunarine Labs. See the [Beta 6 release notes](RELEASE.md) for this release. For source builds or optional modules, see [release maintenance](docs/releasing.md) and [optional services](docs/optional-services.md). See [LICENSE](LICENSE) and [NOTICE](NOTICE.md) for code and bundled assets.
