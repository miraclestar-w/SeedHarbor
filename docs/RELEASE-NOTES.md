# SeedHarbor 0.1.0rc4 · 测试版

泊种是按需使用的 qBittorrent、Transmission 与 NAS 做种整理工具：先选择保留站点，再按共享文件筛选资源，审核后清理。

## 本版更新

- 右上角支持一键跳转已添加的 qBittorrent / Transmission WebUI，并新增“＋ 添加种子”弹窗（支持磁力链接、URL 与本地 `.torrent` 文件，指定保存目录、分类、标签及暂停状态）。
- 新增批量增删/修改标签与分类、批量修改 Tracker（后端直接替换，不回传 passkey），以及批量移动种子与文件到其他目录（默认自动联动共用同一文件的全部辅种任务，防止其他站点红种）。
- 所有弹窗支持点击弹窗外部关闭；发现新版本时在右上角自动显示高亮更新提示，更新检查支持 `ETag` 缓存减少 GitHub 匿名 API 限流。
- 内置 14 条常见 PT 站点补充域名映射，支持通过“从 GitHub 同步映射与资料”在线热更新域名映射、站点分类、官种归属与图标。

**0.1.0rc2 / rc3 桌面版可直接通过“软件更新”升级到 0.1.0rc4。**

## 下载哪个包

| 设备 | 推荐下载 | 打开方式 |
| --- | --- | --- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc4/SeedHarbor-0.1.0rc4-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc4/SeedHarbor-0.1.0rc4-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.1.0rc4/SeedHarbor-0.1.0rc4-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |

桌面包内置 Python。Windows 需要 WebView2 Runtime，必须保留 EXE 同目录的 `_internal` 文件夹。Mac ZIP 同时提供，供便携使用与自动更新；普通用户无需下载报告、锁文件、源码和 wheel。

本测试版尚无 Apple Developer ID 签名／公证或 Windows 发布者签名，系统可能阻止打开。请遵循系统提示，不要关闭安全保护。下载校验不能替代发布者签名。

## Docker / 源码

镜像：`ghcr.io/miraclestar-w/seedharbor:0.1.0rc4`，支持 Linux amd64 / arm64。

下载仓库中的 `compose.image.yaml` 和 `.env.example`，将后者复制为 `.env`，设置自己的访问密码后运行：

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

升级时更新镜像标签并再次运行上述命令，保留数据卷。NAS / 局域网访问方式见 [部署说明](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DEPLOYMENT.md)。

源码用户可下载 `seedharbor-0.1.0rc4.tar.gz`，使用 Python 3.11+ 运行 `start.sh` / `start.cmd`。首次安装依赖需要联网；已有 Python 环境也可使用 wheel 与 `requirements.lock`。

文件主机通过 SSH 管理，需要 Python 3.11+ 和目录访问权限。桌面内置 Python 不会替远程 NAS 安装 Python。

## 使用与反馈

[快速上手](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/QUICKSTART.md) · [桌面版与更新](https://github.com/miraclestar-w/SeedHarbor/blob/main/docs/DESKTOP.md)

首次使用请用独立测试目录和可丢弃文件验证。受保护任务可以单次确认解除保护；仍被保留任务引用的文件不会获准删除。清理后查看核实结果，出现不确定状态时先核对，勿重复删除。

自动化验证使用临时数据与模拟下载器，不包含真实 NAS 删除。不同 NAS / SMB 文件系统、系统文件对话框、签名提示和真实旧数据升级仍需实机反馈。附件的代码提交、校验值与自动验收结果见各平台报告及 SHA256 清单。

反馈请附系统、应用和下载器版本、复现步骤及脱敏诊断。不要发送密码、tracker passkey 或个人缓存。
