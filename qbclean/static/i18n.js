'use strict';

const LANG_KEY = 'seedharbor.lang';

const ZH_TO_EN = {
  // Navigation & Topbar
  '工作台': 'Workspace',
  '总览': 'Overview',
  '全部站点': 'Sites',
  '多站做种': 'Cross-Seed',
  '磁盘空间': 'Disk Space',
  '目录与连接': 'Connections & Scope',
  '历史记录': 'History',
  '暂存文件需要检查，未计为释放空间': 'Staged entries need attention; no reclaimed space recorded',
  '请在文件主机上检查以下位置。若存在 entry，请将它恢复到原路径；原路径已有内容时不要覆盖，可改名保留两份。确认内容已保留后，仅移除空暂存目录，再点“核对结果”。本工具不会自动继续删除。': 'Check the locations below on the file host. Restore entry to the original path. If that path is occupied, preserve both under different names without overwriting. Remove only the empty staging directory, then check results. Deletion will not resume automatically.',
  '原路径': 'Original path',
  '暂存目录': 'Staging directory',
  '本机访问': 'Local access',
  '登录保护已启用': 'Password protected',
  '退出登录': 'Sign out',
  '版本信息': 'Version',
  '等待读取下载器': 'Waiting for downloader',
  '本地缓存': 'Local cache',
  '未读取数据': 'No data yet',
  '数据待同步': 'Sync needed',
  '未添加连接': 'No connections',
  '＋ 添加种子': '+ Add Torrent',
  '新版本': 'Update',
  '已连接': 'Online',
  '连接失败': 'Offline',
  '未配置': 'Unconfigured',
  '未启用': 'Disabled',
  '未检查': 'Unchecked',
  '检查中': 'Checking',
  '待检查': 'Stale',
  '查看更新详情': 'Cache details',
  '同步下载器变化': 'Sync downloader',
  '核对 NAS 变化': 'Check NAS changes',
  '完整重读下载器明细': 'Full re-read tasks',
  '完整重扫 NAS': 'Full rescan NAS',

  // Overview
  '做种与空间总览': 'Seeding & Storage Overview',
  '连接下载器，先看清每一份占用。': 'Connect your downloaders and see every byte clearly.',
  '扫描任务明细': 'Scan task details',
  '读取任务明细': 'Read task details',
  '更新任务明细': 'Update task details',
  '↻ 刷新统计': '↻ Refresh',
  '↻ 同步 下载器变化': '↻ Sync Downloader',
  '连接设备，开始整理': 'Connect devices to get started',
  '连接下载器': 'Connect downloader',
  '设置下载器': 'Configure downloader',
  '确认文件目录': 'Confirm directories',
  '可稍后': 'Optional',
  '设置文件主机与目录': 'Configure NAS & paths',
  '读取任务': 'Read tasks',
  '连接与路径映射说明 ↗': 'Connection & path mapping guide ↗',
  '种子任务': 'Torrents',
  '已识别 PT 站点': 'Recognized Sites',
  'Tracker 地址': 'Trackers',
  '已扫描做种占用': 'Scanned Footprint',
  '待扫描': 'Not scanned',
  '磁盘容量': 'Disk Capacity',
  '空间热力图 →': 'Space Treemap →',
  '更新容量': 'Refresh Capacity',
  '读取中…': 'Loading…',
  '站点分布': 'Site Distribution',
  '管理站点 →': 'Manage Sites →',
  '开始整理': 'Start Organizing',
  '先预览，再执行': 'Preview before acting',
  '筛选做种资源': 'Filter Seeding Resources',
  '保留主力站，清理剩余资源': 'Keep core sites, review the rest',
  '检查磁盘残留': 'Inspect Unlinked Files',
  '查看未关联任务的文件与种子': 'Find orphan data and .torrent files',
  '管理站点与保护': 'Manage Sites & Protection',
  '确认 tracker 归属，设置站点规则': 'Verify tracker mapping & protection rules',
  '容量不等于可释放空间': 'Logical size ≠ reclaimable space',
  '查看磁盘残留 →': 'View Unlinked Files →',

  // Sites page
  '关联下载任务': 'Link to tasks',
  '仅保存主页': 'Homepage only',
  '站点清单已更新，请重新打开编辑窗口': 'Site list updated. Reopen the editor and try again.',
  '站点管理': 'Site Manager',
  '常用站点与主页': 'Favorite sites and homepages',
  '← 全部站点': '← All Sites',
  '自定义站点': 'Custom Site',
  '添加站点': 'Add Sites',
  '已启用': 'Enabled',
  '已停用': 'Disabled',
  '搜索站名、域名或备注': 'Search names, domains or notes',
  '搜索我的站点': 'Search my sites',
  '筛选站点分类': 'Filter by category',
  '刷新清单': 'Reload',
  '启用': 'Enable',
  '停用': 'Disable',
  '移出清单': 'Remove',
  '取消选择': 'Clear selection',
  '常用站点': 'Favorites',
  '未设主页': 'No homepage',
  '暂无任务': 'No tasks',
  '未分类': 'Uncategorized',
  '上移': 'Move up',
  '下移': 'Move down',
  '清空筛选后排序': 'Clear filters to reorder',
  '编辑': 'Edit',
  '移出': 'Remove',
  '站点名称': 'Site name',
  '主页': 'Homepage',
  '分类': 'Category',
  '下载任务': 'Tasks',
  '操作': 'Actions',
  '还没有常用站点': 'No favorites yet',
  '从下载任务或站点库添加': 'Add from tasks or catalog',
  '全选筛选结果': 'Select all results',
  '正在读取站点清单…': 'Loading sites…',
  '站点清单已保存': 'Site list saved',
  '没有匹配的站点': 'No matching sites',
  '取消': 'Cancel',
  '搜索站点库': 'Search catalog',
  '站名、别名、域名或 ID': 'Name, alias, domain or ID',
  '添加来源': 'Source',
  '全选当前结果': 'Select all results',
  '清空': 'Clear',
  '添加到清单': 'Add selected',
  '没有可添加的站点': 'No available sites',
  '编辑站点': 'Edit Site',
  '主页地址': 'Homepage URL',
  '备注': 'Note',
  '显示在常用站点': 'Show in favorites',
  '请填写站点名称': 'Enter a site name',
  '请填写 HTTP 或 HTTPS 主页地址，去掉账号、参数和锚点': 'Enter an HTTP or HTTPS homepage without credentials, parameters or fragments',
  '移出站点清单': 'Remove from site list',
  '仅移除以上站点的清单记录，保留下载任务、Tracker 映射和保护规则。': 'Remove these entries only. Keep tasks, tracker mappings and protection rules.',
  '确认移出': 'Confirm removal',
  '该主页已在站点清单中': 'This homepage is already listed',
  '同一站点只能添加一次': 'This site is already listed',
  '站点清单已在其他窗口更新，请刷新清单后重试': 'Site list changed in another window. Reload the list and try again.',
  '站点资料已变化，请刷新后重新选择': 'Site details changed. Reload and select again.',
  '自定义站点需要填写主页地址': 'A custom site requires a homepage',
  '按标签匹配域名': 'Match Domains by Tags',
  '从 GitHub 同步映射与资料': 'Sync Mappings from GitHub',
  '正在从 GitHub 同步…': 'Syncing from GitHub…',
  '规则已保存': 'Rules saved',
  '撤销修改': 'Revert',
  '保存规则': 'Save Rules',
  '已识别': 'Recognized',
  '待确认': 'Unmatched',
  '我确认的': 'Manual',
  '全部分类': 'All Tiers',
  '全部分级': 'All Tiers',
  '十二大 / 潜力站优先': 'Top / Potential First',
  '十二大 / 潜力优先': 'Top / Potential First',
  '按我的分级顺序': 'My Tier Order',
  '文件占用从大到小': 'Footprint (High → Low)',
  'Tracker 地址从多到少': 'Trackers (High → Low)',
  '任务数从多到少': 'Tasks (High → Low)',
  '本站独占从大到小': 'Exclusive Size (High → Low)',
  '我的分级与排序': 'My Tiers & Order',
  '分类说明': 'Tier Guide',
  '清理保护设置与辅种开关': 'Cleanup Protection & Cross-Seed Settings',
  '将共用文件的辅种任务纳入清理': 'Include cross-seed tasks sharing files',
  '下载器标注': 'Downloader Labels',
  '同步 下载器名称与标签': 'Sync Downloader Labels',
  '已识别站点': 'Recognized Sites',
  '待确认域名': 'Unmatched Domains',
  '已记住的手动映射': 'Saved Manual Mappings',
  '逐个确认 →': 'Review Domains →',
  '关联占用': 'Footprint',
  '未统计': 'Unmeasured',
  '独占': 'Exclusive',
  '共享': 'Shared',
  '任务': 'Tasks',

  // Cross-seed page
  '读取多站做种列表': 'Read Resource List',
  '同步列表变化': 'Sync List Changes',
  '读取资源列表': 'Read Resource List',
  '扫描磁盘占用': 'Scan Disk Footprint',
  '核对磁盘变化': 'Check Disk Changes',
  '保留站点': 'Keep Sites',
  '比较站点覆盖': 'Compare Coverage',
  '记住选择': 'Remember',
  '已记住': 'Saved',
  '已选保留站点': 'Selected Keep Sites',
  '全部撤销': 'Clear All',
  '调整保留站点': 'Adjust Keep Sites',
  '选择保留站点': 'Select Keep Sites',
  '重置站点筛选': 'Reset Site Filters',
  '保留筛选站点': 'Keep Filtered',
  '保留全部站点': 'Keep All Sites',
  '反选全部站点': 'Invert Sites',
  '筛选剩余资源': 'Filter Remaining Resources',
  '专注列表': 'Focus List',
  '返回站点选择': 'Back to Sites',
  '全部资源': 'All Resources',
  '多站做种资源': 'Multi-Site',
  '单站资源': 'Single-Site',
  '复用做种': 'Reused Files',
  '更多筛选': 'More Filters',
  '方案': 'Preset',
  '未保存的筛选': 'Unsaved Filter',
  '保存': 'Save',
  '管理': 'Manage',
  '官种归属': 'Release Origin',
  '全部官种归属': 'All Origins',
  '文件名标签': 'Format Tags',
  '全部文件名标签': 'All Formats',
  '下载器': 'Downloader',
  '全部下载器': 'All Downloaders',
  '下载器标签': 'Tags',
  '全部标签': 'All Tags',
  '下载器分类': 'Category',
  '勾选本页': 'Select Page',
  '全选结果': 'Select All',
  '反选': 'Invert',
  '清空选择': 'Clear Selection',
  '取消筛选外的选择': 'Clear Hidden',
  '只看已选': 'Selected Only',
  '重置筛选': 'Reset Filters',
  '显示列': 'Columns',
  '常用信息': 'Standard',
  '做种表现': 'Activity',
  '全部指标': 'All Metrics',
  '审核清理清单': 'Review Cleanup',
  '移动目录': 'Move Directory',
  '批量改标签': 'Batch Tags',
  '批量改 Tracker': 'Batch Trackers',
  '预览：仅移除任务': 'Preview: Tasks Only',
  '预览：任务与文件': 'Preview: Tasks & Files',
  '去重资源': 'Unique Resources',
  '其中多站资源': 'Multi-Site Resources',
  '已由选定站点保留': 'Kept by Selected Sites',
  '剩余待筛选资源': 'Remaining to Review',
  '占用空间': 'Footprint',
  '累计上传': 'Uploaded',
  '做种天数': 'Seeding Days',
  '无活动天数': 'Idle Days',
  '上传回报': 'Upload Ratio',
  '选择条件': 'Eligibility',
  '做种站点': 'Seeding Sites',
  '资源 / 保存位置': 'Resource / Path',

  // Disk page
  '通过 SSH 扫描磁盘': 'Scan Disk via SSH',
  '空间热力图': 'Space Treemap',
  '未关联文件': 'Unlinked Files',
  '刷新视图': 'Refresh View',
  '单任务使用': 'Single Task',
  '未关联': 'Unlinked',
  '引用待补全': 'Unknown Refs',
  '展开小块': 'Expand Small',
  '合并小块': 'Group Small',
  '完整名称': 'Full Name',
  '打开项目 →': 'Open Item →',
  '取消选中': 'Clear',
  '资源与种子': 'Data & .torrent',
  '资源文件': 'Data Files',
  '.torrent 文件': '.torrent Files',
  '按目录勾选': 'Select by Folder',
  '匹配本页中文名': 'Match Titles on Page',
  '当前扫描范围': 'Active Scan Roots',

  // Settings / Connections page
  '软件更新': 'Updates',
  '备份与迁移 ↗': 'Backup & Transfer ↗',
  '设备连接': 'Device Connections',
  '扫描与路径映射': 'Scan Scope & Path Maps',
  '＋ 添加 qBittorrent': '+ Add qBittorrent',
  '＋ 添加 Transmission': '+ Add Transmission',
  '＋ 添加 NAS': '+ Add NAS',
  '连接诊断': 'Diagnostics',
  '密码在本机加密保存': 'Passwords are stored encrypted on this device',
  '重试读取统计': 'Retry reading statistics',
  '还没有添加连接': 'No connections added yet',
  '移除': 'Remove',
  '测试连接': 'Test Connection',
  '管理地址': 'WebUI URL',
  'RPC / WebUI 地址': 'RPC / WebUI URL',
  '用户名': 'Username',
  '密码': 'Password',
  '主机': 'Host',
  '端口': 'Port',
  '高级选项（密钥、Python 与指纹）': 'Advanced (Key, Python & Fingerprint)',
  '远程 Python': 'Remote Python',
  '私钥路径': 'Private Key Path',
  '首次连接时自动记录主机指纹': 'Host fingerprint is recorded automatically on first connect',
  '重置指纹': 'Reset Fingerprint',
  '扫描范围': 'Scan Scope',
  '跟随当前任务目录': 'Follow current torrent directories',
  '导入当前任务目录': 'Import current directories',
  '＋ 添加目录': '+ Add Directory',
  '历史目录台账': 'Directory History',
  '排除目录': 'Excluded Directories',
  '＋ 添加排除目录': '+ Add Exclusion',
  '高级映射': 'Advanced Mappings',
  '保存后的有效范围': 'Effective Scan Scope',
  '保存目录设置': 'Save Directory Settings',

  // Appearance & Updates & Modals
  '界面外观': 'Appearance & Language',
  '配色': 'Theme',
  '曜石黑': 'Obsidian Dark',
  '低亮度 · 深色工作区': 'Low glare · Dark workspace',
  '月光白': 'Moonlight Light',
  '柔和浅灰 · 清晰文字': 'Soft gray · Crisp text',
  '版式': 'Layout',
  '紧凑': 'Compact',
  '舒展': 'Comfortable',
  '专注': 'Focus',
  '语言 / Language': 'Language / 语言',
  '打开使用说明 ↗': 'Open User Guide ↗',
  '检查更新': 'Check for Updates',
  '下载并安装': 'Download & Install',
  '发布页面 ↗': 'Releases Page ↗',
  '查看更新内容': 'Release Notes',
  '启动桌面应用时检查更新': 'Check for updates on desktop startup',
  '接收测试版': 'Include prereleases',
  '添加种子 / 磁力链接': 'Add Torrents / Magnets',
  '目标下载器': 'Target Downloader',
  '保存目录（可选）': 'Save Path (Optional)',
  '分类（qBittorrent，可选）': 'Category (qBittorrent, Optional)',
  '标签（逗号分隔，可选）': 'Tags (Comma-separated, Optional)',
  '磁力链接或种子 URL（每行一条）': 'Magnet links or torrent URLs (one per line)',
  '或选择本地 .torrent 文件（可多选，总计 ≤ 16 MiB）': 'Or choose local .torrent files (multi-select, ≤ 16 MiB total)',
  '添加后保持暂停，不立即开始下载': 'Add in paused state',
  '添加到下载器': 'Add to Downloader',
  '批量修改标签与分类': 'Batch Update Tags & Category',
  '修改任务标签与分类': 'Edit Task Tags & Category',
  '修改标签 / 分类 ↗': 'Edit Tags / Category ↗',
  '移动保存目录 ↗': 'Move Directory ↗',
  '批量改 Tracker ↗': 'Batch Edit Trackers ↗',
  '标签操作方式': 'Tag Action',
  '追加标签（保留原有标签）': 'Add tags (keep existing)',
  '移除指定标签': 'Remove specified tags',
  '替换单个标签（旧标签 → 新标签）': 'Replace a tag (old → new)',
  '覆盖设为指定标签（清空原标签）': 'Set exact tags (replace all)',
  '标签（逗号分隔）': 'Tags (comma-separated)',
  '原标签': 'Old Tag',
  '新标签': 'New Tag',
  '同时修改分类（仅 qBittorrent；留空则不改动）': 'Set Category (qBittorrent only; leave blank to keep)',
  '应用到下载器': 'Apply Changes',
  '批量修改 Tracker': 'Batch Edit Trackers',
  '操作方式': 'Action',
  '替换 Tracker 域名或片段（保留原有 passkey）': 'Replace tracker host/text (preserves passkey)',
  '追加新的 Tracker 地址': 'Add tracker URLs',
  '查找内容（例如旧域名）': 'Find (e.g. old domain)',
  '替换为（例如新域名）': 'Replace with (e.g. new domain)',
  '要追加的 Tracker 地址（每行一条）': 'Tracker URLs to add (one per line)',
  '执行批量修改': 'Apply Batch Update',
  '移动种子与文件到其他目录': 'Move Torrents & Files',
  '移动任务与文件到其他目录': 'Move Task & Files',
  '目标保存目录（下载器路径）': 'Target Directory (Downloader Path)',
  '自动联动移动共用同一文件的全部辅种任务（强烈推荐，防止其他站点红种）': 'Automatically move all sibling cross-seed tasks sharing the same files (recommended)',
  '同时由下载器移动磁盘文件（取消勾选仅对 Transmission 生效：只改指向目录、不搬文件）': 'Move files on disk via downloader (unchecking only repoints Transmission without moving)',
  '开始移动': 'Start Move',

  // Login page
  '登录这台设备上的做种整理工作台。': 'Sign in to the SeedHarbor workspace on this device.',
  '访问密码': 'Access Password',
  '进入工作台': 'Sign In',
  '使用部署时设置的访问密码。下载器与 NAS 账号在工作台内单独配置。': 'Use the server access password configured at deployment. Downloader and NAS credentials are managed inside the app.',
  '站点详情': 'Site Details',
  '标签匹配域名': 'Match by Labels',
  '站点补打标签': 'Auto-Tag Sites',
  '同步站点库': 'Sync Catalog',
  '批量操作与清理预览': 'Batch Actions & Cleanup Preview',
  '改标签': 'Tags',
  '改 Tracker': 'Trackers',
  '预览：仅删任务': 'Preview: Tasks Only',
  '清退非保留站': 'Clean Unselected Sites',
  '保留站精简': 'Optimize Kept Sites',
  '保留站综合性价比评估': 'Kept-Site Value & Cleanup Advisor',
  '仅评估所选保留站内的综合价值，忽略未勾选站点': 'Evaluates value strictly across selected kept sites; unselected sites are ignored',
  '自动最佳状态': 'Auto Optimal',
  '按目标腾盘': 'Target Space',
  '魔力跌幅护栏': 'Bonus Drop Guardrail',
  '≤ 3%（保守）': '≤ 3% (Conservative)',
  '≤ 5%（推荐）': '≤ 5% (Recommended)',
  '≤ 10%（激进腾盘）': '≤ 10% (Aggressive)',
  '目标腾盘 (GiB)': 'Target Reclaim (GiB)',
  '保护稀缺官种（≤3人）': 'Protect rare official (≤3 seeders)',
  '建议清理': 'Recommended to Clean',
  '预计腾出空间': 'Est. Space Reclaimed',
  '预计减少做种量': 'Est. Seeding Reduction',
  '所选站魔力影响': 'Kept-Site Bonus Impact',
  '一键勾选建议清理': 'Select Recommended',
  '清空勾选': 'Clear Selection',
  '全部所选站资源': 'All Kept-Site Resources',
  '仅看最佳建议清理': 'Recommended Only',
  '低效 / 可按需清理': 'Low / Borderline Value',
  '仅看建议保留': 'Recommended to Keep',
  '仅看已勾选': 'Selected Only',
  '资源与评估理由': 'Resource & Reasons',
  '所选站覆盖': 'Kept Sites',
  '保留价值（越高越留）': 'Keep Value (Higher = Keep)',
  '魔力性价比': 'Bonus Efficiency',
  '所选站上传 / 静默': 'Upload / Idle',
  '可腾空间': 'Reclaimable',
  '评分依据与阈值说明': 'Scoring & Thresholds',
  '站点工具 ▾': 'Site Tools ▾',
  '批量选择 ▾': 'Select ▾',
  '更多操作 ▾': 'More Actions ▾',
  '评估范围（保留站）': 'Scope (Kept Sites)',
  '已勾选清理': 'Selected to Clean',
  '沿用已记住的保留站': 'Use Saved Kept Sites',
  '展开站点选择器': 'Open Site Picker',
  '推荐清理': 'Recommended',
  '几乎无损': 'Negligible',
  '保留站精简预览': 'Kept-Site Cleanup Preview',
  '可安全释放空间': 'Safely Reclaimable',
  '开始清理 →': 'Start Cleanup →',
  '每小时魔力': 'Hourly Bonus',
  '站点占用 Top 6': 'Top 6 Sites by Size',
  '清理': 'Cleanup',
  '站点': 'Sites',
  '空间': 'Space',
  '设置': 'Settings',
  '磁盘残留': 'Orphan Files',
  '外观与性能': 'Appearance & Performance',
  '打开外观预览': 'Open Appearance',
  '性能模式（关闭顶栏、侧栏与抽屉的毛玻璃特效，在 Intel Mac 上滚动更流畅）': 'Performance Mode (disable glass blur for smoother scrolling on Intel Mac)',
  '预览：删任务与文件': 'Preview: Tasks & Files',
  '按站点补打标签': 'Auto-Tag by Site',
  '按已识别站点补打标签': 'Auto-Tag Torrents by Recognized Site',
  '确认写入下载器': 'Apply to Downloader',
  '异常 / 红种资源': 'Anomalies / Unregistered',
  '异常 / 红种': 'Anomalies / Unregistered',
  '无外部硬链接（真可腾盘）': 'No External Hardlinks (Reclaimable)',
  '无外部硬链接': 'No External Hardlinks',
  '魔力产出估算': 'Seeding Bonus Estimate',
  '魔力性价比排行 ↗': 'Bonus Efficiency Rank ↗',
  '调整公式参数 ↗': 'Edit Formula ↗',
  '预计时魔': 'Est. Bonus/h',
  '当前 A 值': 'Total A',
  '基础饱和度': 'Base Saturation',
  '在保官种': 'Official Torrents',
  '保存并重算': 'Save & Recalculate',
  '恢复站点预设': 'Reset to Preset',
  '← 返回站点详情': '← Site Details',
  '极佳': 'Top',
  '金种': 'High',
  '良种': 'Good',
  '低效': 'Low',
  '按上传量排序': 'Sort by Upload',
  '魔力性价比高 → 低（金种）': 'Bonus/GiB High → Low',
  '魔力性价比低 → 高（可优先清理）': 'Bonus/GiB Low → High (Clean First)',
  '单种魔力 A 值从高到低': 'Torrent A-Value High → Low',
  '访问站点 ↗': 'Visit Site ↗',
  '特色标签': 'Specialties',
  '来源 ↗': 'Source ↗',
  '影视': 'Film & TV',
  '影视,原盘': 'Film & TV, Discs',
  '体育': 'Sports',
  '动画': 'Animation',
  '印度': 'India',
  '外语': 'Languages',
  '少儿': 'Children',
  '巴西': 'Brazil',
  '教育网': 'Campus',
  '文学': 'Literature',
  '有声书': 'Audiobooks',
  '漫画': 'Comics',
  '电视剧': 'TV Series',
  '画集': 'Artbooks',
  '综艺': 'Variety',
  '软件': 'Software',
  '轻小说': 'Light Novels',
  '运动': 'Sports',
  '高清': 'HD',
  '成人': 'Adult',
  '学习': 'Learning',
  '纪录片': 'Documentaries',
  '电子书': 'E-books',
  '有声': 'Audiobooks',
  '站庆日期': 'Anniversary',
  '近期站庆': 'Upcoming Anniversaries',
  '近期站庆提醒': 'Upcoming Site Anniversaries',
  '今天站庆': 'Anniversary Today',
  '综合': 'General',
  '原盘': 'Blu-ray',
  '压制': 'Encodes',
  '动漫': 'Anime',
  '音乐': 'Music',
  '无损': 'Lossless',
  '教育': 'Edu',
  '海外': 'Overseas',
  '游戏': 'Games',
  '电影': 'Movies',
  '剧集': 'TV',
  '调整映射 ↗': 'Edit Mapping ↗',
  '确认归属 ↗': 'Confirm Site ↗',
  '保存策略': 'Save Policy',
  '高级阈值 ↗': 'Thresholds ↗',
  '完全保留': 'Keep All',
  '按规则筛选': 'Filter by Rules',
  '整站清退': 'Exit Site',
  '上一页': 'Prev',
  '下一页': 'Next',
};

