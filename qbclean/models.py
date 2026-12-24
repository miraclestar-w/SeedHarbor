from typing import Literal
from urllib.parse import urlsplit
from pydantic import BaseModel, Field, field_validator, model_validator


class ExtraDownloader(BaseModel):
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{1,31}$')
    kind: Literal['qb', 'transmission'] = 'qb'
    name: str = Field(default='', max_length=64)
    enabled: bool = True
    url: str = ''
    username: str = ''
    password: str = Field(default='', repr=False)

    @field_validator('url')
    @classmethod
    def url_valid(cls, value):
        value = value.strip()
        if not value:
            return value
        p = urlsplit(value)
        if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or p.query or p.fragment:
            raise ValueError('请输入不含密码、查询参数的 HTTP(S) 管理地址')
        return value.rstrip('/')

    def public(self):
        return self.model_dump(exclude={'password'})

    def as_connection(self):
        if self.kind == 'transmission':
            return Connection(transmission_enabled=True, transmission_url=self.url,
                              transmission_username=self.username, transmission_password=self.password)
        return Connection(qb_enabled=True, qb_url=self.url, qb_username=self.username, qb_password=self.password)


class ExtraSshHost(BaseModel):
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{1,31}$')
    name: str = Field(default='', max_length=64)
    enabled: bool = True
    host: str = ''
    port: int = Field(default=22, ge=1, le=65535)
    username: str = ''
    password: str = Field(default='', repr=False)
    key: str = ''
    fingerprint: str = ''
    python: Literal['auto', 'python3', 'python', 'py -3'] = 'auto'

    def public(self):
        return self.model_dump(exclude={'password'})

    def as_connection(self):
        return Connection(ssh_enabled=True, ssh_host=self.host, ssh_port=self.port,
                          ssh_username=self.username, ssh_password=self.password,
                          ssh_key=self.key, ssh_fingerprint=self.fingerprint, ssh_python=self.python)


class Connection(BaseModel):
    qb_enabled: bool = False
    qb_name: str = Field(default="", max_length=64)
    qb_url: str = ""
    qb_fallback_urls: list[str] = Field(default_factory=list, max_length=6)
    qb_username: str = ""
    qb_password: str = Field(default="", repr=False)
    transmission_enabled: bool = False
    transmission_name: str = Field(default="", max_length=64)
    transmission_url: str = ""
    transmission_fallback_urls: list[str] = Field(default_factory=list, max_length=6)
    transmission_username: str = ""
    transmission_password: str = Field(default="", repr=False)
    ssh_enabled: bool = False
    ssh_name: str = Field(default="", max_length=64)
    ssh_host: str = ""
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_username: str = ""
    ssh_password: str = Field(default="", repr=False)
    ssh_key: str = ""
    ssh_fingerprint: str = ""
    ssh_python: Literal['auto', 'python3', 'python', 'py -3'] = 'auto'
    extra_downloaders: list[ExtraDownloader] = Field(default_factory=list, max_length=16)
    extra_ssh_hosts: list[ExtraSshHost] = Field(default_factory=list, max_length=16)

    @model_validator(mode='before')
    @classmethod
    def infer_enabled_flags(cls, data):
        if isinstance(data, dict):
            value = dict(data)
            if 'qb_enabled' not in value and str(value.get('qb_url', '')).strip():
                value['qb_enabled'] = True
            if 'transmission_enabled' not in value and str(value.get('transmission_url', '')).strip():
                value['transmission_enabled'] = True
            if 'ssh_enabled' not in value and str(value.get('ssh_host', '')).strip():
                value['ssh_enabled'] = True
            return value
        return data

    @field_validator("qb_url", "transmission_url")
    @classmethod
    def url_valid(cls, value):
        value = value.strip()
        if not value:
            return value
        p = urlsplit(value)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment:
            raise ValueError("请输入不含密码、查询参数的 HTTP(S) 管理地址")
        return value.rstrip("/")

    def public(self):
        data = self.model_dump(exclude={"qb_password", "transmission_password", "ssh_password"})
        data['extra_downloaders'] = [d.public() for d in self.extra_downloaders]
        data['extra_ssh_hosts'] = [h.public() for h in self.extra_ssh_hosts]
        return data


