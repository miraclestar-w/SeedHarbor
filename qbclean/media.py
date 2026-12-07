"""Display-only media titles. No file renames and no complete paths sent online."""
import collections
import hashlib
import re
import time
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import PurePosixPath

import httpx

HAN = re.compile(r"[\u3400-\u9fff]")
YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
STOP = re.compile(r"(?i)(?:\b(?:S\d{1,2}(?:E\d{1,3})?|E\d{2,3}|Season|Complete|2160p|1080[pi]|720p|480p|4K|BluRay|Blu.Ray|BDRip|BDMV|REMUX|WEB[ ._-]?(?:DL|Rip)|HDTV|DVDRip|x26[45]|H[ .]?26[45]|HEVC|AVC|HDR10|UHD)\b)")
GENERIC = {"电影", "电视剧", "音乐", "下载", "中字", "字幕", "国语", "资源", "视频", "种子", "剧集", "合集", "动画", "大陆", "日本", "美国", "法国", "英国", "香港", "台湾", "韩国", "中国", "简体", "繁体", "双语", "中英", "简繁", "特效"}
GENERIC.update({"刷流", "辅种", "保种", "旧下载", "历史下载", "下载完成", "临时", "待整理", "未整理", "纪录片", "动漫", "电影合集", "电视剧合集", "经典电影", "蓝光", "原盘", "外挂字幕"})
MEDIA_EXTENSIONS = {"mkv", "mp4", "avi", "m2ts", "ts", "iso", "wmv", "mov", "torrent", "srt", "ass", "ssa", "sub", "idx", "nfo"}


def normalize_title(value):
    return re.sub(r"[^a-z0-9\u3400-\u9fff]", "", value.casefold())


@lru_cache(maxsize=65536)
def parse_title(value, path=False):
    components = list(reversed(PurePosixPath(value).parts)) if path else [value]
    chosen = None
    for component_index, raw in enumerate(components[:6]):
        if raw in ("/", ".", "BDMV", "STREAM", "VIDEO_TS", "CERTIFICATE", "Subs", "Season 1"):
            continue
        raw = re.sub(r"(?i)\.\!qB$", "", raw)
        if path and raw == components[0] and PurePosixPath(raw).suffix.lstrip('.').lower() not in MEDIA_EXTENSIONS:
            return None
        text = re.sub(r"(?i)\.(mkv|mp4|avi|m2ts|ts|iso|wmv|mov|torrent|srt|ass|ssa|sub|idx|nfo)$", "", raw)
        text = text.replace("_", " ").replace(".", " ")
        year_match = next((m for m in YEAR.finditer(text) if m.start() > 0), None)
        marker = STOP.search(text)
        end = min([m.start() for m in (year_match, marker) if m] or [len(text)])
        prefix = text[:end].strip(" []【】()-—")
        if len(prefix) < 2 or (prefix.isdigit() and not year_match) or re.fullmatch(r"(?i:ep?\d+|disc ?\d+|cd ?\d+|sample|trailer)", prefix):
            continue
        chinese = re.findall(r"[\u3400-\u9fff][\u3400-\u9fff·：:！？、\d ]{1,60}", prefix)
        chinese = [c.strip() for c in chinese if c.strip() not in GENERIC and not re.fullmatch(r"[国粤英日简繁中字双语字幕特效内封外挂无水印]+", c.strip())]
        local = chinese[0] if chinese else ""
        if path and component_index > 0 and not (year_match or marker or local):
            continue
        english = re.sub(r"[\u3400-\u9fff]+", " ", prefix)
        english = re.sub(r"[\[\]【】()]+", " ", english)
        english = re.sub(r"\s+", " ", english).strip(" -")
        # A leading [release-group] is not part of the title.
        bracket = re.match(r"^\[([^]]+)\]\s*(.+)", text[:end])
        if bracket and not HAN.search(bracket[1]) and len(bracket[2]) > 3:
            english = re.sub(r"[\u3400-\u9fff]+", " ", bracket[2]).strip()
        query = english if len(re.findall(r"[A-Za-z]", english)) >= 3 or (english.isdigit() and year_match) else local
        query = re.sub(r"[^\w\s'’&!,()\-\u3400-\u9fff]", " ", query)
        query = re.sub(r"\s+", " ", query).strip()[:120]
        if len(query) < 2 or query in GENERIC or query.casefold() in {"pt", "s", "music", "movies", "movie", "tv", "extras", "bdmv", "stream", "season", "english", "chinese", "eng", "chs", "cht", "subs", "subtitles", "data"} or re.fullmatch(r"(?i)[a-z]{2,12}-?\d{2,8}[a-z]*", query):
            continue
        year = int(year_match[1]) if year_match else None
        kind = "tv" if re.search(r"(?i)\bS\d{1,2}|\bSeason\b", text) else "unknown"
        key = hashlib.sha256((normalize_title(query) + "|" + str(year or "") + "|" + kind).encode()).hexdigest()[:24]
        chosen = chosen or {"key": key, "query": query, "year": year, "kind": kind, "local_title": local}
        # Generic episode numbers should inherit a meaningful release directory.
        if year or marker or local or not path:
            chosen = {"key": key, "query": query, "year": year, "kind": kind, "local_title": local}
            break
    return chosen


