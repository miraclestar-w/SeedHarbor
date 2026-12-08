# 桌面版：macOS 与 Windows

泊种的主要使用方式是 macOS 桌面版、Windows 桌面版和 Docker。三个版本复用同一套页面、数据模型、清理预览与文件引用核对。

## 选择下载包

| 设备 | 对应包 | 启动 |
| --- | --- | --- |
| Apple 芯片 Mac | `SeedHarbor-版本-macos-arm64.dmg` | 打开 DMG，将 `SeedHarbor.app` 放入“应用程序”，双击打开 |
| Intel Mac | `SeedHarbor-版本-macos-x64.dmg` | 同上 |
| Windows x64 | `SeedHarbor-版本-windows-x64.zip` | 完整解压到自己的可写目录，双击 `SeedHarbor.exe` |
| Linux / NAS / 服务器 | Docker | 按 [部署说明](DEPLOYMENT.md) 配置后启动，通过浏览器访问 |

下载包内置 Python 和应用依赖，使用者不需要安装 Python、Node.js 或 Git。Windows 使用 Microsoft Edge WebView2 Runtime；若系统缺少它，需要先从微软安装对应运行时。Windows 不要只拷贝 `.exe`，同目录的 `_internal` 资源必须保留。

Mac 推荐下载 DMG，将应用拖入“应用程序”；同时提供 ZIP 供自动更新使用。Windows 提供便携 ZIP，完整解压后运行 `SeedHarbor/SeedHarbor.exe`，不需要安装器。Release 中的 `.json` 报告、锁文件和源码附件供核验或开发使用，桌面用户只需下载自己系统对应的一个包。

当前候选包没有 Apple Developer ID 签名／公证或 Windows 发布者证书，系统可能阻止打开。公开测试版仍需遵循系统提示，不要关闭系统安全保护。只有通过对应平台验收的附件才应出现在 Release 中，CI 配置存在并不等于包已构建成功。

Windows ARM、旧 macOS、32 位系统与 32 位 ARM NAS 不作为首批原生支持目标。Docker 的目标为 Linux amd64 / arm64。不要把 CPU 架构兼容理解为所有 NAS 文件系统都已实测。

## 日常使用

1. 双击打开应用，进入“目录与连接”，填写自己的下载器与文件主机连接。
2. 按 [上手指南](QUICKSTART.md) 读取任务、确认目录、扫描并审核清理。
3. 完成后关闭窗口退出；不会继续驻留后台。正在扫描、生成预览或执行清理时，关闭操作会被取消，待当前任务结束后再退出。

应用只监听本机回环地址，不对局域网开放；页面和图标随安装包提供。核心统计、筛选和清理不依赖公网。在线中文名查询是主动触发的可选功能。手机访问请用 Docker 版。

同一数据目录同时只允许运行一个实例。重复启动会提示切回已有窗口；不要同时启动桌面版和使用相同数据目录的 Python 版。

## 数据保存与升级

| 系统 | 默认数据目录 |
| --- | --- |
| macOS | `~/Library/Application Support/SeedHarbor` |
| Windows | `%LOCALAPPDATA%\SeedHarbor` |

这里保存连接设置、加密密码、任务与 NAS 缓存、规则及历史；桌面浏览器数据位于 `webview/`。桌面版不会自动读取源码目录里的 `.local/`。使用“备份与迁移”导出规则时不包含连接密码，新实例需重新填写连接。完整数据目录含解密密钥和私人运行数据，应限制访问并妥善保管备份。

升级时先关闭应用，保留数据目录，替换整个 `.app` 或 Windows 解压目录。下载器和 SSH 密码在本机加密保存，重启后可继续使用。

## 检查和安装更新

从 **0.1.0rc2** 开始，桌面版启动时检查 GitHub Releases。点击左下角版本号或“目录与连接 → 软件更新”，可手动检查、关闭启动检查，以及选择是否接收测试版。不会静默下载或安装。

发现新版本后，点击“下载并安装”。程序核对系统架构、版本、下载地址、大小和 GitHub 提供的 SHA256，展开后先以空白临时数据验证新程序能启动，再自动退出并试运行新版本。扫描、清理及其他后台操作进行中不能安装；未保存的站点规则需要先保存或撤销。

更新采用版本并存：新程序保存在用户数据目录的 `updates/versions/`，原来的 APP 或 EXE 继续作为启动入口。只有新版本完成实际界面初始化，才切换默认版本；失败则恢复更新前的 JSON 配置、缓存及历史并返回旧程序。旧版本与更新前的数据备份暂时保留在该目录，便于恢复，因此需要额外本机磁盘空间。不要在应用或更新程序运行时手动清理这些目录。

检查和下载只访问 GitHub，不发送 NAS 地址、tracker、文件路径或账号。检查失败不影响日常整理；私有仓库或请求受限会明确报错。包校验基于 GitHub 的 HTTPS 发布信息与 SHA256，不能替代 Apple / Windows 发布者签名。

`0.1.0rc1` 尚无更新入口，需要先手动下载并安装 rc2。Docker 与源码运行仅提供版本检查和发布页面，使用各自的部署方式更新。

## 开发与打包

需要在相同操作系统与 CPU 架构的构建机上执行：

```sh
uv sync --locked --python 3.12 --extra test --extra desktop --extra desktop-build
uv run --no-sync seedharbor-desktop
uv run --no-sync python scripts/build_desktop.py --native-smoke --output dist/desktop
```

构建参数、产物与验收步骤以 [build_desktop.py](../scripts/build_desktop.py) 和 [checks.yml](../.github/workflows/checks.yml) 为准。`--native-smoke` 需要可运行桌面窗口的会话；无图形会话的后端启动不能代替原生窗口验收。

仍需人工检查系统文件对话框、键盘操作、缩放、旧数据升级、系统签名与局域网权限，见 [发布入口](RELEASING.md)。
