"""Versioned, allowlisted preferences transfer. Never includes connection secrets."""
import copy
import hashlib
import json
import re
import time

from pydantic import ValidationError
from .models import Policy, FilterPreset, SiteProfileUpdate, ProfileGroupsUpdate, ReleaseGroupMapping
from .paths import normalize
from .site_profiles import GROUPS, profile_groups

FILES = {'policy.json', 'site-profiles.json', 'profile-groups.json', 'filter-presets.json', 'release-groups.json'}
SECTIONS = {'stations', 'profiles', 'presets', 'directories'}


def export_settings(state):
    policy = state.policy.model_dump()
    groups = profile_groups(state.profile_group_settings)
    group_settings = {'custom': [{k: g[k] for k in ('id', 'label', 'color')} for g in groups if g.get('custom')],
                      'order': [g['id'] for g in groups]}
    profiles = {key: {k: value[k] for k in ('group', 'note') if k in value} for key, value in state.site_profiles.items()}
    return {'format': 'seedharbor-settings', 'version': 1, 'created_at': time.time(), 'sections': {
        'stations': {k: policy[k] for k in ('resource_keep_sites', 'sites', 'aliases', 'defaults', 'include_cross_seed')},
        'profiles': {'sites': profiles, 'groups': group_settings,
                     'release_groups': copy.deepcopy(state.release_mappings)},
        'presets': [{k: v[k] for k in ('id', 'name', 'filters')} for v in state.filter_presets.values()],
        'directories': {k: policy[k] for k in ('scan_roots', 'extra_roots', 'exclude_paths', 'path_maps')},
    }}


def digest(value):
    value = {k: v for k, v in value.items() if k != 'created_at'}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def exact(value, allowed):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError('配置包含不支持的字段，请使用本工具导出的配置。')


def validate_bundle(bundle):
    exact(bundle, ('format', 'version', 'created_at', 'sections'))
    if bundle.get('format') != 'seedharbor-settings' or bundle.get('version') != 1:
        raise ValueError('不支持这个配置文件版本。')
    sections = bundle.get('sections', {})
    exact(sections, SECTIONS)
    clean = {}
    try:
        if 'stations' in sections:
            value = sections['stations']
            fields = ('resource_keep_sites', 'sites', 'aliases', 'defaults', 'include_cross_seed')
            exact(value, fields)
            policy = Policy(**value).model_dump()
            if max(len(policy[k]) for k in ('resource_keep_sites', 'sites', 'aliases')) > 3000:
                raise ValueError('站点设置数量过多。')
            for host, target in policy['aliases'].items():
                if not re.fullmatch(r'[a-zA-Z0-9._-]{1,253}', host) or len(target) > 250:
                    raise ValueError('Tracker 映射必须使用域名，不能携带完整 URL 或密钥。')
            clean['stations'] = {k: policy[k] for k in value}
        if 'directories' in sections:
            value = sections['directories']
            exact(value, ('scan_roots', 'extra_roots', 'exclude_paths', 'path_maps'))
            policy = Policy(**value)
            for key in ('scan_roots', 'extra_roots', 'exclude_paths'):
                paths = getattr(policy, key)
                if paths is not None:
                    if len(paths) > 1000:
                        raise ValueError('目录数量过多。')
                    setattr(policy, key, sorted({normalize(p) for p in paths}))
            for mapping in policy.path_maps:
                exact(mapping, ('from', 'to'))
                mapping['from'], mapping['to'] = normalize(mapping['from']), normalize(mapping['to'])
            clean['directories'] = {k: policy.model_dump()[k] for k in value}
        if 'profiles' in sections:
            value = sections['profiles']
            exact(value, ('sites', 'groups', 'release_groups'))
            groups = value.get('groups', {})
            exact(groups, ('custom', 'order'))
            definitions = {**GROUPS}
            for group in groups.get('custom', []):
                if not group.get('id', '').startswith('custom:') or group['id'] in definitions:
                    raise ValueError('自定义分级 ID 不正确或重复。')
                definitions[group['id']] = group
            order = list(dict.fromkeys(groups.get('order', []) + list(definitions)))
            if set(order) != set(definitions):
                raise ValueError('分级排序包含未知项目。')
            validated = ProfileGroupsUpdate(groups=[definitions[k] for k in order])
            if len({g.label.casefold() for g in validated.groups}) != len(validated.groups):
                raise ValueError('分级名称重复。')
            sites = {}
            if len(value.get('sites', {})) > 6000 or len(value.get('release_groups', {})) > 3000:
                raise ValueError('分级或官种映射数量过多。')
            for ident, setting in value.get('sites', {}).items():
                exact(setting, ('group', 'note', 'updated_at'))
                item = SiteProfileUpdate(site_id=ident, **{k:v for k,v in setting.items() if k != 'updated_at'})
                if item.group not in definitions:
                    raise ValueError('站点引用了不存在的分级。')
                sites[ident] = {'group': item.group, 'note': item.note}
            releases = {}
            for group, site in value.get('release_groups', {}).items():
                item = ReleaseGroupMapping(group=group, site_id=site)
                releases[group.casefold()] = item.site_id
            clean['profiles'] = {'sites': sites, 'groups': {'custom': [g.model_dump() for g in validated.groups if g.id not in GROUPS], 'order': order}, 'release_groups': releases}
        if 'presets' in sections:
            values = sections['presets']
            if not isinstance(values, list) or len(values) > 100:
                raise ValueError('最多导入 100 个筛选方案。')
            clean['presets'] = []
            ids = set()
            for value in values:
                exact(value, ('id', 'name', 'filters', 'updated_at'))
                item = FilterPreset(**value)
                if not item.id:
                    raise ValueError('方案缺少标识。')
                if item.id in ids:
                    raise ValueError('方案标识重复。')
                ids.add(item.id)
                clean['presets'].append(item.model_dump())
    except (ValidationError, TypeError, KeyError, AttributeError):
        raise ValueError('配置格式不正确，请检查站点、分级、目录或筛选方案。') from None
    return clean