const PATTERNS = [
  [/^已选 ([\d,]+) 个站点$/, (_, n) => n + ' selected'],
  [/^下载任务 \((\d+)\)$/, (_, n) => 'Tasks (' + n + ')'],
  [/^全部可添加 \((\d+)\)$/, (_, n) => 'All available (' + n + ')'],
  [/^选择 (.+)$/, (_, name) => 'Select ' + name],
  [/^(.+) 常用站点$/, (_, name) => name + ' favorite'],
  [/^工作台 \/ (.+)$/, (_, p) => 'Workspace / ' + (ZH_TO_EN[p] || p)],
  [/^↑ 新版本 (.+)$/, (_, v) => '↑ Update ' + v],
  [/^新版本 (.+)$/, (_, v) => 'Update ' + v],
  [/^软件更新 · (.+)$/, (_, v) => 'Updates · ' + translateText(v)],
  [/^当前版本 (.+)$/, (_, v) => 'Current version ' + v],
  [/^已信任主机指纹：(.+)$/, (_, fp) => 'Trusted fingerprint: ' + fp],
  [/^共 ([\d,]+) 条记录$/, (_, n) => `${n} records`],
  [/^([\d,]+) 个任务$/, (_, n) => `${n} tasks`],
  [/^([\d,]+) 份资源$/, (_, n) => `${n} resources`],
  [/^([\d,]+) 个站点$/, (_, n) => `${n} sites`],
  [/^([\d,]+) 个目录$/, (_, n) => `${n} directories`],
  [/^· ([\d,]+) 个目录$/, (_, n) => `· ${n} directories`],
  [/^([\d,]+) 个任务 ↗$/, (_, n) => `${n} tasks ↗`],
  [/^同步 (.+)$/, (_, t) => 'Synced ' + t],
  [/^批量修改 (.+) 的 Tracker$/, (_, s) => `Batch Edit Trackers · ${s}`],
  [/^(今天站庆|\d+ 天后站庆)(?: · (\d+) 周年)?$/, (_, d, y) => (d==='今天站庆'?'Anniversary Today':`Anniversary in ${parseInt(d,10)} ${parseInt(d,10)===1?'day':'days'}`)+(y?` · ${y} years`:'')],
  [/^站庆 (\d+)天后$/, (_, d) => `Anniversary ${d}d`],
  [/^站庆 今天$/, () => 'Anniversary Today'],
];

