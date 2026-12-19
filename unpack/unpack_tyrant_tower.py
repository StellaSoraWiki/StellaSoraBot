"""Export Tyrant's Tower super-deformed (SD) characters and animation clips to glTF.

Omits separate expression/blink/particle tracks managed by Unity.

    STELLA_SORA_DIR=/path/to/game uv run -m unpack.unpack_tyrant_tower
    STELLA_SORA_DIR=/path/to/game uv run -m unpack.unpack_tyrant_tower --char-id 13301
"""

import argparse
import json
import re
from pathlib import Path
from typing import Any

import UnityPy

from unpack.unpack_model import (
    AnimationExporter,
    CharacterExporter,
    GltfBuilder,
    TOON_TEXTURES,
    _clip_display_name,
    blend_shape_channels,
    character_display_name,
    rebuild_cab_index,
    character_is_known,
    find_prefab_root,
    get_cab_index,
    slug,
)
from unpack.unpack_utils import get_unity3d_files

DEFAULT_OUTPUT = Path("assets/TyrantTower/chara")
MODEL_BUNDLE = re.compile(r"char_sd_(\d+)_models\.unity3d\Z")


def available_bundles() -> dict[str, Path]:
    return {path.name: path for path in get_unity3d_files()}


def available_character_ids(bundles: dict[str, Path]) -> list[str]:
    return sorted(match.group(1) for name in bundles
                  if (match := MODEL_BUNDLE.fullmatch(name)))


def load_tower_env(char_id: str, bundles: dict[str, Path]) -> UnityPy.Environment:
    """Load the prefab, its assets, and the shared facial texture library."""
    names = [f"char_sd_{char_id}{part}.unity3d"
             for part in ("", "_models", "_materials", "_textures")]
    names += ["actor_sd_common.unity3d", "actor_common.unity3d"]
    missing = [name for name in names if name not in bundles]
    if missing:
        raise FileNotFoundError(f"Missing required bundles: {', '.join(missing)}")
    return UnityPy.Environment(*(str(bundles[name]) for name in names))


def unique_flat_path_aliases(paths: frozenset[str]) -> dict[str, str]:
    """Map bare GameObject names to full paths when they identify one transform."""
    aliases: dict[str, list[str]] = {}
    for path in paths:
        aliases.setdefault(path.rsplit("/", 1)[-1], []).append(path)
    return {name: matches[0] for name, matches in aliases.items() if len(matches) == 1}


class TowerCharacterExporter(CharacterExporter):
    def __init__(self, char_id: str, env: UnityPy.Environment) -> None:
        self.char_id = char_id
        self.include_lod = False
        self.gltf = GltfBuilder()
        self.node_of_transform = {}
        self.texture_cache = {}
        self.material_cache = {}
        self.env = env
        self.shown = set()

    def _resolve(self, pointer: Any) -> Any:
        """Load a referenced Unity serialized asset file when needed."""
        try:
            return pointer.read()
        except FileNotFoundError:
            assets_file = pointer.assetsfile
            if not assets_file or pointer.m_FileID <= 0:
                raise
            external = assets_file.externals[pointer.m_FileID - 1]
            cab = external.path.rsplit("/", 1)[-1].lower()
            bundle = get_cab_index().get(cab)
            if not bundle:
                bundle = rebuild_cab_index().get(cab)
            if not bundle:
                raise FileNotFoundError(f"No bundle found for referenced {cab}") from None
            self.env.load_file(bundle)
            return pointer.read()

    def _add_texture(self, pointer: Any) -> int | None:
        if pointer and pointer.m_PathID:
            self._resolve(pointer)
        result = super()._add_texture(pointer)
        if pointer and pointer.m_PathID and result is None:
            raise ValueError(f"Could not decode texture {pointer.m_PathID}")
        return result

    def _add_material(self, pointer: Any) -> int | None:
        material = self._resolve(pointer)
        for name, tex_env in material.m_SavedProperties.m_TexEnvs:
            if name in TOON_TEXTURES and tex_env.m_Texture.m_PathID:
                self._resolve(tex_env.m_Texture)
        return super()._add_material(pointer)

    def export(self, out_path: Path) -> Path:
        root = find_prefab_root(self.env, self.char_id)
        self.gltf.root["scenes"][0]["nodes"] = [self._add_node(root)]

        def collect_visible(transform: Any, active: bool = True) -> None:
            game_object = transform.m_GameObject.read()
            active = active and bool(game_object.m_IsActive)
            for component in game_object.m_Component:
                if component.component.type.name == "SkinnedMeshRenderer":
                    renderer = component.component.read()
                    if active and renderer.m_Enabled:
                        self.shown.add(renderer.object_reader.path_id)
            for child in transform.m_Children:
                collect_visible(child.read(), active)

        collect_visible(root)
        if not self.shown:
            raise ValueError(f"No initially visible renderers for {self.char_id}")
        # Keep inactive eye, blush, and alternate-face meshes: the viewer can
        # hide those tagged optional, and later expression work can reveal them.
        for renderer in self._collect_renderers(root):
            self._resolve(renderer.m_Mesh)
            self._add_renderer(renderer)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self.gltf.save(out_path)
        return out_path


