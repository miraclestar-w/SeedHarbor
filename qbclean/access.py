"""Explicit local/server access policy; no secrets are sent through bootstrap."""
import hashlib
import ipaddress
import json
import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool


def hostname(value):
    if value == '::1':
        return value
    parsed = urlsplit('//'+value)
    if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise ValueError('访问主机名不合法')
    parsed.port  # Reject malformed/out-of-range ports.
    return (parsed.hostname or '').lower()


class Access:
    cookie = 'seedharbor_session'
    ttl = 30 * 24 * 3600
    session_file = 'sessions.json'

    def __init__(self, env=None, data_dir=None):
        env = os.environ if env is None else env
        self.mode = env.get('QBCLEAN_ACCESS', 'local')
        if self.mode not in ('local', 'password'):
            raise ValueError('QBCLEAN_ACCESS 必须为 local 或 password')
        self.secure = env.get('QBCLEAN_SECURE_COOKIE', '0') == '1'
        ttl_days_raw = env.get('QBCLEAN_SESSION_TTL_DAYS', '').strip()
        if ttl_days_raw:
            try:
                days = max(1, min(365, int(ttl_days_raw)))
                self.ttl = days * 24 * 3600
            except ValueError:
                pass
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.hosts = {'127.0.0.1', 'localhost', '::1', 'testserver'}
        self.salt, self.digest = secrets.token_bytes(32), None
        if self.mode == 'password':
            configured = env.get('QBCLEAN_ALLOWED_HOSTS', '127.0.0.1,localhost')
            self.hosts = {hostname(h.strip()) for h in configured.split(',') if h.strip()}
            if not self.hosts or '*' in self.hosts or '' in self.hosts:
                raise ValueError('请明确设置 QBCLEAN_ALLOWED_HOSTS，不能使用通配符')
            password = env.get('QBCLEAN_PASSWORD', '')
            if env.get('QBCLEAN_PASSWORD_FILE'):
                password = Path(env['QBCLEAN_PASSWORD_FILE']).read_text(encoding='utf-8').rstrip('\r\n')
            if len(password) < 12 or len(password) > 256:
                raise ValueError('服务器访问密码须为 12–256 个字符，请设置 QBCLEAN_PASSWORD 或 QBCLEAN_PASSWORD_FILE')
            self.digest = self.password_hash(password)
        self.sessions = {}
        self.attempts = deque()
        self.lock = threading.Lock()
        if self.mode == 'password' and self.data_dir is not None:
            self._load_sessions()

    def _session_path(self):
        return (self.data_dir / self.session_file) if self.data_dir is not None else None

    def _load_sessions(self):
        path = self._session_path()
        if path is None or not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict):
                return
            now_wall = time.time()
            now_mono = time.monotonic()
            for hex_key, exp_wall in raw.items():
                if not isinstance(hex_key, str) or not isinstance(exp_wall, (int, float)):
                    continue
                rem = float(exp_wall) - now_wall
                if rem <= 0:
                    continue
                try:
                    digest = bytes.fromhex(hex_key)
                except ValueError:
                    continue
                if len(digest) == 32:
                    self.sessions[digest] = now_mono + min(rem, float(self.ttl))
        except (OSError, ValueError):
            pass

    def _save_sessions(self):
        path = self._session_path()
        if path is None:
            return
        try:
            now_wall = time.time()
            now_mono = time.monotonic()
            payload = {
                k.hex(): now_wall + (v - now_mono)
                for k, v in self.sessions.items()
                if v > now_mono
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.parent / f'.{path.name}.{secrets.token_hex(4)}.tmp'
            tmp.write_text(json.dumps(payload), encoding='utf-8')
            if os.name != 'nt':
                os.chmod(tmp, 0o600)
            tmp.replace(path)
        except OSError:
            pass

    def password_hash(self, password):
        return hashlib.scrypt(password.encode('utf-8'), salt=self.salt, n=16384, r=8, p=1)

    def authenticated(self, request):
        if self.mode == 'local':
            return True
        token = request.cookies.get(self.cookie, '')
        if not token:
            return False
        key = hashlib.sha256(token.encode()).digest()
        with self.lock:
            now = time.monotonic()
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
            return key in self.sessions

    def boundary(self, request):
        try:
            if request.url.path == '/healthz' and request.client and request.client.host in ('127.0.0.1', '::1'):
                return None
            host = request.headers.get('host', '')
            if hostname(host) not in self.hosts:
                return '此访问地址未获允许，请检查 QBCLEAN_ALLOWED_HOSTS'
            if self.mode == 'local':
                peer = request.client.host if request.client else ''
                if peer != 'testclient' and not ipaddress.ip_address(peer).is_loopback:
                    return '当前仅允许本机访问'
            origin = request.headers.get('origin')
            if origin:
                parsed = urlsplit(origin)
                if parsed.scheme != request.url.scheme or parsed.netloc != host or parsed.path or parsed.query or parsed.fragment:
                    return '拒绝跨站请求'
            if request.headers.get('sec-fetch-site') == 'cross-site':
                return '拒绝跨站请求'
            if self.secure and request.url.scheme != 'https':
                return '已启用安全 Cookie，请通过 HTTPS 访问'
        except ValueError:
            return '访问地址不合法'
        return None

    def login(self, password):
        if self.mode != 'password':
            raise HTTPException(400, '本机模式无需登录')
        # One bounded global limiter for this single-user administrative tool.
        # Reserve the attempt before expensive hashing, including concurrent calls.
        with self.lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 10:
                raise HTTPException(429, '尝试次数过多，请稍后一分钟再试')
            self.attempts.append(now)
        if not secrets.compare_digest(self.password_hash(password), self.digest):
            raise HTTPException(401, '访问密码不正确')
        token = secrets.token_urlsafe(32)
        with self.lock:
            if len(self.sessions) >= 32:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[hashlib.sha256(token.encode()).digest()] = time.monotonic() + self.ttl
            self._save_sessions()
        response = JSONResponse({'ok': True})
        response.set_cookie(self.cookie, token, httponly=True, secure=self.secure, samesite='strict', max_age=self.ttl, path='/')
        return response

    def install(self, app, static, token_reader):
        public = {'/login', '/auth/login', '/static/login.js', '/static/login.css', '/static/i18n.js',
                  '/static/tokens.css', '/static/brand/logo-128.png', '/static/brand/favicon.ico'}

        @app.middleware('http')
        async def guard(request, call_next):
            path = request.url.path
            error = self.boundary(request)
            if error:
                response = JSONResponse({'detail': error}, status_code=403)
            elif path == '/healthz':
                response = JSONResponse({'status': 'ok'})
            elif path not in public and not self.authenticated(request):
                response = (JSONResponse({'detail': '请先登录'}, status_code=401)
                            if path.startswith('/api/') or path.startswith('/auth/')
                            else RedirectResponse('/login', status_code=303))
            elif (path.startswith('/api/') and path != '/api/bootstrap' or path == '/auth/logout') and not secrets.compare_digest(request.headers.get('x-local-token', ''), token_reader()):
                response = JSONResponse({'detail': '请刷新页面'}, status_code=403)
            else:
                response = await call_next(request)
            response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                'Referrer-Policy': 'no-referrer',
                'Content-Security-Policy': "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
            return response

        @app.get('/login')
        def login_page(request: Request):
            return RedirectResponse('/', status_code=303) if self.authenticated(request) else FileResponse(static / 'login.html')

        @app.post('/auth/login')
        async def login(request: Request):
            # Bound streamed body as well as declared length before parsing.
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 4096:
                    raise HTTPException(413, '登录请求过大')
            import json
            try:
                value = json.loads(body)
                password = value.get('password') if isinstance(value, dict) else None
            except (ValueError, UnicodeError):
                password = None
            if not isinstance(password, str) or not 1 <= len(password) <= 256:
                raise HTTPException(400, '请输入访问密码')
            return await run_in_threadpool(self.login, password)

        @app.post('/auth/logout')
        def logout(request: Request):
            with self.lock:
                self.sessions.pop(hashlib.sha256(request.cookies.get(self.cookie, '').encode()).digest(), None)
                self._save_sessions()
            response = JSONResponse({'ok': True})
            response.delete_cookie(self.cookie, path='/', secure=self.secure, httponly=True, samesite='strict')
            return response
