"""Trekker gameplay sound effects from Wwise Character banks.

Event names are not in the data tables. The game ships them in
AssetBundles/audio.unity3d: the SoundBankManager MonoBehaviour
carries mEventNameLs, a list of "<event>/<bank>" strings covering
every Wwise event. Trekker gameplay sounds live in the
Character_<default skin id> bank, one copy under SoundBanks/Japanese
and one under SoundBanks/Chinese; the copies differ where an event
layers a language voice take (hurt grunts, death), so both are
rendered, matching the jp/cn split of the voice-line pages.

Rendering reuses the story sound-effect route: wwiser --txtp on
the bank, look the event up by its Wwise FNV-1 hash, then
vgmstream-cli txtp -> wav. Stop and loop events are skipped: a stop
event renders silence and a loop event has no natural end.
Random-container events (hurt takes) publish every take: the
wwiser txtp is split into one txtp per random choice, rendered as
<event>_<n>_<lang>.wav with a numbered title. Single-take events
keep the plain <event>_<lang>.wav name.
"""
import re
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path

# Titles for the events every Trekker shares. Anything else falls
# back to its event suffix so new events show up without a code
# change, ready for a human title pass.
EVENT_TITLES = {
    "hurt_light": "Taking light damage",
    "hurt_heavy": "Taking heavy damage",
    "hurtA": "Taking damage A",
    "hurtB": "Taking damage B",
    "death": "Death",
    "die": "Death",
    "daze": "Dazed",
    "dodge": "Dodge",
}

_LOOP_RE = re.compile(r"(_lp|loop)(_|$)", re.IGNORECASE)


def is_publishable_event(event: str) -> bool:
    if event.endswith("_stop") or "_all_stop" in event:
        return False
    if _LOOP_RE.search(event):
        return False
    return True


def event_title(event: str, skin_id: int) -> str:
    suffix = event.removeprefix(f"char_{skin_id}_")
    if suffix in EVENT_TITLES:
        return EVENT_TITLES[suffix]
    return suffix.replace("_", " ")


def parse_event_bank_map(entries: list[str]) -> dict[str, list[str]]:
    """Group "<event>/<bank>" strings by bank, sorted, de-duplicated."""
    result: dict[str, list[str]] = {}
    for entry in entries:
        event, sep, bank = entry.rpartition("/")
        if not sep or not event or not bank:
            continue
        result.setdefault(bank, [])
        if event not in result[bank]:
            result[bank].append(event)
    for bank in result:
        result[bank].sort()
    return result


@cache
def load_event_bank_map() -> dict[str, list[str]]:
    import UnityPy

    from unpack.unpack_paths import unity_asset_dir_2

    bundle = unity_asset_dir_2 / "audio.unity3d"
    env = UnityPy.load(str(bundle))
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        tree = obj.read_typetree()
        if "mEventNameLs" in tree:
            return parse_event_bank_map(tree["mEventNameLs"])
    raise RuntimeError(f"No SoundBankManager mEventNameLs in {bundle}")


def character_sound_events(skin_id: int) -> list[str]:
    bank = f"Character_{skin_id}"
    events = load_event_bank_map().get(bank, [])
    return [e for e in events if is_publishable_event(e)]


def bank_path(skin_id: int, lang: str) -> Path:
    from unpack.unpack_paths import sound_dir

    folder = {"jp": "Japanese", "cn": "Chinese"}[lang]
    path = sound_dir / folder / f"Character_{skin_id}.bnk"
    if path.exists():
        return path
    # A few Trekkers also ship a language-neutral bank at the top
    # level; it is an older subset, so it is only a fallback.
    return sound_dir / f"Character_{skin_id}.bnk"


@cache
def _hash_to_txtp(bank: Path) -> dict[str, Path]:
    from utils.audio_utils import get_wwiser_executable_path

    txtp_dir = bank.parent / f"{bank.stem}_txtp"
    subprocess.run(
        [sys.executable, get_wwiser_executable_path().absolute(),
         "--txtp", bank.absolute()],
        check=True, cwd=bank.parent)
    shutil.rmtree(txtp_dir, ignore_errors=True)
    (bank.parent / "txtp").rename(txtp_dir)
    result: dict[str, Path] = {}
    for file in txtp_dir.glob("*.txtp"):
        m = re.search(r"CAkEvent\[\d+] (\d+)", file.read_text())
        if m:
            result[m.group(1)] = file
    return result


