"""Local NexusPHP seeding bonus (魔力值) estimation and efficiency advisor.

Computes per-torrent A-value, A-per-GiB efficiency, marginal bonus loss, and
site saturation purely from local downloader metadata (size, seeder count,
age/creation time, seeding duration, and official release detection).
"""
from __future__ import annotations

import math
import time

GIB = 1024 ** 3
MIB = 1024 ** 2
TIB = 1024 ** 4
WEEK = 7 * 86400
DAY = 86400
SQRT2 = math.sqrt(2.0)

DEFAULT_RULE = {
    'preset': 'default',
    'label': 'NexusPHP 通用公式',
    't0': 4.0,
    'n0': 7.0,
    'b0': 50.0,
    'b_offset': 0.0,
    'a_shift': 0.0,
    'l': 300.0,
    'count_bonus': 0.0,
    'count_cap': 0,
    'normal_weight': 1.0,
    'official_weight': 1.0,
    'official_low_seed_bonus': 0.0,
    'official_low_seed_limit': 10,
    'official_separate_factor': 0.0,
    'continuous_per_100_pct': 0.0,
    'min_continuous_mb': 10.0,
    'over_tb_pct': 0.0,
    'over_tb_threshold': 1.0,
    'user_bonus_pct': 0.0,
    'donor': False,
    'note': '标准 NexusPHP 魔力公式，可按实际站点规则微调参数。',
}

PRESETS = {
    'ptd:mteam': {
        **DEFAULT_RULE,
        'preset': 'ptd:mteam',
        'label': 'M-Team · 馒头',
        't0': 4.0,
        'n0': 7.0,
        'b0': 50.0,
        'l': 300.0,
        'count_bonus': 0.1,
        'count_cap': 50,
        'continuous_per_100_pct': 2.0,
        'min_continuous_mb': 10.0,
        'note': '基本奖励上限 50 + 种数上限 5；单种官种额外加成不受 50 封顶；每满 100 个连续做种 >24h 且 ≥10MB 种子 +2%。',
    },
    'ptd:chdbits': {
        **DEFAULT_RULE,
        'preset': 'ptd:chdbits',
        'label': 'CHDBits · 彩虹岛',
        't0': 4.0,
        'n0': 7.0,
        'b0': 120.0,
        'l': 300.0,
        'count_bonus': 0.0,
        'count_cap': 0,
        'note': 'T0=4, N0=7, B0=120, L=300；无做种数固定加分，捐赠者 2 倍。',
    },
    'ptd:hdhome': {
        **DEFAULT_RULE,
        'preset': 'ptd:hdhome',
        'label': 'HDHome · 家园',
        't0': 5.0,
        'n0': 7.0,
        'b0': 120.0,
        'l': 800.0,
        'normal_weight': 0.5,
        'official_weight': 1.0,
        'official_low_seed_bonus': 0.2,
        'official_low_seed_limit': 10,
        'over_tb_pct': 5.0,
        'over_tb_threshold': 1.0,
        'note': '普通种权重 0.5、官种权重 1.0；做种 <10 人的官种额外 +0.2/种；连续做种 >24h 体积超 1TB 部分每 TB 额外 +5%。',
    },
    'ptd:hhanclub': {
        **DEFAULT_RULE,
        'preset': 'ptd:hhanclub',
        'label': 'HHanClub · 憨憨',
        't0': 8.0,
        'n0': 10.0,
        'b0': 20.0,
        'b_offset': 20.0,
        'a_shift': 5.0,
        'l': 300.0,
        'count_bonus': 0.02,
        'count_cap': 500,
        'official_separate_factor': 0.4,
        'note': 'T0=8, N0=10, B0=20 (+20), L=300；做种数最多计 500 个 (+0.02/种)；官种单独计算后再乘官种系数。',
    },
    'ptd:audiences': {
        **DEFAULT_RULE,
        'preset': 'ptd:audiences',
        'label': 'Audiences · 观众',
        't0': 4.0,
        'n0': 7.0,
        'b0': 60.0,
        'l': 300.0,
        'normal_weight': 0.5,
        'official_weight': 1.5,
        'note': '官组权重 1.5、普通种权重 0.5（官种 3 倍权重）；零魔种在 ≥10 人时不计入。',
    },
    'ptd:hdsky': {
        **DEFAULT_RULE,
        'preset': 'ptd:hdsky',
        'label': 'HDSky · 天空',
        'formula': 'hdsky',
        't0': 4.0,
        'n0': 7.0,
        'b0': 100.0,
        'l': 300.0,
        'normal_weight': 1.0,
        'official_weight': 3.0,
        'target_seeders': 2.0,
        'note': 'HDSky 特有公式：官种权重 K=3，并乘以 M/(Ni+1)（M=2），少人官种收益极高。',
    },
    'ptd:hdarea': {
        **DEFAULT_RULE,
        'preset': 'ptd:hdarea',
        'label': 'HDArea · 好大 v2',
        'formula': 'hdarea_v2',
        't0': 4.0,
        'n0': 7.0,
        'b0': 100.0,
        'l': 300.0,
        'note': 'HDArea v2 稀缺度算法：(S>5?1:0) + S*(1+0.02*T)*(1+1/N)*0.05。',
    },
}

