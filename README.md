# MediaLyze

<p align="center">
  <a href="./LICENSE"><img alt="AGPL-3.0 License" src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg"></a>
  <a href="https://discord.gg/xWqbtJFeAk"><img alt="Join the MediaLyze Discord" src="https://img.shields.io/badge/Discord-Join%20the%20community-5865F2?logo=discord&logoColor=white"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="React 19" src="https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-Single%20Container-2496ED?logo=docker&logoColor=white">
  <img alt="Electron" src="https://img.shields.io/badge/Desktop-Electron-47848F?logo=electron&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-07405E?logo=sqlite&logoColor=white">
</p>

<p align="center">
  Self-hosted analysis for video, music, and audiobook collections.
  Scans your libraries and run analyses using <code>ffprobe</code>.
  Explore technical metadata through a FastAPI + React web UI.
  Options for transcoding are in Beta now!
</p>

## Desktop Downloads

| Platform | Download |
| --- | --- |
| macOS Apple Silicon | [Download](https://github.com/frederikemmer/MediaLyze/releases/latest/download/MediaLyze-arm64.dmg) |
| Linux | [Download](https://github.com/frederikemmer/MediaLyze/releases/latest/download/MediaLyze.AppImage) |
| Windows | [Download](https://github.com/frederikemmer/MediaLyze/releases/latest/download/MediaLyze.Setup.exe) |
| All release assets | [Open latest release](https://github.com/frederikemmer/MediaLyze/releases/latest) |

![MediaLyze dashboard](docs/images/2026-10-02/Dashboard.png)

## Why MediaLyze

MediaLyze is built for self-hosted setups that need visibility into large media collections without depending on external services and designed around ffprobe with normalized metadata.

Everything with a simple deployment model: one container, one SQLite database, one UI.
Bring your own auth (for now).

## Features

- Technical media analysis powered by `ffprobe`
- Safe FFmpeg transcoding into linked video variants with hardware-required execution by default; original files remain untouched unless explicit replacement is confirmed
- Full and incremental scans using `path + size + mtime`
- historical analysis
- many different charts for all metrics
- Normalized formats, streams, subtitles, scan jobs, and quality scores (feel free to suggest improvements)
- recognize shows, seasons, bonus content
- Ignore files and folders with simple glob patterns such as `*.nfo` or `*/Extras/*`
- Native desktop packaging for Windows, macOS, and Linux in addition to the Docker/web deployment path
- and more

## Screenshots

<table>
  <tr>
    <td><img alt="Dashboard view" src="docs/images/2026-10-02/Dashboard.png"></td>
    <td><img alt="Comparison Page" src="docs/images/2026-10-02/Comparison_Page.png"></td>
    <td><img alt="Library edit" src="docs/images/2026-10-02/Library_edit.png"></td>
  </tr>
  <tr>
    <td><img alt="Library Tableview" src="docs/images/2026-10-02/Library_Tableview.png"></td>
    <td><img alt="Transcode plan" src="docs/images/2026-10-02/Transcode_Plan.png"></td>
    <td><img alt="Running transcode" src="docs/images/2026-10-02/Transcoding_Page.png"></td>
  </tr>
</table>

## Community

Join the [MediaLyze Discord](https://discord.gg/xWqbtJFeAk) for setup help, feedback, and release announcements. Report reproducible bugs on [GitHub Issues](https://github.com/frederikemmer/MediaLyze/issues).

## Support MediaLyze

If you find MediaLyze useful and would like to support ongoing development, you can do so here:

[![Donate with PayPal](https://img.shields.io/badge/Donate-PayPal-00457C?style=for-the-badge&logo=paypal&logoColor=white)](https://www.paypal.com/donate/?hosted_button_id=59TAHP5C5VB3Y)
[![GitHub Sponsors](https://img.shields.io/badge/Sponsor-GitHub-181717?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/frederikemmer)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=000000)](https://buymeacoffee.com/medialyze)

## Quick Start

### Docker Compose

use the production ready docker compose file:
[docker-compose.yaml](docker/docker-compose.yaml)

```yaml
services:
  medialyze:
    image: ghcr.io/frederikemmer/medialyze:latest
    container_name: medialyze
    ports:
      - "${HOST_PORT:-8080}:8080"
    environment:
      # change to your timezone, e.g. "Europe/Berlin" or "America/New_York"
      TZ: UTC
      MEDIALYZE_TRANSCODE_OUTPUT_ROOT: /transcode-output
    volumes:
      - ./config:/config
      # use .env or change "./media" to the path of your media directory
      - ./media:/media:ro
      - ./Transcode_Output:/transcode-output:rw

      # additional media mounts by extending this pattern if needed:
      # /PATH/TO/MEDIA0:/media/MEDIA0:ro
      # /PATH/TO/MEDIA1:/media/MEDIA1:ro
```

can be extended by .env using:
[docker-compose-ENV.yaml](docker/docker-compose-ENV.yaml)
and 
[env.example](docker/env.example)

For automatic local GPU wiring, use `docker/start-medialyze.sh` on Linux/macOS
or `docker/start-medialyze.ps1` on Windows. The launcher starts the CPU-safe
Compose file and creates a temporary override for NVIDIA (`gpus: all`) and
Linux `/dev/dri` plus the host device-group IDs only when the corresponding
host capability is present. It does not install drivers. MediaLyze then probes
the visible encoders and selects a passing AMD, Intel, or NVIDIA path without
requiring a vendor-specific setting. The media mount remains read-only;
transcoded output is written to `./Transcode_Output` by default and can be
moved with `TRANSCODE_OUTPUT_HOST_DIR`.

This includes integrated media engines: Intel CPU/iGPU Quick Sync and AMD APU/iGPU VCN
on Linux through `/dev/dri`, plus native Windows QSV/AMF and macOS VideoToolbox in the
desktop app. On native Windows hybrid systems, the desktop sidecar enumerates the
physical D3D11 adapters so an AMD/Intel integrated engine and a discrete NVIDIA GPU
are probed and selected independently. A CPU software encoder is used only in the
explicit `cpu_only` mode.


Open `http://localhost:8080`, or set `HOST_PORT` to expose the container on a different host port.
The container serves plain HTTP on its internal port `8080` by default - if you want HTTPS, terminate it in a reverse proxy.

#### Configuration through [Docker configuration](#docker-configuration)

---

### Desktop app

Built with Electron, desktop builds run the same FastAPI + React stack locally with a local SQLite database and `ffprobe`.

Desktop behavior:

- choose local folders directly from the OS
- choose mounted NAS / SMB locations and, on Windows, UNC paths such as `\\server\share\videos`
- watch mode is limited to local paths; network paths fall back to scheduled scans
- closing the main window keeps MediaLyze and its transcoding jobs running. Reopen it from the tray or by launching MediaLyze again. The tray shows local jobs and work received through Federation. On Linux, tray visibility depends on the desktop environment. Use the application menu or tray to quit completely.

Release artifacts are packaged as:

- Windows: `.exe`
- macOS: `.dmg`
- Linux: `AppImage`

---

### Build locally

run:
```bash
cp docker/env.example .env
docker compose -f docker-compose-dev.yaml up --build
```

The default container setup mounts:

- `config` to `/config`
- `${MEDIA_ROOT:-./media}` to `/media` as read-only
- `${TRANSCODE_OUTPUT_HOST_DIR:-./Transcode_Output}` to `/transcode-output` as writable output

These are the local-build Compose defaults; the production Compose file uses `CONFIG_HOST_DIR` and `MEDIA_HOST_DIR` bind mounts instead.

If you want a different media-path, or external port change `env.example` or `.env`.

## Local Development

For a single-command local dev setup, use `scripts/dev-local.sh` on macOS/Linux or `scripts/dev-local.ps1` on Windows.

### Backend

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
CONFIG_PATH="$PWD/.local/config" MEDIA_ROOT="$PWD/media" uvicorn backend.app.main:app --reload --port 8080 --ws websockets-sansio
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

The Vite dev server proxies `/api` to the backend on port 8080 by default. The combined scripts also pass a custom `BACKEND_HOST` and `BACKEND_PORT` to Vite.

### Combined startup scripts

macOS/Linux:

```bash
./scripts/dev-local.sh
```

Windows PowerShell:

```powershell
.\scripts\dev-local.ps1
```

The macOS/Linux script creates the Python virtual environment and installs missing Python and frontend dependencies automatically. If Node.js 22.12 or newer or npm is missing, it installs Node.js locally under `.local-config` on supported 64-bit Linux and macOS systems. It requires Python 3.12 or newer (including `venv`), curl, tar, a SHA-256 utility, and network access for the initial installation. Its default media root is your Desktop if present, otherwise it creates `media` in the repository. An explicitly supplied `MEDIA_ROOT` must already exist.

The Windows script expects:

- `.venv` with `pip install -e ".[dev]"`
- `frontend/node_modules` from `npm --prefix frontend install`
- a valid `MEDIA_ROOT` directory, defaulting to your Desktop if not overridden

They start the backend with reload enabled, wait for `/api/health`, then launch the Vite dev server in the foreground.
Both services listen on all IPv4 interfaces by default. Once both are ready, the scripts print app URLs for the machine's IP addresses and hostnames. Open a LAN address or resolvable hostname from another device on the same network. Terminal support determines whether the printed URLs are clickable. Set `BACKEND_HOST` or `FRONTEND_HOST` to `127.0.0.1` to restrict either service to the local machine; `BACKEND_PORT` and `FRONTEND_PORT` override the default ports. The machine's firewall must allow incoming connections to the chosen ports.
The launchers track both service processes, stop their child processes when the launcher exits, and clean up matching leftovers on the next start. If another application owns a configured port, startup reports it and leaves that process running.

### Desktop

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cd frontend
npm install
npm run build

cd ../desktop
npm install
npm run dev
```

Local desktop development expects `ffprobe` in your `PATH`.
For packaged `.app`, `.dmg`, `.exe`, and `AppImage` builds, see [docs/build_desktop.md](docs/build_desktop.md).

## Docker configuration

The complete environment-variable reference, including application settings,
Docker Compose interpolation, entrypoint permissions, defaults,
and security notes is in [docs/environment.md](docs/environment.md).

The most commonly used variables are:

- `MEDIALYZE_RUNTIME`: runtime mode, `server` or `desktop`, default `server`
- `CONFIG_PATH`: writable config/data directory, default `/config` in server mode and the OS user-data directory in desktop mode
- `MEDIA_ROOT`: media mount root for server mode, default `/media`
- `APP_HOST`: bind host for the backend, default `0.0.0.0` in server mode and `127.0.0.1` in desktop mode
- `HOST_PORT`: HTTP port exposed on the host by the provided Docker Compose files, default `8080`; access the app via `http://<host>:<HOST_PORT>`
- `FRONTEND_DIST_PATH`: optional explicit frontend bundle path, mainly used by packaged desktop builds
- `TZ`: process/container timezone, default `UTC`
- `DISABLE_DEFAULT_IGNORE_PATTERNS`: optional; when set to `true`, built-in default ignore patterns are not preloaded
- `MEDIALYZE_TELEMETRY_DISABLED`: optional; when set to `true`, telemetry is forced off and the UI toggle is locked
- `MEDIALYZE_TELEMETRY_ENDPOINT`: optional; overrides the telemetry ingest endpoint, default `https://www.medialyze.app/api/telemetry/ingest`
- `FFPROBE_PATH`: optional override for the `ffprobe` binary path
- `FFMPEG_PATH`: optional override for the `ffmpeg` binary used for preview generation and transcoding
- `MEDIALYZE_TRANSCODE_OUTPUT_ROOT`: optional writable path inside the runtime for separate transcoded output; Compose maps this to `/transcode-output`
- `MEDIALYZE_HW_RENDER_NODE`: optional Linux DRM render node override for Intel/AMD VAAPI/QSV, for example `/dev/dri/renderD128`; when omitted MediaLyze probes every visible render node and selects a passing device automatically
- `TRANSCODE_OUTPUT_HOST_DIR`: Compose host directory for `/transcode-output`, default `./Transcode_Output`
- `JELLYFIN_API_KEY_FILE`: optional path to a Jellyfin API-key secret file; see [Jellyfin integration](docs/connectors.md#jellyfin-integration)
- `PUID` / `PGID`: optional runtime user/group ids for shared-folder permission setups; set both or leave both unset to keep the default root runtime user

`MEDIA_ROOT` should be mounted read-only in production.

If you need a specific runtime uid/gid, set `PUID` and `PGID` for the production Compose file. For automatic interpolation from a repository-root `.env`, use `docker compose --env-file .env -f docker/docker-compose.yaml up -d`. Compose interpolation and passing variables into the container are separate; the local-build Compose file loads `.env` via `env_file`.

For SMB / NAS setups, the recommended approach is to mount the share on the Docker host first and then point `MEDIA_HOST_DIR` at that host mount path.
In the desktop app, mounted network shares and UNC paths can be selected directly.

Scan parallelism is configured in the UI under `Settings -> App settings -> Scan performance`.
MediaLyze exposes separate limits for per-scan analysis workers and parallel library scans so you can tune throughput without editing compose or env files.

Transcoding is configured under `Settings -> Transcoding`. Hardware-required is
the default and never falls back silently to CPU. The page shows the real
FFmpeg capability probe, including NVIDIA driver/API failures, and lets you
choose the CPU budget, GPU slots, output policy, retry behavior, and partial
output cleanup. Same-directory variants are excluded from primary counts and
future scans; replacing an original is an explicit, no-backup operation.
Desktop FFmpeg artifacts and Docker's architecture-specific FFmpeg package are
pinned and checksummed in [docs/ffmpeg-manifest.json](docs/ffmpeg-manifest.json).

Ignore rules use glob patterns matched against the normalized relative path inside each library. MediaLyze ships editable built-in defaults for common system and temporary paths such as `*/.DS_Store`, `*/@eaDir/*`, `*/.deletedByTMM/*`, and `*.part`. Set `DISABLE_DEFAULT_IGNORE_PATTERNS=true` if you do not want those defaults preloaded on first start.
See [docs/patterns.md](docs/patterns.md) for folder discovery, series recognition, bonus-content rules, and ignore-pattern examples.

Telemetry payloads are documented in [docs/telemetry.md](docs/telemetry.md), including the `none`, `minimal`, and `enabled` payload contracts and the privacy-preserving rounding rules for coarse usage counts.

Provider-neutral connections, conservative automatic path inference, automatic/manual library assignment, synchronization, and provider development are documented in [docs/connectors.md](docs/connectors.md). Jellyfin-specific permissions, playback-data privacy, compatibility, and secret handling are documented in [docs/connectors.md#jellyfin-integration](docs/connectors.md#jellyfin-integration). `JELLYFIN_API_KEY_FILE` applies only to the migrated standard Jellyfin connection; additional Jellyfin servers can be configured in the shared Connector Settings accordions. Remaining read-only diagnostics stages are tracked in [docs/connectors.md#remaining-connector-work](docs/connectors.md#remaining-connector-work).

Repository automation, Docker and desktop publishing, manual workflow controls, and release recovery are documented in [docs/github_actions.md](docs/github_actions.md).

## Tech Stack

- Backend: Python, FastAPI, SQLAlchemy, SQLite
- Frontend: React, Vite, TypeScript, i18next
- Desktop packaging: Electron, electron-builder
- Media analysis: `ffprobe` / FFmpeg
- Scheduling and watch mode: APScheduler, watchdog
- Packaging: GHCR

## Project Status

MediaLyze is an open-source project under active development. The current scope includes video, music, and audiobook analysis, scan management, statistics, file inspection, read-only connectors, and explicit transcoding. `main` tracks stable releases; `dev` may include changes beyond the latest release.

### In the media

> “One of the things I like most about this app is that we can filter and sort our entire movie collection by bitrate.”
>
> — [Rubén Teruel, AVPasión](https://www.avpasion.com/tus-pelis-4k-buena-calidad-herramienta-dudas/) (translated from Spanish)

> “This is incredibly useful if you're trying to identify files that are using outdated codecs, files that are unnecessarily large […]”
>
> — [ServersatHome (4:07)](https://www.youtube.com/watch?v=LU5q0GzsAIk&t=247s)

Also featured in [selfh.st Weekly](https://selfh.st/weekly/2026-03-13/).

## Star History

[![Star History Chart](https://star-history.dera.page/svg?repos=frederikemmer/medialyze&type=date&legend=top-left)](https://star-history.dera.page/#frederikemmer/medialyze&type=date&legend=top-left)

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## License

MediaLyze is licensed under the GNU Affero General Public License v3.0 (`AGPL-3.0`).
See the [LICENSE](LICENSE) file for details.
