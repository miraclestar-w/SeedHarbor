"""Native desktop window around the same loopback-only, protected application."""
import argparse
import html
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time

from .runtime import DataLock, data_directory


def configure_environment(directory):
    # A desktop launch must never inherit a server's public bind or password mode.
    for name in list(os.environ):
        if name.startswith('QBCLEAN_'):
            del os.environ[name]
    os.environ.update(QBCLEAN_DATA=str(Path(directory).resolve()), QBCLEAN_ACCESS='local',
                      QBCLEAN_BIND='127.0.0.1')


def bind_listener(directory):
    """Keep a stable origin for browser preferences; reserve it without a port race."""
    record = Path(directory) / 'desktop-port.json'
    port = 0
    try:
        value = json.loads(record.read_text(encoding='utf-8'))
        if type(value) is int and 1024 <= value <= 65535:
            port = value
    except (OSError, ValueError):
        pass
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == 'nt':
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(('127.0.0.1', port))
        listener.listen(128)
        listener.setblocking(False)
        port = listener.getsockname()[1]
        temp = record.with_suffix('.tmp')
        temp.write_text(str(port), encoding='utf-8')
        temp.chmod(0o600)
        temp.replace(record)
        return listener
    except OSError:
        listener.close()
        raise RuntimeError('桌面版的本地端口被占用或数据目录不可写。请关闭其他泊种实例，并检查数据目录权限后重试。') from None


def reserve_shutdown(state):
    """Atomically refuse closing during work, or prevent new work from starting."""
    with state.lock:
        if state.job and state.job.get('status') == 'running':
            return False
        state.shutting_down = True
        return True


class DesktopServer:
    def __init__(self, directory):
        self.listener = bind_listener(directory)
        self.url = 'http://127.0.0.1:' + str(self.listener.getsockname()[1])
        self.module = self.server = None
        self.error = None
        self.error_detail = None
        self.ready = threading.Event()
        self.stopping = threading.Event()
        self.pending_update = None
        self.thread = threading.Thread(target=self._run, name='seedharbor-server', daemon=True)

    def _run(self):
        try:
            import uvicorn
            from . import server
            self.module = server
            self.server = uvicorn.Server(uvicorn.Config(server.app, host='127.0.0.1',
                port=self.listener.getsockname()[1], workers=1, access_log=False,
                proxy_headers=False, log_config=None, log_level='error',
                loop='asyncio', http='h11', ws='none', timeout_graceful_shutdown=2,
                timeout_keep_alive=2))
            self.ready.set()
            if not self.stopping.is_set():
                self.server.run(sockets=[self.listener])
        except BaseException as exc:
            self.error = type(exc).__name__
            self.error_detail = str(exc)
            self.ready.set()

    def start(self, timeout=90):
        self.thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.error or not self.thread.is_alive():
                raise RuntimeError('本地服务启动失败，请检查数据目录和安装包。错误类型：' + (self.error or 'ServerStopped'))
            if self.server and self.server.started:
                return
            if self.stopping.wait(.05):
                return
        raise RuntimeError('读取本机缓存超时，请关闭应用后重试。')

    def can_close(self):
        if self.error or self.stopping.is_set():
            return True
        return self.ready.is_set() and self.module is not None and reserve_shutdown(self.module.state)

    def begin_stop(self):
        self.stopping.set()
        if self.server:
            self.server.should_exit = True

    def stop(self):
        self.begin_stop()
        if self.thread.ident:
            self.thread.join(timeout=1.2)
            if self.thread.is_alive() and self.server:
                self.server.force_exit = True
                self.thread.join(timeout=1.2)
        self.listener.close()


def message_page(title, detail):
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<style>body{background:#0d0e10;color:#f5f5f7;font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;'
            'display:grid;place-content:center;min-height:90vh;margin:24px}h1{font-size:22px;font-weight:600}'
            'p{color:#a1a1a6;max-width:480px;line-height:1.7}</style>'
            '<h1>' + html.escape(title) + '</h1><p>' + html.escape(detail) + '</p></html>')


