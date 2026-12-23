"""Einstufung nach den Textregeln: Einschränkungen in „Activate 1 …“ und Evenly Matched."""

import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from card_stats import CardStatsDB, create_tables
from handtrap_rules import classify_handtrap
from starter_rules import classify

TIP = ('Activate 1 of these effects, but skip your next Battle Phase after activation; '
       '● Add 1 "Runick" card from your Deck to your hand, except "Runick Tip". '
       '● Special Summon 1 "Runick" monster from your Extra Deck to the Extra Monster Zone.')
AIWASS = ('Activate 1 of these effects, but you cannot declare attacks for the rest of this turn, except with Fusion '
          'Monsters; ● Special Summon 1 "Aiwass, Divine Spirit of the Law" from your Deck or GY.')
EVENLY = ("At the end of the Battle Phase, if your opponent controls more cards than you do: You can make your "
          "opponent banish cards. If you control no cards, you can activate this card from your hand.")


class RulesTest(unittest.TestCase):
    def test_restriction_in_the_cost_does_not_block(self):
        for text in (TIP, AIWASS):
            self.assertTrue(classify("Spell Card", "spell", text, None, "Normal").starter, text)

    def test_evenly_matched_is_no_handtrap(self):
        self.assertFalse(classify_handtrap("Trap Card", "trap", EVENLY, "Evenly Matched").handtrap)

    def test_old_database_is_reclassified_but_own_choices_stay(self):
        path = os.path.join(tempfile.mkdtemp(), "own.db")
        con = sqlite3.connect(path)
        create_tables(con)
        for cid in ("1", "2"):
            card = (cid, "Runick Tip", "Spell Card", "spell", "Quick-Play", None, "", TIP, 0)
            con.execute("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", card)
            con.execute("INSERT INTO starter_auto VALUES (?, 0, 'alt')", (cid,))
        con.execute("INSERT INTO starter_overrides VALUES ('2', 0, 0)")
        con.execute("INSERT INTO meta VALUES ('rules_version', '4')")
        con.commit()
        con.close()
        db = CardStatsDB(path, fetch=mock.Mock(), base_path=None)
        self.assertTrue(db.starter("1").starter)
        self.assertEqual(db.starter("2")[::2], (False, True))


if __name__ == "__main__":
    unittest.main()