def split_txtp_takes(txtp_text: str) -> list[str]:
    """Split a wwiser txtp into one txtp per random-container take.

    Character banks produce fixed layer lines plus one or more
    "group = -R<n>>1" random segments, closed by "group = -L<k>".
    Layered random segments choose by the same index, so take i
    picks line i from every random segment. No random segment, or
    a shape this does not recognise, returns the original text as
    a single take.
    """
    body = []
    for line in txtp_text.splitlines():
        if line.startswith("#"):
            break
        if line.strip():
            body.append(line)
    segments = []  # (units, is_random); a unit is a list of lines
    pending = []
    for line in body:
        m = re.search(r"group\s*=\s*-[RS](\d+)>1", line)
        seq = re.search(r"group\s*=\s*-S(\d+)", line)
        if m:
            takes = int(m.group(1))
            if takes > len(pending):
                return [txtp_text]
            fixed, choices = pending[:-takes], pending[-takes:]
            segments.extend(([unit], False) for unit in fixed)
            segments.append((choices, True))
            pending = []
        elif seq:
            # Sequence group: the last n units play as one take.
            count = int(seq.group(1))
            if count > len(pending):
                return [txtp_text]
            unit = [l for u in pending[-count:] for l in u]
            unit.append(line)
            pending = pending[:-count] + [unit]
        elif re.search(r"group\s*=\s*-L\d+", line):
            segments.extend(([unit], False) for unit in pending)
            pending = []
        elif line.strip().startswith("group"):
            return [txtp_text]
        else:
            pending.append([line])
    segments.extend(([unit], False) for unit in pending)
    random_segments = [lines for lines, is_random in segments if is_random]
    if not random_segments:
        return [txtp_text]
    take_count = max(len(lines) for lines in random_segments)
    out = []
    for i in range(take_count):
        lines = []
        for segment, is_random in segments:
            if is_random:
                lines.extend(segment[i % len(segment)])
            else:
                for unit in segment:
                    lines.extend(unit)
        if len(segments) > 1:
            lines.append(f"group = -L{len(segments)} #@layer-v")
        out.append("\n".join(lines) + "\n")
    return out


def render_sound_effect(event: str, skin_id: int, lang: str) -> list[Path]:
    """Render every take of one event to assets/audio wavs.

    Multi-take events render <event>_<n>_<lang>.wav, single-take
    events <event>_<lang>.wav, matching upload_audio_files.
    """
    from page_generators.discs import txtp_to_wav
    from utils.audio_utils import wwise_fnv_hash
    from utils.data_utils import audio_wav_root

    audio_wav_root.mkdir(parents=True, exist_ok=True)
    bank = bank_path(skin_id, lang)
    if not bank.exists():
        print(f"Sound effects: missing bank {bank}")
        return []
    txtp = _hash_to_txtp(bank).get(str(wwise_fnv_hash(event)))
    if txtp is None:
        print(f"Sound effects: {event} not in {bank.name}")
        return []
    takes = split_txtp_takes(txtp.read_text())
    rendered = []
    for i, take_text in enumerate(takes, start=1):
        stem = f"{event}_{i}" if len(takes) > 1 else event
        wav_path = audio_wav_root / f"{stem}_{lang}.wav"
        if not wav_path.exists():
            take_txtp = txtp.with_name(f"{txtp.stem}-take{i}.txtp")
            take_txtp.write_text(take_text)
            txtp_to_wav(take_txtp, wav_path)
        rendered.append(wav_path)
    return rendered


def get_sound_effect_lines(char_id: int):
    """AudioLine rows for one Trekker's gameplay sound effects."""
    from character_info.audio import AudioLine
    from utils.audio_utils import wwise_fnv_hash
    from utils.data_utils import autoload

    skin_id = autoload("Character")[str(char_id)]["DefaultSkinId"]
    lines = []
    for event in character_sound_events(skin_id):
        rendered = {lang: render_sound_effect(event, skin_id, lang)
                    for lang in ("jp", "cn")}
        take_count = max((len(v) for v in rendered.values()), default=0)
        for i in range(1, take_count + 1):
            numbered = take_count > 1
            lines.append(AudioLine(
                id=wwise_fnv_hash(event) + i,
                title=event_title(event, skin_id)
                + (f" {i}" if numbered else ""),
                source=f"{event}_{i}" if numbered else event,
                transcription_jp="",
                transcription_cn="",
                translation="",
                voice_type=4,
            ))
    return lines