def show_error(message):
    """A visible error even when a frozen application has no console."""
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, 'SeedHarbor · 泊种', 0x10)
    elif sys.platform == 'darwin':
        from AppKit import NSAlert, NSApplication
        NSApplication.sharedApplication()
        alert = NSAlert.alloc().init()
        alert.setMessageText_('SeedHarbor · 泊种')
        alert.setInformativeText_(message)
        alert.addButtonWithTitle_('关闭')
        alert.runModal()
    elif sys.stderr:
        print(message, file=sys.stderr)


def run_window(backend, directory, *, smoke_report=None, update_trial=None):
    def progress(stage):
        if smoke_report:
            Path(smoke_report).write_text(json.dumps({'status': 'running', 'stage': stage}), encoding='utf-8')
    progress('importing native webview')
    import webview
    webview.settings['ALLOW_DOWNLOADS'] = True
    webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = True
    window = webview.create_window('SeedHarbor · 泊种',
        html=message_page('正在打开泊种', '正在读取本机配置与缓存，请稍候。'),
        width=1280, height=820, min_size=(900, 600), background_color='#0d0e10',
        text_select=True)
    failed = threading.Event()
    def closing():
        if failed.is_set() or backend.can_close():
            backend.begin_stop()
            return True
        # Close is cancelled even if native notification fails; never stop a cleanup.
        def notify():
            try:
                window.run_js("if(typeof toast==='function')toast('当前操作尚未结束，请等待完成后再关闭窗口。')")
            except Exception:
                pass
        # Native close callbacks may run on the UI thread. Never wait for JS there.
        threading.Thread(target=notify, daemon=True).start()
        return False
    window.events.closing += closing

    def boot():
        try:
            progress('starting local backend')
            backend.start()
            if backend.stopping.is_set():
                return
            from . import desktop_update
            updates = backend.module.state.updates
            updates.desktop = True
            updates.testing = bool(smoke_report or update_trial)
            def install_ready(nonce):
                backend.pending_update = nonce
                def close_when_finished():
                    while not backend.stopping.wait(.1):
                        with backend.module.state.lock:
                            job = backend.module.state.job
                            if job and job.get('status') == 'running':
                                continue
                            backend.module.state.shutting_down = True
                            break
                    window.destroy()
                threading.Thread(target=close_when_finished, daemon=True).start()
            if getattr(sys, 'frozen', False) and not smoke_report:
                desktop_update.validate_bundle(desktop_update.running_bundle(), updates.version)
                updates.install_callback = install_ready
            progress('opening local page')
            window.events.loaded.clear()
            window.load_url(backend.url)
            if update_trial:
                trial_plan = desktop_update.pending(directory, update_trial)
                if not window.events.loaded.wait(40):
                    raise RuntimeError('新版本界面加载超时。')
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline:
                    ready = window.run_js("JSON.stringify(typeof appReady!=='undefined' && appReady===true)")
                    if ready == 'true':
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError('新版本初始化未完成。')
                desktop_update.trial_ready(directory, update_trial, backend)
                updates.testing = False
                if trial_plan.get('test_exit_on_commit'):
                    window.destroy()
            if smoke_report:
                from .desktop_check import check_window
                check_window(window, backend, smoke_report)
        except Exception as exc:
            failed.set()
            if smoke_report:
                Path(smoke_report).write_text(json.dumps({'status': 'failed', 'error': type(exc).__name__, 'detail': str(exc), 'backend_error': backend.error_detail}), encoding='utf-8')
                window.destroy()
            else:
                detail = str(exc) if isinstance(exc, RuntimeError) else '请检查安装包完整性与数据目录权限后重试。'
                window.load_html(message_page('暂时无法启动', detail))

    progress('starting native event loop')
    webview.start(boot, gui='edgechromium' if sys.platform == 'win32' else None,
        private_mode=False, storage_path=str(Path(directory) / 'webview'), debug=False,
        localization={'global.quit': '退出', 'global.cancel': '取消', 'global.saveFile': '保存文件',
                      'global.openFile': '打开文件', 'global.ok': '确定'})


