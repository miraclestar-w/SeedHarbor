# 部署与目录配置

SeedHarbor 是按需使用的单用户管理工具。同一个实例管理一组 qBittorrent、Transmission 和一个 SSH 文件主机；多人需要隔离的数据时，应使用独立实例和数据目录。

## 本机启动

普通 macOS / Windows 使用者优先选择 [桌面版](DESKTOP.md)：完整解压后双击，不需要 Python。桌面窗口关闭即退出；忙碌时阻止关闭，同一数据目录有进程锁。下表是源码／Python 包的备用启动方式，需要 Python 3.11+，首次安装会下载依赖。

| 平台 | 操作 |
| --- | --- |
| macOS / Linux | 终端进入项目目录，运行 `./start.sh` |
| Windows | 安装 Python 并加入 PATH，双击 `start.cmd`；也可在终端运行它 |
| 已安装 Python 包 | `python -m qbclean` 或 `seedharbor` |

打开 `http://127.0.0.1:8765/`。默认只允许本机访问，不需要应用登录密码。Windows 主机不需要安装 Linux；远程 NAS 文件操作通过 SSH 执行。

macOS 提示局域网访问权限时，允许实际运行的 Python／终端访问。Linux 安装包可能需要另外安装系统的 `python3-venv`。启动脚本和 Docker 从 `requirements.lock` 安装固定版本并校验包文件哈希；第一次安装中断后，再运行启动脚本会重试。手动安装时，先在虚拟环境中执行 `python -m pip install --require-hashes -r requirements.lock`，再执行 `python -m pip install --no-deps -e .`。

源码启动优先使用项目的 `.local/`；已安装的包默认使用 macOS 的 `~/Library/Application Support/SeedHarbor`、Windows 的 `%LOCALAPPDATA%\SeedHarbor`、Linux 的 `~/.local/share/seedharbor`。`QBCLEAN_DATA` 可指定自己的目录。项目运行目录与 NAS 下载目录相互独立。

## Docker：本机、NAS 或其他服务器

### 使用预构建镜像

镜像地址为 `ghcr.io/miraclestar-w/seedharbor:0.1.0rc2`，同一标签支持 Linux amd64 和 arm64。公开镜像无需 GitHub 登录。

将仓库中的 `compose.image.yaml` 和 `.env.example` 放在同一目录，然后执行：

```sh
cp .env.example .env
# 编辑 .env，填写自己的 SEEDHARBOR_PASSWORD（12–256 字符）
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
```

该方式只拉取镜像，不构建源码；安全设置与下面的源码构建方式相同。使用私有 Fork 镜像时，再用具备读取权限的账号登录 GHCR；令牌只在 Docker 登录密码提示中输入，不写入 Compose。

### 更新容器

软件更新页可检查新版本；容器不会自行替换运行中的程序。将 `compose.image.yaml` 的镜像标签改为目标版本，执行 `docker compose -f compose.image.yaml pull`，再执行 `docker compose -f compose.image.yaml up -d`。保留原数据卷，避免在清理或扫描期间重建。

### 从源码构建

```sh
cp .env.example .env
# 编辑 .env，填写自己的 SEEDHARBOR_PASSWORD（12–256 字符）
docker compose up -d --build
```

Windows 可以用 `copy .env.example .env`，其余 Docker 命令相同。Compose 默认只发布到本机 `127.0.0.1:8765`，且容器始终要求登录。运行完毕可执行 `docker compose stop`；下次 `docker compose start`。应用不需要长期运行。

部署到 NAS／服务器时，在 `.env` 调整：

```dotenv
SEEDHARBOR_BIND_IP=0.0.0.0
SEEDHARBOR_PORT=8765
SEEDHARBOR_ALLOWED_HOSTS=192.168.1.10,nas.local
```

把示例 IP／主机名替换成自己浏览器访问服务器时使用的地址，不填写协议、端口或路径，不使用 `*`。本地与远程访问都需要部署时设置的密码；登录有效期 12 小时，服务重启后重新登录。密码连续尝试受速率限制。