function normalizeLang(value) {
  return value === 'en' ? 'en' : 'zh-CN';
}

function readLang() {
  try {
    return normalizeLang(localStorage.getItem(LANG_KEY));
  } catch {
    return 'zh-CN';
  }
}

let currentLang = readLang();
let i18nObserver = null;
const originalText = new WeakMap();
const originalAttrs = new WeakMap();

function translateText(raw) {
  if (typeof raw !== 'string') return raw;
  const trimmed = raw.trim();
  if (!trimmed) return raw;
  if (Object.prototype.hasOwnProperty.call(ZH_TO_EN, trimmed)) {
    return raw.replace(trimmed, ZH_TO_EN[trimmed]);
  }
  for (const [re, fn] of PATTERNS) {
    if (re.test(trimmed)) {
      return raw.replace(trimmed, trimmed.replace(re, fn));
    }
  }
  return raw;
}

function translateNode(node, lang) {
  if (!node) return;
  if (node.nodeType === 3) {
    const parent = node.parentElement;
    const parentTag = parent?.tagName;
    if (parentTag === 'SCRIPT' || parentTag === 'STYLE' || parentTag === 'CODE' || parentTag === 'PRE') return;
    if (parent?.closest?.('[data-no-i18n]')) return;
    if (!originalText.has(node)) originalText.set(node, node.nodeValue);
    const source = originalText.get(node);
    const next = lang === 'en' ? translateText(source) : source;
    if (node.nodeValue !== next) node.nodeValue = next;
    return;
  }
  if (node.nodeType !== 1) return;
  if (node.tagName === 'SCRIPT' || node.tagName === 'STYLE' || node.hasAttribute('data-no-i18n')) return;
  let saved = originalAttrs.get(node);
  if (!saved) {
    saved = {};
    originalAttrs.set(node, saved);
  }
  for (const attr of ['placeholder', 'title', 'aria-label']) {
    if (!node.hasAttribute(attr)) continue;
    if (!(attr in saved)) saved[attr] = node.getAttribute(attr);
    const src = saved[attr];
    const next = lang === 'en' ? translateText(src) : src;
    if (node.getAttribute(attr) !== next) node.setAttribute(attr, next);
  }
  for (const child of node.childNodes) {
    translateNode(child, lang);
  }
}

