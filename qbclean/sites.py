"""Offline, provenance-preserving PT-depiler host matching and policy migration."""
import collections
import ipaddress
import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from .models import SiteRule, Thresholds

_DATA_DIR = Path(__file__).parent / "data"
_BUILTIN_ICONS = Path(__file__).parent / "static/site-icons"
_EXTRA_ICON_DIR = None

CATALOG = json.loads((_DATA_DIR / "pt-depiler.json").read_text(encoding='utf-8'))
SITE_MAPPINGS = json.loads((_DATA_DIR / "site-mappings.json").read_text(encoding='utf-8')) if (_DATA_DIR / "site-mappings.json").is_file() else {"version": 1, "hosts": {}, "sites": []}
BY_ID = {}
HOSTS = collections.defaultdict(set)


def normalize_host(host):
    return str(host).strip().lower().rstrip(".")


def _rebuild_index():
    BY_ID.clear()
    HOSTS.clear()
    for s in CATALOG.get("sites", []):
        if isinstance(s, dict) and s.get("id") and s.get("name"):
            BY_ID["ptd:" + s["id"]] = dict(s)
    for extra in SITE_MAPPINGS.get("sites", []):
        if not isinstance(extra, dict) or not extra.get("id") or not extra.get("name"):
            continue
        raw_id = str(extra["id"])
        key = raw_id if raw_id.startswith(("ptd:", "custom:")) else "ptd:" + raw_id
        merged = {**BY_ID.get(key, {}), **extra}
        if key in BY_ID:
            merged["aka"] = list(dict.fromkeys([*BY_ID[key].get("aka", []), *extra.get("aka", [])]))
            for field in ("urls", "legacyUrls", "trackerUrls"):
                merged[field] = list(dict.fromkeys([*BY_ID[key].get(field, []), *extra.get(field, [])]))
        BY_ID[key] = merged
    for site_id, site in BY_ID.items():
        for field in ("urls", "legacyUrls", "trackerUrls"):
            for url in site.get(field, []):
                parsed_host = urlsplit(url).hostname if "://" in str(url) else str(url)
                if not parsed_host:
                    continue
                host = normalize_host(parsed_host)
                HOSTS[host].add(site_id)
                if host.startswith("www."):
                    HOSTS[host[4:]].add(site_id)
    for raw_host, target in (SITE_MAPPINGS.get("hosts") or {}).items():
        host = normalize_host(raw_host)
        target_id = str(target).strip()
        if host and target_id:
            if target_id not in BY_ID and ("ptd:" + target_id) in BY_ID:
                target_id = "ptd:" + target_id
            if target_id in BY_ID:
                HOSTS[host] = {target_id}


_rebuild_index()


def reload_catalog(*, pt_depiler=None, site_mappings=None, icon_dir=None):
    global _EXTRA_ICON_DIR
    if pt_depiler is not None:
        CATALOG.clear()
        CATALOG.update(pt_depiler)
    if site_mappings is not None:
        SITE_MAPPINGS.clear()
        SITE_MAPPINGS.update(site_mappings)
    if icon_dir is not None:
        _EXTRA_ICON_DIR = Path(icon_dir)
    _rebuild_index()
    automatic_match.cache_clear()


def site_icon(site_id):
    icon = BY_ID.get(site_id, {}).get("icon", "")
    if not icon:
        return ""
    filename = icon.rsplit("/", 1)[-1]
    if _EXTRA_ICON_DIR and not (_BUILTIN_ICONS / filename).is_file() and (_EXTRA_ICON_DIR / filename).is_file():
        return "/api/catalog/icons/" + filename
    return icon


@lru_cache(maxsize=4096)
def automatic_match(host):
    host = normalize_host(host)
    candidates = [host]
    try:
        ipaddress.ip_address(host)
    except ValueError:
        parts = host.split(".")
        candidates += [".".join(parts[i:]) for i in range(1, len(parts) - 1)]
    for candidate in candidates:
        owners = HOSTS.get(candidate, set())
        if len(owners) == 1:
            key = next(iter(owners))
            site = BY_ID[key]
            return {"id": key, "name": site["name"], "aka": site.get("aka", []),
                    "match": "exact" if host == candidate else "parent", "matched_host": candidate}
        if len(owners) > 1:
            return {"id": host, "name": host, "aka": [], "match": "ambiguous", "matched_host": candidate}
    return {"id": host, "name": host, "aka": [], "match": "unknown", "matched_host": ""}


