from concurrent.futures import ProcessPoolExecutor
from enum import Enum
from multiprocessing import get_all_start_methods, get_context
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from PIL import Image

try:
    from UnityPy.enums import ClassIDType
except ModuleNotFoundError:
    # These synthetic publication tests need the UnityPy type names, not its parser.
    class ClassIDType(Enum):
        Texture2D = "Texture2D"
        Sprite = "Sprite"

    class _Environment:
        pass

    unitypy = ModuleType("UnityPy")
    unitypy.__path__ = []
    unitypy.Environment = _Environment
    unitypy.load = lambda _: None
    enums = ModuleType("UnityPy.enums")
    enums.ClassIDType = ClassIDType
    files = ModuleType("UnityPy.files")
    files.ObjectReader = type("ObjectReader", (), {})
    sys.modules.update(
        {
            "UnityPy": unitypy,
            "UnityPy.enums": enums,
            "UnityPy.files": files,
        }
    )

from unpack.unpack_image import (
    _set_image_output_lock,
    export_images,
    image_export,
    sprite_export,
    texture2d_export,
)
from unpack.unpack_utils import asset_map


_worker_events = None


class _TrackingLock:
    """Signal when a second process reaches the protected publication step."""

    def __init__(self, context):
        self._lock = context.Lock()
        self._attempts = context.Value("i", 0)
        self.second_attempt = context.Event()

    def __enter__(self):
        with self._attempts.get_lock():
            self._attempts.value += 1
            if self._attempts.value == 2:
                self.second_attempt.set()
        self._lock.acquire()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self._lock.release()


class _SyntheticObject:
    def __init__(
        self,
        path: Path,
        object_type: ClassIDType,
        color: tuple[int, int, int, int],
        metadata: dict,
        fail_image: bool = False,
        fail_metadata: bool = False,
    ):
        self.container = str(path)
        self.type = object_type
        self._color = color
        self._metadata = metadata
        self._fail_image = fail_image
        self._fail_metadata = fail_metadata

    def read(self):
        if self._fail_image:
            raise ValueError("synthetic image read failure")
        return SimpleNamespace(image=Image.new("RGBA", (2, 2), self._color))

    def read_typetree(self):
        if self._fail_metadata:
            raise ValueError("synthetic metadata read failure")
        return self._metadata


def _initialize_image_worker(lock, texture_checked, release_texture):
    global _worker_events
    _set_image_output_lock(lock)
    _worker_events = {
        "texture_checked": texture_checked,
        "release_texture": release_texture,
    }


def _image_worker(
    role: str,
    path: Path,
    color: tuple[int, int, int, int],
    metadata: dict,
    pause_texture_after_check: bool = False,
    fail_image: bool = False,
    fail_metadata: bool = False,
):
    object_type = ClassIDType.Texture2D if role == "texture" else ClassIDType.Sprite
    if pause_texture_after_check:
        original_exists = Path.exists

        def paused_exists(candidate: Path) -> bool:
            exists = original_exists(candidate)
            if candidate == path:
                _worker_events["texture_checked"].set()
                if not _worker_events["release_texture"].wait(10):
                    raise TimeoutError("texture publication was not released")
            return exists

        Path.exists = paused_exists

    image_export(
        _SyntheticObject(
            path,
            object_type,
            color,
            metadata,
            fail_image=fail_image,
            fail_metadata=fail_metadata,
        ),
        None,
        object_type,
    )


def _same_bundle_worker(path: Path):
    _image_worker("texture", path, (200, 10, 10, 255), {"kind": "texture"})
    _image_worker("sprite", path, (10, 20, 200, 255), {"kind": "sprite"})


def _export_sequential(path: Path, role: str, color, metadata, **kwargs):
    object_type = ClassIDType.Texture2D if role == "texture" else ClassIDType.Sprite
    image_export(
        _SyntheticObject(path, object_type, color, metadata, **kwargs),
        None,
        object_type,
    )


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _seed_outputs(root: Path) -> None:
    root.mkdir(parents=True)
    (root / "preexisting.png").write_bytes(b"keep existing texture output")
    (root / "existing-sprite.png").write_bytes(b"old sprite")
    (root / "existing-sprite.json").write_text('{"old": true}', encoding="utf-8")
    (root / "failed-sprite.png").write_bytes(b"keep failed sprite output")
    (root / "failed-sprite.json").write_text('{"keep": "metadata"}', encoding="utf-8")
    (root / "metadata-failure.png").write_bytes(b"old image")
    (root / "metadata-failure.json").write_text('{"keep": "old metadata"}', encoding="utf-8")


