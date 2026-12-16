"""Lightweight cached movie/TV poster lookup (RAM + persistent disk cache; Douban + IMDb)."""
import base64
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import quote, urlparse

import httpx

from .runtime import data_directory

_CJK_RE = re.compile(r'[\u4e00-\u9fff]')
_MAX_RAM_CACHE = 400
_MAX_DISK_FILES = 2000
_NEG_TTL = 3600.0 * 12
_POS_TTL = 86400.0 * 30
_MAX_IMAGE_BYTES = 512 * 1024
_ALLOWED_IMAGE_HOSTS = ('doubanio.com', 'media-amazon.com', 'ssl-images-amazon.com', 'imdb.com')
_ALLOWED_IMAGE_TYPES = frozenset({'image/jpeg', 'image/jpg', 'image/png', 'image/webp', 'image/gif'})

_lock = threading.Lock()
_cache: OrderedDict[tuple[str, str], tuple[float, dict]] = OrderedDict()


def _disk_cache_dir() -> Path:
    d = data_directory() / 'poster-cache'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _disk_path(key: tuple[str, str]) -> Path:
    digest = hashlib.sha256(f'{key[0]}|{key[1]}'.encode('utf-8')).hexdigest()[:32]
    return _disk_cache_dir() / f'{digest}.json'


def _read_disk(key: tuple[str, str], now_wall: float) -> dict | None:
    try:
        p = _disk_path(key)
        if not p.is_file():
            return None
        obj = json.loads(p.read_text(encoding='utf-8'))
        if not isinstance(obj, dict):
            return None
        exp = float(obj.get('exp') or 0.0)
        if now_wall >= exp:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
            return None
        val = obj.get('data')
        return val if isinstance(val, dict) else None
    except Exception:
        return None


def _is_allowed_image_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or '').strip())
        if parsed.scheme != 'https':
            return False
        host = (parsed.hostname or '').lower().rstrip('.')
        return bool(host) and any(host == d or host.endswith('.' + d) for d in _ALLOWED_IMAGE_HOSTS)
    except Exception:
        return False


def _write_disk(key: tuple[str, str], val: dict, ttl: float, now_wall: float) -> None:
    tmp_name = ''
    try:
        d = _disk_cache_dir()
        p = _disk_path(key)
        with tempfile.NamedTemporaryFile(
            'w', encoding='utf-8', dir=d, prefix=f'.{p.stem}.', suffix='.tmp', delete=False
        ) as fh:
            tmp_name = fh.name
            json.dump({'exp': now_wall + ttl, 'data': val}, fh, ensure_ascii=False)
        os.replace(tmp_name, p)
        tmp_name = ''
       
        # Lightweight opportunistic pruning if cache grows beyond cap
        files = list(d.glob('*.json'))
        if len(files) > _MAX_DISK_FILES:
            files.sort(key=lambda f: f.stat().st_mtime)
            for old in files[:len(files) - _MAX_DISK_FILES]:
                old.unlink(missing_ok=True)
    except Exception:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _clean_query(q: str) -> str:
    text = re.sub(r'\s+', ' ', str(q or '').strip())
    return text[:100]


def _pick_douban(items: list, year: str) -> dict | None:
    best = None
    for item in items:
        if not isinstance(item, dict) or not item.get('img'):
            continue
        if year and str(item.get('year') or '') == year:
            return item
        if best is None:
            best = item
    return best


def _pick_imdb(items: list, year: str) -> dict | None:
    best = None
    for item in items:
        if not isinstance(item, dict):
            continue
        img = (item.get('i') or {}).get('imageUrl') if isinstance(item.get('i'), dict) else ''
        if not img:
            continue
        if year and str(item.get('y') or '') == year:
            return item
        if best is None:
            best = item
    return best


def _shrink_amazon_url(url: str) -> str:
    if 'media-amazon.com/images/' in url and '._V1_' in url:
        return re.sub(r'\._V1_[^.]*\.', '._V1_UX420_.', url)
    return url


