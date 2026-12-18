<p align="center">
  <img src="qbclean/static/brand/logo-128.png" width="112" height="112" alt="SeedHarbor Logo">
</p>

<h1 align="center">SeedHarbor · 泊种</h1>

<p align="center">PT 玩家的一体化做种与下载器辅助工作台。<br><small>All-in-one PT player companion for qBittorrent, Transmission, and NAS.</small></p>

<p align="center">
  <strong>简体中文</strong> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="docs/QUICKSTART.md">快速上手</a> ·
  <a href="docs/DESKTOP.md">桌面版</a> ·
  <a href="docs/DEPLOYMENT.md">Docker 部署</a> ·
  <a href="https://github.com/miraclestar-w/SeedHarbor/issues">反馈问题</a>
</p>

---

SeedHarbor（泊种）是面向 **PT 玩家与 NAS 用户的一体化辅助工作台**，支持 macOS、Windows 和 Docker，同时接管 **qBittorrent 与 Transmission**。

集 **双端实时下载器管理（类 `qui` 三栏界面）**、**全站魔力性价比分析**、**共享文件去重清理与保留站精简**、**qB → TR 极速免校验转种**、**NAS 空间热力图** 与 **Bark 通知推送** 于一体，一站搞定日常下种、保种、腾盘与迁移。

<p align="center">
  <img src="docs/release-assets/02-resources.png" width="1200" alt="资源列表：选择保留站点后，筛选未被这些站点使用的资源">
</p>

*截图使用虚构演示数据。当前界面以简体中文为主。*

## 能做什么

- **看清复用关系**：同时读取 qB 与 Transmission，合并全部共享或部分重叠的文件引用，一份资源只展示一次。
- **按站点整理做种**：勾选保留站点后实时排除其资源；按占用、累计上传、做种时间等筛选，支持多选、反选与保存方案。
- **算清空间收益**：统计去重文件占用，区分独占与共享；磁盘容量按卷展示，目录热力图帮助定位大文件。
- **找到未关联文件**：扫描指定目录中的残留文件和 `.torrent`，查看路径后自行选择清理。
- **审核后执行清理**：支持仅移除任务，或同时删除文件与相关空目录；核对保留引用，清理后自动同步并核实结果。
- **按自己的习惯使用**：站点图标、手动映射与分级、官种归属提示、深浅主题、三种布局及移动端页面。

任务和磁盘数据缓存在本地，按需同步，不要求长期运行。页面、图标和前端依赖随程序提供；核心统计与清理只连接你的下载器和文件主机。在线中文名查询为可选操作。

<details>
<summary><strong>更多界面：总览、空间热力图与浅色主题</strong></summary>

**总览与多磁盘容量**

![总览与各磁盘容量](docs/release-assets/01-overview.png)

**目录空间热力图**

![按占用大小显示目录方块的空间热力图](docs/release-assets/03-treemap.png)

**浅色主题**

![浅色主题总览](docs/release-assets/04-light.png)

</details>

## 安装

当前最新版本为 **0.3.1 正式版**。桌面安装包见 [Releases](https://github.com/miraclestar-w/SeedHarbor/releases)，Docker 镜像见 [Packages](https://github.com/miraclestar-w/SeedHarbor/pkgs/container/seedharbor)。桌面包的选择与签名状态见 [桌面版说明](docs/DESKTOP.md)。

| 使用方式 | 平台 | 启动方式 |
| --- | --- | --- |
| 桌面版 | macOS Apple 芯片 / Intel | 打开对应 DMG，将 `SeedHarbor.app` 拖入“应用程序” |
| 桌面版 | Windows x64 | 完整解压，打开 `SeedHarbor.exe`；需要 WebView2 Runtime |
| Docker | Linux amd64 / arm64、NAS、服务器 | 拉取镜像，使用浏览器访问 |
| 源码 | macOS / Windows / Linux，Python 3.11+ | 运行 `./start.sh` 或 `start.cmd` |

桌面版支持启动时检查更新，确认后下载、校验并自动重启；也可关闭检查。Docker 使用镜像更新并保留数据卷。

桌面包内置 Python。**文件所在设备仍需提供 SSH、Python 3.11+ 和相应目录访问权限**；支持 Linux、macOS、Windows 文件主机，以及下载器路径到实际路径的映射。

### Docker 快速启动

下载仓库中的 `compose.image.yaml` 和 `.env.example`，放到同一目录后复制配置：

```sh
cp .env.example .env
```

编辑 `.env`，为 `SEEDHARBOR_PASSWORD` 设置至少 12 位的独立密码，然后启动：

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

浏览器打开 `http://127.0.0.1:8765`。部署到 NAS 或服务器供局域网访问时，还需设置监听地址与允许的主机名，见 [部署说明](docs/DEPLOYMENT.md)。数据保存在独立 Docker 卷中。

公开镜像无需 GitHub 登录。也可从源码构建，见 [部署说明](docs/DEPLOYMENT.md)。

## 开始使用

1. **连接设备**：填写下载器和文件主机的连接信息，读取任务明细。
2. **确认目录**：核对扫描范围和路径映射，扫描文件占用。
3. **选择资源**：在“多站做种”中选择保留站点，再筛选、勾选剩余资源。
4. **审核清理**：选择仅移除任务或同时删除文件，核对预览后确认；完成后查看结果与空间变化。

详细操作见 [快速上手](docs/QUICKSTART.md)。扫描仅读取文件元数据，不执行媒体内容的哈希校验；预览和删除只核对相关路径，无需为每次清理重扫全盘。

**清理前请留意：** 删除无法撤销。站点保护可以单次确认解除，但仍被保留任务使用的文件不会因此获准删除。执行期间应避免 IYUU 等程序新增引用、移动或写入待删文件；“未关联文件”也可能被其他程序使用。

项目近期方向见 [路线图](docs/ROADMAP.md)：优先稳定性、兼容性与首次使用体验。

## 文档与参与

| 想了解什么 | 文档 |
| --- | --- |
| 首次连接、筛选与清理 | [快速上手](docs/QUICKSTART.md) |
| 桌面安装、升级与数据位置 | [桌面版说明](docs/DESKTOP.md) |
| Docker、SSH、Windows / NAS 路径映射 | [部署说明](docs/DEPLOYMENT.md) |
| 占用与上传口径、复用判断、保护和缓存 | [功能与统计口径](docs/REFERENCE.md) |
| 版本变化 | [更新记录](CHANGELOG.md) |
| 开发环境与测试 | [开发指南](docs/DEVELOPMENT.md) |

欢迎通过 [Issues](https://github.com/miraclestar-w/SeedHarbor/issues) 反馈问题或提出建议，也欢迎提交改进。请附系统、版本、复现步骤和脱敏诊断，勿提交密码、tracker passkey 或私人任务快照。

## 许可与致谢

项目原创代码采用 [MIT 许可证](LICENSE)。站点资料参考 [PT-depiler](https://github.com/pt-plugins/PT-depiler)，界面使用 Tabulator 与 Lucide。第三方代码、资料和站点标识保留各自许可与归属，见 [第三方说明](THIRD-PARTY-NOTICES.md)。