class TowerAnimationExporter(AnimationExporter):
    def __init__(self, char_id: str, model_env: UnityPy.Environment,
                 bundles: dict[str, Path]) -> None:
        self.char_id = char_id
        self.id_tokens = {char_id, char_id[:-2]}
        self.rest: dict[str, dict[str, Any]] = {}
        self.shapes: dict[str, list[str]] = {}
        transforms: dict[int, str] = {}
        bone_ids: set[int] = set()

        def walk(transform: Any, prefix: str) -> None:
            game_object = transform.m_GameObject.read()
            path = f"{prefix}/{game_object.m_Name}" if prefix else game_object.m_Name
            self.rest[path] = {"name": game_object.m_Name}
            transforms[transform.object_reader.path_id] = path
            for component in game_object.m_Component:
                if component.component.type.name != "SkinnedMeshRenderer":
                    continue
                renderer = component.component.read()
                bone_ids.update(bone.m_PathID for bone in renderer.m_Bones)
                if renderer.m_Mesh and renderer.m_Mesh.m_PathID:
                    names = [channel.name for channel in
                             blend_shape_channels(renderer.m_Mesh.read())]
                    if names:
                        self.shapes[path] = names
            for child in transform.m_Children:
                walk(child.read(), path)

        root = find_prefab_root(model_env, char_id)
        for child in root.m_Children:
            walk(child.read(), "")
        self.compatible_paths = frozenset(self.rest)
        # The Avatar table of strings (m_TOS) can contain flat names instead
        # of paths; use an alias only when it identifies one transform.
        self.flat_path_aliases = unique_flat_path_aliases(self.compatible_paths)
        self.character_bones = frozenset(transforms[bone] for bone in bone_ids
                                         if bone in transforms)
        self.sources = []
        # Each animation bundle has its own Avatar table of strings.
        for part in ("animations", "timelines"):
            name = f"char_sd_{char_id}_{part}.unity3d"
            if name in bundles:
                env = UnityPy.Environment(str(bundles[name]))
                tos = self._read_tos(env)
                for path_hash, path in tuple(tos.items()):
                    if path not in self.compatible_paths and "/" not in path:
                        resolved = self.flat_path_aliases.get(path)
                        if resolved is not None:
                            tos[path_hash] = resolved
                self.sources.append((env, tos))
        if not self.sources:
            raise FileNotFoundError(f"No SD animation bundles for {char_id}")