容器以 UID 10001 的普通用户运行；根文件系统只读，临时目录和 `/data` 可写，不需要特权、Docker socket 或下载目录挂载。`/data` 的命名卷 `seedharbor-data` 保存连接设置、缓存和历史；停止或重建容器会保留数据。不要在保留数据时使用 `docker compose down -v`。

密码环境变量可以被宿主机管理员通过 Docker 配置看到。使用 Docker secret 时，可以直接为容器设置 `QBCLEAN_PASSWORD_FILE=/run/secrets/seedharbor_password` 并挂载对应文件，替代 `QBCLEAN_PASSWORD`。Compose 示例使用环境变量，便于本机快速部署；两者的密码都不写入应用的连接配置。

使用宿主机目录替代命名卷时，需保证 UID 10001 能读写该目录。SSH 私钥可只读挂载到容器内，例如 `/keys/id_ed25519`，在连接页填写这个**容器内路径**。不挂载密钥时，也可在页面输入 SSH 密码。下载器与 SSH 密码在数据目录中加密保存，重启后可继续使用；密钥与密文保存在同一数据目录，应限制该目录的访问权限。

### HTTPS 反向代理

直接 HTTP 仅用于可信局域网；跨不可信网络使用 HTTPS 反向代理或 VPN。代理应保留浏览器的 `Host`，转发 `X-Forwarded-Proto`，并限制应用端口只能由该代理访问。在 `.env` 中设置：

```dotenv
SEEDHARBOR_ALLOWED_HOSTS=seedharbor.example.com
SEEDHARBOR_SECURE_COOKIE=1
SEEDHARBOR_TRUSTED_PROXIES=172.20.0.10
```

最后一项是应用实际看到的代理地址，可以填写明确的 IP／网段，不能用 `*`。启用安全 Cookie 后，应用拒绝普通 HTTP 页面访问；容器内部只返回简单健康状态的回环健康检查仍然可用。

这不是多用户权限系统：登录者可修改连接、预览并确认清理。不要把这个实例当成公共网站发布。

## Windows、macOS、Linux 与各类 NAS 目录

应用运行在哪个系统，和被管理文件在哪个系统没有绑定。文件主机需要 SSH 和 Python 3.11+；连接页的远程 Python 默认为自动检测 `python3`、`python`、`py -3`，也可手动选择。

| 文件主机 / 下载器路径 | 示例实际路径 |
| --- | --- |
| 群晖等 Linux NAS | `/volume1/downloads` |
| 飞牛 | `/vol1/1000/PT`，以实际 SSH 路径为准 |
| 威联通等 Linux NAS | `/share/Downloads`；如为符号链接，使用实际目录 |
| 普通 Linux | `/mnt/storage/downloads` |
| macOS | `/Volumes/Media/Downloads` |
| Windows 本地盘 | `D:\Downloads` 或 `D:/Downloads` |
| Windows SMB / UNC | `\\nas\media\Downloads` |

不同 NAS 的目录没有固定模板，工具以下载器保存／临时目录为线索，使用者确认 SSH 下的实际位置。不要填写网页文件管理器的 URL、`smb://` 或资源管理器中的显示名称。

### 路径映射

“目录与连接 → 扫描目录 → 高级映射”每行写 `下载器路径 = SSH 实际路径`。例如：

```text
/downloads = /volume1/downloads
D:\Downloads = /volume1/downloads
\\nas\media\Downloads = /volume1/downloads
/downloads = D:\Downloads
/media = /Volumes/Media
```

映射使用最长匹配目录前缀，不移动文件。Windows 来源匹配不区分大小写，但映射到 Linux/macOS 时保留文件名原有大小写。Windows 目标统一为 `/` 分隔的小写内部标识，避免同一文件因为大小写或斜杠不同重复统计。

