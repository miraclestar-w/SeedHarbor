# SeedHarbor 0.3.0 · 正式版

> **核心升级**：全新 `qui` 风格 PT 玩家一体化辅助工作台、qB + TR 双端实时下载器管理、热缓存 + 增量同步 + 服务端分页百倍提速、全量实例参数编辑、三级缓存影视海报浮窗与脱敏运行日志。

## 本次主要更新

1. **`qui` 风格双端下载器管理**：统一管理 qBittorrent 与 Transmission 实时任务，支持左侧多选筛选（合并同站多 Tracker 域名并带 282 站点图标）、可拖拽调序表格列、底部可拖拽调高五分页详情卡片（常规/内容/节点与 Tracker/全量辅种/标签与路径）及右键菜单。
2. **热缓存 + 增量同步 + 持久化磁盘缓存**：`ClientSyncHub` 复用长连接并发增量拉取 + 服务端筛选/排序/分页，搭配 `view-cache.json.gz` 与历史统计缓存，6,500+ 种子下翻页 `< 65 ms`、重启首屏提速 25×–60×。
3. **完整实例设置 & 影视海报浮窗**：5 分页实例设置支持 qB 198 项 / TR 59 项全部参数实时读写；悬停种子名称显示影视规格与海报（支持浏览器+内存+磁盘三级缓存及悬停放大高清图）。
4. **总览仪表盘重塑 & 运行日志诊断**：四层网格总览页接入 3 秒实时速率轮询；侧边栏底部新增「运行日志」实时查看与一键复制报错入口（自动脱敏 passkey/token）。

## Docker（推荐，NAS / 服务器）

镜像：`ghcr.io/miraclestar-w/seedharbor:0.3.0`（同步推送 `:latest`），支持 Linux `amd64 / arm64`。

```bash
docker compose -f compose.image.yaml up -d
```

## 桌面安装包（macOS / Windows）

| 平台 | 下载包 | 说明 |
| :--- | :--- | :--- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.0/SeedHarbor-0.3.0-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.0/SeedHarbor-0.3.0-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.0/SeedHarbor-0.3.0-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |
