# 测试与发布入口

当前版本以 [pyproject.toml](../pyproject.toml) 为准；发布正文见 [RELEASE-NOTES.md](RELEASE-NOTES.md)。

## 本地候选

```sh
uv run --python 3.12 --no-project python scripts/prepare_release.py
```

桌面包在对应系统与 CPU 的构建机上生成：

```sh
uv sync --locked --python 3.12 --extra test --extra desktop --extra desktop-build
uv run --no-sync python scripts/build_desktop.py --native-smoke --output dist/desktop
```

产物、参数和自动门禁以 [prepare_release.py](../scripts/prepare_release.py)、[build_desktop.py](../scripts/build_desktop.py)、[checks.yml](../.github/workflows/checks.yml) 为准。安装要求见 [桌面版说明](DESKTOP.md)。

## GitHub 发布

在 Actions 中选择已经通过 `checks` 的完整源码 SHA 和运行 ID：

| 入口 | 用途 |
| --- | --- |
| `publish-release` | 生成 Release 草稿；审核后选 `publish` 发布 |
| `publish-container` | 推送 GHCR；`expected_visibility` 选择预期可见性 |
| `publish-container` 的 `verify_existing` | 对已经上传的镜像进行只读核验 |

初次发布时在 Packages 设置页确认 Repository source。仓库与镜像是否公开由维护者决定。Release 提供桌面包与源码附件，Packages 提供镜像；不要将 Actions 的临时附件当作长期下载入口。

## 自动化不能替代的验收

使用独立测试目录和可丢弃文件，在实际目标设备上核对：

1. 从安装包首次启动、连接自有下载器和文件设备，核对路径映射与目录权限。
2. 同一文件被多个任务引用时，保留一个站点后清理其他任务，确认保留任务仍可做种。
3. 审核一次文件清理，检查空目录、结果同步和结果核实；断线后先核对结果。
4. 重启后确认配置、加密密码、缓存和历史可用；检查系统文件对话框、手机宽度和深浅配色。
5. 用最终安装包验证旧数据升级、系统权限、签名提示及退出行为。

Windows、不同 NAS 和 SMB 的实测结果分别记录，不能互相替代。未验证的平台与未签名状态应如实写入发布说明，边界见 [ACCEPTANCE.md](ACCEPTANCE.md)。签名和公证应在最终验收及校验值生成之前完成。

每次发版更新版本、发布说明和变更记录。正式版取决于目标设备实测与阻断问题是否解决，不以 CI 全绿代替该判断。
