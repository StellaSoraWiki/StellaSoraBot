import enum
import re
import shutil
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import groupby
from pathlib import Path
from typing import Any

from pywikibot import FilePage, Page
from pywikibot.pagegenerators import PreloadingGenerator
from wikitextparser import Template, parse

from character_info.characters import Character, get_characters, get_character_pages
from utils.audio_utils import compute_audio_distance
from utils.data_utils import autoload, load_json_from_path, en_root, jp_root, audio_wav_root, temp_dir, cn_root, \
    string_postprocessor
from utils.upload_utils import UploadRequest, process_uploads, upload_file
from utils.wiki_utils import save_page, s, find_templates_by_name
from utils.text_utils import escape_text


@dataclass
class AudioLine:
    id: int
    title: str
    source: str
    transcription_jp: str
    transcription_cn: str
    translation: str
    voice_type: int
    sort_key: int = -1

    def file_name(self, lang: str):
        return f"{self.source}_{lang}"

    def file_page(self, lang: str):
        return f"{self.file_name(lang)}.ogg"


class VoiceType(enum.Enum):
    STAR_TOWER = 10
    SUMMIT_SHOW = 11
    EVENT_CALENDAR = 12


@dataclass
class CharacterAudio:
    char: Character
    lines: AudioLine


def process_transcription(original: list[str] | str) -> str:
    if type(original) is str:
        original = [original]
    return escape_text("<br/>".join(o.replace("==RT==", "") for o in original if o.strip() != ""))


@cache
def get_transcriptions(source: str) -> tuple[str, str, str] | None:
    bubble_data_jp: dict = load_json_from_path(jp_root / "bubble/_jp/BubbleData.json")
    if source not in bubble_data_jp:
        return None
    bubble_data_cn: dict = load_json_from_path(cn_root / "bubble/_cn/BubbleData.json")
    bubble_data_en: dict = load_json_from_path(en_root / "bubble/_en/BubbleData.json")
    if source.startswith('vo_LoginNpc') and (source not in bubble_data_cn or source not in bubble_data_en):
        return None
    transcription_jp = process_transcription(bubble_data_jp[source]['text']['female_jp'])
    transcription_cn = (process_transcription(bubble_data_cn[source]['text']['female_cn'])
                        if source in bubble_data_cn else '')
    translation = process_transcription(bubble_data_en[source]['text']['female_jp'])
    return transcription_jp, transcription_cn, translation


voice_title_mapping = {
    'valentine': "Valentine's day",
    'xmas': "Christmas",
    'newyear': "New Year",
    'yostar': "Title screen",
    "yourbirth": "Player birthday",
    "birth": "Trekker birthday",
}

login_npc_event_title = {
    'Xmas25': "Christmas 2025",
    'NewYear26': "New Year 2026",
    'Valentine26': "Valentine's Day 2026",
    'ChineseNewYear26': "Chinese New Year 2026",
    'HalfAnniversary': "Half Anniversary",
    'SummerEvent26': "Summer 2026",
    'FirstAnniversary': "First Anniversary",
    'Xmas26': "Christmas 2026",
    'NewYear27': "New Year 2027",
}

npc_voice_title_mapping = {
    'greet_npc': "Greeting",
    'greetmorn_npc': "Morning",
    'greetnoon_npc': "Afternoon",
    'greetnight_npc': "Night",
    'posterchat_npc': "Conversation",
    'hfc_npc': "Favorability Cap",
    'hang_npc': "Hanging Out",
    'exhang_npc': "Farewell",
    'clear': "Area Clear",
    'twin_greet': "Twin Greeting",
    'thank_npc': "Thank You",
    'thankLvup': "Level Up",
    'thanksp': "Special Thank You",
    'limited': "Limited",
    'onsale': "On Sale",
    'Tower_typeA': "Tower_typeA",
    'Tower_typeB': "Tower_typeB",
    'Tower_typeC': "Tower_typeC",
    'final': "final",
    'leave': "leave",
    'TrekkerVersus_clear1': "TrekkerVersus_clear1",
    'TrekkerVersus_clear2': "TrekkerVersus_clear2",
    'TrekkerVersus_clear3': "TrekkerVersus_clear3",
    'TrekkerVersus_clear4': "TrekkerVersus_clear4",
    'TrekkerVersus_clear5': "TrekkerVersus_clear5",
    'TrekkerVersus_defeat': "TrekkerVersus_defeat",
    'TrekkerVersus_difficulty1': "TrekkerVersus_difficulty1",
    'TrekkerVersus_difficulty2': "TrekkerVersus_difficulty2",
    'TrekkerVersus_difficulty3': "TrekkerVersus_difficulty3",
    'TrekkerVersus_difficulty4': "TrekkerVersus_difficulty4",
    'TrekkerVersus_difficulty5': "TrekkerVersus_difficulty5",
    'TrekkerVersus_fail': "TrekkerVersus_fail",
    'TrekkerVersus_largeG': "TrekkerVersus_largeG",
    'TrekkerVersus_normalG': "TrekkerVersus_normalG",
    'TrekkerVersus_smallG': "TrekkerVersus_smallG",
    'TrekkerVersus_victory': "TrekkerVersus_victory",
    'greet_th_hunt0': "Greeting (Hunt)",
    'greet_th_trace0': "Greeting (Trace 1)",
    'greet_th_trace1': "Greeting (Trace 2)",
    'poster_th_hunt0': "Conversation (Hunt)",
    'poster_th_trace0': "Conversation (Trace 1)",
    'poster_th_trace1': "Conversation (Trace 2)",
    'heal': "Heal",
    'twin_effect': "Twin Effect",
}

