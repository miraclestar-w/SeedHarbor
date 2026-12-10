# 开发入口

```sh
uv sync --locked --python 3.12 --extra test
uv run --no-sync python -m pytest -q
python scripts/test_ui.py
```

生成式不变量测试随 `pytest` 运行，使用独立的集合／图模型核对共享引用、空间、路径、缓存与结果日志；前端测试生成筛选和异步乱序场景。加压及重现失败：

```sh
HYPOTHESIS_PROFILE=stress uv run --no-sync python -m pytest tests/test_properties.py tests/test_property_boundaries.py --hypothesis-seed=20261208 --hypothesis-show-statistics
uv run --no-sync python -m pytest tests/test_bounded_invariants.py
```

`test_bounded_invariants.py` 穷举明确的有限输入域，不能证明整个程序或实际 NAS 在所有并发环境下安全。POSIX 文件名替换回归、恢复冲突与子进程退出测试在 `test_posix_staging.py`；[安全边界](../SECURITY.md)列出未覆盖的外部写入和文件系统假设。失败时保留的 `.hypothesis/` 仅用于本机重放，不进入分发包。历史缺陷的集成、平台和视觉回归仍需一起运行。

CPU 基准仅生成合成数据，不访问下载器或 NAS。对两个源码目录使用相同参数，比较每次采样、中位数和输出摘要：

```sh
python scripts/benchmark_core.py --root /path/to/baseline --count 6000 --repeat 5 --output /tmp/before.json
python scripts/benchmark_core.py --count 6000 --repeat 5 --compare /tmp/before.json --output /tmp/after.json
```

可用 `--roots 1` 验证同目录任务，`--only analyze` 测整体分析，`--profile /tmp/core` 定位调用开销。基准不包含网络或磁盘耗时，不能当作完整清理过程的加速倍数。

- 依赖与解释器要求：[pyproject.toml](../pyproject.toml)、[uv.lock](../uv.lock)。
- CI 与平台选择：[checks.yml](../.github/workflows/checks.yml)。
- 测试隔离：[conftest.py](../tests/conftest.py)；公共文件范围：[check_release.py](../scripts/check_release.py)。
- 分发与实机验收：[发布入口](RELEASING.md)、[覆盖边界](ACCEPTANCE.md)。

更新依赖：

```sh
uv lock
uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file requirements.lock
```

更新内置站点资料，先将 PT-depiler 源码放入本地目录：

```sh
npm install --prefix .local/site-parser --ignore-scripts --no-audit --no-fund @babel/parser
node scripts/import_pt_depiler.mjs .local/PT-depiler
```

来源与许可见 [第三方说明](../THIRD-PARTY-NOTICES.md)。不明确的站点归属需要人工核对。