def export_character(char_id: str, output_root: Path,
                     bundles: dict[str, Path], overwrite: bool,
                     animations_enabled: bool = True) -> dict[str, Any]:
    if not character_is_known(char_id):
        raise ValueError(f"No character data for skin {char_id}")
    name = character_display_name(char_id)
    stem = slug(name)
    directory = output_root / stem
    model_path = directory / f"{stem}.glb"
    manifest_path = directory / f"{stem}.anims.json"
    export_exists = model_path.exists() and (not animations_enabled or manifest_path.exists())
    if not overwrite and export_exists:
        manifest = {}
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return {"id": char_id, "file": f"{stem}/{model_path.name}",
                "label": name, "clips": len(manifest.get("clips", [])),
                "skipped": True}

    env = load_tower_env(char_id, bundles)
    model = TowerCharacterExporter(char_id, env)
    model.export(model_path)
    if not animations_enabled:
        return {"id": char_id, "file": f"{stem}/{model_path.name}",
                "label": name, "clips": 0}
    animations = TowerAnimationExporter(char_id, env, bundles)
    clip_dir = directory / f"{stem}_anims"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clips = []
    taken: set[str] = set()
    for clip, tos in animations.clips():
        gltf = animations.build(clip, tos)
        if gltf is None:
            print(f"  Skipping non-character clip {clip.m_Name}")
            continue
        clip_name = _clip_display_name(clip.m_Name, animations.id_tokens)
        clip_stem = slug(clip_name)
        while clip_stem in taken:
            clip_stem += "_"
        taken.add(clip_stem)
        clip_path = clip_dir / f"{clip_stem}.glb"
        gltf.save(clip_path)
        channels = gltf.root["animations"][0]["channels"]
        clips.append({
            "name": clip_name,
            "source": clip.m_Name,
            "file": f"{stem}/{clip_dir.name}/{clip_path.name}",
            "duration": round(float(clip.m_MuscleClip.m_StopTime
                                    - clip.m_MuscleClip.m_StartTime), 4),
            "loop": bool(clip.m_MuscleClip.m_LoopTime),
            "face": any(channel["target"]["path"] == "weights" for channel in channels),
            "bytes": clip_path.stat().st_size,
        })
    for stale in clip_dir.glob("*.glb"):
        if stale.stem not in taken:
            stale.unlink()
    manifest_path.write_text(json.dumps({"id": char_id, "clips": clips}, indent=2) + "\n",
                             encoding="utf-8")
    return {"id": char_id, "file": f"{stem}/{model_path.name}",
            "label": name, "clips": len(clips)}


def write_index(output_root: Path, bundles: dict[str, Path]) -> list[dict[str, Any]]:
    """Index every SD character present on disk, so partial runs keep prior entries."""
    entries = []
    for char_id in filter(character_is_known, available_character_ids(bundles)):
        name = character_display_name(char_id)
        stem = slug(name)
        model_path = output_root / stem / f"{stem}.glb"
        if not model_path.exists():
            continue
        manifest_path = output_root / stem / f"{stem}.anims.json"
        clip_count = 0
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            clip_count = len(manifest.get("clips", []))
        entries.append({"id": char_id, "file": f"{stem}/{model_path.name}",
                        "label": name, "clips": clip_count})
    (output_root / "index.json").write_text(json.dumps(entries, indent=2) + "\n",
                                            encoding="utf-8")
    return entries


def export_tyrant_tower_characters(
    char_ids: set[str] | None = None,
    output_root: Path = DEFAULT_OUTPUT,
    overwrite: bool = False,
    animations: bool = True,
) -> list[dict[str, Any]]:
    bundles = available_bundles()
    available = set(available_character_ids(bundles))
    ids = set(char_ids) if char_ids is not None else available
    missing = ids - available
    if missing:
        raise FileNotFoundError(f"No SD model bundle for: {', '.join(sorted(missing))}")
    unknown = {cid for cid in ids if not character_is_known(cid)}
    if char_ids is None:
        for cid in sorted(unknown):
            print(f"WARNING: No CharacterSkin entry for {cid}")
        ids -= unknown
    output_root.mkdir(parents=True, exist_ok=True)
    for char_id in sorted(ids):
        print(f"Exporting {char_id}...", flush=True)
        entry = export_character(char_id, output_root, bundles, overwrite, animations)
        suffix = " (existing, skipped)" if entry.get("skipped") else ""
        print(f"  {entry['file']}: {entry['clips']} clips{suffix}", flush=True)
    return write_index(output_root, bundles)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--char-id", action="append", dest="char_ids",
                        help="Skin ID to export")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    try:
        export_tyrant_tower_characters(
            char_ids=set(args.char_ids) if args.char_ids else None,
            output_root=args.out,
        )
    except FileNotFoundError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
