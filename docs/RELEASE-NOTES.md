# SeedHarbor 0.1.0rc3 · 测试版

泊种是按需使用的 qBittorrent、Transmission 与 NAS 做种整理工具：先选择保留站点，再按共享文件筛选资源，审核后清理。

## 本版更新

- 连接设置改为按需添加 qBittorrent / Transmission / NAS，各卡片独立保存与测试，右上角状态栏仅显示已添加的连接。
- NAS（SSH）首次连接自动记录主机指纹（TOFU），只需填写主机、端口、用户名和密码；主机指纹异常变化仍会拦截，高级选项支持手动重置。
- 支持根据下载器标签自动匹配未识别站点域名，并在站点页新增“从 GitHub 同步映射与资料”，可在线同步域名映射、站点分类、官种归属及新增图标，无需更新软件。
- 强化清理交互稳定性、后台作业串行提交与后端并发安全，避免堆积未执行的预览文件。

**0.1.0rc2 桌面版可直接通过“软件更新”升级到 0.1.0rc3。** 首次使用或从 rc1 升级请手动下载对应安装包。

## 下载哪个包

| 设备 | 推荐下载 | 打开方式 |
| --- | --- | --- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc3/SeedHarbor-0.1.0rc3-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc3/SeedHarbor-0.1.0rc3-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc3/SeedHarbor-0.1.0rc3-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |

桌面包内置 Python。Windows 需要 WebView2 Runtime，必须保留 EXE 同目录的 `_internal` 文件夹。Mac ZIP 同时提供，供便携使用与自动更新；普通用户无需下载报告、锁文件、源码和 wheel。

本测试版尚无 Apple Developer ID 签名／公证或 Windows 发布者签名，系统可能阻止打开。请遵循系统提示，不要关闭安全保护。下载校验不能替代发布者签名。

## Docker / 源码

镜像：`ghcr.io/miraclestar-w/seedharbor:0.1.0rc3`，支持 Linux amd64 / arm64。

下载仓库中的 `compose.image.yaml` 和 `.env.example`，将后者复制为 `.env`，设置自己的访问密码后运行：

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

升级时更新镜像标签并再次运行上述命令，保留数据卷。NAS / 局域网访问方式见 [部署说明](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DEPLOYMENT.md)。

源码用户可下载 `seedharbor-0.1.0rc3.tar.gz`，使用 Python 3.11+ 运行 `start.sh` / `start.cmd`。首次安装依赖需要联网；已有 Python 环境也可使用 wheel 与 `requirements.lock`。

文件主机通过 SSH 管理，需要 Python 3.11+ 和目录访问权限。桌面内置 Python 不会替远程 NAS 安装 Python。

## 使用与反馈

[快速上手](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/QUICKSTART.md) · [桌面版与更新](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DESKTOP.md)

首次使用请用独立测试目录和可丢弃文件验证。受保护任务可以单次确认解除保护；仍被保留任务引用的文件不会获准删除。清理后查看核实结果，出现不确定状态时先核对，勿重复删除。

自动化验证使用临时数据与模拟下载器，不包含真实 NAS 删除。不同 NAS / SMB 文件系统、系统文件对话框、签名提示和真实旧数据升级仍需实机反馈。附件的代码提交、校验值与自动验收结果见各平台报告及 SHA256 清单。

反馈请附系统、应用和下载器版本、复现步骤及脱敏诊断。不要发送密码、tracker passkey 或个人缓存。
