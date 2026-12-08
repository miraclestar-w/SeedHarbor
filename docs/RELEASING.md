# 测试与发布

当前发布候选为 **0.1.0rc5 测试版**，Git 标签为 `v0.1.0rc5`。先通过下列验收，再创建 GitHub **Pre-release**。测试版不是所有平台、所有 NAS 都已通过实机验证的承诺。

## 1. 一条命令准备候选包

需要 Python 3.11+、uv、Node.js 22 和 Git。先提交已经审核的改动，保持工作区干净；建议在 Python 3.12 环境运行：

```sh
uv run --python 3.12 --no-project python scripts/prepare_release.py
```

Windows PowerShell 使用同一条命令。脚本为测试创建临时虚拟环境，不使用正在运行应用的环境、连接或 NAS 数据；下载依赖需要联网。失败会停止，成功后生成 `dist/0.1.0rc5/`：

| 文件 | 用途 |
| --- | --- |
| `seedharbor-0.1.0rc5.tar.gz` | 源码／Docker 构建；包含启动脚本、配置、文档和测试 |
| `seedharbor-0.1.0rc5-py3-none-any.whl` | 已有 Python 环境时安装 |
| `requirements.lock` | 安装 wheel 前使用的带哈希依赖锁 |
| `SHA256SUMS` | 核对每个附件是否完整 |
| `RELEASE-NOTES.md` | 可直接用作 GitHub Release 正文 |
| `release-report.json` | 本机系统、Python 版本、代码提交、测试结果；不含连接、路径清单或账号 |

脚本会检查两份锁文件一致，执行 Python 和前端测试，检查分发包是否缺文件／夹带私人运行数据，解压源码包复测清理流程，在新环境安装 wheel，再从仓库之外启动它，验证空配置、静态资源、本机模式、密码登录、请求保护和退出登录。

若输出目录已有内容，脚本会停止。保留旧包后指定新的空目录，例如 `--output dist/retest`，避免把旧附件混入新候选。脚本要求工作区干净，并会在结束时再次核对提交；期间改动代码会停止生成。通过验收后不要改代码再上传旧包；先提交，再重跑，确认报告中 `working_tree_clean` 为 `true`、`commit` 与发布标签一致。

Windows 本机运行脚本时采用原生 Windows 兼容性测试；POSIX 清理流程由 macOS / Linux 验证。脚本不构建 Docker、不推送、不创建标签、不上传包。

桌面包另外在对应系统与 CPU 上生成，见 [桌面版说明](DESKTOP.md)：

```sh
uv sync --locked --python 3.12 --extra test --extra desktop --extra desktop-build
uv run --no-sync python scripts/build_desktop.py --native-smoke --output dist/desktop
```

Mac 输出 DMG 和含 `.app` 的 ZIP，Windows 输出含 `.exe` 和依赖目录的 ZIP；各包附独立 SHA256 与验收报告。三个桌面架构分别构建，不用 Intel 的测试结果替代 Apple 芯片或 Windows。

## 2. GitHub Actions 验证其他平台

将已审核的提交推到自己的 GitHub 仓库后，打开 **Actions → checks**，等待全部作业完成：

- Python 3.11／3.12 × macOS、Linux、Windows：回归测试、前端测试、分发包独立安装与两种访问模式。
- Docker：在 amd64 / arm64 Linux 分别构建镜像，以普通用户、只读根文件系统和临时数据卷运行，验证登录、空数据及页面资源。
- 桌面：Mac Intel、Mac Apple 芯片、Windows x64 分别打包，启动包内程序并验收原生窗口，输出各自 ZIP 和报告。
- `release-candidate`：只在上述作业全部成功后生成 `seedharbor-release-candidate` 附件。

优先使用这次通过 Actions 的候选附件。不要直接压缩桌面项目目录，也不要上传 `.local/`、`.env`、测试日志、虚拟环境或其他个人文件。Actions 配置存在不代表远端测试已经通过，应检查具体提交的运行结果。

### 将已验收版本发布到 Packages

`checks` 只生成构建附件，不发布 Release 或 Docker 镜像。维护者在 **Actions → publish-container → Run workflow** 中填写已通过检查的完整提交 SHA 和对应 `checks` 运行 ID。

发布流程会验证两者一致，分别在原生 amd64 / arm64 runner 构建该提交，测试实际待上传镜像的认证、空数据、普通用户和重启，再推送 GHCR 并组合版本标签。镜像带源码提交、版本与仓库归属；不覆盖已有的组合版本标签，也不把测试版标为 `latest`。

工作流只使用短期 `GITHUB_TOKEN`，写包权限限定在发布作业；不会读取本机凭据或 NAS 配置。发布流程核对所选的 `expected_visibility`（private / public），上传后实际拉取两个架构，核对版本、源码提交和仓库来源，并通过 GitHub API 检查可见性。GHCR API 的仓库字段可能缺失，首次发布还需在包设置页确认 Repository source。改变仓库或镜像可见性需要单独决定，不由工作流自动执行。