def prepare(state, bundle, selected):
    incoming = validate_bundle(bundle)
    if (not isinstance(selected, list) or not selected or
            any(not isinstance(item, str) for item in selected) or
            len(set(selected)) != len(selected) or set(selected) - SECTIONS or set(selected) - incoming.keys()):
        raise ValueError('请选择文件中存在的配置部分。')
    current = export_settings(state)['sections']
    merged = copy.deepcopy(current)
    changes = []
    for section in selected:
        source = incoming[section]
        if section == 'presets':
            old = {p['id']: p for p in merged[section]}
            for preset in source:
                old[preset['id']] = preset
            if len(old) > 100:
                raise ValueError('合并后超过 100 个方案，请先删除不再使用的方案。')
            merged[section] = list(old.values())
        elif section == 'profiles':
            for key in ('sites', 'release_groups'):
                merged[section][key].update(source[key])
            groups = merged[section]['groups']
            custom = {g['id']: g for g in groups.get('custom', [])}
            custom.update({g['id']: g for g in source['groups']['custom']})
            merged[section]['groups'] = {'custom': list(custom.values()),
                'order': list(dict.fromkeys(source['groups']['order'] + groups.get('order', []) + list(custom)))}
        else:
            for key, value in source.items():
                if key in ('sites', 'aliases'):
                    merged[section][key].update(value)
                else:
                    merged[section][key] = value
        if current[section] != merged[section]:
            changes.append({'section': section, 'before': current[section], 'after': merged[section]})
    validate_bundle({'format': 'seedharbor-settings', 'version': 1, 'sections': merged})
    policy = Policy(**{**state.policy.model_dump(), **merged['stations'], **merged['directories']})
    return {'policy.json': policy.model_dump(), 'site-profiles.json': merged['profiles']['sites'],
            'profile-groups.json': merged['profiles']['groups'], 'release-groups.json': merged['profiles']['release_groups'],
            'filter-presets.json': {p['id']: {**p, 'updated_at': state.filter_presets.get(p['id'], {}).get('updated_at', time.time())} for p in merged['presets']}}, changes
