# 开发入口

```sh
uv sync --locked --python 3.12 --extra test
uv run --no-sync python -m pytest -q
python scripts/test_ui.py
```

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