若上传已经成功但后续核验失败，选择 `verify_existing` 可只读检查现有版本；不会重建、覆盖或再次推送。核验识别 BuildKit 的证明附件，不将 `unknown/unknown` 证明条目当作额外 CPU 架构。

Release 与 Packages 分开管理：前者放桌面包、源码包和校验文件；后者放容器镜像。Release 标签须指向附件报告的实际提交，不能直接使用新增发布配置后默认分支的最新提交。rc1 的包来源为 `5e507662e0dc40ef4c4d03ad51b73f707ddd0085`；后续版本以其完整通过 CI 的提交为准。

## 3. 新设备上做一次实际使用验收

用专门的测试下载目录与可丢弃文件，依次检查：

1. 解压桌面包，打开 `.app` 或 `.exe`；Docker 用户按照 [部署说明](DEPLOYMENT.md) 设置访问密码后启动。源码用户仍可用 `start.sh` / `start.cmd`。
2. 首次页面应显示连接引导，没有演示任务、开发者地址、历史或磁盘路径。配置自己的下载器、SSH 与扫描范围，运行连接诊断。
3. 同一测试文件由两个任务引用，读取任务明细并扫描；核对去重占用和热力图。
4. 保留一个站点，确认共享文件不会进入待清理文件清单。仅移除另一个任务后，保留任务及文件仍存在。
5. 在测试目录审核并清理不再被引用的文件，检查文件与空目录已删除，结果自动同步且可重新核实。
6. 重启应用，配置／历史／缓存保留，密码需要重新填写。切换手机宽度和深浅配色，确认预览与确认按钮可见。
7. 桌面版测试重复启动提示、操作中关闭保护、空闲退出后进程结束、导出文件保存及导入文件选择、升级替换程序后数据仍在。确认签名／系统权限流程符合预期。

Windows 文件主机、ARM NAS、其他文件系统／SMB 环境必须各自记录实测结果；在 macOS 上通过路径测试不能代替这些验收。测试反馈附系统、Python、下载器版本、复现步骤及连接诊断的脱敏报告；不用发送密码、passkey、完整快照。

## 4. 创建测试版草稿并检查

推荐使用 **Actions → publish-release → Run workflow**：填写完整通过 `checks` 的源码 SHA 和运行 ID。默认保留草稿；勾选 `publish` 后，附件核验成功即发布测试版。该流程直接在 GitHub 下载同一次 CI 的产物，核对版本、架构、验收报告和全部 SHA256，再创建指向准确源码的标签。已有 Release 或不匹配的标签会停止；不会覆盖附件或移动标签。

下面是手动发布的备用方式。

仓库、可见性和发布目标确认后才执行远端操作。以下命令在 PowerShell 与常见终端均可用，将 `OWNER/REPO` 换成实际仓库，并将 `dist/candidate/` 换成通过验收的附件目录。

```sh
# 确认当前提交与报告一致，并确认该提交的 checks 全部通过。
git status --short
git rev-parse HEAD

git tag -a v0.1.0rc5 -m "SeedHarbor 0.1.0rc5"
git push origin v0.1.0rc5

gh release create v0.1.0rc5 dist/candidate/seedharbor-0.1.0rc5.tar.gz dist/candidate/seedharbor-0.1.0rc5-py3-none-any.whl dist/candidate/requirements.lock dist/candidate/SHA256SUMS dist/candidate/release-report.json dist/candidate/RELEASE-NOTES.md --repo OWNER/REPO --verify-tag --draft --prerelease --title "SeedHarbor 0.1.0rc5 · 测试版" --notes-file dist/candidate/RELEASE-NOTES.md
```

以上创建的是草稿。检查标题、附件、校验值和测试边界后，再在 GitHub 点击发布。给第一批测试者发送 Release 页面与 [上手指南](QUICKSTART.md)，有阻断问题时修复并发布下一个版本，保留原版本记录，不替换已经公开的同名附件。

在草稿中追加同一提交的三个桌面 ZIP、两个 Mac DMG 及各自 SHA256／报告。发布者签名、公证或 Windows 签名应在最终验收及校验值生成之前完成；签名会改变文件，不能沿用签名前的 SHA256。未完成实机验证或签名的平台在说明中明确标注，不用“全平台已测”描述。

Docker 镜像通过前述 `publish-container` 工作流发布，填写同一已验收源码提交和对应检查运行 ID。Release 正文应同时提供桌面下载入口和镜像部署说明，避免把 Actions 的临时构建附件当作正式下载入口。

## 5. 后续版本

例如使用 `uv version --no-sync 0.1.0rc5` 更新版本和锁文件，更新发布说明与变更记录，提交后重新执行步骤 1–4。准备正式版时，完成目标平台实测并确认没有阻断清理／引用核对／结果核实的问题，再改为 `0.1.0` 并发布正式 Release。

源码包和 wheel 不捆绑 Python，也不是 macOS `.app` 或 Windows `.exe`。本项目尚未上传 PyPI；Docker 可使用 GHCR 预构建镜像或从源码构建。