class Thresholds(BaseModel):
    protect_days: float = Field(default=30, ge=0, le=36500)
    idle_days: float = Field(default=60, ge=1, le=36500)
    seed_days: float = Field(default=30, ge=0, le=36500)
    uploaded_gib: float = Field(default=5, ge=0, le=1e9)
    ratio: float = Field(default=0.2, ge=0, le=10000)
    large_gib: float = Field(default=50, ge=0, le=1e9)
    large_ratio: float = Field(default=0.1, ge=0, le=10000)
    idle_enabled: bool = True
    cumulative_enabled: bool = True
    large_enabled: bool = True


class SiteRule(BaseModel):
    mode: Literal["keep", "rules", "exit"] = "rules"
    thresholds: Thresholds = Field(default_factory=Thresholds)


class Policy(BaseModel):
    include_cross_seed: bool = False
    sites: dict[str, SiteRule] = Field(default_factory=dict)
    aliases: dict[str, str] = Field(default_factory=dict)
    defaults: Thresholds = Field(default_factory=Thresholds)
    extra_roots: list[str] = Field(default_factory=list)
    scan_roots: list[str] | None = None
    exclude_paths: list[str] = Field(default_factory=list)
    path_maps: list[dict[str, str]] = Field(default_factory=list)
    resource_keep_sites: list[str] = Field(default_factory=list)


class Selection(BaseModel):
    hashes: list[str] = Field(default_factory=list)
    orphan_paths: list[str] = Field(default_factory=list)
    delete_task_files: bool = False
    resource_ids: list[str] = Field(default_factory=list)
    keep_sites: list[str] = Field(default_factory=list)
    allow_protected: bool = False
    allow_unmeasured: bool = False
    auto_sync: bool = False


class ResourceSites(BaseModel):
    sites: list[str] = Field(default_factory=list, max_length=1000)


class Execute(BaseModel):
    plan_id: str
    confirmation: str
    confirm_protected: bool = False
    confirm_unmeasured: bool = False
    auto_sync_disk: bool = False


class ReleaseGroupMapping(BaseModel):
    group: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9-]{1,31}$')
    site_id: str = Field(default='', max_length=100)
    reset: bool = False


class ColumnFilter(BaseModel):
    query: str = Field(default='', max_length=500)
    min: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    values: list[str] = Field(default_factory=list, max_length=1000)


class TableSort(BaseModel):
    field: str = Field(max_length=40)
    dir: Literal['asc', 'desc']


class ResourceFilterState(BaseModel):
    keep_sites: list[str] = Field(default_factory=list, max_length=1000)
    site_hosts: dict[str, list[str]] = Field(default_factory=dict)
    resource_query: str = Field(default='', max_length=500)
    site_query: str = Field(default='', max_length=500)
    kind: Literal['all', 'multi', 'single', 'reuse'] = 'all'
    resource_filters: dict[str, ColumnFilter] = Field(default_factory=dict)
    site_filters: dict[str, ColumnFilter] = Field(default_factory=dict)
    resource_sort: list[TableSort] = Field(default_factory=list, max_length=10)
    site_sort: list[TableSort] = Field(default_factory=list, max_length=10)
    site_group: str = Field(default='all', max_length=30)

    @field_validator('kind', mode='before')
    @classmethod
    def normalize_legacy_kind(cls, value):
        # Older file-layout filters now share the reuse view. An old uncertainty
        # filter opens all resources so its formerly unknown single tasks remain visible.
        return 'reuse' if value in ('full', 'partial') else 'all' if value == 'unknown' else value


class SiteProfileUpdate(BaseModel):
    site_id: str = Field(min_length=1, max_length=250)
    group: str = Field(min_length=1, max_length=30, pattern=r'^[a-z0-9:_-]+$')
    note: str = Field(default='', max_length=500)


class ProfileGroupDefinition(BaseModel):
    id: str = Field(min_length=1, max_length=30, pattern=r'^[a-z0-9:_-]+$')
    label: str = Field(min_length=1, max_length=20)
    color: Literal['gold', 'green', 'blue', 'purple', 'rose', 'cyan', 'slate'] = 'slate'

    @field_validator('label')
    @classmethod
    def trim_label(cls, value):
        if not value.strip():
            raise ValueError('分级名称不能为空')
        return value.strip()


class ProfileGroupsUpdate(BaseModel):
    groups: list[ProfileGroupDefinition] = Field(min_length=1, max_length=28)