def resolve_site(host, aliases):
    host = normalize_host(host)
    alias = next((v.strip() for k, v in aliases.items() if normalize_host(k) == host and v.strip()), "")
    if alias:
        if alias.startswith("alias:"):
            alias = alias[6:]
        # A user can map an unlisted domain to an existing canonical ID/name.
        matches = [key for key, s in BY_ID.items() if alias == key or alias.casefold() == s["name"].casefold()]
        if len(matches) == 1:
            key = matches[0]
            s = BY_ID[key]
            return {"id": key, "name": s["name"], "aka": s.get("aka", []), "match": "manual", "matched_host": host}
        return {"id": "alias:" + alias, "name": alias, "aka": [], "match": "manual", "matched_host": host}
    return automatic_match(host)


def observed_hosts(snapshot):
    return sorted({t["host"] for t in (snapshot or {}).get("trackers", [])}
                  | {t["tracker_host"] for t in (snapshot or {}).get("torrents", []) if t.get("tracker_host")})


def public_site_url(raw):
    if not isinstance(raw, str):
        return ""
    url = raw.strip()
    if not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in '\\<>"\'' for c in url):
        return ""
    try:
        parsed = urlsplit(url)
        if (parsed.scheme in ("http", "https") and parsed.hostname
                and parsed.username is None and parsed.password is None
                and not parsed.query and not parsed.fragment):
            # Accessing port validates its numeric value and range.
            _ = parsed.port
            return url
    except ValueError:
        pass
    return ""


def site_homepage(site_id):
    urls = BY_ID.get(site_id, {}).get("urls", [])
    if isinstance(urls, list):
        for raw in urls:
            if url := public_site_url(raw):
                return url
    return ""


def merge_rules(rules):
    """Intersection of allowed deletions: retain wins; exit requires unanimity."""
    if all(r == rules[0] for r in rules):
        return rules[0].model_copy(deep=True)
    keep = any(r.mode == "keep" for r in rules)
    filters = [r.thresholds for r in rules if r.mode != "exit"]
    if not filters:
        return SiteRule(mode="exit")
    values = {}
    for key in Thresholds.model_fields:
        vals = [getattr(t, key) for t in filters]
        values[key] = all(vals) if key.endswith("_enabled") else min(vals) if key in ("uploaded_gib", "ratio", "large_ratio") else max(vals)
    return SiteRule(mode="keep" if keep else "rules", thresholds=Thresholds(**values))


def migrate_policy(policy, snapshot, previous=None):
    """Move legacy/renamed groups without silently weakening any protection."""
    result = policy.model_copy(deep=True)
    old_aliases = previous.aliases if previous else policy.aliases
    destinations = collections.defaultdict(list)
    consumed = set()
    changed = set()
    preferred_destinations, preferred_consumed = set(), set()
    for host in observed_hosts(snapshot):
        old = resolve_site(host, old_aliases)
        new = resolve_site(host, policy.aliases)
        if old['id'] in policy.resource_keep_sites:
            preferred_destinations.add(new['id'])
            preferred_consumed.add(old['id'])
        # Canonical rule is authoritative once migrated. Otherwise accept the
        # legacy manual label, automatic label, or exact raw domain rule.
        legacy_alias = next((v for k, v in old_aliases.items() if normalize_host(k) == normalize_host(host)), None)
        keys = [old["id"], legacy_alias, old["name"], host]
        source = next((k for k in keys if k in policy.sites), None)
        rule = policy.sites[source] if source else SiteRule(thresholds=policy.defaults)
        destinations[new["id"]].append(rule)
        if source:
            consumed.add(source)
            if source != new["id"]:
                changed.add(new["id"])
        if old["id"] != new["id"]:
            changed.add(new["id"])
    for key in consumed:
        result.sites.pop(key, None)
    for key, rules in destinations.items():
        if key in consumed or key in changed:
            result.sites[key] = merge_rules(rules)
    result.resource_keep_sites = sorted((set(policy.resource_keep_sites) - preferred_consumed) | preferred_destinations)
    return result
