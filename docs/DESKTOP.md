# 桌面版：macOS 与 Windows

泊种的主要使用方式是 macOS 桌面版、Windows 桌面版和 Docker。三个版本复用同一套页面、数据模型、清理预览与文件引用核对。

## 选择下载包

| 设备 | 对应包 | 启动 |
| --- | --- | --- |
| Apple 芯片 Mac | `SeedHarbor-版本-macos-arm64.zip` | 解压，将 `SeedHarbor.app` 放入“应用程序”，双击打开 |
| Intel Mac | `SeedHarbor-版本-macos-x64.zip` | 同上 |
| Windows x64 | `SeedHarbor-版本-windows-x64.zip` | 完整解压到自己的可写目录，双击 `SeedHarbor.exe` |
| Linux / NAS / 服务器 | Docker | 按 [部署说明](DEPLOYMENT.md) 配置后启动，通过浏览器访问 |

下载包内置 Python 和应用依赖，使用者不需要安装 Python、Node.js 或 Git。Windows 使用 Microsoft Edge WebView2 Runtime；若系统缺少它，需要先从微软安装对应运行时。Windows 不要只拷贝 `.exe`，同目录的 `_internal` 资源必须保留。

当前提供的是便携 ZIP：Windows 启动文件在解压后的 `SeedHarbor/SeedHarbor.exe`，Mac 是 `SeedHarbor.app`。本版没有独立的 Windows 安装器或 macOS DMG；无需安装器也能运行。Release 中的 `.json` 报告、锁文件和源码附件供核验或开发使用，桌面用户只需下载自己系统对应的 ZIP。

当前候选包没有 Apple Developer ID 签名／公证或 Windows 发布者证书，系统可能阻止打开。正式发布前应完成签名；不要关闭系统安全保护。只有通过对应平台验收的附件才应出现在 Release 中，CI 配置存在并不等于包已构建成功。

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

这里保存连接设置（不含密码）、任务与 NAS 缓存、规则及历史；桌面浏览器数据位于 `webview/`。桌面版不会自动读取源码目录里的 `.local/`，避免将开发数据带给普通使用者。原用户可用“备份与迁移”迁移规则并重新填写连接；确需沿用完整缓存时，退出所有实例后备份并迁移自己的数据目录，不能把它混入安装包。

升级时先关闭应用，保留数据目录，替换整个 `.app` 或 Windows 解压目录。下载器和 SSH 密码仅保存在运行时内存，重启后需重新输入；已配置的密钥可继续使用。不自动下载或安装更新。

## 开发与打包

需要在相同操作系统与 CPU 架构的构建机上执行：

```sh
uv sync --locked --python 3.12 --extra test --extra desktop --extra desktop-build
uv run --no-sync seedharbor-desktop
uv run --no-sync python scripts/build_desktop.py --native-smoke --output dist/desktop
```

输出包括 ZIP、SHA256 和该架构验收报告；已有输出目录不会覆盖。正式候选要求工作区干净，构建前后处于同一提交；开发中可加 `--allow-dirty` 试打包，但该结果不能用于发布。打包仅收集程序模块和公共资源，不包含 `.local/` 或连接信息。不签名、不上传、不发布。

打包验收从临时目录启动真正的可执行文件，使用空白数据，检查请求保护、23 个页面资源、远程执行脚本、忙碌时的关闭保护、页面导航、外观切换与退出。`--native-smoke` 需要可运行桌面窗口的会话；没有图形会话时不能把后端启动成功称为桌面验收通过。

正式发布还应人工检查配置文件导入／保存对话框、键盘操作、缩放、更新后数据保留、系统签名与局域网权限。见 [测试与发布](RELEASING.md)。