class ImagePublicationPrecedenceTests(unittest.TestCase):
    def test_export_images_passes_a_shared_lock_to_the_pool(self) -> None:
        with (
            patch("unpack.unpack_image.get_unity3d_files", return_value=[]),
            patch("unpack.unpack_image.asset_map") as map_assets,
        ):
            export_images()

        args, kwargs = map_assets.call_args
        self.assertEqual(args[1], (texture2d_export, sprite_export))
        self.assertIs(kwargs["initializer"], _set_image_output_lock)
        self.assertEqual(len(kwargs["initargs"]), 1)
        self.assertTrue(hasattr(kwargs["initargs"][0], "acquire"))

    def test_asset_map_forwards_worker_initializer(self) -> None:
        initializer = lambda: None
        shared_state = object()
        with patch("unpack.unpack_utils.ProcessPoolExecutor") as pool_factory:
            pool_factory.return_value.__enter__.return_value = Mock()
            self.assertEqual(
                asset_map(
                    [],
                    lambda obj, env: None,
                    max_workers=1,
                    initializer=initializer,
                    initargs=(shared_state,),
                ),
                [],
            )

        pool_factory.assert_called_once_with(
            max_workers=1,
            initializer=initializer,
            initargs=(shared_state,),
        )

    def test_parallel_publication_matches_base_two_pass_outputs(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            base = root / "base"
            parallel = root / "parallel"
            _seed_outputs(base)
            _seed_outputs(parallel)

            texture_specs = [
                ("shared.png", (220, 10, 10, 255), {"kind": "texture"}, {}),
                ("preexisting.png", (30, 220, 30, 255), {"kind": "texture"}, {}),
                ("texture-only.png", (40, 50, 60, 255), {"kind": "texture"}, {}),
                ("same-bundle.png", (200, 10, 10, 255), {"kind": "texture"}, {}),
            ]
            sprite_specs = [
                ("shared.png", (10, 20, 220, 255), {"kind": "sprite"}, {}),
                ("existing-sprite.png", (20, 30, 210, 255), {"kind": "sprite"}, {}),
                (
                    "failed-sprite.png",
                    (1, 2, 3, 255),
                    {"kind": "unreadable"},
                    {"fail_image": True},
                ),
                (
                    "metadata-failure.png",
                    (90, 80, 70, 255),
                    {"kind": "unreadable metadata"},
                    {"fail_metadata": True},
                ),
            ]

            # The base implementation completed the texture pass before sprites.
            for name, color, metadata, options in texture_specs:
                _export_sequential(base / name, "texture", color, metadata, **options)
            for name, color, metadata, options in sprite_specs:
                _export_sequential(base / name, "sprite", color, metadata, **options)
            _export_sequential(
                base / "same-bundle.png",
                "sprite",
                (10, 20, 200, 255),
                {"kind": "sprite"},
            )

            context = get_context("fork" if "fork" in get_all_start_methods() else None)
            texture_checked = context.Event()
            release_texture = context.Event()
            lock = _TrackingLock(context)
            with ProcessPoolExecutor(
                max_workers=2,
                mp_context=context,
                initializer=_initialize_image_worker,
                initargs=(lock, texture_checked, release_texture),
            ) as executor:
                texture = executor.submit(
                    _image_worker,
                    "texture",
                    parallel / "shared.png",
                    (220, 10, 10, 255),
                    {"kind": "texture"},
                    True,
                )
                self.assertTrue(texture_checked.wait(5), "texture did not reach its existence check")
                sprite = executor.submit(
                    _image_worker,
                    "sprite",
                    parallel / "shared.png",
                    (10, 20, 220, 255),
                    {"kind": "sprite"},
                )
                self.assertTrue(
                    lock.second_attempt.wait(5),
                    "sprite did not contend while texture was between check and write",
                )
                release_texture.set()
                texture.result(timeout=5)
                sprite.result(timeout=5)

                futures = [
                    executor.submit(_image_worker, "texture", parallel / name, color, metadata)
                    for name, color, metadata, _ in texture_specs
                    if name not in {"shared.png", "same-bundle.png"}
                ]
                futures.extend(
                    executor.submit(
                        _image_worker,
                        "sprite",
                        parallel / name,
                        color,
                        metadata,
                        False,
                        options.get("fail_image", False),
                        options.get("fail_metadata", False),
                    )
                    for name, color, metadata, options in sprite_specs
                    if name != "shared.png"
                )
                futures.append(executor.submit(_same_bundle_worker, parallel / "same-bundle.png"))
                for future in futures:
                    future.result(timeout=5)

            self.assertEqual(_snapshot(parallel), _snapshot(base))

    def test_sprite_wins_in_both_strict_orders(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            sprite_bytes = None
            for order in (("texture", "sprite"), ("sprite", "texture")):
                output = root / f"{'-'.join(order)}.png"
                for role in order:
                    color = (210, 20, 30, 255) if role == "texture" else (20, 30, 210, 255)
                    _export_sequential(output, role, color, {"kind": role})
                if sprite_bytes is None:
                    sprite_bytes = output.read_bytes()
                self.assertEqual(output.read_bytes(), sprite_bytes)


if __name__ == "__main__":
    unittest.main()