多个下载器使用同一批文件时，要把它们的路径映射到同一个实际位置。qB 的路径映射和扫描范围必须使用同一文件主机的目录。Windows 的映射盘符可能只对交互登录用户存在，SSH 会话看不到时改用 UNC 路径；SSH 账号还须有相应网络共享访问权限。

### Windows 原生文件操作的范围

Windows 文件主机需要启用 OpenSSH Server、安装 Python 3.11+ 并授予文件权限。实现使用 Win32 文件句柄核对身份、阻止路径被替换，并通过文件句柄删除；没有 PowerShell 递归删除命令。

直接删除需要 Windows 10/11 或相应 Windows Server 文件系统支持 `FileDispositionInfoEx` 的 POSIX 删除语义。文件正在写入、被独占打开、系统不支持所需操作或文件身份不可靠时，会停止并保留待处理项目。NTFS 目录联接、符号链接、云占位文件和开启大小写敏感的 Windows 目录不会作为可删路径；设备路径、ADS 数据流、整盘和 UNC 共享根目录也不接受。

Windows 原生实现已在 Windows CI 的临时目录验证句柄删除、硬链接、目录联接拦截和文件变化保护。macOS 与 Linux 容器亦有独立验证；这些结果不能视为所有 Windows／SMB 文件系统均已实测。首次使用新的文件主机，应先用专门的测试目录确认预览、删除及核实结果。

## 磁盘容量与清理结果

“总览 → 磁盘容量”按扫描目录所在的磁盘／文件系统分别展示总容量、已用、当前 SSH 账号可用空间和更新时间。相同文件系统的目录合并；未包含在扫描范围的磁盘不自动探测。NAS 的卷／存储池可能跨多块硬盘，或多个卷共享池容量，因此这里不是物理硬盘型号列表，也不把卷容量直接相加。

打开页面先显示缓存；SSH 连通且容量超过 5 分钟未更新时读取一次计数，也可点“更新容量”。此操作不遍历目录、不读取文件内容。

删除前后采样可用空间，结果自动打开。历史详情分别显示：原计划预计释放、已删文件预计释放、文件系统可用空间净变化，以及任务／文件是否仍存在。负数净变化表示期间有其他空间变化，并不表示删除被撤销；快照、回收站、压缩、共享块和同时下载等都可能影响它。

“重新核实当前结果”只检查这条记录涉及的任务、路径与容量，不再次删除，也不修改历史已完成数量。重新添加的任务／文件会显示“当前存在”。旧记录没有清理前采样时显示“无法比较”，不编造实际释放量。

## 启动配置

迁移用户设置使用“目录与连接 → 备份与迁移”。导出不包含连接信息、密码、缓存、历史或待删选择；每个新实例重新配置自己的连接。可选目录导入必须先审核差异，不会自动触发扫描。

连接问题可运行“连接诊断”：检查下载器、SSH、Python 和目录访问，不遍历文件、不写入测试文件。诊断采用已保存设置；更改连接后先保存，再运行。可导出不含地址、路径、任务名或 tracker 的支持报告。

| 环境变量 | 默认 / 用途 |
| --- | --- |
| `QBCLEAN_DATA` | 私人运行数据目录 |
| `QBCLEAN_BIND` / `QBCLEAN_PORT` | 本机 `127.0.0.1` / `8765` |
| `QBCLEAN_ACCESS` | `local`；远程部署使用 `password` |
| `QBCLEAN_PASSWORD` / `QBCLEAN_PASSWORD_FILE` | 服务器访问密码，两者同时设置时文件优先 |
| `QBCLEAN_ALLOWED_HOSTS` | 明确的访问主机名 / IP 列表 |
| `QBCLEAN_SECURE_COOKIE` | HTTPS 模式填 `1` |
| `QBCLEAN_TRUSTED_PROXIES` | 明确的反向代理 IP／网段；默认不信任转发头 |

仅运行一个进程、一个 worker；不要启用多 worker 或让两个实例共享同一个数据目录。多个进程无法共享内存中的任务锁与一次性清理计划。
