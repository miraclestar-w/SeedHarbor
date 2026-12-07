# Build on each native OS/CPU. Do not collect the checkout or any runtime state.
from pathlib import Path
import sys
import tomllib
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH).parent
version = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
datas = collect_data_files('qbclean', includes=['static/**/*', 'data/*'])
datas += [(str(root / 'qbclean' / name), 'qbclean') for name in ('remote.py', 'remote_windows.py', 'paths.py')]
datas += copy_metadata('pywebview')
datas += copy_metadata('seedharbor')
datas += [(str(root / 'build/desktop-icons/seedharbor-build.json'), '.')]
datas += [(str(root / 'LICENSE'), 'licenses'), (str(root / 'THIRD-PARTY-NOTICES.md'), 'licenses')]
datas += [(str(path), str(Path('third-party-licenses') / path.parent.relative_to(root / 'build/desktop-licenses')))
          for path in (root / 'build/desktop-licenses').rglob('*') if path.is_file()]
a = Analysis([str(root / 'scripts/desktop_entry.py')], pathex=[str(root)],
    datas=datas, binaries=[],
    hiddenimports=['qbclean.server', 'uvicorn.logging', 'uvicorn.loops.asyncio',
        'uvicorn.protocols.http.h11_impl', 'uvicorn.lifespan.on'],
    excludes=['pytest', 'tkinter', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi'],
    noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='SeedHarbor',
    debug=False, strip=False, upx=False, console=False,
    icon=str(root / 'build/desktop-icons/app.ico') if sys.platform == 'win32' else None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='SeedHarbor')
if sys.platform == 'darwin':
    app = BUNDLE(coll, name='SeedHarbor.app',
        icon=str(root / 'build/desktop-icons/app.icns'),
        bundle_identifier='app.seedharbor.desktop',
        info_plist={'CFBundleName': 'SeedHarbor', 'CFBundleDisplayName': 'SeedHarbor · 泊种',
            'CFBundleShortVersionString': version, 'CFBundleVersion': '1',
            'NSHighResolutionCapable': True,
            'NSLocalNetworkUsageDescription': '泊种需要连接你配置的局域网下载器和 NAS，以统计任务、核对文件并执行已确认的清理。'})