EDITABLE_NUMERIC = {
    't0': (0.1, 100.0),
    'n0': (1.1, 100.0),
    'b0': (1.0, 10000.0),
    'b_offset': (0.0, 10000.0),
    'a_shift': (0.0, 1000.0),
    'l': (1.0, 100000.0),
    'count_bonus': (0.0, 100.0),
    'count_cap': (0, 100000),
    'normal_weight': (0.0, 20.0),
    'official_weight': (0.0, 20.0),
    'official_low_seed_bonus': (0.0, 100.0),
    'official_low_seed_limit': (1, 10000),
    'official_separate_factor': (0.0, 20.0),
    'continuous_per_100_pct': (0.0, 100.0),
    'min_continuous_mb': (0.0, 100000.0),
    'over_tb_pct': (0.0, 100.0),
    'over_tb_threshold': (0.0, 1000.0),
    'user_bonus_pct': (0.0, 500.0),
}


def sanitize_rule_override(raw: dict) -> dict:
    if not isinstance(raw, dict):
        return {}
    clean = {}
    for key, (lo, hi) in EDITABLE_NUMERIC.items():
        if key not in raw or raw[key] is None or raw[key] == '':
            continue
        try:
            val = int(raw[key]) if isinstance(lo, int) and isinstance(hi, int) else float(raw[key])
        except (TypeError, ValueError):
            raise ValueError(f'参数 {key} 必须是有效数字') from None
        if not math.isfinite(val) or val < lo or val > hi:
            raise ValueError(f'参数 {key} 超出允许范围（{lo} ~ {hi}）')
        clean[key] = val
    if 'donor' in raw:
        clean['donor'] = bool(raw['donor'])
    if isinstance(raw.get('note'), str):
        clean['note'] = raw['note'].strip()[:240]
    return clean


def rule_for_site(site_id: str, custom_rules: dict | None = None) -> dict:
    base = dict(PRESETS.get(site_id, DEFAULT_RULE))
    override = (custom_rules or {}).get(site_id)
    if isinstance(override, dict) and override:
        base.update(sanitize_rule_override(override))
        base['custom'] = True
    else:
        base['custom'] = False
    base['has_preset'] = site_id in PRESETS
    return base


def curve_b(a_total: float, rule: dict) -> float:
    if a_total <= 0:
        return 0.0
    b0 = float(rule.get('b0', 50.0))
    l_param = max(1.0, float(rule.get('l', 300.0)))
    a_shift = float(rule.get('a_shift', 0.0))
    b_offset = float(rule.get('b_offset', 0.0))
    val = b0 * (2.0 / math.pi) * math.atan(a_total / l_param - a_shift) + b_offset
    return max(0.0, val)


def _extract_seeders(task: dict, site_hosts: set[str], details: dict | None) -> tuple[int, bool]:
    if details:
        tracker_rows = details.get(task.get('hash')) or []
        matched = [
            int(r['seeds'])
            for r in tracker_rows
            if isinstance(r, dict) and r.get('host') in site_hosts
            and isinstance(r.get('seeds'), (int, float)) and r['seeds'] > 0
        ]
        if matched:
            return max(matched), True
    for key in ('num_complete', 'num_seeds'):
        val = task.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val), True
    return 1, False