star_tower_type_mapping = {
    'event_lv1': 'event_lv1',
    'event_lv2': 'event_lv2',
    'event_lv3': 'event_lv3',
    'chat_lv1': 'chat_lv1',
    'chat_lv2': 'chat_lv2',
    'chat_lv3': 'chat_lv3',
}


def parse_calendar_source(source: str) -> tuple[int, str, int] | None:
    match = re.fullmatch(r'vo_LoginNpc(\d+)_(.+)_day(\d+)', source)
    if not match:
        return None
    char_id, event, day = match.groups()
    title = login_npc_event_title.get(event, event)
    day_number = int(day)
    return int(char_id), f"{title} Day {day_number}", day_number


def append_vo_directory_data(result: dict[int, list[AudioLine]]):
    existing_sources = {line.source for lines in result.values() for line in lines}

    def append(char_id: int, voice_id: int, source: str, title: str, sort_key: int, voice_type: int = 3):
        if char_id not in result or source in existing_sources:
            return
        transcriptions = get_transcriptions(source)
        if transcriptions is None:
            return
        lines = result[char_id]
        index = len(lines)
        if voice_type == 2:
            # Pages use list order. Keep extra takes with the archive ultimates.
            index = next((i for i, line in enumerate(lines)
                          if line.voice_type == 2 and '_combat_ultskill_' not in line.source), index)
        lines.insert(index, AudioLine(
            voice_id, title, source, *transcriptions, voice_type=voice_type, sort_key=sort_key,
        ))

    calendar_ids = {}
    for k, v in autoload("VoDirectory").items():
        source = v['voResource']
        voice_type = v['votype']
        if voice_type.startswith('login_npc_day'):
            calendar_ids[source] = int(k)
        elif voice_type in voice_title_mapping:
            append(v['characterId'], int(k), source, voice_title_mapping[voice_type],
                   list(voice_title_mapping).index(voice_type))

    # Reused NPC/day slots overwrite older VoDirectory rows. BubbleData
    # still has their sources, and get_transcriptions requires a JP entry.
    bubbles = load_json_from_path(jp_root / "bubble/_jp/BubbleData.json") or {}
    for source in sorted(bubbles):
        if parsed := parse_calendar_source(source):
            char_id, title, _ = parsed
            append(char_id, calendar_ids.get(source, 0), source, title, len(voice_title_mapping))
        elif ult := re.fullmatch(r'vo_(\d+)_combat_ultskill_(\d+)', source):
            char_id, take = map(int, ult.groups())
            append(char_id, 0, source, f"Ultimate Battle Cry {take}", take, voice_type=2)


@cache
def get_audio() -> dict[int, list[AudioLine]]:
    result = get_voice_archive_data()
    append_vo_directory_data(result)
    return result


def get_voice_archive_data() -> dict[int, list[AudioLine]]:
    result: dict[int, list[AudioLine]] = {}
    data = autoload("CharacterArchiveVoice")
    for k, v in data.items():
        char_id = v['CharacterId']
        if char_id not in result:
            result[char_id] = []
        voice_type = v['ArchVoiceType']
        source = determine_audio_source(v, char_id, voice_type)
        if source is None:
            continue
        tr_jp, tr_cn, translation = get_transcriptions(source)
        result[char_id].append(AudioLine(
            id=int(k),
            title=v['Title'],
            source=source,
            transcription_jp=tr_jp,
            transcription_cn=tr_cn,
            translation=translation,
            sort_key=v['Sort'],
            voice_type=voice_type,
        ))
    return result


