import unittest

from character_info.sound_effects import (
    event_title, is_publishable_event, parse_event_bank_map,
    split_txtp_takes)


class SoundEffectEventTests(unittest.TestCase):
    def test_stop_and_loop_events_are_skipped(self) -> None:
        for event in ("char_11501_attack_stop",
                      "char_11501_all_stop",
                      "char_11501_all_global_stop",
                      "char_11501_laser_lp",
                      "char_11501_skill_B2P2_loop"):
            self.assertFalse(is_publishable_event(event), event)

    def test_damage_and_gameplay_events_are_kept(self) -> None:
        for event in ("char_11501_hurt_light",
                      "char_11501_hurt_heavy",
                      "char_11501_death",
                      "char_11501_daze",
                      "char_11501_attack1",
                      "char_11501_skill_ultra1_inCS"):
            self.assertTrue(is_publishable_event(event), event)

    def test_titles(self) -> None:
        self.assertEqual(event_title("char_11501_hurt_light", 11501),
                         "Taking light damage")
        self.assertEqual(event_title("char_11501_hurt_heavy", 11501),
                         "Taking heavy damage")
        self.assertEqual(event_title("char_14701_hurtA", 14701),
                         "Taking damage A")
        self.assertEqual(
            event_title("char_11501_skill_ultra1_inCS", 11501),
            "skill ultra1 inCS")

    def test_parse_event_bank_map(self) -> None:
        result = parse_event_bank_map([
            "char_11501_hurt_light/Character_11501",
            "char_11501_death/Character_11501",
            "char_11501_death/Character_11501",
            "se_001/AVG",
            "no-bank-separator",
        ])
        self.assertEqual(result, {
            "Character_11501": ["char_11501_death",
                                "char_11501_hurt_light"],
            "AVG": ["se_001"],
        })

    def test_split_txtp_takes(self) -> None:
        layered = (
            " ../Character_11501.jp.bnk #s71 #i  ##111.wem\n"
            "  ../Character_11501.jp.bnk #s69 #i  ##222.wem\n"
            "  ../Character_11501.jp.bnk #s59 #i  ##333.wem\n"
            " group = -R2>1\n"
            "group = -L2 #@layer-v\n"
            "# CAkEvent[337] 239179116\n")
        takes = split_txtp_takes(layered)
        self.assertEqual(len(takes), 2)
        self.assertIn("##111.wem", takes[0])
        self.assertIn("##222.wem", takes[0])
        self.assertNotIn("##333.wem", takes[0])
        self.assertIn("group = -L2", takes[0])
        plain = " ../bank.bnk #s1 #i  ##111.wem\n# comment\n"
        self.assertEqual(split_txtp_takes(plain), [plain])


if __name__ == "__main__":
    unittest.main()
