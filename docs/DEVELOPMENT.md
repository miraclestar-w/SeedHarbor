# 开发指南

[项目首页](../README.md) · [English README](../README.en.md)

## 环境与测试

开发需要 Python 3.11+、uv 和 Node.js 22。前端依赖已经随项目提供，运行应用无需安装 Node.js。

```sh
uv sync --locked --python 3.12 --extra test
uv run --no-sync python -m pytest -q
node --test tests/*_ui.cjs
```

文件清理测试只使用临时目录和模拟下载器。原生文件句柄测试在 Windows 执行，POSIX 执行器测试在 macOS / Linux 执行；平台跳过项不代表对应能力已经验证。真实文件删除须有使用者审核的具体清单。

提交改动时说明实际行为变化和验证结果。测试与打包流程见 [测试与发布](RELEASING.md)。

## 依赖与构建

`uv.lock` 用于开发和 CI，`requirements.lock` 用于源码启动与 Docker，后者包含下载哈希。依赖变化后同时更新两份锁文件：

```sh
uv lock
uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file requirements.lock
uvx --from pip-audit==2.10.1 pip-audit --strict --disable-pip -r requirements.lock
```

CI 在 Python 3.11 / 3.12 下执行 macOS、Linux 和 Windows 回归，检查独立安装、依赖漏洞、两个架构的 Docker 启动，以及三个桌面目标的构建与原生窗口。验收范围与已知限制见 [验收记录](ACCEPTANCE.md)。

准备分发包时，先提交已审核改动，在干净工作区运行：

```sh
uv run --python 3.12 --no-project python scripts/prepare_release.py
```

脚本在临时环境中执行测试、内容检查与独立安装，输出源码包、wheel、锁文件、SHA256 与报告，不推送或发布。已存在的输出目录不会覆盖，可用 `--output` 指定新目录。桌面打包见 [桌面版说明](DESKTOP.md)。

## 项目结构

```text
qbclean/              后端、下载器适配、引用分析与清理执行
  api/                更新、诊断、历史记录 HTTP 路由，共用应用状态与执行锁
  static/             页面、样式、图标与前端依赖
  data/               公共站点映射、参考分级、发布组资料与许可
scripts/              验证、打包、资料导入与图标生成
packaging/            原生桌面打包配置
tests/                临时文件、模拟客户端与前端回归
docs/                 使用、部署和发布文档
start.sh / start.cmd  源码启动入口
Dockerfile            容器构建
compose.yaml          访问保护与持久化配置
```

Python 模块名为 `qbclean`，发行包名为 `seedharbor`。品牌图标生成工具是 `scripts/build_brand_icons.py`；原始图不随项目分发。

源码运行数据默认写入 `.local/`，可用 `QBCLEAN_DATA` 指定独立目录。该目录含私人连接设置、文件路径、任务缓存与执行记录，不能提交或打包。POSIX 数据目录使用 0700、文件使用 0600；Windows 继承所在目录的 ACL。密码只驻留进程内存，快照不保存完整 tracker URL、passkey 或磁力链接。

个人草稿、宣传材料和本机协作说明也应留在忽略目录。公开文档采用明确的文件清单；新增项目文档时同步更新 `MANIFEST.in` 和 `scripts/check_release.py`，运行 `python scripts/check_release.py --repository .` 检查跟踪文件，再检查实际构建的分发包。

## 更新内置站点资料

资料和来源见 `qbclean/data/` 与 [第三方说明](../THIRD-PARTY-NOTICES.md)。运行时不向 GitHub 请求站点资料；维护者更新时先准备 PT-depiler 源码，再运行：

```sh
npm install --prefix .local/site-parser --ignore-scripts --no-audit --no-fund @babel/parser
node scripts/import_pt_depiler.mjs .local/PT-depiler
```

导入器只提取静态字段，不执行上游脚本。更新后检查映射、许可和相关测试，手动确认不明确的归属。

## 状态与异步操作约定

`static/ui-state.js` 提供按资源区分的请求版本、弹窗归属与保存防重。读取结果只允许最新请求写回；保存成功可更新数据，但只关闭发起操作的弹窗。后台结果只有在用户未切换页面或打开其他弹窗时自动展示，否则保留顶部结果入口。`poll()` 合并并发进度查询，完成后的数据刷新也属于操作锁定阶段。配置导入的状态刷新不依赖原弹窗是否仍打开。不能通过中断 HTTP 请求假定后端操作已取消。清理回执不明确时只读查询，不自动重发删除。

`server.py` 保留共享状态和清理编排。`api/` 中路由通过明确参数注入同一个状态、空闲检查和任务启动函数；不创建独立执行锁或权限体系。后续按业务边界逐批迁移，每批保持接口与行为不变，通过原有回归后再继续。