class FilterPreset(BaseModel):
    id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    name: str = Field(min_length=1, max_length=60)
    filters: ResourceFilterState

    @field_validator('name')
    @classmethod
    def nonempty_name(cls, value):
        if not value.strip():
            raise ValueError('请填写方案名称')
        return value.strip()


class MediaSearch(BaseModel):
    key: str = Field(min_length=24, max_length=24)
    query: str = Field(min_length=2, max_length=120)
    year: int | None = Field(default=None, ge=1800, le=2200)


class MediaConfirm(BaseModel):
    key: str = Field(min_length=24, max_length=24)
    title: str = Field(default="", max_length=160)


class MediaBatch(BaseModel):
    keys: list[str] = Field(default_factory=list, max_length=75)


class TorrentFileUpload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1, max_length=24 * 1024 * 1024)


class TorrentAdd(BaseModel):
    downloader: Literal['qb', 'transmission']
    urls: list[str] = Field(default_factory=list, max_length=50)
    files: list[TorrentFileUpload] = Field(default_factory=list, max_length=20)
    save_path: str = Field(default='', max_length=1000)
    category: str = Field(default='', max_length=120)
    tags: list[str] = Field(default_factory=list, max_length=50)
    paused: bool = False


class BatchTagUpdate(BaseModel):
    hashes: list[str] = Field(default_factory=list, max_length=50000)
    resource_ids: list[str] = Field(default_factory=list, max_length=50000)
    action: Literal['add', 'remove', 'replace', 'set'] = 'add'
    tags: list[str] = Field(default_factory=list, max_length=50)
    old_tag: str = Field(default='', max_length=120)
    new_tag: str = Field(default='', max_length=120)
    category: str | None = Field(default=None, max_length=120)


class BatchTrackerUpdate(BaseModel):
    hashes: list[str] = Field(default_factory=list, max_length=50000)
    resource_ids: list[str] = Field(default_factory=list, max_length=50000)
    site_id: str = Field(default='', max_length=250)
    action: Literal['replace', 'add'] = 'replace'
    find: str = Field(default='', max_length=500)
    replace: str = Field(default='', max_length=500)
    urls: list[str] = Field(default_factory=list, max_length=20)


class BatchMoveLocation(BaseModel):
    hashes: list[str] = Field(default_factory=list, max_length=50000)
    resource_ids: list[str] = Field(default_factory=list, max_length=50000)
    location: str = Field(min_length=1, max_length=1000)
    include_shared: bool = True
    move_files: bool = True


class BonusRuleUpdate(BaseModel):
    site_id: str = Field(min_length=1, max_length=250)
    rule: dict = Field(default_factory=dict)
    reset: bool = False


class AutoTagSites(BaseModel):
    dry_run: bool = False


class NotificationSettings(BaseModel):
    bark_enabled: bool = False
    bark_url: str = Field(default='', max_length=512, repr=False)
    clear_bark_url: bool = False
    bark_group: str = Field(default='SeedHarbor', max_length=64)
    bark_sound: str = Field(default='', max_length=40)
    bark_urgent_on_error: bool = True
    notify_cleanup_done: bool = True
    notify_transfer_done: bool = True
    notify_move_done: bool = True
    notify_scan_done: bool = False
    notify_on_error: bool = True

    @field_validator('bark_url')
    @classmethod
    def bark_url_valid(cls, value):
        value = str(value or '').strip()
        if not value:
            return ''
        p = urlsplit(value)
        if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or p.query or p.fragment:
            raise ValueError('请输入不含查询参数的 Bark HTTP(S) 推送地址，例如 https://api.day.app/你的Key')
        if not p.path.strip('/'):
            raise ValueError('Bark 推送地址缺少 Device Key，例如 https://api.day.app/你的Key')
        return value.rstrip('/')

    def public(self):
        data = self.model_dump(exclude={'bark_url', 'clear_bark_url'})
        raw = str(self.bark_url or '').strip().rstrip('/')
        data['has_bark_url'] = bool(raw)
        if raw:
            p = urlsplit(raw)
            parts = [x for x in p.path.split('/') if x]
            masked = '/'.join([*parts[:-1], '••••••']) if parts else ''
            data['bark_url_masked'] = f"{p.scheme}://{p.netloc}/{masked}" if masked else f"{p.scheme}://{p.netloc}"
        else:
            data['bark_url_masked'] = ''
        return data


