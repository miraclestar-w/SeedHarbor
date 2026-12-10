"""Editorial station groups are display metadata, independent of cleanup policy."""
import json
from datetime import date
from pathlib import Path
import re

from .sites import public_site_url

CATALOG = json.loads((Path(__file__).parent / 'data/site-profiles.json').read_text(encoding='utf-8'))
GROUPS = {g['id']: g for g in CATALOG['groups']}


def metadata_source(entry, field, catalog=None):
    catalog = CATALOG if catalog is None else catalog
    key = entry.get(field + '_source')
    source = catalog.get('sources', {}).get(key) if isinstance(key, str) else None
    return public_site_url(source.get('url')) if isinstance(source, dict) else ''


def valid_anniversary(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{2}-\d{2}', value):
        return False
    try:
        date(2000, *map(int, value.split('-')))
        return True
    except ValueError:
        return False


def validate_profiles(data):
    if (not isinstance(data, dict) or not isinstance(data.get('groups'), list)
            or not isinstance(data.get('sites'), dict) or not isinstance(data.get('sources'), dict)
            or not isinstance(data.get('checked_at'), str)):
        raise ValueError('站点资料缺少有效的分级、来源或核对日期')
    ids = set()
    for group in data['groups']:
        if (not isinstance(group, dict)
                or not all(isinstance(group.get(k), str) and group[k] for k in ('id', 'label', 'color'))
                or group['id'] in ids):
            raise ValueError('站点分级格式不正确或重复')
        ids.add(group['id'])
    if 'other' not in ids:
        raise ValueError('站点分级缺少默认分类')
    for entry in data['sites'].values():
        if not isinstance(entry, dict) or not isinstance(entry.get('group'), str) or entry['group'] not in ids:
            raise ValueError('站点资料引用了无效分级')
        tags = entry.get('tags', [])
        if (not isinstance(tags, list) or len(tags) > 12
                or any(not isinstance(t, str) or not t.strip() or len(t) > 40 for t in tags)
                or len(set(tags)) != len(tags)):
            raise ValueError('站点标签必须是最多 12 个不重复的短文本')
        if tags and not metadata_source(entry, 'tags', data):
            raise ValueError('站点标签缺少可追溯来源')
        if entry.get('anniversary') is not None:
            if not valid_anniversary(entry['anniversary']) or not metadata_source(entry, 'anniversary', data):
                raise ValueError('站庆日期无效或缺少可追溯来源')
        if entry.get('founded') is not None:
            if (type(entry['founded']) is not int or not 1900 <= entry['founded'] <= date.today().year
                    or not valid_anniversary(entry.get('anniversary'))):
                raise ValueError('站点创立年份无效或缺少站庆日期')
    return data


def reload_profiles(data):
    validate_profiles(data)
    CATALOG.clear()
    CATALOG.update(data)
    GROUPS.clear()
    GROUPS.update({g['id']: g for g in CATALOG.get('groups', [])})


def profile_groups(settings=None):
    settings = settings or {}
    known = {**GROUPS, **{g['id']: {**g, 'custom': True} for g in settings.get('custom', [])}}
    order = list(dict.fromkeys(settings.get('order', []) + list(known)))
    return [{**known[k], 'rank': i} for i, k in enumerate(order) if k in known]


def reference_profile(site):
    value = CATALOG['sites'].get(site['id'])
    if value is not None:
        return value
    # Manual display-name aliases keep the exact registered host's reference.
    # An unknown host is not matched merely by its display name.
    from .sites import automatic_match
    identities = {automatic_match(h)['id'] for h in site.get('hosts', [])}
    if len(identities) == 1:
        return CATALOG['sites'].get(next(iter(identities)), {})
    return {}


def profile_for(site, overrides, settings=None):
    groups = {g['id']: g for g in profile_groups(settings)}
    ref = reference_profile(site)
    tags_source = metadata_source(ref, 'tags')
    anniversary_source = metadata_source(ref, 'anniversary')
    tags = ref.get('tags', [])
    anniversary = ref.get('anniversary')
    anniversary = anniversary if anniversary_source and valid_anniversary(anniversary) else ''
    founded = ref.get('founded')
    meta = {'tags': [t for t in tags if isinstance(t, str) and t.strip()][:12]
            if tags_source and isinstance(tags, list) else [],
            'tags_source': tags_source, 'anniversary': anniversary,
            'anniversary_source': anniversary_source if anniversary else '',
            'founded': founded if anniversary and type(founded) is int and 1900 <= founded <= date.today().year else None}
    def result(group, **extra):
        definition = groups.get(group, groups['other'])
        return {'group': definition['id'], 'label': definition['label'],
                'color': definition['color'], 'rank': definition['rank'], **meta, **extra}
    # A confirmed manual station rename retains its category by tracker domain.
    candidates = [overrides[k] for k in [site['id'], *['host:'+h for h in site.get('hosts', [])]] if k in overrides]
    if candidates:
        chosen = {c['group'] for c in candidates}
        if len(chosen) == 1 and candidates[0]['group'] in groups:
            value = candidates[0]
            return result(value['group'], manual=True, note=value.get('note', ''), sources=[], checked_at=value.get('updated_at'))
        return result('other', label='待确认分类', manual=False,
                      note='手动分级存在冲突或已失效，请重新确认。', sources=[], checked_at=CATALOG['checked_at'])
    group = ref.get('group', 'other')
    return result(group, manual=False,
                  note=ref.get('note', '尚无足够公开依据，可手动指定你的分级。'),
                  sources=ref.get('sources', []), checked_at=CATALOG['checked_at'])
