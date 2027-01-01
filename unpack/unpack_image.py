from contextlib import contextmanager
import json
from io import BytesIO
from multiprocessing import Lock
from pathlib import Path
from typing import Iterator

from UnityPy import Environment
from UnityPy.enums import ClassIDType
from UnityPy.files import ObjectReader

from unpack.unpack_utils import UnityJsonEncoder, asset_map, get_unity3d_files

_image_output_lock = None


def _set_image_output_lock(lock) -> None:
    global _image_output_lock
    _image_output_lock = lock


@contextmanager
def _locked_image_output() -> Iterator[None]:
    if _image_output_lock is None:
        yield
        return
    with _image_output_lock:
        yield


def image_export(obj: ObjectReader, _: Environment, type_filter: ClassIDType | None) -> None:
    if not obj.container:
        return
    if type_filter and obj.type != type_filter:
        return
    if not obj.container.endswith("png"):
        return
    exclude_patterns = ['/ui/', '/fonts/', 'lightmap', '/ui_gachacover/commonfx/']
    if any(pat in obj.container for pat in exclude_patterns):
        return
    path = Path(obj.container)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Prefer sprites over tex2d
    new_image_bytes = _image_bytes(obj, path)
    if new_image_bytes is None:
        return
    is_sprite = obj.type == ClassIDType.Sprite
    metadata_path = path.with_suffix(".json")
    with _locked_image_output():
        image_exported = _publish_image(
            path,
            new_image_bytes,
            overwrite=is_sprite,
        )
        if image_exported and is_sprite:
            metadata = _image_metadata(obj, metadata_path)
            if metadata is not None:
                _publish_metadata(metadata_path, metadata)


def texture2d_export(obj: ObjectReader, env: Environment) -> None:
    image_export(obj, env, ClassIDType.Texture2D)


def sprite_export(obj: ObjectReader, env: Environment) -> None:
    image_export(obj, env, ClassIDType.Sprite)


def export_image(obj: ObjectReader, path: Path, overwrite: bool = True) -> bool:
    new_image_bytes = _image_bytes(obj, path)
    if new_image_bytes is None:
        return False
    with _locked_image_output():
        return _publish_image(path, new_image_bytes, overwrite)


def _image_bytes(obj: ObjectReader, path: Path) -> bytes | None:
    try:
        data = obj.read()
        buffer = BytesIO()
        data.image.save(buffer, format='png')
        return buffer.getvalue()
    except Exception as e:
        print(f"Failed to save {path}: {e}")
        return None


def _publish_image(path: Path, new_image_bytes: bytes, overwrite: bool) -> bool:
    if path.exists():
        if not overwrite:
            return True
        with open(path, "rb") as f:
            existing_image_bytes = f.read()
        if existing_image_bytes == new_image_bytes:
            # They're the same. No need for updates.
            return True
        # They're different. Writing to the file.
        pass
    with open(path, "wb") as f:
        f.write(new_image_bytes)
        print(f"Successfully saved: {path}")
    return True


def export_image_metadata(obj: ObjectReader, path: Path) -> None:
    data = _image_metadata(obj, path)
    if data is None:
        return
    with _locked_image_output():
        _publish_metadata(path, data)


def _image_metadata(obj: ObjectReader, path: Path) -> str | None:
    try:
        return json.dumps(
            obj.read_typetree(),
            indent=4,
            ensure_ascii=False,
            cls=UnityJsonEncoder,
        )
    except Exception as e:
        print(f"Failed to save {path}: {e}")


def _publish_metadata(path: Path, data: str) -> None:
    def dump(d) -> str:
        return json.dumps(d, indent=4, ensure_ascii=False, cls=UnityJsonEncoder)

    if path.exists():
        try:
            with open(path, "r") as f:
                existing = dump(json.load(f))
            if existing == data:
                return
        except Exception as e:
            pass
    with open(path, "w", encoding="utf-8") as f:
        f.write(data)
        print(f"Written to {path}")



def export_images():
    files = get_unity3d_files()
    output_lock = Lock()
    asset_map(
        files,
        (texture2d_export, sprite_export),
        initializer=_set_image_output_lock,
        initargs=(output_lock,),
    )


if __name__ == "__main__":
    export_images()