def main(argv=None):
    parser = argparse.ArgumentParser(description='SeedHarbor desktop')
    parser.add_argument('--smoke-test', type=Path, metavar='REPORT', help='Isolated native-window check; never loads user settings')
    parser.add_argument('--backend-test', type=Path, metavar='REPORT', help='Isolated packaged-backend check without a window')
    parser.add_argument('--update-test', type=Path, metavar='REPORT', help='Isolated packaged update and relaunch check')
    parser.add_argument('--finish-update', help=argparse.SUPPRESS)
    parser.add_argument('--update-trial', help=argparse.SUPPRESS)
    parser.add_argument('--update-data', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if sum(bool(v) for v in (args.smoke_test, args.backend_test, args.update_test)) > 1:
        parser.error('Choose a single test mode')
    report = args.smoke_test or args.backend_test or args.update_test
    report = report.resolve() if report else None
    if report:
        report.write_text(json.dumps({'status': 'running'}), encoding='utf-8')
    trace_log = None
    if report:
        # Windowed Windows binaries have no stderr. Test-only diagnostics must
        # survive a hung GUI and must never open real application data.
        import faulthandler
        trace_log = report.with_suffix('.log').open('w', encoding='utf-8', buffering=1)
        if sys.stdout is None:
            sys.stdout = trace_log
        if sys.stderr is None:
            sys.stderr = trace_log
        faulthandler.enable(file=trace_log)
        faulthandler.dump_traceback_later(120, file=trace_log)
    # WebView2 releases its profile lock asynchronously after the window closes.
    # The build runner owns the parent and removes any remainder after process exit.
    temp = tempfile.TemporaryDirectory(prefix='seedharbor-desktop-check-', dir=report.parent,
                                      ignore_cleanup_errors=True) if report else None
    backend = None
    try:
        if args.update_test:
            from .desktop_update import check_packaged_update
            report.write_text(json.dumps(check_packaged_update(Path(temp.name)), indent=2), encoding='utf-8')
            return 0
        if sys.platform not in ('darwin', 'win32') and not args.backend_test:
            raise RuntimeError('此桌面版支持 macOS 和 Windows。Linux 请使用 Docker 或源码启动。')
        directory = Path(temp.name) if temp else (args.update_data.resolve() if args.update_data else data_directory(installed=True))
        if not report and getattr(sys, 'frozen', False):
            from . import desktop_update
            if args.finish_update:
                return desktop_update.run_installer(directory, args.finish_update)
            if args.update_trial:
                plan = desktop_update.pending(directory, args.update_trial)
                if desktop_update.binary(desktop_update.payload_path(directory, plan)).resolve() != Path(sys.executable).resolve():
                    raise RuntimeError('更新启动路径不匹配。')
            elif desktop_update.redirect_installed(directory):
                return 0
        configure_environment(directory)
        if args.update_trial:
            os.environ['QBCLEAN_UPDATE_TRIAL'] = args.update_trial
        with DataLock(directory):
            backend = DesktopServer(directory)
            try:
                if args.backend_test:
                    from .desktop_check import check_backend
                    backend.start()
                    result = check_backend(backend)
                    report.write_text(json.dumps(result, indent=2), encoding='utf-8')
                else:
                    run_window(backend, directory, smoke_report=report, update_trial=args.update_trial)
            finally:
                backend.stop()
        if backend.pending_update:
            from .desktop_update import spawn
            spawn([sys.executable, '--finish-update', backend.pending_update, '--update-data', directory])
        if report and (not report.exists() or json.loads(report.read_text(encoding='utf-8')).get('status') != 'passed'):
            return 1
        return 0
    except Exception as exc:
        if report:
            report.write_text(json.dumps({'status': 'failed', 'error': type(exc).__name__, 'detail': str(exc), 'backend_error': backend.error_detail if backend else None}), encoding='utf-8')
        else:
            show_error(str(exc) if isinstance(exc, RuntimeError) else '无法启动桌面版。请检查安装包；Windows 需要 Microsoft Edge WebView2 Runtime。')
        return 1
    finally:
        if temp:
            temp.cleanup()
        if trace_log:
            faulthandler.cancel_dump_traceback_later()
            faulthandler.disable()
            if sys.stdout is trace_log:
                sys.stdout = None
            if sys.stderr is trace_log:
                sys.stderr = None
            trace_log.close()


if __name__ == '__main__':
    raise SystemExit(main())