def determine_audio_source(v: dict, char_id: int, voice_type: int) -> str | None:
    source = v['Source']
    sort_key = v['Sort']
    s1, s2 = source.split("_")
    s2 = int(s2)
    type_strings = ['combat', 'ui']
    if voice_type == 1:
        type_strings.reverse()
    type_strings.append('')
    # posterchat 7 corresponds to discuss 1, and so on
    if s1 == "posterchat" and s2 >= 7:
        s1 = "discuss"
        s2 = s2 - 6
    sources = [
        f"vo_{char_id}_{type_string}_{s1}_{s2:03d}"
        for type_string in type_strings
    ]
    if sort_key >= 76:
        s2 = sort_key - 75
        sources.append(
            f"vo_story_{char_id}_{s2:03d}_{s1}"
        )
    sources.extend([source.lower()
                    for source in sources
                    if source.lower() != source])
    for source in sources:
        if get_transcriptions(source) is not None:
            break
    else:
        print(f"Audio: {source} not found")
        return None
    return source


def wav_to_ogg(wav_path: Path, ogg_path: Path) -> Path:
    subprocess.run(["ffmpeg", "-i", wav_path, "-c:a", "libopus", "-b:a", "128k", "-y", ogg_path],
                   check=True,
                   stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL
                   )
    return ogg_path


def upload_audio_files(char_name: str, audio_lines: list[AudioLine]) -> None:
    upload_requests = []
    ogg_dir = audio_wav_root / 'ogg'
    ogg_dir.mkdir(parents=True, exist_ok=True)
    for audio_line in audio_lines:
        for lang in ["jp", "cn"]:
            filename = f"{audio_line.source}_{lang}"
            source = audio_wav_root / f"{filename}.wav"
            if not source.exists():
                continue
            ogg_file = ogg_dir / f"{filename}.ogg"
            if not ogg_file.exists():
                wav_to_ogg(source, ogg_file)
            target_page = audio_line.file_page(lang)
            upload_requests.append(UploadRequest(
                source=ogg_file,
                target=FilePage(s, target_page),
                text=f"[[Category:{char_name} voice lines]]",
                summary="upload voice lines"
            ))
    process_uploads(upload_requests, force=True)
    # Note: extremely expensive operation; uncomment only when needed.
    # check_file_diff(upload_requests)


def check_file_diff(upload_requests: list[UploadRequest]):
    wiki_cache_dir = audio_wav_root / 'wiki_cache'
    wiki_cache_dir.mkdir(parents=True, exist_ok=True)
    for r in upload_requests:
        file_page: FilePage
        ogg_file, file_page = r.source, r.target
        wiki_cache_file = wiki_cache_dir / ogg_file.name
        if not wiki_cache_file.exists():
            file_page.download(filename=wiki_cache_file)
        try:
            distance = compute_audio_distance(wiki_cache_file, ogg_file)
            if distance > 1:
                print(f"For file {ogg_file.name}: {distance}")
                upload_file(file_page.text, file_page, "upload voice lines", file=ogg_file, force=True)
                wiki_cache_file.unlink()
                shutil.copy2(ogg_file, wiki_cache_file)
        except Exception:
            pass


def get_character_audio_pages() -> dict[Character, Page]:
    return get_character_pages(suffix="/audio", must_exist=False)


@cache
def get_npc_id_to_name() -> dict[int, str]:
    data = autoload("NPCConfig")
    result = {}
    for v in data.values():
        npc_id = v['Id']
        if npc_id >= 9000:
            result[npc_id] = v['Name']
    board_data = autoload("BoardNPC")
    for v in board_data.values():
        npc_id = v['Id']
        if npc_id >= 9000 and npc_id not in result:
            result[npc_id] = v['Name']
    return result


@cache
def get_star_tower_transcriptions() -> dict[str, tuple[str, str, str]]:
    jp_bin = load_json_from_path(jp_root / "bin/StarTowerTalk.json")
    jp_lang = load_json_from_path(jp_root / "language/ja_JP/StarTowerTalk.json")
    cn_bin = load_json_from_path(cn_root / "bin/StarTowerTalk.json")
    cn_lang = load_json_from_path(cn_root / "language/zh_CN/StarTowerTalk.json")
    en_data = autoload("StarTowerTalk")
    result = {}
    for k, v in en_data.items():
        source = v['Voice']
        jp_text = string_postprocessor(jp_lang.get(jp_bin[k]['Content'], jp_bin[k]['Content']).replace('\r', ''))
        cn_text = string_postprocessor(cn_lang.get(cn_bin[k]['Content'], cn_bin[k]['Content']).replace('\r', ''))
        result[source] = (jp_text, cn_text, v['Content'])
    return result