function applyI18n(root = document.body) {
  document.documentElement.lang = currentLang;
  if (!root) return;
  if (i18nObserver) {
    i18nObserver.disconnect();
    i18nObserver = null;
  }
  translateNode(root, currentLang);
  if (currentLang === 'en' && typeof MutationObserver === 'function') {
    let pendingNodes = new Set(), rafId = 0;
    const flush = () => {
      rafId = 0;
      if (currentLang !== 'en' || !i18nObserver) return;
      const batch = [...pendingNodes];
      pendingNodes.clear();
      i18nObserver.disconnect();
      try {
        for (const target of batch) translateNode(target, 'en');
      } finally {
        if (currentLang === 'en' && i18nObserver) {
          i18nObserver.observe(document.body, { childList: true, subtree: true, characterData: true });
        }
      }
    };
    i18nObserver = new MutationObserver(mutations => {
      if (currentLang !== 'en') return;
      for (const m of mutations) {
        if (m.type === 'characterData') {
          originalText.set(m.target, m.target.nodeValue);
          pendingNodes.add(m.target);
        } else {
          for (const added of m.addedNodes) pendingNodes.add(added);
        }
      }
      if (!rafId && pendingNodes.size) rafId = requestAnimationFrame(flush);
    });
    i18nObserver.observe(document.body, { childList: true, subtree: true, characterData: true });
  }
  for (const btn of document.querySelectorAll('[data-lang-choice]')) {
    btn.setAttribute('aria-pressed', String(btn.dataset.langChoice === currentLang));
  }
  const singleBtn = document.getElementById('topbar-lang-toggle');
  if (singleBtn && singleBtn.tagName === 'BUTTON') {
    singleBtn.textContent = currentLang === 'en' ? 'EN' : '中';
    singleBtn.setAttribute('aria-pressed', String(currentLang === 'en'));
  }
}

