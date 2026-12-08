# SeedHarbor 0.1.0 · 正式版

泊种（SeedHarbor）是面向 PT 玩家与 NAS 用户的 qBittorrent、Transmission 与 NAS 做种整理工具：统一管理多下载器任务与文件引用，先选择保留站点，再按共享文件去重筛选、审核并安全清理。

## 核心亮点

- **多下载器与 NAS 统一管理**：按需连接 qBittorrent、Transmission 与 NAS（SSH 首次连接自动记录主机指纹，本地 `0600` 独立加密保存连接密码，重启无需重输）；支持右上角一键跳转 WebUI、添加种子/磁力链接、批量修改标签/分类/Tracker 及联动辅种安全移动目录。
- **多站辅种去重与安全清理**：按共享文件与硬链接去重计算真实占用，支持站点规则保护、空间热力图与未关联残留扫描；所有清理与修改均先预览后执行，支持历史核实与断线幂等恢复。
- **丰富 PT 站点资料与在线热同步**：内置 340+ PT 站点识别与官种归属、主流站点特色标签（支持搜索）、官网直达入口与活跃做种站点近期站庆倒计时，支持「从 GitHub 同步映射与资料」免更新热扩充。
- **苹果毛玻璃深浅双色 + 中英文切换**：支持曜石黑/月光白毛玻璃界面、紧凑/舒展/专注版式与顶栏常驻「中 / EN」一键切换；桌面端关闭极速响应无卡顿，支持抗限流自动检查更新与一键安全升级。

**所有 `0.1.0rc2–rc7` 桌面版均可直接通过右上角“软件更新”一键升级到 `0.1.0` 正式版。**

## 下载哪个包

| 设备 | 推荐下载 | 打开方式 |
| --- | --- | --- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0/SeedHarbor-0.1.0-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0/SeedHarbor-0.1.0-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0/SeedHarbor-0.1.0-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |

桌面包内置 Python。Windows 需要 WebView2 Runtime，必须保留 EXE 同目录的 `_internal` 文件夹。Mac ZIP 同时提供，供便携使用与自动更新；普通用户无需下载报告、锁文件、源码和 wheel。

本版本尚无 Apple Developer ID 签名／公证或 Windows 发布者签名，浏览器首次下载打开时系统可能提示安全校验。请遵循系统提示，不要关闭系统安全保护；通过应用内“软件更新”升级通常不会触发浏览器下载隔离提示。

## Docker / 源码

镜像：`ghcr.io/miraclestar-w/seedharbor:0.1.0`，支持 Linux amd64 / arm64。

下载仓库中的 `compose.image.yaml` 和 `.env.example`，将后者复制为 `.env`，设置自己的访问密码后运行：

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

升级时更新镜像标签并再次运行上述命令，保留数据卷。NAS / 局域网访问方式见 [部署说明](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DEPLOYMENT.md)。

源码用户可下载 `seedharbor-0.1.0.tar.gz`，使用 Python 3.11+ 运行 `start.sh` / `start.cmd`。首次安装依赖需要联网；已有 Python 环境也可使用 wheel 与 `requirements.lock`。

文件主机通过 SSH 管理，需要 Python 3.11+ 和目录访问权限。桌面内置 Python 不会替远程 NAS 安装 Python。

## 使用与反馈

[快速上手](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/QUICKSTART.md) · [桌面版与更新](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DESKTOP.md)

首次使用请用独立测试目录和可丢弃文件验证。受保护任务可以单次确认解除保护；仍被保留任务引用的文件不会获准删除。清理后查看核实结果，出现不确定状态时先核对，勿重复删除。

自动化验证使用临时数据与模拟下载器，不包含真实 NAS 删除。不同 NAS / SMB 文件系统、系统文件对话框、签名提示和真实旧数据升级仍需实机反馈。附件的代码提交、校验值与自动验收结果见各平台报告及 SHA256 清单。

反馈请附系统、应用和下载器版本、复现步骤及脱敏诊断。不要发送密码、tracker passkey 或个人缓存。
