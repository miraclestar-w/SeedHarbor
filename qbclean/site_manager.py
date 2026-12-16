"""Personal site directory. Associations refer to existing site IDs, never policy rules."""
import uuid
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .sites import BY_ID, public_site_url, site_homepage, site_icon


class ManagedSite(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    site_id: str = Field(default='', max_length=512)
    name: str = Field(min_length=1, max_length=256)
    homepage: str = Field(default='', max_length=1024)
    category: str = Field(default='', max_length=40)
    note: str = Field(default='', max_length=200)
    enabled: StrictBool = True


class SiteDirectory(BaseModel):
    model_config = ConfigDict(extra='forbid')

    revision: str = Field(max_length=32)
    sites: list[ManagedSite] = Field(max_length=2000)


def catalog_entries():
    return [{'id': key, 'name': site['name'], 'aka': site.get('aka', []),
             'homepage': site_homepage(key), 'icon': site_icon(key)}
            for key, site in BY_ID.copy().items()]


def updated_directory(value, previous, observed):
    known = set(BY_ID) | {site['id'] for site in observed}
    known.update(site['site_id'] for site in previous['sites'])
    ids, addresses = set(), set()
    result = []
    for entry in value.sites:
        key = entry.site_id
        if key and key not in known:
            raise ValueError('站点资料已变化，请刷新后重新选择')
        if key in ids:
            raise ValueError('同一站点只能添加一次')
        if not key:
            key = 'local:' + uuid.uuid4().hex
        ids.add(key)
        if not entry.homepage and key.startswith('local:'):
            raise ValueError('自定义站点需要填写主页地址')
        if entry.homepage:
            url = public_site_url(entry.homepage)
            if not url or '?' in url or '#' in url:
                raise ValueError('请填写 HTTP 或 HTTPS 主页地址，去掉账号、参数和锚点')
            parsed = urlsplit(url)
            port = parsed.port
            if port == (443 if parsed.scheme == 'https' else 80):
                port = None
            address = (parsed.hostname.rstrip('.'), port, parsed.path.rstrip('/'))
            if address in addresses:
                raise ValueError('该主页已在站点清单中')
            addresses.add(address)
        result.append({**entry.model_dump(), 'site_id': key})
    return {'revision': uuid.uuid4().hex, 'sites': result}
