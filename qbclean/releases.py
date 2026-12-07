"""Local filename clues, deliberately separate from tracker and station certification."""
import json
import re
from functools import lru_cache
from pathlib import Path

from .sites import BY_ID

CATALOG = json.loads((Path(__file__).parent / 'data/release-groups.json').read_text(encoding='utf-8'))
GROUPS = {group.casefold(): {**site, 'group': group}
          for site in CATALOG['sites'] for group in site['groups']}


def reload_releases(data):
    CATALOG.clear()
    CATALOG.update(data)
    GROUPS.clear()
    GROUPS.update({group.casefold(): {**site, 'group': group}
                   for site in CATALOG.get('sites', []) for group in site.get('groups', [])})
    parse_name.cache_clear()
GROUP_NAME = r'[A-Za-z0-9][A-Za-z0-9-]{1,31}'
# A terminal release signature, not a tracker/site prefix such as [HDHome].
SUFFIX = re.compile(r'(?:[-@]\s*(' + GROUP_NAME + r')|\[(' + GROUP_NAME + r')\])'
                    r'(?P<tail>(?:\s*[\[【][^\]】]*[\]】])*)\s*$', re.I)
EXTENSION = re.compile(r'(?i)\.(?:mkv|mp4|avi|m2ts|ts|iso|wmv|mov|m4v|flac|ape|mp3|wav|m4a|aac|torrent|srt|ass|ssa|nfo)$')
SIDECAR = re.compile(r'(?i)\.(?:srt|ass|ssa|sub|idx|nfo|txt|jpg|png)$')
TEMP = re.compile(r'(?i)(?:\.\!qB|\.part)$')
YEAR = re.compile(r'(?<!\d)(?:19|20)\d{2}(?!\d)')
TECHNICAL = re.compile(r'(?i)(?<![a-z0-9])(?:\d{3,4}[pi]|[xh][ ._-]?26[45]|HEVC|AVC|WEB[ ._-]?(?:DL|Rip)|Blu[ ._-]?Ray|BDRip|BDMV|Remux|FLAC|APE|MP3|WAV)(?![a-z0-9])|蓝光|原盘')
RESERVED = {s.casefold() for s in ['DL','Rip','HD','MA','DTS','AAC','HEVC','AVC','HDR','HDR10','DOVI','DV','Atmos','TrueHD','DDP','CHS','CHT','ENG','CHN','UTF8','GB','WEB-DL','WEBRip','BluRay','x264','x265','H264','H265','FLAC','MP3','WAV','Sample','REPACK','PROPER','REMUX','BDMV','UHD','iNT','DIY','CHS-ENG','CHT-ENG']}
TAG_PATTERNS = [(label, re.compile(pattern, re.I)) for label, pattern in [
    ('蓝光', r'(?<![a-z0-9])(?:Blu[ ._-]?Ray|BDRip|BDMV)(?![a-z0-9])|蓝光'),
    ('Remux', r'(?<![a-z0-9])Remux(?![a-z0-9])'),
    ('WEB-DL', r'(?<![a-z0-9])WEB[ ._-]?DL(?![a-z0-9])'),
    ('WEBRip', r'(?<![a-z0-9])WEB[ ._-]?Rip(?![a-z0-9])'),
    ('原盘', r'(?<![a-z0-9])(?:BDMV|BDISO|BD25|BD50|BD66|BD100)(?![a-z0-9])|原盘'),
    ('HDTV', r'(?<![a-z0-9])HDTV(?![a-z0-9])'),
    ('DVD', r'(?<![a-z0-9])(?:DVD|DVDRip|VIDEO_TS)(?![a-z0-9])'),
    ('2160p / 4K', r'(?<![a-z0-9])(?:2160p|4K)(?![a-z0-9])'),
    ('1080p', r'(?<![a-z0-9])1080p(?![a-z0-9])'),
    ('1080i', r'(?<![a-z0-9])1080i(?![a-z0-9])'),
    ('720p', r'(?<![a-z0-9])720p(?![a-z0-9])'),
    ('HDR', r'(?<![a-z0-9])HDR(?:10\+?)?(?![a-z0-9])'),
    ('杜比视界', r'(?<![a-z0-9])(?:DV|DoVi|Dolby[ ._-]?Vision)(?![a-z0-9])|杜比视界'),
    ('H.265', r'(?<![a-z0-9])(?:[xh][ ._-]?265|HEVC)(?![a-z0-9])'),
    ('H.264', r'(?<![a-z0-9])(?:[xh][ ._-]?264|AVC)(?![a-z0-9])'),
    ('AV1', r'(?<![a-z0-9])AV1(?![a-z0-9])'),
    ('Atmos', r'(?<![a-z0-9])Atmos(?![a-z0-9])'),
    ('FLAC', r'(?<![a-z0-9])FLAC(?![a-z0-9])')
]]


