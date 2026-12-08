"""Editorial station groups are display metadata, independent of cleanup policy."""
import json
from pathlib import Path

CATALOG = json.loads((Path(__file__).parent / 'data/site-profiles.json').read_text(encoding='utf-8'))
GROUPS = {g['id']: g for g in CATALOG['groups']}


def reload_profiles(data):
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
    meta = {
        'tags': list(ref.get('tags', [])) if isinstance(ref.get('tags'), list) else [],
        'anniversary': str(ref.get('anniversary') or ''),
        'founded': ref.get('founded') if isinstance(ref.get('founded'), int) else None,
    }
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
