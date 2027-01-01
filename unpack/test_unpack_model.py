import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from unpack import unpack_model
from unpack.unpack_model import _character_bone_paths, _character_skeleton_paths

# The rows the NPC naming rules are written against, trimmed to the fields
# they read. 917202 is Beatrixa's Streamer skin on the placeholder model.
FAKE_TABLES = {
    "Character": {"133": {"Id": 133, "Name": "Nazuka"}},
    "CharacterSkin": {
        "13301": {"Id": 13301, "CharId": 133, "Type": 1, "Name": "Nazuka: Default"},
    },
    "NPCSkin": {
        "917201": {"Id": 917201, "CharId": 917201, "Type": 1,
                   "Model": "Actor/NPC/NPC_93003/NPC_93003_Actor"},
        "917202": {"Id": 917202, "CharId": 917202, "Type": 1,
                   "Model": "Actor/NPC/NPC_333/NPC_333"},
        "917203": {"Id": 917203, "CharId": 917203, "Type": 1,
                   "Model": "Actor/NPC/NPC_93003/NPC_93003_Actor_heal"},
        "917301": {"Id": 917301, "CharId": 917301, "Type": 1,
                   "Model": "Actor/NPC/NPC_93002/NPC_93002_Actor"},
        "917302": {"Id": 917302, "CharId": 917302, "Type": 1,
                   "Model": "Actor/NPC/NPC_917302/NPC_917302_Actor"},
        "917401": {"Id": 917401, "CharId": 917401, "Type": 1,
                   "Model": "Actor/NPC/NPC_93001/NPC_93001_Actor"},
        "917402": {"Id": 917402, "CharId": 917402, "Type": 1,
                   "Model": "Actor/NPC/NPC_917402/NPC_917402_Actor"},
        "913301": {"Id": 913301, "CharId": 9133, "Type": 1,
                   "Model": "Actor/NPC/NPC_13301/NPC_Portia_13301_shop"},
        "913302": {"Id": 913302, "CharId": 913302, "Type": 1,
                   "Model": "Actor/NPC/NPC_13301/NPC_Portia_13301_room"},
        "710301": {"Id": 710301, "CharId": 7103, "Type": 1,
                   "Model": "Actor/Character/10301/10301_Actor"},
    },
    "BoardNPC": {
        "917201": {"Id": 917201, "Name": "Beatrixa", "Alias": "Nurse",
                   "DefaultSkinId": 917201},
        "917202": {"Id": 917202, "Name": "Beatrixa", "Alias": "Streamer",
                   "DefaultSkinId": 917202},
        "917203": {"Id": 917203, "Name": "Beatrixa", "Alias": "Healing",
                   "DefaultSkinId": 917203},
        "917301": {"Id": 917301, "Name": "Bernina", "Alias": "Devil",
                   "DefaultSkinId": 917301},
        "917302": {"Id": 917302, "Name": "Bernina", "Alias": "Bunny Girl",
                   "DefaultSkinId": 917302},
        "917401": {"Id": 917401, "Name": "Virigia", "Alias": "Devil",
                   "DefaultSkinId": 917401},
        "917402": {"Id": 917402, "Name": "Virigia", "Alias": "Bunny Girl",
                   "DefaultSkinId": 917402},
        "9133": {"Id": 9133, "Name": "Portia", "Alias": "Monolith Shop",
                 "DefaultSkinId": 913301},
        "913302": {"Id": 913302, "Name": "Portia", "Alias": "Monolith Shop",
                   "DefaultSkinId": 913302},
        "7103": {"Id": 7103, "Name": "Amber", "Alias": "Special Check-In",
                 "DefaultSkinId": 710301},
    },
}


class NpcModelTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(
            unpack_model, "autoload", lambda name: FAKE_TABLES[name])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_npc_skins_are_known_and_named_like_trekkers(self) -> None:
        self.assertTrue(unpack_model.character_is_known("917201"))
        self.assertEqual(unpack_model.character_base_name("917201"), "Beatrixa")
        self.assertEqual(unpack_model.character_display_name("917201"), "Beatrixa")
        self.assertEqual(unpack_model.character_display_name("917203"),
                         "Beatrixa: Healing")
        self.assertEqual(unpack_model.character_display_name("917301"), "Bernina")
        self.assertEqual(unpack_model.character_display_name("917302"),
                         "Bernina: Bunny Girl")
        self.assertEqual(unpack_model.character_display_name("917401"), "Virigia")
        self.assertEqual(unpack_model.character_display_name("917402"),
                         "Virigia: Bunny Girl")
        # BoardNPC keyed by CharId, not skin id.
        self.assertEqual(unpack_model.character_display_name("913301"), "Portia")
        self.assertEqual(unpack_model.character_display_name("913302"),
                         "Portia: Monolith Shop 913302")

    def test_placeholder_and_trekker_models_are_not_npc_exports(self) -> None:
        self.assertFalse(unpack_model.character_is_known("917202"))
        self.assertFalse(unpack_model.character_is_known("710301"))

    def test_npc_bundle_names_and_siblings(self) -> None:
        self.assertEqual(
            unpack_model._bundle_names("917203", unpack_model.MODEL_PARTS),
            ["npc_npc_93003.unity3d"])
        self.assertEqual(
            unpack_model._bundle_names("917302", ("animations",)),
            ["npc_npc_917302.unity3d"])
        self.assertEqual(unpack_model._sibling_skin_ids("917203"),
                         ["917201", "917203"])
        self.assertEqual(unpack_model._sibling_skin_ids("917302"),
                         ["917301", "917302"])

    def test_available_npc_ids_need_the_bundle_present(self) -> None:
        files = [Path("npc_npc_93003.unity3d"), Path("npc_npc_333.unity3d"),
                 Path("char_13301_models.unity3d")]
        with mock.patch.object(unpack_model, "get_unity3d_files",
                               return_value=files):
            self.assertEqual(unpack_model.available_npc_ids(),
                             ["917201", "917203"])
            self.assertEqual(unpack_model.available_model_ids(),
                             ["13301", "917201", "917203"])

    def test_prefab_root_is_the_model_the_table_names(self) -> None:
        def root(name):
            game_object = SimpleNamespace(m_Name=name)
            return SimpleNamespace(
                m_Father=None,
                m_GameObject=SimpleNamespace(read=lambda: game_object))

        roots = [root("NPC_93003_Actor"), root("NPC_93003_Actor_heal")]
        env = SimpleNamespace(objects=[
            SimpleNamespace(type=SimpleNamespace(name="Transform"),
                            read=lambda r=r: r) for r in roots])
        self.assertIs(unpack_model.find_prefab_root(env, "917201"), roots[0])
        self.assertIs(unpack_model.find_prefab_root(env, "917203"), roots[1])


class SharedAnimationPathTests(unittest.TestCase):
    def test_outfit_skeleton_paths_include_twist_bones_but_not_summons(self) -> None:
        paths = _character_skeleton_paths("10301")
        self.assertIn(
            "Root/Bip001/Bip001 Pelvis/Bip001 Spine/Bip001 LThighTwist", paths)
        self.assertIn(
            "Root/Bip001/Bip001 Pelvis/Bip001 Spine/Bip001 Spine1/Bip001 Neck/"
            "Bip001 L Clavicle/Bip001 L UpperArm/Bip001 L ForeTwist", paths)
        self.assertNotIn("Root/Body_WeiYi/Bone_001", paths)

    def test_skinned_bones_exclude_weapon_only_clips(self) -> None:
        paths = _character_bone_paths("11201")

        self.assertIn("Root/Bip001/Bip001 Pelvis", paths)
        self.assertNotIn("weapon", paths)