class NotificationTestRequest(BaseModel):
    bark_url: str = Field(default='', max_length=512, repr=False)
    bark_group: str = Field(default='', max_length=64)
    bark_sound: str | None = Field(default=None, max_length=40)


class TransferPathRule(BaseModel):
    mode: Literal['replace', 'add', 'sub', 'eq'] = 'replace'
    source_prefix: str = Field(default='', max_length=500)
    target_prefix: str = Field(default='', max_length=500)


class TransferPreviewRequest(BaseModel):
    source_id: str = Field(default='qb', max_length=40)
    target_id: str = Field(default='transmission', max_length=40)
    hashes: list[str] = Field(default_factory=list, max_length=50000)
    resource_ids: list[str] = Field(default_factory=list, max_length=50000)
    site_id: str = Field(default='', max_length=250)
    tag_filter: str = Field(default='', max_length=120)
    dir_filter: str = Field(default='', max_length=500)
    min_idle_days: int = Field(default=0, ge=0, le=3650)
    path_rules: list[TransferPathRule] = Field(default_factory=list, max_length=32)
    skip_transferred: bool = True
    skip_dead: bool = True


class TransferExecuteRequest(BaseModel):
    source_id: str = Field(default='qb', max_length=40)
    target_id: str = Field(default='transmission', max_length=40)
    hashes: list[str] = Field(default_factory=list, max_length=50000)
    path_rules: list[TransferPathRule] = Field(default_factory=list, max_length=32)
    switch_mode: Literal['pause_source', 'delete_source', 'verify_only'] = 'delete_source'
    sync_tags: bool = True
    sync_category_as_label: bool = True
    extra_label: str = Field(default='from-qb', max_length=64)
    verify_concurrency: int = Field(default=2, ge=1, le=4)
    skip_transferred: bool = True
    fast_mode: bool = False
    tr_config_dir: str = Field(default='', max_length=500)
    tr_stop_cmd: str = Field(default='', max_length=300)
    tr_start_cmd: str = Field(default='', max_length=300)


class TransferCleanupFailedRequest(BaseModel):
    target_id: str = Field(default='transmission', max_length=40)
    hashes: list[str] = Field(default_factory=list, max_length=50000)


class TransferCleanupSourceRequest(BaseModel):
    source_id: str = Field(default='qb', max_length=40)
    hashes: list[str] = Field(default_factory=list, max_length=50000)


class TransferResetLedgerRequest(BaseModel):
    source_id: str = Field(default='qb', max_length=40)
    target_id: str = Field(default='transmission', max_length=40)
    hashes: list[str] = Field(default_factory=list, max_length=50000)


class ClientTorrentActionRequest(BaseModel):
    client_id: str = Field(default='qb', max_length=40)
    hashes: list[str] = Field(min_length=1, max_length=50000)
    action: Literal['start', 'pause', 'recheck', 'reannounce', 'delete_task']


class ClientSpeedLimitRequest(BaseModel):
    client_id: str = Field(default='all', max_length=40)
    toggle_alt: bool = False
    alt_enabled: bool | None = None
    dl_limit_kib: int | None = Field(default=None, ge=0, le=10_000_000)
    up_limit_kib: int | None = Field(default=None, ge=0, le=10_000_000)


class ClientPreferencesUpdate(BaseModel):
    client_id: str = Field(default='qb', max_length=40)
    listen_port: int | None = Field(default=None, ge=1, le=65535)
    upnp: bool | None = None
    save_path: str | None = Field(default=None, max_length=500)
    alt_enabled: bool | None = None
    dl_limit_kib: int | None = Field(default=None, ge=0, le=10_000_000)
    up_limit_kib: int | None = Field(default=None, ge=0, le=10_000_000)
    alt_dl_kib: int | None = Field(default=None, ge=0, le=10_000_000)
    alt_up_kib: int | None = Field(default=None, ge=0, le=10_000_000)
    max_connec: int | None = Field(default=None, ge=0, le=50000)
    max_connec_per_torrent: int | None = Field(default=None, ge=0, le=5000)
    max_active_downloads: int | None = Field(default=None, ge=0, le=1000)
    max_active_uploads: int | None = Field(default=None, ge=0, le=10000)
    dht: bool | None = None
    pex: bool | None = None
    network_interface: str | None = Field(default=None, max_length=120)
    values: dict = Field(default_factory=dict)