def _is_official_for_site(task: dict, site_id: str) -> bool:
    rel = task.get('release')
    if not isinstance(rel, dict) or not rel.get('official'):
        return False
    if rel.get('site_id') == site_id:
        return True
    site_ids = rel.get('site_ids')
    if isinstance(site_ids, list) and site_id in site_ids:
        return True
    origins = rel.get('origins')
    if isinstance(origins, list):
        return any(isinstance(o, dict) and o.get('site_id') == site_id for o in origins)
    return False


def _is_seeding_active(task: dict) -> bool:
    progress = task.get('progress', 0)
    state = str(task.get('state', '')).lower()
    if progress is not None and progress < 0.999:
        return False
    return 'paused' not in state and 'stopped' not in state and 'error' not in state and 'missing' not in state


def analyze_site_bonus(
    site_id: str,
    site_hosts: list[str] | set[str],
    tasks: list[dict],
    *,
    details: dict | None = None,
    custom_rules: dict | None = None,
    now: float | None = None,
) -> tuple[dict, dict[str, dict]]:
    """Return (site_bonus_summary, {task_hash: task_bonus_metrics})."""
    now = time.time() if now is None else float(now)
    rule = rule_for_site(site_id, custom_rules)
    hosts_set = set(site_hosts or ())
    t0 = max(0.1, float(rule['t0']))
    n0 = max(1.1, float(rule['n0']))
    normal_w = float(rule['normal_weight'])
    official_w = float(rule['official_weight'])
    min_cont_bytes = float(rule['min_continuous_mb']) * MIB

    per_task = {}
    a_total = 0.0
    a_official = 0.0
    active_count = 0
    official_count = 0
    official_low_seed_count = 0
    continuous_count = 0
    continuous_bytes = 0
    seeders_known_count = 0
    age_exact_count = 0

    for t in tasks:
        h = t['hash']
        size_bytes = max(0, int(t.get('size') or t.get('total_size') or 0))
        size_gib = size_bytes / GIB
        created = t.get('creation_date') or 0
        added = t.get('added_on') or 0
        if isinstance(created, (int, float)) and created > 946684800:
            age_weeks = max(0.01, (now - created) / WEEK)
            age_exact = True
            age_exact_count += 1
        elif isinstance(added, (int, float)) and added > 946684800:
            age_weeks = max(0.01, (now - added) / WEEK)
            age_exact = False
        else:
            age_weeks = t0
            age_exact = False

        seeders, seeders_known = _extract_seeders(t, hosts_set, details)
        if seeders_known:
            seeders_known_count += 1
        is_official = _is_official_for_site(t, site_id)
        weight = official_w if is_official else normal_w
        formula = rule.get('formula', 'nexusphp')
        if formula == 'hdarea_v2':
            count_score = 1.0 if size_gib > 5.0 else 0.0
            a_val = count_score + size_gib * (1.0 + max(age_weeks, 0.0) * 0.02) * (1.0 + 1.0 / seeders) * 0.05
        else:
            time_factor = 1.0 - (10.0 ** (-age_weeks / t0))
            seed_factor = 1.0 + SQRT2 * (10.0 ** (-(seeders - 1.0) / (n0 - 1.0)))
            a_val = time_factor * size_gib * seed_factor * weight
            if formula == 'hdsky':
                a_val *= float(rule.get('target_seeders', 2.0)) / (seeders + 1.0)
        a_per_gib = (a_val / size_gib) if size_gib > 0 else 0.0
        active = _is_seeding_active(t)

        if active:
            active_count += 1
            a_total += a_val
            if is_official:
                official_count += 1
                a_official += a_val
                if seeders < int(rule['official_low_seed_limit']):
                    official_low_seed_count += 1
            seeding_sec = t.get('seeding_time') or 0
            if isinstance(seeding_sec, (int, float)) and seeding_sec >= DAY:
                continuous_bytes += size_bytes
                if size_bytes >= min_cont_bytes:
                    continuous_count += 1

        # 4-tier A/GiB grading aligned with PTMyBonusCalc (top >=2, gold >=1.5, good >=1.0, low <1.0)
        if a_per_gib >= 2.0 or (is_official and a_per_gib >= 1.5):
            tier = 'top'
        elif is_official or a_per_gib >= 1.5:
            tier = 'gold'
        elif a_per_gib >= 1.0:
            tier = 'good'
        else:
            tier = 'low'
        per_task[h] = {
            'a_value': round(a_val, 3),
            'a_per_gib': round(a_per_gib, 3),
            'seeders': seeders,
            'seeders_known': seeders_known,
            'age_weeks': round(age_weeks, 1),
            'age_exact': age_exact,
            'official': is_official,
            'weight': weight,
            'active': active,
            'tier': tier,
            'marginal_b': 0.0,
        }

    base_b = curve_b(a_total, rule)
    cap_b = float(rule['b0']) + float(rule['b_offset'])
    saturation_pct = min(100.0, (base_b / cap_b * 100.0)) if cap_b > 0 else 0.0
    count_bonus_val = float(rule['count_bonus']) * min(active_count, int(rule['count_cap']))
    official_low_val = float(rule['official_low_seed_bonus']) * official_low_seed_count
    official_sep_val = curve_b(a_official, rule) * float(rule['official_separate_factor']) if rule['official_separate_factor'] > 0 else 0.0
    cont_100_blocks = continuous_count // 100 if rule['continuous_per_100_pct'] > 0 else 0
    cont_100_val = (float(rule['continuous_per_100_pct']) / 100.0) * cont_100_blocks * (base_b + count_bonus_val)
    cont_tb = continuous_bytes / TIB
    over_tb_val = max(0.0, cont_tb - float(rule['over_tb_threshold'])) * (float(rule['over_tb_pct']) / 100.0) * base_b if rule['over_tb_pct'] > 0 else 0.0

    subtotal = base_b + count_bonus_val + official_low_val + official_sep_val + cont_100_val + over_tb_val
    user_extra = subtotal * (float(rule['user_bonus_pct']) / 100.0)
    total_b = (subtotal + user_extra) * (2.0 if rule.get('donor') else 1.0)

    # Exact single-torrent marginal bonus drop when removed.
    for h, m in per_task.items():
        if not m['active']:
            continue
        rem_base = curve_b(max(0.0, a_total - m['a_value']), rule)
        delta = max(0.0, base_b - rem_base)
        if rule['official_low_seed_bonus'] > 0 and m['official'] and m['seeders'] < int(rule['official_low_seed_limit']):
            delta += float(rule['official_low_seed_bonus'])
        if rule['official_separate_factor'] > 0 and m['official']:
            delta += max(0.0, official_sep_val - curve_b(max(0.0, a_official - m['a_value']), rule) * float(rule['official_separate_factor']))
        m['marginal_b'] = round(delta, 4)

    advice = []
    if saturation_pct >= 92:
        advice.append(f'基础魔力已 {saturation_pct:.1f}% 饱和（A={a_total:.0f}），继续增加普通大种几乎不再涨基础魔力，可放心清理低效普通大种腾盘。')
    elif saturation_pct >= 70:
        advice.append(f'基础魔力已达 {saturation_pct:.1f}%，优先保留高性价比老种、少人种与官种。')
    elif active_count > 0:
        advice.append(f'基础魔力饱和度 {saturation_pct:.1f}%，仍有较大提升空间，优先保大体积、少人做种的资源。')
    if site_id == 'ptd:mteam':
        advice.append(f'当前在保官种 {official_count} 个（官种额外加成不受 50 封顶）；连续做种满 24h 且 ≥10MB 的种子 {continuous_count} 个（每满 100 个 +2%）。')
    elif site_id == 'ptd:hdhome':
        advice.append(f'官种权重为普通种 2 倍；做种 <10 人官种 {official_low_seed_count} 个（+0.2/种）；连续做种体积 {cont_tb:.2f} TiB。')
    elif site_id == 'ptd:hhanclub':
        advice.append(f'官种单独计分叠加加成；在保 {active_count} 个（上限 500 个享数量加分）。')

    summary = {
        'rule': rule,
        'a_total': round(a_total, 2),
        'base_b': round(base_b, 3),
        'cap_b': round(cap_b, 1),
        'saturation_pct': round(saturation_pct, 1),
        'count_bonus': round(count_bonus_val, 3),
        'official_bonus': round(official_low_val + official_sep_val, 3),
        'extra_bonus': round(cont_100_val + over_tb_val + user_extra, 3),
        'total_b': round(total_b, 3),
        'active_count': active_count,
        'official_count': official_count,
        'continuous_count': continuous_count,
        'seeders_known_ratio': round(seeders_known_count / len(tasks), 2) if tasks else 0.0,
        'age_exact_ratio': round(age_exact_count / len(tasks), 2) if tasks else 0.0,
        'advice': ' '.join(advice),
    }
    return summary, per_task
