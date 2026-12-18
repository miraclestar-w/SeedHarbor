# SeedHarbor 0.3.1 · 正式版

> **核心升级**：30 天持久登录免重复输保护码、下载器全列补齐与服务端排序修复、列宽顺序自动记忆、移动端 PWA 顶部导航与弹窗全面适配、自定义设备命名、PTD 备份导入与插件中心。

## 本次主要更新

1. **30 天登录会话持久化**：NAS / Docker 密码保护模式会话哈希持久化落盘（`0600` 权限），重启容器或 NAS 不再要求重输登录保护码，有效期由 12 小时延长至 30 天。
2. **下载器管理表格与排序完善**：新增「做种」「下载用户」及 7 项可选列（已下载/剩余时间/做种时长/完成时间/最后活动/分类/保存路径）与「本地错误」筛选；修复 Tabulator 前端排序与服务端排序冲突；解除「名称」列宽度限制并持久化记住列宽、显隐与列顺序；100% 任务隐藏进度条；全面替换原生浏览器确认框。
3. **移动端 / PWA 深度适配**：重构顶部横向导航栏、筛选抽屉关闭按钮与遮罩、全站视口内浮层弹窗及禁止 iOS 输入聚焦自动放大。
4. **自定义设备命名与站点工作台**：设置内所有下载器与 NAS 支持自定义名称并联动侧边栏与单色 Lucide 图标；新增站点加密凭据、账号数据同步/签到/聚合搜索、PT-Depiler 备份导入及内置 Cron 插件中心。

## Docker（推荐，NAS / 服务器）

镜像：`ghcr.io/miraclestar-w/seedharbor:0.3.1`（同步推送 `:latest`），支持 Linux `amd64 / arm64`。

```bash
docker compose -f compose.image.yaml up -d
```

## 桌面安装包（macOS / Windows）

| 平台 | 下载包 | 说明 |
| :--- | :--- | :--- |
| Apple 芯片 Mac | [macOS arm64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.1/SeedHarbor-0.3.1-macos-arm64.dmg) | 打开 DMG，将 SeedHarbor 拖入“应用程序” |
| Intel Mac | [macOS x64 DMG](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.1/SeedHarbor-0.3.1-macos-x64.dmg) | 同上 |
| Windows x64 | [Windows 便携 ZIP](https://github.com/miraclestar-w/SeedHarbor/releases/download/v0.3.1/SeedHarbor-0.3.1-windows-x64.zip) | 完整解压，运行 `SeedHarbor/SeedHarbor.exe` |
