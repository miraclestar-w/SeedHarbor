# SeedHarbor 0.1.0rc1 · 测试版

泊种是按需使用的 qBittorrent、Transmission 与 NAS 做种整理工具。本版用于收集首次安装和跨平台使用反馈。

## 核心功能

- 按共享文件归并资源，选择要保留的 PT 站点，筛选剩余任务和文件。
- 清理预览、保护解除确认、跨下载器文件引用核对、空目录清理，以及清理后自动同步与结果核实。
- 可编辑扫描目录、跨平台路径映射、多磁盘容量、缓存与增量同步。
- 磁盘空间热力图、完整名称与路径查看、站点映射和个人分级、历史记录、筛选方案。
- 深浅主题、三种版式、手机布局、连接诊断、审核式配置导入导出。
- macOS / Windows 独立桌面窗口，空闲关闭即退出，操作中关闭保护；同一数据目录的重复实例会被阻止。

## 下载与启动

普通电脑使用者只需下载下表中适合自己系统的一个 ZIP。包内已有可运行的桌面程序和 Python，无需搭建服务：

| 设备 | 包名 |
| --- | --- |
| Apple 芯片 Mac | [SeedHarbor-0.1.0rc1-macos-arm64.zip](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc1/SeedHarbor-0.1.0rc1-macos-arm64.zip) |
| Intel Mac | [SeedHarbor-0.1.0rc1-macos-x64.zip](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc1/SeedHarbor-0.1.0rc1-macos-x64.zip) |
| Windows x64 | [SeedHarbor-0.1.0rc1-windows-x64.zip](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc1/SeedHarbor-0.1.0rc1-windows-x64.zip) |

Mac 解压后将 `SeedHarbor.app` 放入“应用程序”并打开；Windows 完整解压后打开 `SeedHarbor/SeedHarbor.exe`，需要 WebView2 Runtime。**当前为便携 ZIP，未提供 DMG 或 Windows 安装器。** Windows 的 `_internal` 目录必须与 `.exe` 一起保留。升级时先退出，再替换程序目录；个人数据保留在系统用户数据目录。具体版本限制、签名状态与数据位置见仓库或源码包的 `docs/DESKTOP.md`。当前候选未进行发布者签名或公证。

报告（`.json`）、SHA256、锁文件、源码包和 wheel 用于核验或开发，桌面用户无需全部下载。

源码用户下载 `seedharbor-0.1.0rc1.tar.gz`。源码启动需要 Python 3.11+；macOS／Linux 运行 `./start.sh`，Windows 运行 `start.cmd`，打开 `http://127.0.0.1:8765/`。首次安装依赖需要联网。

Docker 镜像：`ghcr.io/miraclestar-w/seedharbor:0.1.0rc1`，支持 Linux amd64 / arm64。镜像和本 Release 当前均为私有，需要访问权限。参照 [镜像部署说明](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DEPLOYMENT.md#使用预构建镜像)，下载仓库中的 `compose.image.yaml` 与 `.env.example`，设置访问密码并登录 GHCR 后运行：

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

也可从源码包运行 `docker compose up -d --build`。NAS 局域网访问需要按部署说明设置监听地址和允许主机。

已有 Python 环境可在虚拟环境中安装附件：

```sh
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps seedharbor-0.1.0rc1-py3-none-any.whl
seedharbor
```

文件主机通过 SSH 管理，需要 Python 3.11+ 和文件访问权限。桌面内置 Python 不会替远程 NAS 安装 Python。

操作说明见仓库／源码包 `docs/QUICKSTART.md`，或应用“界面外观 → 打开使用说明”。附件校验值见对应 `SHA256SUMS` 文件。项目代码采用 MIT，第三方资料保留各自许可。

## 测试边界与反馈

测试仅使用临时目录和模拟下载器进行删除验证，不包含使用者的连接、任务或私人运行数据。构建时的本机测试结果和提交见 `release-report.json`，平台测试状态应以该提交的 GitHub Actions 结果为准。

首次在自己的设备上使用，先选专门的测试目录走通预览、清理、保留资源检查和结果核实。Windows 原生文件主机、ARM NAS、不同文件系统和 SMB 共享仍需要对应设备实测；本机测试通过不等于所有环境都已验证。

反馈请提供操作系统、Python／下载器版本、复现步骤，以及连接诊断的脱敏报告。无需提供密码、tracker passkey 或个人缓存文件。存在阻断问题时将发布新的测试版。
