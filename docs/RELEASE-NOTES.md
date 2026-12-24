# SeedHarbor 0.3.2 · 正式版

> **核心升级**：清理前后自动增量同步下载器与 NAS、合并「同步数据」与「核对 NAS 变化」、清理失败悬浮提示与文件变动诊断、不可选复用做种一键移除异常任务并即时刷新快照。

## 本次主要更新

1. **清理前/后全自动同步闭环**：点击「清理预览」自动先同步下载器与 NAS 变化并过滤已消失的旧残留项；清理执行完成后自动再次同步下载器与 NAS 变化。
2. **「同步数据」一键双同步**：合并下载器增量同步与 NAS 元数据增量核对到同一个按钮。
3. **清理失败醒目提示 & 明确原因**：失败时立即弹出悬浮 `toast`，并列出具体变动/缺失文件数量与示例文件名。
4. **不可选复用做种原因展示与一键移除**：列表行与详情弹窗直接标出未完成/异常成员任务，支持一键「仅移除任务」并实时从清理快照中剔除。

## Docker（推荐，NAS / 服务器）

镜像：`ghcr.io/miraclestar-w/seedharbor:0.3.2`（同步推送 `:latest`），支持 Linux `amd64 / arm64`。

```bash
docker compose -f compose.image.yaml up -d
```

## 桌面安装包（macOS / Windows）

| 平台 | 下载包 | 说明 |
| :--- | :--- | :--- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.2/SeedHarbor-0.3.2-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.2/SeedHarbor-0.3.2-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.2/SeedHarbor-0.3.2-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |
