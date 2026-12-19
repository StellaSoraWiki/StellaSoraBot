import json
import re
import time

import requests
from pywikibot import Page
from pywikibot.pagegenerators import PreloadingGenerator

from page_generators.discs import Disc, get_discs
from utils.data_utils import assets_dir, cn_root, load_json_from_path
from utils.wiki_utils import s, save_page

BILIBILI_MID = 3546645778139206
BILIBILI_SEASON_IDS = (6663671, 6792200)
descriptions_dir = assets_dir / "bilibili_descriptions"
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0"


def _bilibili_get(url: str, params: dict) -> dict | list | str:
    response = session.get(url, params=params, timeout=30)
    response.raise_for_status()
    data = response.json()
    if data["code"] != 0:
        raise RuntimeError(f"{url} failed: {data['code']} {data['message']}")
    return data["data"]


def _list_season_videos(season_id: int) -> list[dict]:
    videos = []
    page_num = 1
    while True:
        data = _bilibili_get(
            "https://api.bilibili.com/x/polymer/web-space/seasons_archives_list",
            {"mid": BILIBILI_MID, "season_id": season_id, "page_num": page_num, "page_size": 100},
        )
        videos.extend(data["archives"])
        if len(videos) >= data["page"]["total"] or not data["archives"]:
            return videos
        page_num += 1


def download_descriptions(refresh: bool = False) -> None:
    descriptions_dir.mkdir(parents=True, exist_ok=True)
    videos = [video for season_id in BILIBILI_SEASON_IDS for video in _list_season_videos(season_id)]
    for video in videos:
        path = descriptions_dir / f"{video['bvid']}.json"
        if path.exists() and not refresh:
            continue
        desc = _bilibili_get("https://api.bilibili.com/x/web-interface/archive/desc", {"bvid": video["bvid"]})
        record = {"bvid": video["bvid"], "title": video["title"], "pubdate": video["pubdate"], "desc": desc}
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Saved {video['bvid']} {video['title']}")
        time.sleep(1)


def load_descriptions() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(descriptions_dir.glob("*.json"))]


CREDIT_ROLES = {
    "音乐制作": "Music",
    "母带制作": "Mastering",
    "管弦乐录音": "Orchestral recording",
    "吉他/贝司/混音": "Guitar/Bass/Mixing",
    "作曲": "Composition",
    "作词": "Lyrics",
    "编曲": "Arrangement",
    "人声制作": "Vocal production",
    "混音": "Mixing",
    "吉他": "Guitar",
    "贝斯": "Bass",
    "吉他录音": "Guitar recording",
    "音乐监制": "Music supervision",
    "制作人/编曲/混音师": "Producer/Arrangement/Mixing",
}


def _parse_credits(desc: str) -> list[tuple[str, str]]:
    credits = []
    for line in desc.splitlines():
        match = re.fullmatch(r"\s*([^：:]+)[：:]\s*(.+?)\s*", line)
        if match is None or match.group(1) not in CREDIT_ROLES:
            continue
        role = match.group(1)
        artist = re.sub(rf"^(?:{'|'.join(map(re.escape, CREDIT_ROLES))})[：:]", "", match.group(2)).strip()
        artist = artist.replace("（", " (").replace("）", ")")
        artist = re.sub(r"\s+", " ", artist).replace(" )", ")")
        artist = re.sub(r"\)(?=[^\s)/])", ") ", artist)
        credits.append((CREDIT_ROLES[role], artist))
    return credits


def _match_discs() -> list[tuple[Disc, dict]]:
    discs = get_discs()
    cn_items = load_json_from_path(cn_root / "language" / "zh_CN" / "Item.json")
    cn_title_to_disc = {cn_items[f"Item.{disc_id}.1"].strip(): disc for disc_id, disc in discs.items()}
    result = []
    for record in load_descriptions():
        title_match = re.search(r"「(.+?)」", record["title"])
        disc = cn_title_to_disc.get(title_match.group(1).strip()) if title_match else None
        if disc is None:
            print(f"No disc matches {record['bvid']} {record['title']}")
            continue
        result.append((disc, record))
    return result


def _credits_text(record: dict, credits: list[tuple[str, str]]) -> str:
    lines = [f"Credits ([https://www.bilibili.com/video/{record['bvid']} source]):"]
    for role, artist in credits:
        if role in ("Music", "Composition", "Lyrics"):
            artist = f"{{{{MusicArtist|{artist}}}}}"
        lines.append(f"* {role}: {artist}")
    return "\n".join(lines)


def save_disc_bgm_artists() -> None:
    matched = []
    for disc, record in _match_discs():
        credits = _parse_credits(record["desc"])
        if not credits:
            print(f"No credits found for {disc.name} ({record['bvid']})")
            continue
        matched.append((disc, record, credits))
    name_to_entry = {disc.name: (record, credits) for disc, record, credits in matched}
    for page in PreloadingGenerator([Page(s, disc.name) for disc, _, _ in matched]):
        if not page.exists():
            print(f"Page {page.title()} does not exist")
            continue
        record, credits = name_to_entry[page.title()]
        text = re.sub(r"(\{\{DiscBGM}})\n?Credits \(\[https://www\.bilibili\.com/video/[^\n]*\n(\* [^\n]*(\n|$))*", r"\1", page.text)
        if "{{DiscBGM}}" not in text:
            print(f"Page {page.title()} has no DiscBGM template")
            continue
        text = text.replace("{{DiscBGM}}", "{{DiscBGM}}\n" + _credits_text(record, credits) + "\n", 1)
        save_page(page, text, "add BGM credits")


def main():
    download_descriptions()
    save_disc_bgm_artists()


if __name__ == '__main__':
    main()
