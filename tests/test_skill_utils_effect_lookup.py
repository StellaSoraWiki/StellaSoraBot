import unittest
from unittest.mock import patch

from utils import skill_utils
from utils.skill_utils import Effect


class EffectLookupTests(unittest.TestCase):
    def test_exact_pair_wins_and_first_duplicate_is_returned(self) -> None:
        effects = [
            Effect(1, 7, 2, "type fallback"),
            Effect(2, 7, 3, "first exact"),
            Effect(3, 7, 3, "duplicate exact"),
        ]
        with patch.object(skill_utils, "get_effects", return_value=effects):
            self.assertIs(skill_utils.get_effect_by_type(7, 3), effects[1])

    def test_fallback_is_first_effect_of_type_in_table_order(self) -> None:
        effects = [
            Effect(1, 7, 2, "first fallback"),
            Effect(2, 8, 4, "other type"),
            Effect(3, 7, 5, "second fallback"),
        ]
        with patch.object(skill_utils, "get_effects", return_value=effects):
            self.assertIs(skill_utils.get_effect_by_type(7, 99), effects[0])

    def test_missing_type_keeps_existing_error(self) -> None:
        with patch.object(skill_utils, "get_effects", return_value=[]):
            with self.assertRaisesRegex(
                    RuntimeError, "No effect description for type 7/99"):
                skill_utils.get_effect_by_type(7, 99)

    def test_lookup_observes_effect_and_list_mutations(self) -> None:
        fallback = Effect(1, 7, 2, "fallback")
        effects = [fallback]
        with patch.object(skill_utils, "get_effects", return_value=effects):
            self.assertIs(skill_utils.get_effect_by_type(7, 99), fallback)
            fallback.type2 = 99
            self.assertIs(skill_utils.get_effect_by_type(7, 99), fallback)

            exact = Effect(2, 7, 5, "new exact")
            effects.append(exact)
            self.assertIs(skill_utils.get_effect_by_type(7, 5), exact)

    def test_get_effects_cache_clear_reloads_source_rows(self) -> None:
        first_row = {"Id": 1, "TypeID": 7, "Type2ID": 2, "Desc": "old"}
        replacement_row = {"Id": 2, "TypeID": 7, "Type2ID": 2, "Desc": "new"}
        skill_utils.get_effects.cache_clear()
        try:
            with patch.object(skill_utils, "autoload", return_value={"1": first_row}) as load:
                self.assertEqual(skill_utils.get_effect_by_type(7, 2).desc, "old")
                load.return_value = {"2": replacement_row}
                self.assertEqual(skill_utils.get_effect_by_type(7, 2).desc, "old")
                skill_utils.get_effects.cache_clear()
                self.assertEqual(skill_utils.get_effect_by_type(7, 2).desc, "new")
        finally:
            skill_utils.get_effects.cache_clear()


if __name__ == "__main__":
    unittest.main()