function getLang() {
  return currentLang;
}

function setLang(next) {
  currentLang = normalizeLang(next);
  try {
    localStorage.setItem(LANG_KEY, currentLang);
  } catch {}
  applyI18n(document.body);
}

if (typeof document !== 'undefined') {
  const bootI18n = () => {
    if (currentLang === 'en') applyI18n(document.body);
    else {
      for (const btn of document.querySelectorAll('[data-lang-choice]')) {
        btn.setAttribute('aria-pressed', String(btn.dataset.langChoice === currentLang));
      }
    }
    const topbarLang = document.getElementById('topbar-lang-toggle');
    if (topbarLang) {
      if (topbarLang.tagName === 'BUTTON') {
        topbarLang.textContent = currentLang === 'en' ? 'EN' : '中';
        topbarLang.addEventListener('click', () => setLang(currentLang === 'en' ? 'zh-CN' : 'en'));
      } else {
        topbarLang.addEventListener('click', event => {
          const btn = event.target.closest?.('[data-lang-choice]');
          if (btn) setLang(btn.dataset.langChoice);
        });
      }
    }
    const toggle = document.getElementById('login-lang-toggle');
    if (toggle) {
      const updateToggle = () => { toggle.textContent = currentLang === 'en' ? '简体中文' : 'English'; };
      updateToggle();
      toggle.addEventListener('click', () => { setLang(currentLang === 'en' ? 'zh-CN' : 'en'); updateToggle(); });
    }
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bootI18n);
  else bootI18n();
}

if (typeof module !== 'undefined') {
  module.exports = { translateText, normalizeLang };
}