@lru_cache(maxsize=65536)
def parse_name(name):
    """Return immutable clues so cached parsing can be shared across cross seeds."""
    text = TEMP.sub('', str(name).strip())
    tags = tuple(label for label, pattern in TAG_PATTERNS if pattern.search(text))
    text = EXTENSION.sub('', text)
    match = SUFFIX.search(text)
    if not match:
        return None, tags
    group = match[1] or match[2]
    prefix = text[:match.start()]
    # Hyphenated editions may precede a known group (e.g. REPACK-FRDS).
    # Prefer the full known signature, otherwise use an exact terminal group.
    if group.casefold() not in GROUPS and '-' in group:
        candidate = group.rsplit('-', 1)[-1]
        if candidate.casefold() in GROUPS:
            prefix += group[:-len(candidate)]
            group = candidate
    # Do not call a film named 'Dream' a release from the Dream team, and do not
    # infer origin from a bare site-named folder. Accept descriptive music names
    # only with a year/codec, just as for video releases.
    if not prefix.strip(' ._-') or not (YEAR.search(prefix) or TECHNICAL.search(prefix)):
        return None, tags
    if group.casefold() in RESERVED or group.isdigit():
        return None, tags
    return group, tags


@lru_cache(maxsize=32768)
def release_parts(name):
    if not name or name.startswith('/') or '\\' in name:
        return ()
    parts = tuple(p for p in name.split('/') if p and p != '.')
    return () if '..' in parts else parts


@lru_cache(maxsize=32768)
def release_file_clues(name):
    parts = release_parts(name)
    return tuple((part, 'file' if index == len(parts) - 1 else 'directory')
                 for index, part in enumerate(parts)
                 if index != len(parts) - 1 or not SIDECAR.search(TEMP.sub('', part)))


def task_clues(task, files):
    names = {str(task.get('name', '')): 'task'}
    for f in files:
        name = str(f.get('name', ''))
        # qB and TR use torrent-relative names. Ignore unexpected absolute paths:
        # NAS save directories and station folders are not publisher evidence.
        for part, source in release_file_clues(name):
            names.setdefault(part, source)
    groups, tags = {}, set()
    for name, source in names.items():
        group, found_tags = parse_name(name)
        # A generic directory called '4K' is not release metadata. A BDMV/VIDEO_TS
        # directory is structural evidence of a disc layout.
        if source != 'directory' or group or TECHNICAL.search(name) and YEAR.search(name) or name.upper() in {'BDMV', 'VIDEO_TS'}:
            tags.update(found_tags)
        if not group:
            continue
        row = groups.setdefault(group.casefold(), {'group': group, 'evidence': [], 'count': 0})
        row['count'] += 1
        if len(row['evidence']) < 2:
            row['evidence'].append({'name': name, 'source': source})
    return {'groups': list(groups.values()), 'tags': sorted(tags)}


def resolve_clues(clues, overrides=None):
    rows = []
    for clue in clues['groups']:
        key = clue['group'].casefold()
        builtin = GROUPS.get(key, {})
        manual = key in (overrides or {})
        site_id = (overrides[key] if manual else 'ptd:' + builtin['id'] if builtin else '')
        site = BY_ID.get(site_id)
        source_key = builtin.get('references', {}).get(builtin.get('group'), builtin.get('source'))
        source = CATALOG['sources'].get(source_key, {}) if not manual else {}
        rows.append({**clue, 'group': builtin.get('group', clue['group']),
                     'site_id': site_id if site else '', 'site_name': site['name'] if site else '',
                     'label': (builtin['label'] if builtin and site_id == 'ptd:' + builtin['id'] else site['name']) if site else '',
                     'source': 'manual' if manual else 'catalog' if site else 'unknown',
                     'reference': source, 'ignored': manual and not site})
    return summarize(rows, clues['tags'])


def summarize(groups, tags):
    sites = sorted({g['site_id'] for g in groups if g['site_id']})
    return {'groups': groups, 'sites': sites, 'tags': sorted(set(tags)),
            'status': 'mixed' if len(sites) > 1 else 'matched' if sites else 'unmatched'}


def combine_releases(releases):
    groups, tags = {}, set()
    for release in releases:
        tags.update(release['tags'])
        for row in release['groups']:
            key = row['group'].casefold()
            if key not in groups:
                groups[key] = {**row, 'evidence': list(row['evidence'])}
            else:
                old = groups[key]
                for item in row['evidence']:
                    if item not in old['evidence'] and len(old['evidence']) < 2:
                        old['evidence'].append(item)
    return summarize(list(groups.values()), tags)