def append_star_tower_data(result: dict[str, list[AudioLine]]):
    npc_id_to_name = get_npc_id_to_name()
    transcriptions = get_star_tower_transcriptions()
    en_data = autoload("StarTowerTalk")
    for k, v in en_data.items():
        source = v['Voice']
        npc_id = v['NPCId']
        if npc_id not in npc_id_to_name:
            continue
        npc_name = npc_id_to_name[npc_id]
        if npc_name not in result:
            continue
        parts = source.split('_')
        type_key = f"{parts[2]}_{parts[3]}"
        if type_key not in star_tower_type_mapping:
            print(f"Audio: unknown StarTowerTalk type {type_key!r} in {source}")
            continue
        jp_text, cn_text, en_text = transcriptions[source]
        result[npc_name].append(AudioLine(
            id=v['Id'],
            title=star_tower_type_mapping[type_key],
            source=source,
            transcription_jp=jp_text,
            transcription_cn=cn_text,
            translation=en_text,
            voice_type=VoiceType.STAR_TOWER.value,
            sort_key=v['Id'],
        ))


def get_voice_type(title: str) -> int:
    if title.startswith('TrekkerVersus'):
        return VoiceType.SUMMIT_SHOW.value
    return 1


@cache
def get_npc_audio() -> dict[str, list[AudioLine]]:
    npc_id_to_name = get_npc_id_to_name()
    result: dict[str, list[AudioLine]] = {name: [] for name in npc_id_to_name.values()}
    board_npcs = autoload("BoardNPC")
    seen_board_lines: set[tuple[str, str]] = set()
    for k, v in autoload("VoDirectory").items():
        char_id = v['characterId']
        votype = v['votype']
        source = v['voResource']
        calendar = votype.startswith('login_npc')
        if calendar or 8000 <= char_id < 9000:
            npc = board_npcs.get(str(char_id))
            if not npc:
                continue
            npc_name = npc['Name']
            if calendar:
                parsed = parse_calendar_source(source)
                if not parsed:
                    continue
                _, title, sort_key = parsed
            elif '_eventshop_' in source:
                title = "Event Shop"
                sort_key = len(npc_voice_title_mapping)
            else:
                continue
            if (npc_name, source) in seen_board_lines:
                continue
            seen_board_lines.add((npc_name, source))
        else:
            npc_name = npc_id_to_name.get(char_id)
            if npc_name is None and char_id >= 100000:
                npc_name = npc_id_to_name.get(char_id // 100)
            if npc_name is None or votype not in npc_voice_title_mapping:
                continue
            title = npc_voice_title_mapping[votype]
            sort_key = list(npc_voice_title_mapping).index(votype)
        transcriptions = get_transcriptions(source)
        if transcriptions is None:
            if votype != 'heal' or char_id != 9172:
                continue
            transcriptions = ("", "", "")
        tr_jp, tr_cn, translation = transcriptions
        result.setdefault(npc_name, []).append(AudioLine(
            id=int(k),
            title=title,
            # Fix missing vo_npc173_twin_greet_002_EX
            source=source if calendar else source.replace("_EX", ""),
            transcription_jp=tr_jp,
            transcription_cn=tr_cn,
            translation=translation,
            voice_type=VoiceType.EVENT_CALENDAR.value if calendar else get_voice_type(votype),
            sort_key=sort_key,
        ))
    append_star_tower_data(result)
    return {name: sorted(lines, key=lambda l: l.sort_key)
            for name, lines in result.items() if lines}


def get_npc_audio_pages() -> dict[str, Page]:
    npc_names = sorted(get_npc_audio())
    gen = PreloadingGenerator(Page(s, name + "/audio") for name in npc_names)
    return {page.title().split("/")[0]: page for page in gen}


def lines_to_template(lines: list[AudioLine]) -> str:
    result = []
    for line in lines:
        t = Template("{{AudioRow}}")
        t.set_arg("title", line.title)
        t.set_arg("file_jp", line.file_page("jp"))
        t.set_arg("file_cn", line.file_page("cn"))
        t.set_arg("text_jp", line.transcription_jp)
        t.set_arg("text_cn", line.transcription_cn)
        t.set_arg("trans_en", line.translation)
        result.append(str(t))
    return "\n".join(result)


def sections_to_templates(page: Page, sections: dict[str, list[AudioLine]]) -> dict[str, str]:
    result = {heading: lines_to_template(lines) for heading, lines in sections.items()}
    if not page.exists():
        return result
    new_titles = {line.title for lines in sections.values() for line in lines}
    calendar_files = {line.file_page("jp") for lines in sections.values() for line in lines
                      if line.source.startswith("vo_LoginNpc")}
    for section in parse(page.text).sections:
        if not section.title:
            continue
        heading = section.title.strip()
        deleted_rows = [str(t) for t in find_templates_by_name(section, "AudioRow")
                        if (arg := t.get_arg("title")) is not None
                        and arg.value.strip() not in new_titles
                        # A retitled row is not a deleted row: do not
                        # keep the old title next to the new one.
                        and ((file_arg := t.get_arg("file_jp")) is None
                             or file_arg.value.strip() not in calendar_files)]
        if deleted_rows:
            result[heading] = "\n".join(r for r in [result.get(heading, ""), *deleted_rows] if r)
    return result


def generate_audio_page():
    audio = get_audio()
    npc_audio = get_npc_audio()
    for char, page in get_character_audio_pages().items():
        if not should_process_char_audio(char.name):
            continue
        if char.id not in audio:
            continue
        lines = audio[char.id]
        upload_audio_files(char.name, lines)
        lines_by_type = defaultdict(list)
        for line in lines:
            lines_by_type[line.voice_type].append(line)
        if char.name in npc_audio:
            existing_sources = {line.source for line in lines if line.source.startswith('vo_LoginNpc')}
            npc_lines = [line for line in npc_audio[char.name]
                         if line.source not in existing_sources]
            upload_audio_files(char.name, npc_lines)
            lines_by_type[3].extend(npc_lines)
        sections = sections_to_templates(page, {
            "Daily Voice Chat": lines_by_type[1],
            "Combat Voice Chat": lines_by_type[2],
            "Special Voice Lines": lines_by_type[3],
        })
        result = ["{{TrekkerAudioTop}}",
                  "",
                  "==Daily Voice Chat==",
                  sections["Daily Voice Chat"],
                  "",
                  "==Combat Voice Chat==",
                  sections["Combat Voice Chat"],
                  "",
                  "==Special Voice Lines==",
                  sections["Special Voice Lines"],
                  ""
                  "{{TrekkerAudioBottom}}"]
        save_page(page, "\n".join(result), summary="update voice lines page")


def generate_npc_audio_page():
    audio = get_npc_audio()
    pages = get_npc_audio_pages()
    char_names = set(get_characters().keys())
    for npc_name, page in pages.items():
        if npc_name in char_names:
            continue
        if npc_name not in audio:
            continue
        lines = audio[npc_name]
        upload_audio_files(npc_name, lines)

        type_to_title = {
            0: "Voice lines",
            VoiceType.STAR_TOWER.value: "Ascension voice lines",
            VoiceType.SUMMIT_SHOW.value: "Summit Show voice lines",
            VoiceType.EVENT_CALENDAR.value: "Event calendar voice lines",
        }

        buckets: dict[int, list[AudioLine]] = defaultdict(list)
        for line in lines:
            if line.voice_type in type_to_title:
                buckets[line.voice_type].append(line)
            else:
                buckets[0].append(line)

        sections = sections_to_templates(page, {v: buckets[k] for k, v in type_to_title.items()})
        result = ["{{TrekkerAudioTop}}",
                  ""]
        for heading, rows in sections.items():
            if rows == "":
                continue
            result.append(f"=={heading}==")
            result.append(rows)
        result.extend([
            "",
            "{{TrekkerAudioBottom}}"])
        save_page(page, "\n".join(result), summary="update NPC voice lines page")


def should_process_char_audio(char: str | int) -> bool:
    # Change the allow list to permit only a subset of character audio pages to be updated
    # allow_list = [get_characters()['Shia']]
    allow_list = list(get_characters().values())
    allowed_names = set(c.name for c in allow_list)
    allowed_ids = set(c.id for c in allow_list)
    if char in allowed_names:
        return True
    if char in allowed_ids:
        return True
    return False


def main():
    generate_audio_page()
    generate_npc_audio_page()


if __name__ == '__main__':
    main()