def _fetch_douban(client: httpx.Client, q: str, year: str) -> tuple[str, str, str, str] | None:
    try:
        r = client.get(
            'https://movie.douban.com/j/subject_suggest',
            params={'q': q},
            headers={'Referer': 'https://movie.douban.com/'},
        )
        if r.status_code != 200:
            return None
        items = r.json()
        if not isinstance(items, list) or not items:
            return None
        hit = _pick_douban(items, year)
        if not hit:
            return None
        return (
            str(hit.get('img') or ''),
            str(hit.get('title') or ''),
            str(hit.get('year') or ''),
            'douban',
        )
    except Exception:
        return None


def _fetch_imdb(client: httpx.Client, q: str, year: str) -> tuple[str, str, str, str] | None:
    try:
        slug = quote(q.lower(), safe='')
        if not slug:
            return None
        r = client.get(f'https://v3.sg.media-imdb.com/suggestion/x/{slug}.json')
        if r.status_code != 200:
            return None
        data = r.json()
        items = data.get('d') if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            return None
        hit = _pick_imdb(items, year)
        if not hit:
            return None
        raw_url = str((hit.get('i') or {}).get('imageUrl') or '')
        return (
            _shrink_amazon_url(raw_url),
            str(hit.get('l') or ''),
            str(hit.get('y') or ''),
            'imdb',
        )
    except Exception:
        return None


def lookup_poster(q: str, year: str = '') -> dict:
    clean_q = _clean_query(q)
    clean_year = str(year or '').strip()[:4]
    if not clean_q:
        return {'poster': '', 'title': '', 'year': '', 'source': ''}

    key = (clean_q.lower(), clean_year)
    now = time.monotonic()
    now_wall = time.time()
    with _lock:
        entry = _cache.get(key)
        if entry is not None:
            exp, val = entry
            if now < exp:
                _cache.move_to_end(key)
                return val
            _cache.pop(key, None)

    disk_hit = _read_disk(key, now_wall)
    if disk_hit is not None:
        ttl = _POS_TTL if disk_hit.get('poster') else _NEG_TTL
        with _lock:
            _cache[key] = (now + ttl, disk_hit)
            _cache.move_to_end(key)
            while len(_cache) > _MAX_RAM_CACHE:
                _cache.popitem(last=False)
        return disk_hit

    result = {'poster': '', 'title': '', 'year': '', 'source': ''}
    try:
        with httpx.Client(
            timeout=httpx.Timeout(5.0, connect=3.0),
            follow_redirects=True,
            headers={'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'},
        ) as client:
            is_cjk = bool(_CJK_RE.search(clean_q))
            fetchers = (_fetch_douban, _fetch_imdb) if is_cjk else (_fetch_imdb, _fetch_douban)
            found = None
            for fn in fetchers:
                found = fn(client, clean_q, clean_year)
                if found and found[0]:
                    break
            if found and found[0]:
                img_url, title, hit_year, source = found
                if not _is_allowed_image_url(img_url):
                    img_url = ''
                img_headers = {'Referer': 'https://movie.douban.com/'} if source == 'douban' else {}
                ir = client.get(img_url, headers=img_headers) if img_url else None
                if (
                    ir is not None
                    and ir.status_code == 200
                    and _is_allowed_image_url(str(ir.url))
                    and 0 < len(ir.content) <= _MAX_IMAGE_BYTES
                ):
                    ctype = (ir.headers.get('content-type') or 'image/jpeg').split(';')[0].strip().lower()
                    if ctype in _ALLOWED_IMAGE_TYPES:
                        b64 = base64.b64encode(ir.content).decode('ascii')
                        result = {
                            'poster': f'data:{ctype};base64,{b64}',
                            'title': title,
                            'year': hit_year,
                            'source': source,
                        }
    except Exception:
        pass

    ttl = _POS_TTL if result['poster'] else _NEG_TTL
    _write_disk(key, result, ttl, now_wall)
    with _lock:
        _cache[key] = (now + ttl, result)
        _cache.move_to_end(key)
        while len(_cache) > _MAX_RAM_CACHE:
            _cache.popitem(last=False)
    return result
