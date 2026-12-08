# SeedHarbor 0.1.0rc6 · 测试版

泊种是按需使用的 qBittorrent、Transmission 与 NAS 做种整理工具：先选择保留站点，再按共享文件筛选资源，审核后清理。

## 本版更新

- 修复每次重启应用需要重新输入 SSH / 下载器密码的问题：密码现通过 `0600` 权限独立加密存储于本地数据目录，重启自动恢复；明文绝不写入 `connection.json` 或配置导出。
- 修复 GitHub 匿名 API 速率上限（403）导致右上角自动更新提示不弹出的问题：限流时自动降级通过 `releases.atom` + `SHA256SUMS` 校验检测与一键更新，并新增每 30 分钟后台定时检测。
- 包含 0.1.0rc5 的全部改进：轻量级中英文切换、站点页顶部同步与标签匹配按钮、全站双主题下拉框样式统一重绘。

**0.1.0rc2 / rc3 / rc4 / rc5 桌面版可直接通过“软件更新”升级到 0.1.0rc6。**

## 下载哪个包

| 设备 | 推荐下载 | 打开方式 |
| --- | --- | --- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc6/SeedHarbor-0.1.0rc6-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc6/SeedHarbor-0.1.0rc6-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc6/SeedHarbor-0.1.0rc6-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |

桌面包内置 Python。Windows 需要 WebView2 Runtime，必须保留 EXE 同目录的 `_internal` 文件夹。Mac ZIP 同时提供，供便携使用与自动更新；普通用户无需下载报告、锁文件、源码和 wheel。

本测试版尚无 Apple Developer ID 签名／公证或 Windows 发布者签名，系统可能阻止打开。请遵循系统提示，不要关闭安全保护。下载校验不能替代发布者签名。

## Docker / 源码

镜像：`ghcr.io/miraclestar-w/seedharbor:0.1.0rc6`，支持 Linux amd64 / arm64。

下载仓库中的 `compose.image.yaml` 和 `.env.example`，将后者复制为 `.env`，设置自己的访问密码后运行：

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

升级时更新镜像标签并再次运行上述命令，保留数据卷。NAS / 局域网访问方式见 [部署说明](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DEPLOYMENT.md)。

源码用户可下载 `seedharbor-0.1.0rc6.tar.gz`，使用 Python 3.11+ 运行 `start.sh` / `start.cmd`。首次安装依赖需要联网；已有 Python 环境也可使用 wheel 与 `requirements.lock`。

文件主机通过 SSH 管理，需要 Python 3.11+ 和目录访问权限。桌面内置 Python 不会替远程 NAS 安装 Python。

## 使用与反馈

[快速上手](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/QUICKSTART.md) · [桌面版与更新](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DESKTOP.md)

首次使用请用独立测试目录和可丢弃文件验证。受保护任务可以单次确认解除保护；仍被保留任务引用的文件不会获准删除。清理后查看核实结果，出现不确定状态时先核对，勿重复删除。

自动化验证使用临时数据与模拟下载器，不包含真实 NAS 删除。不同 NAS / SMB 文件系统、系统文件对话框、签名提示和真实旧数据升级仍需实机反馈。附件的代码提交、校验值与自动验收结果见各平台报告及 SHA256 清单。

反馈请附系统、应用和下载器版本、复现步骤及脱敏诊断。不要发送密码、tracker passkey 或个人缓存。
