<p align="center">
  <img src="qbclean/static/brand/logo-128.png" width="112" height="112" alt="SeedHarbor Logo">
</p>

<h1 align="center">SeedHarbor · 泊种</h1>

<p align="center">All-in-one PT player companion for qBittorrent, Transmission, and NAS.</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong>
</p>

<p align="center">
  <a href="docs/QUICKSTART.md">Getting started</a> ·
  <a href="docs/DESKTOP.md">Desktop</a> ·
  <a href="docs/DEPLOYMENT.md">Docker</a> ·
  <a href="https://github.com/miraclestar-w/SeedHarbor/issues">Report an issue</a>
</p>

---

SeedHarbor is an **all-in-one PT player companion for qBittorrent, Transmission, and NAS**, available for macOS, Windows, and Docker.

It brings together **unified dual-client torrent management (qB + TR)**, **site bonus & seeding analytics**, **shared-file deduplicated cleanup & kept-site optimization**, **ultra-fast skip-verify qB → TR migration**, **NAS disk treemap**, and **Bark notifications** in one local-first workspace.

<p align="center">
  <img src="docs/release-assets/02-resources.png" width="1200" alt="Resource list filtered to exclude files used by selected sites">
</p>

*Screenshots use fictional demo data. The application interface and detailed guides are currently primarily in Simplified Chinese.*

## Features

- **Understand shared files.** Read qBittorrent and Transmission together. Group tasks with fully or partially overlapping file references so each resource appears once.
- **Organize by tracker site.** Selecting sites to retain instantly excludes their resources. Filter by disk usage, cumulative upload, seeding time, and more; use batch selection, invert selection, and saved presets.
- **See the space involved.** Measure deduplicated file allocation and distinguish exclusive from shared storage. View capacity per volume and explore large directories with a treemap.
- **Find unreferenced files.** Scan selected directories for files and `.torrent` files not linked to downloader tasks, then choose what to remove.
- **Review before deleting.** Remove tasks alone or also delete eligible files and related empty directories. Check retained references, synchronize afterward, and verify the results.
- **Make it your own.** Site icons, manual mappings and tiers, release-group hints, dark and light themes, three layouts, and a mobile interface.

Task and disk data are cached locally and synchronized on demand. SeedHarbor does not need to stay running. Pages, icons, and frontend dependencies are bundled; core analysis and cleanup communicate only with your downloaders and file host. Online Chinese-title lookup is optional.

<details>
<summary><strong>More screenshots: overview, disk treemap, and light theme</strong></summary>

**Overview and capacity per disk**

![Overview with capacity for each disk](docs/release-assets/01-overview.png)

**Directory treemap**

![Directory tiles sized by allocated disk space](docs/release-assets/03-treemap.png)

**Light theme**

![Overview in the light theme](docs/release-assets/04-light.png)

</details>

## Installation

SeedHarbor is currently at **0.3.0**. Desktop downloads are in [Releases](https://github.com/miraclestar-w/SeedHarbor/releases); Docker images are in [Packages](https://github.com/miraclestar-w/SeedHarbor/pkgs/container/seedharbor). See the [desktop guide](docs/DESKTOP.md) for package selection and signing status.

| Option | Platform | Start |
| --- | --- | --- |
| Desktop | macOS Apple silicon / Intel | Open the matching DMG and drag `SeedHarbor.app` to Applications |
| Desktop | Windows x64 | Extract the entire package and open `SeedHarbor.exe`; requires WebView2 Runtime |
| Docker | Linux amd64 / arm64, NAS, servers | Pull the image and open in a browser |
| Source | macOS / Windows / Linux, Python 3.11+ | Run `./start.sh` or `start.cmd` |

Desktop builds can check for updates at startup, then download, verify, and restart after confirmation. Automatic checks can be disabled. Update Docker by pulling the image and recreating the container while retaining its data volume.

Desktop packages include Python. **The device storing your files still needs SSH, Python 3.11+, and appropriate directory permissions.** Linux, macOS, and Windows file hosts are supported, with path mappings when downloader paths differ from actual host paths.

### Docker quick start

Download `compose.image.yaml` and `.env.example` from this repository into the same directory, then copy the configuration:

```sh
cp .env.example .env
```

Edit `.env` and set `SEEDHARBOR_PASSWORD` to a unique password of at least 12 characters, then start:

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

Open `http://127.0.0.1:8765` in your browser. For LAN access on a NAS or server, configure the bind address and allowed hostnames as described in the [deployment guide](docs/DEPLOYMENT.md). Application data is stored in a dedicated Docker volume.

The public image does not require a GitHub login. Building from source is also supported; see the [deployment guide](docs/DEPLOYMENT.md).

## Getting started

1. **Connect.** Enter your downloader and file-host settings, then load task details.
2. **Check directories.** Review scan scope and path mappings, then scan file allocation.
3. **Select resources.** In the shared-seeding view, choose sites to retain, then filter and select the remaining resources.
4. **Review and clean up.** Choose tasks only or tasks and files, inspect the preview, and confirm. Check the results and space changes afterward.

See the [getting-started guide](docs/QUICKSTART.md) for details. Disk scans read file metadata without hashing media contents. Cleanup previews and execution check relevant paths without rescanning the entire disk each time.

**Before cleaning up:** Deletion cannot be undone. Site-level protection can be overridden for one reviewed operation, but that does not permit deletion of files still referenced by retained tasks. During cleanup, avoid having IYUU or other programs add references, move, or write to selected files. Files unreferenced by downloaders may still be used by other applications.

## Documentation and contributing

The following detailed guides are currently in Simplified Chinese.

| Topic | Guide |
| --- | --- |
| First connection, filtering, and cleanup | [Getting started](docs/QUICKSTART.md) |
| Desktop installation, upgrades, and data locations | [Desktop guide](docs/DESKTOP.md) |
| Docker, SSH, and Windows / NAS path mappings | [Deployment](docs/DEPLOYMENT.md) |
| Space and upload metrics, sharing, protection, and caching | [Feature reference](docs/REFERENCE.md) |
| Changes by version | [Changelog](CHANGELOG.md) |
| Development environment and tests | [Development](docs/DEVELOPMENT.md) |

Bug reports, ideas, and contributions are welcome. Open an [issue](https://github.com/miraclestar-w/SeedHarbor/issues) with your system, version, reproduction steps, and a redacted diagnostic report. Do not share passwords, tracker passkeys, or private task snapshots.

## License and acknowledgments

Original project code is licensed under [MIT](LICENSE). Site metadata draws on [PT-depiler](https://github.com/pt-plugins/PT-depiler); the interface uses Tabulator and Lucide. Third-party code, data, and site marks retain their respective licenses and ownership. See [third-party notices](THIRD-PARTY-NOTICES.md).

See the [roadmap (Chinese)](docs/ROADMAP.md) for stabilization priorities and features currently outside the project scope.
