# SeedHarbor 0.2.4 · 正式版

泊种（SeedHarbor）是面向 PT 玩家与 NAS 用户的 qBittorrent、Transmission 与 NAS 做种整理工具：统一管理多下载器任务与文件引用，先选择保留站点，再按共享文件去重筛选、审核并安全清理。

## 本版更新

- **⚡ 极速免校验转种模式（qBittorrent → Transmission）**：通过物理文件精确字节核验 + 离线注入 Transmission `.resume`，数百个种子数十秒内 100% 直接做种，完整保留全部标签、分类与上传/做种统计，无需漫长磁盘校验。
- **全自动环境探测（非 Linux 自动拦截）**：自动识别飞牛 fnOS（`appcenter-cli`）、群晖（`synopkg`）、Docker 容器与 Linux systemd 部署方式，零手填配置目录与启停命令；不满足安全条件或非 Linux 主机自动隐藏入口。
- **5 重零风险门禁**：物理文件字节核验 → 停 TR 前硬确认离线 → 自动备份 `resume.bak.<ts>` 与保留 `uid:gid` → 先停 qB 防双端红种 → TR 重启 RPC 确认 100% 无报错后才移除 qB 旧任务（不删文件）。

**`0.2.3` / `0.2.2` / `0.2.1` / `0.2.0` / `0.1.0` 桌面版均可直接通过右上角“软件更新”一键升级到 `0.2.4`。**

## 下载哪个包

| 设备 | 推荐下载 | 打开方式 |
| --- | --- | --- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.2.4/SeedHarbor-0.2.4-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.2.4/SeedHarbor-0.2.4-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.2.4/SeedHarbor-0.2.4-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |

桌面包内置 Python。Windows 需要 WebView2 Runtime，必须保留 EXE 同目录的 `_internal` 文件夹。Mac ZIP 同时提供，供便携使用与自动更新；普通用户无需下载报告、锁文件、源码和 wheel。

本版本尚无 Apple Developer ID 签名／公证或 Windows 发布者签名，系统可能阻止打开。请遵循系统提示，不要关闭安全保护。下载校验不能替代发布者签名。

## Docker / 源码

镜像：`ghcr.io/miraclestar-w/seedharbor:0.2.4`，支持 Linux amd64 / arm64。

下载仓库中的 `compose.image.yaml` 和 `.env.example`，将后者复制为 `.env`，设置自己的访问密码后运行：

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

升级时更新镜像标签并再次运行上述命令，保留数据卷。NAS / 局域网访问方式见 [部署说明](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DEPLOYMENT.md)。

源码用户可下载 `seedharbor-0.2.4.tar.gz`，使用 Python 3.11+ 运行 `start.sh` / `start.cmd`。首次安装依赖需要联网；已有 Python 环境也可使用 wheel 与 `requirements.lock`。

文件主机通过 SSH 管理，需要 Python 3.11+ 和目录访问权限。桌面内置 Python 不会替远程 NAS 安装 Python。

## 使用与反馈

[快速上手](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/QUICKSTART.md) · [桌面版与更新](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DESKTOP.md)

首次使用请用独立测试目录和可丢弃文件验证。受保护任务可以单次确认解除保护；仍被保留任务引用的文件不会获准删除。清理后查看核实结果，出现不确定状态时先核对，勿重复删除。

自动化验证使用临时数据与模拟下载器，不包含真实 NAS 删除。不同 NAS / SMB 文件系统、系统文件对话框、签名提示和真实旧数据升级仍需实机反馈。附件的代码提交、校验值与自动验收结果见各平台报告及 SHA256 清单。

反馈请附系统、应用和下载器版本、复现步骤及脱敏诊断。不要发送密码、tracker passkey 或个人缓存。