def annotate(view, cache, overrides):
    tasks = {t["hash"]: t for t in view["tasks"]}
    local = collections.defaultdict(set)
    parsed_tasks = {}
    for h, t in tasks.items():
        parsed_tasks[h] = parsed = parse_title(t["name"])
        if parsed and parsed["local_title"]:
            local[parsed["key"]].add(parsed["local_title"])
    def presentation(parsed, hints=(), tag_hints=()):
        if not parsed:
            return None
        result = {**parsed, "title": "", "source": "unmatched", "status": "unmatched"}
        if parsed["key"] in overrides:
            return {**result, **overrides[parsed["key"]], "source": "manual", "status": "confirmed"}
        names = {p["local_title"] for p in hints if p and p["local_title"]}
        names.update(local.get(parsed["key"], set()))
        names.update(tag_hints)
        if tag_hints:
            result["qb_title_candidates"] = sorted(set(tag_hints))
        if parsed["local_title"]:
            result.update(title=parsed["local_title"], source="filename", status="local")
        elif len(names) == 1:
            title = next(iter(names))
            result.update(title=title, source="qb_tag" if title in tag_hints else "related", status="local")
        elif len(names) > 1:
            result.update(status="ambiguous", local_candidates=sorted(names))
        cached = cache.get(parsed["key"], {})
        result["candidates"] = cached.get("candidates", [])
        result["looked_up"] = bool(cached)
        if not result["title"] and result["candidates"]:
            result.update(title=result["candidates"][0]["title"], source="wikidata", status="suggested")
        return result
    for h, t in tasks.items():
        tags = t.get("qb_labels", {}).get("title_hints", [])
        parsed = parsed_tasks[h] or (parse_title(tags[0]) if len(tags) == 1 else None)
        t["media"] = presentation(parsed, tag_hints=tags)
    for f in view["disk_files"]:
        parsed = parse_title(f["path"], path=True)
        hints = [parsed_tasks.get(h) for h in f["refs"]]
        if parsed:
            for parent in list(PurePosixPath(f["path"]).parents)[:3]:
                if str(parent) in view.get("roots", []):
                    break
                hint = parse_title(parent.name)
                if hint and hint["local_title"] and (not hint["year"] or not parsed["year"] or hint["year"] == parsed["year"]):
                    hints.append(hint)
                    break
        tags = {title for h in f["refs"] for title in tasks.get(h, {}).get("qb_labels", {}).get("title_hints", [])}
        f["media"] = presentation(parsed, hints, tags)
    view["media_summary"] = {"local_files": sum(bool(f.get("media", {}).get("title")) for f in view["disk_files"] if f.get("media")),
                             "cached_titles": len(cache), "confirmed_titles": len(overrides)}
    return view


def safe_query(value):
    value = value.strip()
    if not 2 <= len(value) <= 120 or any(c in value for c in "/\\:@?=<>\x00\n\r"):
        raise ValueError("请输入片名，不要输入完整路径、链接或 tracker")
    return value


class TitleLookup:
    def __init__(self):
        self.client = httpx.Client(base_url="https://www.wikidata.org/w/api.php", timeout=20,
                                   headers={"User-Agent": "BozhongLocal/0.1 (personal NAS title lookup)"})

    def close(self):
        self.client.close()

    def get(self, **params):
        r = self.client.get("https://www.wikidata.org/w/api.php", params={"format": "json", **params})
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            raise RuntimeError("影视资料源暂时繁忙，请稍后重试")
        return data

    def search(self, query, year=None):
        query = safe_query(query)
        results = self.get(action="wbsearchentities", search=query, language="zh" if HAN.search(query) else "en", uselang="zh", limit=8).get("search", [])
        ids = [r["id"] for r in results if re.fullmatch(r"Q\d+", r.get("id", ""))]
        if not ids:
            return []
        entities = self.get(action="wbgetentities", ids="|".join(ids), props="labels|aliases|descriptions|claims", languages="zh-hans|zh-cn|zh|zh-hant|en|mul").get("entities", {})
        candidates = []
        for ident in ids:
            e = entities.get(ident, {})
            labels = e.get("labels", {})
            title = next((labels[k]["value"] for k in ("zh-hans", "zh-cn", "zh", "zh-hant") if k in labels and HAN.search(labels[k]["value"])), "")
            if not title:
                continue
            claims = e.get("claims", {})
            description = " · ".join(x["value"] for x in e.get("descriptions", {}).values())[:500]
            kinds = {c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id") for c in claims.get("P31", []) if isinstance(c.get("mainsnak", {}).get("datavalue", {}).get("value"), dict)}
            if not (kinds & {"Q11424", "Q5398426", "Q15416", "Q581714", "Q202866", "Q21191270", "Q24869"} or re.search(r"(?i)\bfilm\b|\btelevision (?:series|film)\b|\bTV series\b|电影|電影|电视剧|電視劇|动画|動畫", description)):
                continue
            years = sorted({int(m[1]) for c in claims.get("P577", []) if (m := re.search(r"\+(\d{4})-", str(c.get("mainsnak", {}).get("datavalue", {}).get("value", {}))))})
            aliases = [x["value"] for x in labels.values()] + [a["value"] for arr in e.get("aliases", {}).values() for a in arr]
            aliases += [r.get("match", {}).get("text", "") for r in results if r.get("id") == ident]
            score = max((SequenceMatcher(None, normalize_title(query), normalize_title(a)).ratio() for a in aliases), default=0)
            if score < .55 or (year and years and min(abs(year-y) for y in years) > 1):
                continue
            candidates.append({"id": ident, "title": title, "original": labels.get("en", labels.get("mul", {})).get("value", ""),
                               "years": years, "description": description, "score": round(score, 3),
                               "year_match": year in years if year else None, "source": "Wikidata"})
        return sorted(candidates, key=lambda x: (x["year_match"] is True, x["score"]), reverse=True)[:5]
