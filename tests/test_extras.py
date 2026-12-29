"""Extras-Menü: Ziehchancen, Starter-Einstufung, lokale Karten-Datenbank, Deck-Raster, Deck-Überwachung, UI."""

import contextlib
import gc
import io
import os
import random
import tempfile
import threading
import time
import unittest
import weakref
from unittest import mock

from PIL import Image, ImageDraw, ImageTk

import card_stats
import deck_analysis
import deck_export
import md_layout
import motion
from card_db import CardMatch
from card_stats import CardInfo, CardStatsDB, HandtrapInfo, StarterInfo, deck_archetypes
from draw_odds import p_at_least, p_exactly
from handtrap_rules import classify_handtrap
from starter_rules import classify
from window_style import COLOR_NAMES

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    HAS_TK = True
except Exception:
    HAS_TK = False

BACKGROUND = (18, 30, 48)
FRAME = md_layout.Frame(0, 0, 1920, 1080)

# Kartentexte (gekürzt) von YGOPRODeck
TEXTS = {
    "lukias": ("Effect Monster", "effect", 4, "Spellcaster",
               'If this card is Normal or Special Summoned: You can add 1 "Dracotail" monster from your Deck to '
               'your hand, except "Dracotail Lukias". If this card is sent to the GY as material for a Fusion '
               'Summon: You can Set 1 "Dracotail" Spell/Trap from your Deck.'),
    "ash": ("Tuner Monster", "effect", 3, "Zombie",
            "When a card or effect is activated that includes any of these effects (Quick Effect): You can discard "
            "this card; negate that effect.\n● Add a card from the Deck to the hand.\n● Special Summon from the Deck."),
    "diabellstar": ("Effect Monster", "effect", 7, "Spellcaster",
                    "You can Special Summon this card (from your hand) by sending 1 card from your hand or field to "
                    "the GY. If this card is Normal or Special Summoned: You can Set 1 \"Sinful Spoils\" Spell/Trap "
                    "directly from your Deck."),
    "spright_blue": ("Effect Monster", "effect", 2, "Thunder",
                     "If you control a Level/Rank 2 monster, you can Special Summon this card (from your hand). If "
                     "this card is Special Summoned: You can add 1 \"Spright\" monster from your Deck to your hand."),
    "terraforming": ("Spell Card", "spell", None, "Normal", "Add 1 Field Spell from your Deck to your hand."),
    "flame": ("Trap Card", "trap", None, "Normal", "Target 1 face-up Spell on the field; negate its effects."),
    "faimena": ("Effect Monster", "effect", 5, "Spellcaster",
                "During the Main Phase (Quick Effect): You can discard this card; Fusion Summon 1 Dragon or "
                "Spellcaster Fusion Monster from your Extra Deck, using monsters from your hand or field."),
    "pan": ("Effect Monster", "effect", 7, "Dragon",
            "If this card is sent to the GY as material for a Fusion Summon: You can Set 1 \"Dracotail\" "
            "Spell/Trap from your Deck, then you can destroy 1 monster on the field."),
    "arthalion": ("Fusion Monster", "fusion", 8, "Dragon", "2 \"Dracotail\" monsters"),
    "saji": ("Effect Monster", "effect", 4, "Reptile",
             "If this card is Normal or Special Summoned, or if this card is Tributed: You can add 1 \"Mitsurugi\" "
             "Spell/Trap from your Deck to your hand."),
    "fortuna": ("Effect Monster", "effect", 6, "Fairy",
                "You can Special Summon this card (from your hand) to your center Main Monster Zone. During your Main "
                "Phase: You can place 1 \"Elfnote\" Continuous Trap from your hand or Deck, face-up on your field."),
    "medius": ("Effect Monster", "effect", 4, "Fairy",
               "If this card is Normal or Special Summoned: You can add to your hand, or Special Summon, 1 \"Power "
               "Patron\" monster from your Deck."),
    "noroi": ("Effect Monster", "effect", 5, "Machine",
              "If your opponent has 2 or more cards in their hand, you can Normal Summon this card without Tributing. "
              "If this card is Normal Summoned: You can Special Summon 1 non-Machine \"K9\" monster from your Deck."),
    "raye": ("Effect Monster", "effect", 4, "Machine",
             "(Quick Effect): You can Tribute this card; Special Summon 1 \"Sky Striker Ace\" monster from your Extra "
             "Deck to the Extra Monster Zone."),
    "gandora": ("Effect Monster", "effect", 8, "Dragon",
                "If you control \"Shining Sarcophagus\": You can Special Summon this card from your hand. You can pay "
                "half your LP; destroy as many other cards on the field as possible, then Special Summon 1 Level 7 or "
                "lower monster that mentions \"Shining Sarcophagus\" from your Deck."),
    "jj": ("Spell Card", "spell", None, "Continuous",
           "You can Tribute 1 Tuner; add to your hand or Special Summon, 1 \"Kewl Tune\" monster from your Deck."),
    "mitsurugi_ritual": ("Spell Card", "spell", None, "Ritual",
                         "Activate 1 of these effects;\n● Ritual Summon 1 Reptile Ritual Monster from your Deck, by "
                         "Tributing Reptile monsters from your hand or field whose total Levels equal the Level of the "
                         "Ritual Monster.\n● Ritual Summon 1 Reptile Ritual Monster from your hand, by "
                         "Tributing up to 2 "
                         "Reptile monsters from your hand, Deck, or field, whose total Levels equal the Level of the "
                         "Ritual Monster."),
    "branded_fusion": ("Spell Card", "spell", None, "Normal",
                       "Fusion Summon 1 Fusion Monster that mentions \"Fallen of Albaz\" as material from your Extra "
                       "Deck, using 2 monsters from your hand, Deck, or field as material."),
    "murakumo": ("Ritual Effect Monster", "effect", 8, "Reptile",
                 "If this card is Tributed: You can add 1 \"Mitsurugi\" card from your Deck to your hand, except "
                 "\"Ame no Murakumo no Mitsurugi\", then you can Special Summon this card."),
}


def deck_analysis_art(path, size, color):
    import extras_panel
    return extras_panel.art_image(path, size, color)


def guess(key):
    card_type, frame, level, race, desc = TEXTS[key]
    return classify(card_type, frame, desc, level, race)


class DrawOddsTest(unittest.TestCase):
    def test_known_values(self):
        self.assertAlmostEqual(p_at_least(40, 3, 5), 0.3376, places=4)
        self.assertAlmostEqual(p_at_least(40, 3, 6), 0.3943, places=4)
        self.assertAlmostEqual(p_at_least(40, 1, 5), 5 / 40)

    def test_probabilities_sum_to_one(self):
        self.assertAlmostEqual(sum(p_exactly(40, 3, 5, k) for k in range(4)), 1.0)

    def test_edge_cases(self):
        self.assertEqual(p_at_least(40, 0, 5), 0.0)
        self.assertEqual(p_at_least(5, 5, 5), 1.0)
        self.assertEqual(p_at_least(0, 0, 5), 0.0)
        self.assertEqual(p_at_least(40, 3, 5, 4), 0.0)


class StarterRulesTest(unittest.TestCase):
    def test_starters(self):
        for key in ("lukias", "diabellstar", "terraforming", "faimena", "saji", "fortuna", "medius", "noroi", "raye",
                    "branded_fusion"):
            with self.subTest(key):
                self.assertTrue(guess(key).starter)

    def test_not_starters(self):
        # Mitsurugi Ritual: Tribute nur aus Hand/Feld bzw. Ritualmonster muss auf der Hand sein → kein 1-Karten-Starter
        for key in ("ash", "spright_blue", "flame", "pan", "murakumo", "gandora", "jj", "mitsurugi_ritual"):
            with self.subTest(key):
                self.assertFalse(guess(key).starter)

    def test_extra_deck_is_not_drawn(self):
        self.assertIsNone(guess("arthalion").starter)

    def test_reason_is_given(self):
        self.assertEqual(guess("lukias").reason, 'sucht 1 Karte aus dem Deck ("Dracotail" monster)')
        self.assertEqual(guess("raye").reason, 'beschwört per Effekt aus dem Extra Deck ("Sky Striker Ace" monster)')
        self.assertIn("Falle", guess("flame").reason)

    def test_counts_every_searched_card(self):
        desc = ("Add 1 Ritual Spell from your Deck to your hand, and add 1 Ritual Monster from your Deck or GY to "
                "your hand whose name is listed on that Ritual Spell.")
        self.assertEqual(classify("Spell Card", "spell", desc, None, "Normal").reason,
                         "sucht 2 Karten aus dem Deck (Ritual Spell + Ritual Monster)")
        desc = 'Special Summon up to 2 "Clown Crew" monsters from your Deck and/or Extra Deck.'
        self.assertEqual(classify("Spell Card", "spell", desc, None, "Normal").reason,
                         'beschwört 2 Monster aus dem Deck ("Clown Crew" monsters)')


# Handtraps (Kartentexte gekürzt von YGOPRODeck): (Typ, Frame, Text)
HANDTRAPS = {
    "Maxx \"C\"": ("Effect Monster", "effect",
                   "(Quick Effect): You can send this card from your hand to the GY; this turn, each time your "
                   "opponent Special Summons a monster(s), immediately draw 1 card."),
    "Effect Veiler": ("Tuner Monster", "effect",
                      "During your opponent's Main Phase (Quick Effect): You can send this card from your hand to the "
                      "GY, then target 1 Effect Monster your opponent controls; negate the effects of that monster."),
    "Ghost Mourner & Moonlit Chill": ("Tuner Monster", "effect",
                                      "If your opponent Special Summons a monster(s) face-up (except during the Damage "
                                      "Step): You can discard this card, then target 1 of those face-up monsters; "
                                      "negate its effects until the end of this turn."),
    "Infinite Impermanence": ("Trap Card", "trap",
                              "Target 1 face-up monster your opponent controls; negate its effects. If you control no "
                              "cards, you can activate this card from your hand."),
    "Bystial Magnamhut": ("Effect Monster", "effect",
                          "You can target 1 LIGHT or DARK monster in either GY; banish it, and if you do, Special "
                          "Summon this card from your hand. This is a Quick Effect if your opponent controls a "
                          "monster."),
}
NO_HANDTRAPS = {
    "Kuriboh": ("Effect Monster", "effect",
                "During damage calculation, if your opponent's monster attacks (Quick Effect): You can discard this "
                "card; you take no battle damage from that battle."),
    "Tenyi Spirit - Mapura": ("Effect Monster", "effect",
                              "When your opponent activates a card or effect that targets a face-up non-Effect "
                              "Monster(s) you control (Quick Effect): You can banish this card from your hand or GY; "
                              "negate the activation."),
    "Contact \"C\"": ("Effect Monster", "effect",
                      "When your opponent Normal or Special Summons a monster(s): You can Special Summon this card "
                      "from your hand to the opponent's field in Defense Position."),
    "Mystical Space Typhoon": ("Spell Card", "spell", "Target 1 Spell/Trap on the field; destroy that target."),
    "Solemn Judgment": ("Trap Card", "trap", "When a monster(s) would be Summoned: Pay half your LP; negate it."),
}


class HandtrapRulesTest(unittest.TestCase):
    def test_handtraps(self):
        for name, (card_type, frame, desc) in HANDTRAPS.items():
            with self.subTest(name):
                self.assertTrue(classify_handtrap(card_type, frame, desc, name).handtrap)

    def test_no_handtraps(self):
        # Kampf (Kuriboh), schützt nur eigene Karten (Tenyi), beschwört sich zum Gegner (Contact "C"), Zauber,
        # normal gesetzte Falle
        for name, (card_type, frame, desc) in NO_HANDTRAPS.items():
            with self.subTest(name):
                self.assertFalse(classify_handtrap(card_type, frame, desc, name).handtrap)
        self.assertIsNone(guess_handtrap("arthalion").handtrap)
        self.assertFalse(guess_handtrap("lukias").handtrap)

    def test_reason(self):
        self.assertEqual(guess_handtrap("ash").reason, "in beiden Zügen aus der Hand (abwerfen) – negiert")
        self.assertEqual(classify_handtrap(*HANDTRAPS["Effect Veiler"]).reason,
                         "nur im Zug des Gegners aus der Hand (von der Hand auf den Friedhof) – negiert")
        self.assertEqual(classify_handtrap(*HANDTRAPS["Infinite Impermanence"]).reason,
                         "Falle, aus der Hand aktivierbar")


def guess_handtrap(key):
    card_type, frame, _, _, desc = TEXTS[key]
    return classify_handtrap(card_type, frame, desc)


def info(cid, key):
    card_type, frame, level, race, desc = TEXTS[key]
    return CardInfo(cid, key, card_type, frame, race, level, "", desc)


class DeckArchetypesTest(unittest.TestCase):
    @staticmethod
    def cards(archetype, *copies, frame="effect"):
        kind = "Effect Monster" if frame == "effect" else "Quick-Play Spell Card"
        return [(CardInfo(f"{archetype}{i}", f"{archetype} {i}", kind, frame, "", 4, archetype, ""), n)
                for i, n in enumerate(copies)]

    def test_a_small_splash_is_no_deck_type(self):
        ritual = self.cards("Light and Darkness Ritual", 3, 3, 2, 3, 1)
        branded = self.cards("Branded", 2, 1, frame="spell")     # 3 Kopien, aber nur 2 verschiedene Karten
        self.assertEqual(deck_archetypes(branded + ritual + [(None, 3)]), ["Light and Darkness Ritual"])

    def test_hybrids_keep_both_types_strongest_first(self):
        deck = self.cards("Power Patron", 1, 1, 1) + self.cards("Elfnote", 3, 3, 3)
        self.assertEqual(deck_archetypes(deck), ["Elfnote", "Power Patron"])

    def test_handtraps_do_not_count(self):
        ash = info("1", "ash")._replace(archetype="Mulcharmy")
        deck = [(ash._replace(name=f"Mulcharmy {i}"), 3) for i in range(3)]
        self.assertEqual(deck_archetypes(deck), [])


class CardStatsDbTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "stats.db")
        self.fetched = []

    def make_db(self, offline=False):
        def fetch(ids):
            if offline:
                raise ConnectionError("offline")
            self.fetched.append(list(ids))
            return {cid: info(cid, key) for cid, key in (("1", "lukias"), ("2", "ash")) if cid in ids}
        return CardStatsDB(self.path, fetch=fetch, base_path=None)

    def test_looks_up_once_and_works_offline_afterwards(self):
        self.assertEqual(self.make_db().ensure(["1", "2", "99"]), 1)  # 99 gibt es nicht
        self.assertEqual(self.fetched, [["1", "2", "99"]])
        offline = self.make_db(offline=True)
        self.assertEqual(offline.ensure(["1", "2"]), 0)  # alles lokal → keine Anfrage
        self.assertTrue(offline.starter("1").starter)
        self.assertFalse(offline.starter("2").starter)
        self.assertEqual(offline.info("1").level, 4)

    def test_ids_by_name_is_remembered_and_sees_new_cards(self):
        db = self.make_db()
        self.assertEqual(db.ids_by_name(["Lukias", "gibt es nicht"]), {})
        db.ensure(["1"])  # Karte "lukias" kommt dazu → der gemerkte Index muss neu gelesen werden
        self.assertEqual(db.ids_by_name(["LUKIAS", "gibt es nicht"]), {"LUKIAS": ["1"]})
        with mock.patch.object(db, "_connect", side_effect=AssertionError("zweiter Vollscan")):
            self.assertEqual(db.ids_by_name(["lukias"]), {"lukias": ["1"]})

    def test_offline_without_data_is_unknown(self):
        db = self.make_db(offline=True)
        self.assertEqual(db.ensure(["1"]), 1)
        self.assertIsNone(db.starter("1").starter)

    def test_bundled_base_database_works_offline(self):
        import sqlite3
        from card_stats import create_tables
        base = os.path.join(tempfile.mkdtemp(), "base.db")
        con = sqlite3.connect(base)
        create_tables(con)
        con.execute("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (*info("1", "lukias"), 0))
        con.commit()
        con.close()
        db = CardStatsDB(self.path, fetch=mock.Mock(side_effect=ConnectionError("offline")), base_path=base)
        self.assertEqual(db.ensure(["1"]), 0)     # aus der mitgelieferten Datenbank, keine Anfrage
        self.assertTrue(db.starter("1").starter)
        db.set_starter("1", False)                 # eigene Korrektur landet in der eigenen Datei
        self.assertEqual(db.starter("1"), (False, "von dir festgelegt", True))
        self.assertEqual(db.ensure(["1", "5"]), 1)  # neue Karte: nicht in der Grunddatenbank, offline

    def test_fixed_starter_list_beats_the_text_rule(self):
        import sqlite3
        import build_card_db
        from card_stats import create_tables
        cards = {"1": info("1", "lukias"), "2": info("2", "ash"), "3": info("3", "ash")._replace(name="ash")}
        listing = os.path.join(tempfile.mkdtemp(), "list.json")
        with open(listing, "w", encoding="utf-8") as f:
            f.write('{"starter": {"ash": "fester Grund"}, "kein_starter": {"lukias": "nein", "Gibt es nicht": "x"}}')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rows = build_card_db.curated_rows(cards, listing)
        self.assertEqual(sorted(rows), [("1", 0, "nein"), ("2", 1, "fester Grund"), ("3", 1, "fester Grund")])
        self.assertIn("'Gibt es nicht'", output.getvalue())  # unbekannter Name wird beim Bauen gemeldet
        base = os.path.join(tempfile.mkdtemp(), "base.db")
        con = sqlite3.connect(base)
        create_tables(con)
        con.executemany("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [(*c, 0) for c in cards.values()])
        con.executemany("INSERT INTO starter_curated VALUES (?, ?, ?)", rows)
        con.commit()
        con.close()
        db = CardStatsDB(self.path, fetch=mock.Mock(), base_path=base)
        self.assertEqual(db.starter("2"), (True, "fester Grund", False))
        self.assertFalse(db.starter("1").starter)
        db.set_starter("1", True)                   # eigene Korrektur hat Vorrang
        self.assertTrue(db.starter("1").starter)

    def test_stored_results_are_used_only_for_the_current_rules(self):
        import sqlite3
        from card_stats import create_tables
        from starter_rules import RULES_VERSION
        base = os.path.join(tempfile.mkdtemp(), "base.db")
        con = sqlite3.connect(base)
        create_tables(con)
        con.execute("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (*info("1", "lukias"), 0))
        con.execute("INSERT INTO starter_auto VALUES ('1', 0, 'gespeichert')")
        con.execute("INSERT INTO meta VALUES ('rules_version', ?)", (str(RULES_VERSION),))
        con.commit()
        db = CardStatsDB(self.path, fetch=mock.Mock(), base_path=base)
        self.assertEqual(db.starter("1"), (False, "gespeichert", False))
        con.execute("UPDATE meta SET value = '0'")  # alte Regeln → neu berechnen
        con.commit()
        con.close()
        self.assertTrue(db.starter("1").starter)

    def test_online_cards_are_classified_and_stored(self):
        db = self.make_db()
        db.ensure(["1"])
        import sqlite3
        con = sqlite3.connect(self.path)
        self.assertEqual(con.execute("SELECT starter FROM starter_auto WHERE id = '1'").fetchone(), (1,))
        con.close()

    def test_own_rating_is_saved_and_can_be_reset(self):
        db = self.make_db()
        db.ensure(["2"])
        db.set_starter("2", True)
        again = self.make_db()
        self.assertEqual(again.starter("2"), (True, "von dir festgelegt", True))
        again.set_starter("2", None)
        self.assertFalse(again.starter("2").starter)

    def test_handtrap_and_own_rating(self):
        db = self.make_db()
        db.ensure(["1", "2"])
        self.assertEqual(db.handtrap("2").handtrap, True)   # Ash
        self.assertEqual(db.handtrap("1").handtrap, False)  # Lukias
        db.set_handtrap("1", True)
        self.assertEqual(self.make_db().handtrap("1"), (True, "von dir festgelegt", True))
        db.set_handtrap("1", None)
        self.assertFalse(db.handtrap("1").handtrap)

    def test_history_latest_first_and_search(self):
        db = CardStatsDB(self.path, base_path=None, fetch=lambda ids: {
            "1": info("1", "lukias")._replace(name="Dracotail Lukias", archetype="Dracotail"),
            "2": info("2", "ash")._replace(name="Ash Blossom & Joyous Spring"),
            "3": info("3", "arthalion")._replace(name="Dracotail Arthalion", archetype="Dracotail"),
            "4": info("4", "saji")._replace(name="Mitsurugi no Saji", archetype="Mitsurugi")})
        db.ensure(["1", "2", "3", "4"])
        db.add_history("ydke://draco", ["1", "1", "1", "2", "3"], names=["Dracoschwanz Lukias"], now=100)
        db.add_history("ydke://mitsu", ["4", "4", "4", "2"], result="Lücken", now=200)
        first, second = db.history()
        self.assertEqual((first.name, first.code, first.result), ("Mitsurugi", "ydke://mitsu", "Lücken"))
        self.assertEqual((second.name, second.main, second.extra), ("Dracotail", 4, 1))
        # Dasselbe Deck (andere Reihenfolge) noch einmal → derselbe Eintrag, wieder oben
        db.add_history("ydke://draco2", ["3", "2", "1", "1", "1"], names=["Dracoschwanz Lukias"], now=300)
        latest = db.history()
        self.assertEqual([(e.name, e.times) for e in latest], [("Dracotail", 2), ("Mitsurugi", 1)])
        self.assertEqual(latest[0].code, "ydke://draco2")
        # Suche: Name, Archetyp, Karten (englisch und Spielsprache), alle Wörter; Sonderzeichen wörtlich
        self.assertEqual([e.name for e in db.history("ash")], ["Dracotail", "Mitsurugi"])
        self.assertEqual([e.name for e in db.history("ASH saji")], ["Mitsurugi"])
        self.assertEqual([e.name for e in db.history("dracoschwanz")], ["Dracotail"])
        self.assertEqual(db.history("100%"), [])
        db.delete_history(latest[0].id)
        self.assertEqual([e.name for e in db.history()], ["Mitsurugi"])

    def test_guide_rating_beats_rules_but_not_own_rating(self):
        from starter_guides import Verdict
        db = CardStatsDB(self.path, fetch=lambda ids: {"1": info("1", "lukias")._replace(name="Maliss <P> Dormouse")},
                         base_path=None)
        db.ensure(["1"])
        self.assertTrue(db.starter("1").starter)  # Textregeln: sucht aus dem Deck
        # Guides schreiben Namen etwas anders ("Maliss P Dormouse")
        stored = db.store_guide([Verdict("Maliss P Dormouse", False, "isn't a starter on its own", "Maliss Guide")])
        self.assertEqual(stored, {"1": False})
        self.assertEqual(db.starter("1"), (False, "laut Guide „Maliss Guide“", False))
        db.set_starter("1", True)
        self.assertTrue(db.starter("1").manual)


class StarterGuidesTest(unittest.TestCase):
    def test_sentences(self):
        from starter_guides import sentence_verdict
        for text in ["Clown Crew Flair is the best starter in the deck, she allows you to reveal herself.",
                     "Habakiri effect makes Mitsurugi a 1 card combo, by gaining access to Mitsurugi Ritual.",
                     "The best starter of the trio, Lucina allows you to add an Elfnote Monster.",
                     "If you draw her without Concours, you can still perform a 1 card combo with her.",
                     "Nadir Servant is a one-card combo, though less common in modern decklists."]:
            self.assertIs(sentence_verdict(text), True, text)
        self.assertIs(sentence_verdict("While she isn't a starter on her own, Fortuna might be important."), False)
        for text in ["It is nice against cards like Aleister the Invoker and similar normal summon starters.",
                     "A smaller deck allows you to see power cards and starters more often.",
                     "If you are in need of a starter, you can send Herald of the Arc Light.",
                     "Ratios for the card are flexible, starters are very important to draw into.",
                     "Since Blue-Eyes is often starved for starters, a weaker copy is still great."]:
            self.assertIsNone(sentence_verdict(text), text)

    def test_statements_belong_to_the_card_of_the_section(self):
        from starter_guides import guide_verdicts
        text = lambda t: {"type": "text", "content": t}
        tag = lambda name, *children: {"type": "tag", "name": name, "children": list(children)}
        comp = lambda i: {"type": "tag", "name": "component", "attrs": {"id": i}, "children": []}
        markdown = {
            "customComponents": {
                "0": {"type": "CardContainer", "props": {"cards": [{"card": {"name": "Clown Crew Flair"}}]}},
                "1": {"type": "CardContainer", "props": {"cards": [{"card": {"name": "Clown Crew Cappello"}},
                                                                   {"card": {"name": "Clown Crew Finale"}}]}},
                "2": {"type": "CardLink", "props": {"name": "Clown Crew Rehearsal"}},
            },
            "htmlTree": [
                comp("0"), tag("p", text("Clown Crew Flair is the best starter in the deck.")),
                comp("1"), tag("p", text("This is the best starter.")),  # mehrere Karten → wem gehört's?
                tag("h3", text("Elfnote Fortuna")),
                tag("div", text("While she isn't a starter on her own, she sends "), comp("2"), text(".")),
                tag("h2", text("Deck Building")), tag("p", text("Our Lucina is the best starter.")),
            ]}
        verdicts = {v.name: v.starter for v in guide_verdicts(markdown, "Guide", ["Elfnote Fortuna"])}
        self.assertEqual(verdicts, {"Clown Crew Flair": True, "Elfnote Fortuna": False})

    def test_lookup_reads_newest_guide_of_the_archetype(self):
        import starter_guides
        markdown = {"customComponents": {"0": {"type": "CardContainer",
                                               "props": {"cards": [{"card": {"name": "Elfnote Lucina"}}]}}},
                    "htmlTree": [{"type": "tag", "name": "component", "attrs": {"id": "0"}, "children": []},
                                 {"type": "tag", "name": "p",
                                  "children": [{"type": "text", "content": "Lucina is our best starter."}]}]}
        articles = [{"_id": "a", "title": "Elfnote Guide", "url": "/guides/elfnote/", "date": "2026-05-08"},
                    {"_id": "b", "title": "Tier List", "url": "/tier-list/", "date": "2026-09-01"}]

        def get(url, params, timeout):
            body = articles if "search" in params else [{"parsedMarkdown": markdown}]
            assert params.get("_id", "a") == "a"  # nur der Guide wird geladen
            return mock.Mock(json=lambda: body, raise_for_status=lambda: None)

        verdicts = starter_guides.lookup(["Elfnote"], session=mock.Mock(get=get))
        self.assertEqual(verdicts, [starter_guides.Verdict("Elfnote Lucina", True, "Lucina is our best starter.",
                                                           "Elfnote Guide")])


def make_scan(main_names, extra_names=(), signatures=None):
    cards = []
    for zone, names in (("Main", main_names), ("Extra", extra_names)):
        for i, name in enumerate(names):
            cid = (None if name is None
                   else str(1000 + sorted(set(filter(None, main_names + list(extra_names)))).index(name)))
            cards.append(deck_export.ExportedCard(zone, i + 1, name or "", CardMatch(cid, name or "", cid is not None)))
    zones = [("Main", md_layout.deck_slot_positions(len(main_names), md_layout.MAIN_FIRST_CARD[1], 5),
              md_layout.deck_columns(len(main_names), 5)),
             ("Extra", md_layout.deck_slot_positions(len(extra_names), md_layout.EXTRA_FIRST_Y, 2),
              md_layout.deck_columns(len(extra_names), 2))]
    return deck_export.DeckScan(FRAME, zones, cards, signatures or {})


class OneConnectionTest(unittest.TestCase):
    def test_block_opens_the_file_once_saves_and_closes(self):
        path = os.path.join(tempfile.mkdtemp(), "stats.db")
        db = CardStatsDB(path, fetch=lambda ids: {}, base_path=None)
        with mock.patch.object(db, "_open", wraps=db._open) as opened:
            with db.one_connection():
                db.set_starter("1", True)
                with db.one_connection():
                    self.assertTrue(db.starter("1").starter)
                self.assertFalse(db.handtrap("1").handtrap)
            self.assertEqual(opened.call_count, 1)
            self.assertTrue(db.starter("1").starter)  # gespeichert, danach wieder eigene Verbindungen
            self.assertEqual(opened.call_count, 2)
        os.remove(path)  # unter Windows nur möglich, wenn keine Verbindung offen blieb


class RenameDecksTest(unittest.TestCase):
    def test_old_names_follow_the_new_rule_once_with_a_backup(self):
        path = os.path.join(tempfile.mkdtemp(), "stats.db")
        ritual = [f"{i}" for i in range(1, 5)]
        cards = {cid: info(cid, "lukias")._replace(name=f"Ritual {cid}", archetype="Ritual") for cid in ritual}
        cards.update({cid: info(cid, "lukias")._replace(name=f"Branded {cid}", archetype="Branded") for cid in "89"})
        db = CardStatsDB(path, fetch=lambda ids: {c: cards[c] for c in ids if c in cards}, base_path=None)
        db.ensure(cards)
        ids = ritual * 3 + ["8", "8", "9"]
        code = "#main\n" + "\n".join(ids)
        db.add_history(code, ids)
        old = "Ritual / Branded"
        with db._connect() as con:
            con.execute("UPDATE deck_history SET name = ?", (old,))
            con.execute("DELETE FROM meta WHERE key = 'names_version'")
            con.execute("INSERT INTO matches (did, deck_name, deck_code, opp_name, opp_code) VALUES ('a', ?, ?, ?, '')",
                        (old, code, old))
            con.execute("INSERT INTO side_profiles VALUES (?, 'Erster', '{}', '{}', 1)", (old,))
        with mock.patch.object(card_stats.db_backup, "copy_database", return_value=False):
            self.assertEqual(db.rename_decks(), 0)      # keine Sicherung → nichts ändern
        self.assertEqual(db.history()[0].name, old)
        self.assertEqual(db.rename_decks(), 1)
        self.assertEqual(db.history()[0].name, "Ritual")
        with db._connect() as con:                       # Gegner ohne Decklist behält seinen Namen
            self.assertEqual(con.execute("SELECT deck_name, opp_name FROM matches").fetchall(), [("Ritual", old)])
        self.assertEqual([p.deck_name for p in db.side_profiles(None)], ["Ritual"])
        saved = os.listdir(os.path.join(os.path.dirname(path), "backups"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(db.rename_decks(), 0)           # nur einmal


class DeckAnalysisTest(unittest.TestCase):
    def setUp(self):
        names = ["Lukias"] * 3 + ["Ash"] * 3 + [f"Karte {i}" for i in range(33)] + [None]
        self.scan = make_scan(names, ["Arthalion", "Arthalion"])
        self.db = mock.Mock()
        lukias = self.scan.cards[0].match.cid
        self.db.starter.side_effect = lambda cid: StarterInfo(cid == lukias, "", False)
        ash = self.scan.cards[3].match.cid
        self.db.handtrap.side_effect = lambda cid: HandtrapInfo(cid == ash, "", False)
        self.analysis = deck_analysis.DeckAnalysis(self.scan, self.db)

    def test_copies_are_grouped_in_deck_order(self):
        entries = self.analysis.entries("Main")
        self.assertEqual([(e.name, e.copies) for e in entries[:2]], [("Lukias", 3), ("Ash", 3)])
        self.assertEqual(entries[-1].name, "Nicht erkannt")
        self.assertEqual(self.analysis.entry_at("Main", 4).name, "Ash")
        self.assertEqual(self.analysis.entry_at("Extra", 1).copies, 2)

    def test_stats_and_starter_odds(self):
        stats = self.analysis.stats(self.analysis.entry_at("Main", 0))
        self.assertEqual(stats.deck_size, 40)
        self.assertAlmostEqual(stats.first, 0.3376, places=4)
        self.assertEqual(self.analysis.starter_copies(), (3, 1))  # 1 nicht erkannte Karte
        self.assertAlmostEqual(self.analysis.starter_odds()[0], 0.3376, places=4)
        self.assertIsNone(self.analysis.starter(self.analysis.entry_at("Extra", 0)).starter)

    def test_handtrap_odds(self):
        self.assertEqual(self.analysis.handtrap_copies(), (3, 1))
        self.assertAlmostEqual(self.analysis.handtrap_odds()[0], 0.3376, places=4)
        self.assertAlmostEqual(self.analysis.handtrap_odds()[1], 0.3943, places=4)
        self.assertTrue(self.analysis.stats(self.analysis.entry_at("Main", 3)).handtrap.handtrap)


class SlotGeometryTest(unittest.TestCase):
    def test_card_under_mouse(self):
        scan = make_scan(["x"] * 41, ["y"] * 15)
        frame = md_layout.Frame(100, 50, 2560, 1440)
        for zone, index in (("Main", 0), ("Main", 37), ("Main", 40), ("Extra", 14)):
            positions = next(p for name, p, _ in scan.zones if name == zone)
            point = frame.point(*positions[index])
            self.assertEqual(deck_analysis.slot_at(frame, scan.zones, *point), (zone, index))
            left, top, right, bottom = deck_analysis.slot_rect(frame, scan.zones, zone, index)
            self.assertTrue(left < point[0] < right and top < point[1] < bottom)

    def test_gaps_and_empty_slots_are_no_card(self):
        scan = make_scan(["x"] * 41)
        x, y = md_layout.MAIN_FIRST_CARD
        self.assertIsNone(deck_analysis.slot_at(FRAME, scan.zones, x + md_layout.COLUMN_PITCH / 2, y))  # Lücke
        self.assertIsNone(deck_analysis.slot_at(FRAME, scan.zones, x + 2 * md_layout.COLUMN_PITCH, y + 4 * 106.7))
        self.assertIsNone(deck_analysis.slot_at(FRAME, scan.zones, 1500, 500))  # Kartenliste

    def test_compressed_columns_with_60_cards(self):
        scan = make_scan(["x"] * 60)
        positions = scan.zones[0][1]
        for index in (0, 11, 12, 59):
            self.assertEqual(deck_analysis.slot_at(FRAME, scan.zones, *positions[index]), ("Main", index))


def paint_deck(main_count, extra_count=0, seed=1, extra_card_after=False):
    """
    Deck-Bereich mit unterschiedlichen 'Kartenbildern' (Zufallsmuster je Karte).
    extra_card_after: eine Karte mehr direkt hinter der letzten (Raster bleibt gleich).
    """
    image = Image.new("RGB", (1920, 1080), BACKGROUND)
    draw = ImageDraw.Draw(image)
    w, h = md_layout.CARD_SIZE
    rng = random.Random(seed)
    main = md_layout.deck_slot_positions(main_count, md_layout.MAIN_FIRST_CARD[1], 5)
    if extra_card_after:
        main.append((main[0][0] + (main_count % 10) * md_layout.COLUMN_PITCH,
                     main[0][1] + (main_count // 10) * md_layout.ROW_PITCH))
    for positions in (main, md_layout.deck_slot_positions(extra_count, md_layout.EXTRA_FIRST_Y, 2)):
        for rx, ry in positions:
            x1, y1 = rx - w / 2 + 3, ry - h / 2
            for by in range(6):
                for bx in range(4):
                    color = tuple(rng.randrange(60, 255) for _ in range(3))
                    draw.rectangle((x1 + bx * 14.5, y1 + by * 15.7, x1 + (bx + 1) * 14.5, y1 + (by + 1) * 15.7),
                                   fill=color)
    return image


def md_memory_unavailable():
    import md_memory
    return md_memory.MemoryUnavailable("Deck-Editor zu")


def scan_of(image, main_count, extra_count=0):
    scan = make_scan(["x"] * main_count, ["y"] * extra_count)
    panel = FRAME.region(*md_layout.DECK_PANEL)
    crop = image.crop((panel["left"], panel["top"], panel["left"] + panel["width"], panel["top"] + panel["height"]))
    return scan._replace(signatures=deck_export.slot_signatures(crop, (panel["left"], panel["top"]), FRAME, scan.zones))


class DeckChangeTest(unittest.TestCase):
    def check(self, scan, image, cursor=None):
        return deck_analysis.deck_changes(scan, FRAME, image, (0, 0), cursor)

    def test_same_deck(self):
        image = paint_deck(40, 15)
        self.assertIsNone(self.check(scan_of(image, 40, 15), image))

    def test_swapped_card_is_noticed(self):
        image = paint_deck(40, 15)
        scan = scan_of(image, 40, 15)
        swapped = image.copy()
        swapped.paste(paint_deck(40, 15, seed=7).crop((570, 300, 650, 400)), (570, 300))  # 2. Karte, 2. Reihe
        self.assertIn("anders", self.check(scan, swapped))
        # … außer die Maus liegt darauf (Master Duel hebt die Karte dann hervor)
        self.assertIsNone(self.check(scan, swapped, cursor=("Main", 11)))

    def test_added_card_is_noticed(self):
        scan = scan_of(paint_deck(41), 41)
        self.assertIn("Kartenzahl", self.check(scan, paint_deck(41, extra_card_after=True)))

    def test_resized_window(self):
        image = paint_deck(40)
        self.assertIn("Fenstergröße", deck_analysis.deck_changes(
            scan_of(image, 40), md_layout.Frame(0, 0, 2560, 1440), image, (0, 0)))


class FakeSct:
    def __init__(self, image):
        self.image = image

    def grab(self, m):
        crop = self.image.crop((m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]))

        class Shot:
            size = crop.size
            bgra = crop.convert("RGBA").tobytes("raw", "BGRA")
            rgb = crop.tobytes()
        return Shot()


class DeckWatcherTest(unittest.TestCase):
    def make(self, image, counts):
        reads = []

        def read_count(sct, frame, point, cmd):
            reads.append(point)
            return counts["Main" if point == md_layout.REFERENCE_POINTS["DECK_COUNT"] else "Extra"]
        watcher = deck_analysis.DeckWatcher(scan_of(image, 40, 15), "", lambda: None, frame_source=lambda: FRAME,
                                            read_count=read_count)
        return watcher, reads

    def test_count_change_is_sticky_and_ocr_only_runs_when_pixels_change(self):
        image = paint_deck(40, 15)
        counts = {"Main": 40, "Extra": 15}
        watcher, reads = self.make(image, counts)
        sct = FakeSct(image)
        self.assertIsNone(watcher.check(sct))
        self.assertIsNone(watcher.check(sct))
        self.assertEqual(len(reads), 2)  # 2. Runde: Zahlen unverändert → keine Texterkennung
        counts["Main"] = 41
        ImageDraw.Draw(image).text(FRAME.point(*md_layout.REFERENCE_POINTS["DECK_COUNT"]), "41", fill="white")
        self.assertIsNone(watcher.check(sct))  # einmal gelesen kann ein Lesefehler sein
        self.assertIn("41 statt 40", watcher.check(sct))
        counts["Main"] = 40
        self.assertIn("41 statt 40", watcher.check(sct))  # bleibt bis zum neuen Scan

    def test_single_misread_count_is_ignored(self):
        image = paint_deck(40, 15)
        counts = {"Main": 40, "Extra": 15}
        watcher, _ = self.make(image, counts)
        sct = FakeSct(image)
        watcher.check(sct)
        counts["Extra"] = 23  # z.B. Zahl aus einem Fenster darüber gelesen
        ImageDraw.Draw(image).text(FRAME.point(*md_layout.EXTRA_COUNT_POINT), "23", fill="white")
        self.assertIsNone(watcher.check(sct))
        counts["Extra"] = 15
        self.assertIsNone(watcher.check(sct))
        self.assertIsNone(watcher.check(sct))

    def test_memory_scan_is_checked_exactly_without_screen(self):
        # Lesemethode "Speicher": Deck aus dem Speicher vergleichen, kein Bildvergleich (keine Fehlalarme)
        image = paint_deck(40, 15)
        watcher, reads = self.make(image, {"Main": 40, "Extra": 15})
        watcher.scan = watcher.scan._replace(kids=([1, 2, 3], [9]))
        deck = [[1, 2, 3], [9]]
        selected = image.copy()  # z.B. Auswahlrahmen um die zuletzt angeklickte Karte
        selected.paste(paint_deck(40, 15, seed=9).crop((570, 300, 650, 400)), (570, 300))
        with mock.patch.object(deck_analysis.md_memory, "is_ready", return_value=True), \
                mock.patch.object(deck_analysis.md_memory, "shared") as shared:
            shared.return_value.deck = lambda: (list(deck[0]), list(deck[1]))
            self.assertIsNone(watcher.check(FakeSct(selected)))
            self.assertIsNone(watcher.check(FakeSct(selected)))
            self.assertEqual(reads, [])  # keine Texterkennung
            deck[0] = [1, 2, 3, 4]
            self.assertEqual(watcher.check(FakeSct(image)), "Main Deck hat jetzt 4 statt 3 Karten")
            deck[0] = [1, 5, 3]
            self.assertEqual(watcher.check(FakeSct(image)), "Main #2 ist eine andere Karte")
            deck[0] = [3, 2, 1]
            self.assertEqual(watcher.check(FakeSct(image)), "Reihenfolge im Main Deck geändert")
            deck[0] = [1, 2, 3]
            self.assertIsNone(watcher.check(FakeSct(image)))  # wieder wie beim Scan
            shared.return_value.deck = mock.Mock(side_effect=md_memory_unavailable())
            watcher.check(FakeSct(image))
        self.assertEqual(len(reads), 2)  # Speicher nicht lesbar → wieder über den Bildschirm

    def test_card_swap_needs_two_checks_and_clears_again(self):
        image = paint_deck(40, 15)
        watcher, _ = self.make(image, {"Main": 40, "Extra": 15})
        swapped = image.copy()
        swapped.paste(paint_deck(40, 15, seed=9).crop((570, 300, 650, 400)), (570, 300))
        self.assertIsNone(watcher.check(FakeSct(swapped)))   # einmal kann ein Glanzeffekt sein
        self.assertIn("anders", watcher.check(FakeSct(swapped)))
        watcher.check(FakeSct(image))
        self.assertIsNone(watcher.check(FakeSct(image)))     # wieder wie beim Scan


@unittest.skipUnless(HAS_TK, "Tk nicht verfügbar")
class ImmediateThread:
    """Ersatz für threading.Thread: läuft sofort (Tests ohne Warten)."""
    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)

    def is_alive(self):
        return False


class ExtrasPanelTest(unittest.TestCase):
    def setUp(self):
        import extras_panel
        self.root = tk.Tk()
        self.root.withdraw()
        self.db = CardStatsDB(os.path.join(tempfile.mkdtemp(), "s.db"), base_path=None,
                              fetch=lambda ids: {cid: info(cid, "lukias" if cid == "1" else "ash") for cid in ids})
        names = ["Lukias"] * 3 + ["Ash"] * 2 + [f"K{i}" for i in range(35)]
        scan = make_scan(names, ["Arthalion"])
        self.scan = scan._replace(cards=[c._replace(match=c.match._replace(cid="1")) if c.raw_ocr == "Lukias" else c
                                         for c in scan.cards])
        self.db.ensure(c.match.cid for c in self.scan.cards if c.match.cid)
        self.closed = []
        self.cursor = (0, 0)
        self.patches = [mock.patch.object(extras_panel.DeckWatcher, "start", lambda self: None),
                        mock.patch.object(extras_panel.md_layout, "md_frame", return_value=FRAME),
                        mock.patch.object(extras_panel.win_api, "get_cursor_pos", lambda: self.cursor),
                        mock.patch.object(extras_panel.card_images, "download", return_value=0),
                        ]
        self.download = self.patches[-1].start()  # kein Netz im Test
        for p in self.patches[:-1]:
            p.start()
        self.images = tempfile.mkdtemp()
        self.panel = extras_panel.ExtrasPanel(self.root, self.db, "", on_rescan=lambda: None,
                                              on_close=lambda: self.closed.append(True), image_folder=self.images)

    def tearDown(self):
        self.panel.close()
        for p in self.patches:
            p.stop()
        self.root.destroy()

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.01)

    def test_closed_views_are_freed(self):
        self.panel.set_scan(self.scan)
        self.root.update()
        for name, opener in (("history", self.panel.toggle_history), ("side", self.panel.toggle_side),
                             ("options", self.panel.toggle_options)):
            self.panel._go(name, opener)
            self.pump(.1)
            view = getattr(self.panel, name)
            ref = weakref.ref(view.lines[0] if name == "options" else view)
            view = None
            self.panel._go("Deck", self.panel._close_side_panels)
            self.pump(.3)
            gc.collect()
            self.assertIsNone(ref(), name)

    def test_options_fit_into_a_small_game_window(self):
        import extras_panel
        self.panel.has_tray, self.panel.on_check_update = True, lambda: None

        def open_options(height):
            self.panel._close_options()
            self.panel.win.geometry(f"550x{height}")
            self.pump(.1)
            self.panel.toggle_options()
            self.pump(.4)
            view = self.panel.options_view
            return view.scroll.inner.winfo_reqheight(), view.scroll.canvas.winfo_height(), view.lines
        with mock.patch.object(self.panel, "s", 1.0), mock.patch.object(self.panel.options_view, "s", 1.0):
            needed, room, lines = open_options(682)          # Master Duel im Fenster 1600×900
            self.assertLessEqual(needed, room)
            self.assertGreaterEqual(min(line.h for line in lines), 26)
            _, _, lines = open_options(818)                   # 1080p Vollbild: wie bisher
            self.assertEqual(min(line.h for line in lines), extras_panel.OptionsView.__init__.__globals__["ROW"])

    def test_wall_shows_names_until_the_pictures_are_there(self):
        self.panel.set_scan(self.scan)
        self.root.update()
        wall = self.panel.wall
        item = wall.item("1")
        self.assertEqual(wall.canvas.itemcget(item.name_id, "text"), "Lukias")
        name, size = item.name_id, wall.size
        wall._pictures["1", size] = Image.new("RGB", size, "red")
        wall._refresh(item)
        self.assertEqual((item.name_id, wall.canvas.type(name)), (None, None))

    def test_small_game_window_keeps_min_width_inside_work_area(self):
        import extras_panel
        small = md_layout.Frame(160, 100, 1600, 900)  # Master Duel im Fenstermodus
        with mock.patch.object(extras_panel.md_layout, "md_frame", return_value=small),                 mock.patch.object(extras_panel.win_api, "monitor_work_area", return_value=(0, 0, 1920, 1040)):
            self.panel._place_over_card_list()
        self.root.update()
        area = small.region(1318, 180, 1868, 998)
        self.assertEqual((self.panel.win.winfo_x(), self.panel.win.winfo_width()), (area["left"], 550))
        with mock.patch.object(extras_panel.md_layout, "md_frame", return_value=md_layout.Frame(312, 140, 1600, 900)),                 mock.patch.object(extras_panel.win_api, "monitor_work_area", return_value=(0, 0, 1920, 1040)):
            self.panel._place_over_card_list()  # am rechten Rand: bleibt im Arbeitsbereich
        self.root.update()
        self.assertEqual(self.panel.win.winfo_x() + self.panel.win.winfo_width(), 1920)

    def test_opens_over_card_list_and_shows_deck(self):
        self.panel.set_scan(self.scan)
        self.root.update()
        area = FRAME.region(1318, 180, 1868, 998)  # innerhalb der Kartenlisten-Box von Master Duel
        self.assertEqual((self.panel.win.winfo_x(), self.panel.win.winfo_y()), (area["left"], area["top"]))
        self.assertEqual((self.panel.win.winfo_width(), self.panel.win.winfo_height()),
                         (area["width"], area["height"]))
        self.assertLessEqual(self.panel.strip.winfo_reqheight() + 200, self.panel.stage.winfo_height())
        items = self.panel.wall.items
        self.assertEqual(len(items), 1 + 1 + 35 + 1)  # Lukias, Ash, 35 andere, Arthalion
        self.assertEqual([i.card.extra for i in items].count(True), 1)
        self.assertEqual(len(self.panel.wall.item("1").images), 3)  # jede Kopie liegt im Stapel
        # Ash ×2 + 35 andere (Text von Ash) sind Handtraps
        self.assertEqual((self.panel.starter_kpi.copies, self.panel.starter_kpi.text), (3, "33,8 %"))
        self.assertEqual((self.panel.handtrap_kpi.copies, self.panel.handtrap_kpi.text), (37, "100,0 %"))
        self.assertEqual(self.panel._counts_text(), "40 Karten, 1 im Extra Deck")

    def test_overview_shows_the_distribution_on_the_opening_hand(self):
        self.panel.set_scan(self.scan)
        values = [self.panel._strip_values[("starter", k)][1].cget("text") for k in range(4)]
        self.assertEqual(values, ["66 %", "30 %", "4 %", "0 %"])  # 3 Starter in 40 Karten, 5 gezogen
        self.assertAlmostEqual(self.panel._strip_values[("starter", 0)][0].value, 0.6624, places=3)
        self.assertEqual(self.panel.both_label.cget("text"), "33,8 %")  # 3 Starter, alles andere Handtraps

    def test_panel_stays_clear_of_the_main_bar(self):
        self.root.geometry("560x60+1400+1010")  # Hauptleiste am unteren Rand, über der Kartenliste
        self.root.deiconify()
        self.root.update()
        self.panel._place_over_card_list()
        self.root.update()
        self.assertLessEqual(self.panel.win.winfo_y() + self.panel.win.winfo_height(), self.root.winfo_rooty() - 6)

    def pick(self, key):
        """Karte anklicken: unten erscheint ihre Einstufung."""
        self.panel._on_pick(key)
        self.root.update()
        return self.panel.role_switches

    def test_click_on_a_card_changes_its_rating_without_moving_it(self):
        self.panel.set_scan(self.scan)
        self.pump(0.1)
        entry = self.panel.analysis.entry_at("Main", 10)  # eine Karte weiter unten
        item = self.panel.wall.item(entry.key)
        place = item.x, item.y
        switches = self.pick(entry.key)
        self.assertEqual((switches["starter"].value, switches["handtrap"].value), (False, True))
        switches["starter"].invoke(True)
        self.assertTrue(self.db.starter(entry.key).starter)
        self.assertIs(self.panel.wall.item(entry.key), item)  # dieselbe Karte, kein Neuaufbau
        self.assertEqual((item.card.role, (item.x, item.y)), ("both", place))
        self.assertEqual(self.panel.starter_kpi.copies, 4)    # Lukias ×3 + diese Karte
        self.pump(0.4)                                          # danach gibt es "Automatisch"
        auto = [w for w in self.widgets(self.panel.strip.inner) if w.cget("text") == "Automatisch"]
        auto[0].invoke()
        self.assertEqual((item.card.role, self.panel.starter_kpi.copies), ("handtrap", 3))

    def widgets(self, parent):
        import rounded_button
        return [w for child in parent.winfo_children() for w in [child, *self.widgets(child)]
                if isinstance(w, rounded_button.RoundedButton)]

    def test_second_click_or_overview_button_returns_to_the_overview(self):
        self.panel.set_scan(self.scan)
        self.pick("1")
        self.assertEqual(self.panel.wall.selected, "1")
        self.pick("1")
        self.assertIsNone(self.panel.wall.selected)
        self.assertTrue(self.panel._strip_values)  # Verteilung wieder da

    def test_click_on_an_extra_deck_card_leaves_the_overview_alone(self):
        self.panel.set_scan(self.scan)
        self.root.update()
        wall, shown = self.panel.wall, self.panel.strip.inner
        extra = next(i for i in wall.items if i.card.extra)
        with mock.patch.object(wall, "_at", return_value=extra):
            wall._on_click(None)
            self.assertIs(self.panel.strip.inner, shown)  # nicht neu aufgebaut
            self.pick("1")
            wall._on_click(None)                          # eine offene Karte schließt der Klick weiterhin
        self.assertIsNone(wall.selected)
        self.assertTrue(self.panel._strip_values)

    def test_kpi_click_keeps_only_that_role_bright(self):
        self.panel.animation.set(False)
        self.panel._on_option_changed()
        self.panel.set_scan(self.scan)
        self.panel._set_focus("starter")
        dim = {key: self.panel.wall.item(key).dim for key in ("1", "1000")}
        self.assertEqual(dim, {"1": 0, "1000": 3})
        self.panel._set_focus("starter")  # noch ein Klick: wieder alles
        self.assertEqual({i.dim for i in self.panel.wall.items}, {0})

    def test_order_by_role_or_like_in_the_deck_is_remembered(self):
        saved = []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.panel.set_scan(self.scan)
        keys = [i.card.key for i in self.panel.wall._order()]
        self.panel._toggle_starter = None
        self.panel._rate_starter(self.panel.analysis.entry_at("Main", 39), True)  # letzte Karte wird Starter
        last = self.panel.analysis.entry_at("Main", 39).key
        self.panel.sort_btn.invoke()  # "Wie im Deck"
        self.assertEqual([i.card.key for i in self.panel.wall._order()], [e.key for e in self.panel.analysis.entries()])
        self.assertFalse(saved[-1]["DECK_SORT_BY_ROLE"])
        self.panel.sort_btn.invoke()
        self.assertEqual([i.card.key for i in self.panel.wall._order()][:2], [keys[0], last])

    def test_handtrap_can_be_changed_by_click(self):
        self.panel.set_scan(self.scan)
        switches = self.pick("1")
        self.assertFalse(switches["handtrap"].value)
        switches["handtrap"].invoke(True)
        self.assertTrue(self.db.handtrap("1").handtrap)
        self.assertEqual(self.panel.handtrap_kpi.copies, 40)
        self.assertEqual(self.panel._hover_content(self.panel.analysis.entry_at("Main", 0)).badges[-1][0], "Handtrap")
        self.panel._reset_ratings(self.panel.analysis.entry_at("Main", 0))
        self.assertFalse(self.db.handtrap("1").handtrap)

    def test_error_in_the_poll_is_logged_once_and_the_poll_goes_on(self):
        import debug_log
        debug_log.clear_changed("extras-poll")

        def broken():
            raise RuntimeError("kaputt")

        with mock.patch.object(self.panel, "_update_hover", broken), \
                mock.patch.object(debug_log.logger, "info") as log:
            self.panel._poll()  # wirft nicht (sonst kein nächster Takt und ein Traceback je Takt im Log)
            self.assertIsNotNone(self.panel._poll_job)
            self.panel._poll()
        self.assertEqual(log.call_count, 1)
        self.assertIn("RuntimeError: kaputt", log.call_args[0][0])

    def test_late_history_result_does_not_disturb_a_running_scan(self):
        self.panel.set_scan(self.scan)
        analysis = self.panel.analysis
        self.panel.set_scanning()
        self.panel._history_result = (self.scan, mock.Mock(), 0)
        self.panel._show_history_result()
        self.assertTrue(self.panel.scanning)
        self.assertIs(self.panel.analysis, analysis)
        self.assertEqual(str(self.panel.rescan_btn.cget("state")), "disabled")

    def open(self, name):
        """Wie ein Klick in der Symbolleiste."""
        self.panel.rail.items[name].invoke()

    def test_rail_shows_one_view_at_a_time(self):
        panel = self.panel
        self.open("Verlauf")
        self.assertEqual((panel.title_label.cget("text"), panel.rail.current), ("Verlauf", "Verlauf"))
        self.assertEqual(panel.stage.place_slaves(), [panel.history.win])  # im Deck-Fenster, kein eigenes Fenster
        self.open("Winrate")
        self.assertIsNone(panel.history)
        self.assertEqual((panel.title_label.cget("text"), panel.stage.place_slaves()), ("Winrate", [panel.winrate.win]))
        view = panel.winrate
        self.open("Winrate")                                          # schon offen: nichts passiert
        self.assertIs(panel.winrate, view)
        self.open("Deck")
        self.pump(0.05)
        self.assertEqual((panel.title_label.cget("text"), panel.stage.place_slaves(), panel.rail.current),
                         ("Deck", [panel.deck_body], "Deck"))
        self.assertTrue(panel.rescan_btn.winfo_exists())

    def test_history_shows_at_most_50_decks_and_names_the_rest(self):
        import history_panel
        for i in range(60):
            self.db.add_history(f"#main\n{i + 1}\n", [str(i + 1)], now=i + 1)
        self.open("Verlauf")
        history = self.panel.history
        self.assertEqual((len(history.entries), len(history.rows)), (60, history_panel.SHOWN))
        self.assertEqual(history.note.get(), "60 Decks, das letzte oben")
        self.assertEqual(history.canvas.itemcget("more", "text"), "+ 10 weitere – Suche nutzen")

    def test_history_opens_deck_without_game(self):
        import extras_panel
        imported = []
        self.panel.on_import_code = imported.append
        self.root.update()
        ydk = "#main\n" + "1\n" * 3 + "2\n" * 2 + "#extra\n9\n!side\n"
        self.db.add_history(ydk, ["1", "1", "1", "2", "2", "9"], now=1)
        self.open("Verlauf")
        self.pump(0.1)
        self.assertEqual(self.panel.rail.current, "Verlauf")
        history = self.panel.history
        self.assertEqual([e.name for e in history.entries], ["lukias"])
        with mock.patch.object(extras_panel.threading, "Thread", ImmediateThread):
            history._select(history.entries[0].id)  # Klick auf die Zeile
            self.assertIsNotNone(self.panel.history)  # wählt nur aus
            history.action_buttons["Ansehen"].invoke()
        self.pump(0.1)
        self.assertIsNone(self.panel.history)
        analysis = self.panel.analysis
        self.assertEqual((analysis.main_size, [(e.key, e.copies) for e in analysis.entries()]),
                         (6, [("1", 3), ("2", 2), ("9", 1)]))
        self.assertTrue(self.panel.offline)
        self.assertIsNone(self.panel.watcher)  # nicht das Deck im Spiel → keine Prüfung, kein Mouseover
        self.assertIn("Aus dem Verlauf", self.panel.status_label.cget("text"))
        self.assertEqual(self.panel.change_reason(), "Deck aus dem Verlauf angezeigt")  # Export liest neu
        self.cursor = FRAME.point(*self.scan.zones[0][1][0])
        self.pump(0.3)
        self.assertFalse(self.panel.hover.visible)
        # Importieren aus dem Verlauf
        self.panel.toggle_history()
        self.panel.history._import(self.panel.history.entries[0])
        self.assertTrue(self.panel.offline)
        self.assertEqual(imported, [ydk.strip()])
        # Neu scannen → wieder das Deck im Spiel
        self.panel.set_scan(self.scan)
        self.assertFalse(self.panel.offline)
        self.assertIsNotNone(self.panel.watcher)

    def test_history_only_the_selected_deck_shines(self):
        for i in range(2):
            self.db.add_history(f"#main\n{i + 1}\n", [str(i + 1)], now=i + 1)
        self.open("Verlauf")
        history = self.panel.history
        first, second = history.rows[:2]
        self.pump(0.4)  # der Painter ist fertig (hier ohne Kartenbilder)
        for row in (first, second):
            row.set_picture((Image.new("RGBA", (300, 114), "#a04020"), Image.new("RGBA", (300, 114), "#502010"),
                             ("#ffffff", "#000000")))
        self.pump(0.5)
        self.assertEqual([row.shine is not None for row in (first, second)], [True, False])
        history._select(history.entries[1].id)
        self.pump(0.6)
        self.assertEqual([row.shine is not None for row in (first, second)], [False, True])
        self.assertEqual((first.y, second.y, second.y + second.height), (0, first.height, history._size[0]))  # lückenlos
        self.assertGreater(second.height, first.height)
        above = history.canvas.find_all().index
        self.assertLess(max(map(above, history.canvas.find_withtag(first.tag))),
                        min(map(above, history.canvas.find_withtag(second.tag))))  # verdeckt, was aus der ersten übersteht

    def test_history_row_under_the_mouse_lights_up_and_explains_itself(self):
        for i in range(2):
            self.db.add_history(f"#main\n{i + 1}\n", [str(i + 1)], now=i + 1)
        self.open("Verlauf")
        history = self.panel.history
        self.pump(0.4)
        second = history.rows[1]
        history.canvas.event_generate("<Motion>", x=9, y=second.y + 9)
        self.pump(0.5)
        self.assertEqual((history._over, second._glow), (second, 1.0))
        self.assertIsNotNone(history._tip)
        history.canvas.event_generate("<Leave>")
        self.pump(0.4)
        self.assertEqual((history._over, second._glow, history._tip), (None, 0.0, None))

    def test_history_light_follows_the_mouse_except_on_the_selected_deck(self):
        for i in range(3):
            self.db.add_history(f"#main\n{i + 1}\n", [str(i + 1)], now=i + 1)
        self.open("Verlauf")
        history, canvas = self.panel.history, self.panel.history.canvas
        self.pump(0.4)
        first, second, third = history.rows

        def lit(row):
            return canvas.itemcget(f"{row.tag}light", "state") == "normal"

        def move(x, y):
            canvas.event_generate("<Motion>", x=x, y=y)
        move(60, second.y + 20)
        self.pump(0.4)
        self.assertEqual([lit(r) for r in history.rows], [False, True, False])
        light = ImageTk.getimage(second._light).convert("L")
        self.assertGreater(light.getpixel((60, 20)), light.getpixel((second.width - 5, 20)) + 20)
        move(200, second.y + 20)  # sofort, ohne auf ein Bild zu warten
        light = ImageTk.getimage(second._light).convert("L")
        self.assertGreater(light.getpixel((200, 20)), light.getpixel((5, 20)) + 20)
        move(200, first.y + 20)   # die gewählte Zeile hat schon Farbe und Folienglanz
        self.pump(0.4)
        self.assertEqual([lit(r) for r in history.rows], [False] * 3)
        move(60, third.y + 20)
        self.pump(0.4)
        history._select(history.entries[2].id)
        self.assertFalse(lit(third))
        self.pump(0.5)
        motion.set_enabled(False)
        self.addCleanup(motion.set_enabled, True)
        move(60, second.y + 20)
        self.assertEqual((lit(second), second._glow), (False, 1.0))

    def test_history_buttons_act_on_selected_deck_and_search_clears_selection(self):
        copied, ids = [], []
        self.panel.on_copy_code = copied.append
        for i, name in enumerate(("Alpha", "Beta")):
            ids.append(self.db.add_history(f"#main\n{i + 1}\n", [str(i + 1)], names=[name], now=i + 1))
        self.open("Verlauf")
        history = self.panel.history
        self.pump(0.1)
        first, second = history.entries
        self.assertEqual(history.selected, first.id)  # das oberste ist schon gewählt
        row, canvas = history._rows_by_id[second.id], history.canvas

        def ground(deck):
            return canvas.itemcget(f"{deck.tag}ground", "fill")
        with mock.patch.object(self.root, "report_callback_exception") as failed:
            canvas.event_generate("<ButtonPress-1>", x=9, y=row.y + 9)  # gedrückt: hellt sich auf, gewählt beim Loslassen
        failed.assert_not_called()
        self.assertNotEqual(ground(row), ground(history._rows_by_id[first.id]))
        canvas.event_generate("<ButtonRelease-1>", x=9, y=row.y - 9)  # daneben losgelassen = abgebrochen
        self.assertEqual((history.selected, ground(row)), (first.id, ground(history._rows_by_id[first.id])))
        canvas.event_generate("<ButtonPress-1>", x=9, y=row.y + 9)
        canvas.event_generate("<ButtonRelease-1>", x=9, y=row.y + 9)
        self.assertEqual([history._rows_by_id[e.id].selected for e in (first, second)], [False, True])
        history.action_buttons["Code kopieren"].invoke()
        self.assertEqual(copied, [second.code])
        self.assertIn("Kopiert", history.action_buttons["Code kopieren"].cget("text"))
        history.query.set("zzz")  # Suche: gewähltes Deck nicht mehr sichtbar
        history.refresh()
        self.assertIsNone(history.selected)
        history.query.set("")
        history.refresh()
        history._select(first.id)
        with mock.patch("history_panel.ask_choice", return_value=None) as ask:  # Abbrechen: bleibt
            history.action_buttons["Löschen"].invoke()
        self.assertIn("löschen?", ask.call_args.args[2])
        self.assertEqual(len(history.entries), 2)
        with mock.patch("history_panel.ask_choice", return_value=True):
            history.action_buttons["Löschen"].invoke()
        self.assertEqual([e.id for e in history.entries], [second.id])
        self.assertEqual(history.selected, second.id)

    def test_pending_search_timer_is_cancelled_by_refresh_and_close(self):
        self.open("Verlauf")
        history = self.panel.history
        self.pump(0.1)

        def pending():
            return self.root.tk.splitlist(self.root.tk.call("after", "info"))
        history.query.set("abc")
        job = history._search_job
        self.assertIn(job, pending())
        history.refresh()  # direkter Aufruf: die Verzögerung feuert nicht noch einmal
        self.assertNotIn(job, pending())
        history.query.set("abcd")
        job = history._search_job
        history.close()  # sonst "invalid command name ... refresh" nach dem Zerstören
        self.assertNotIn(job, pending())

    def test_art_failure_does_not_stop_the_other_cards(self):
        import queue
        import deck_wall
        good = os.path.join(self.images, "2.jpg")
        Image.new("RGB", (268, 391), (0, 0, 255)).save(good)
        out = queue.Queue()
        with mock.patch.object(deck_wall, "dlog") as log:
            deck_wall._prepare([("1", self.images, (55, 80)), ("2", self.images, (55, 80))], out, threading.Event())
        ident, image = out.get_nowait()
        self.assertEqual((ident, image.size), (("2", (55, 80)), (55, 80)))
        self.assertIn("Kartenbild 1", log.call_args.args[0])

    def test_back_button_returns_to_history_with_selection(self):
        import extras_panel
        for i in range(30):
            self.db.add_history(f"#main\n{i + 1}\n", [str(i + 1)], now=i + 1)
        self.open("Verlauf")
        history = self.panel.history
        self.pump(0.1)
        chosen = history.entries[20].id
        history._select(chosen)
        with mock.patch.object(extras_panel.threading, "Thread", ImmediateThread):
            history.action_buttons["Ansehen"].invoke()
        self.pump(0.2)
        self.assertEqual(self.panel.back_btn.winfo_manager(), "place")
        self.panel.back_btn.invoke()
        self.pump(0.2)
        self.assertEqual(self.panel.back_btn.winfo_manager(), "")
        self.assertEqual(self.panel.history.selected, chosen)
        self.panel.set_scan(self.scan)  # Deck im Spiel: kein Zurück-Knopf mehr
        self.assertEqual(self.panel.back_btn.winfo_manager(), "")

    def test_staples_need_a_scan_and_share_the_place_with_winrate(self):
        self.panel.toggle_staples()
        self.assertIsNone(self.panel.staples)
        self.assertIn("Erst das Deck scannen", self.panel.status_label.cget("text"))
        self.panel.set_scan(self.scan)
        self.open("Staples")
        staples = self.panel.staples
        self.assertEqual(staples.deck["lukias"], 3)
        self.assertEqual(staples.archetypes, [])  # Testkarten ohne Archetyp
        self.assertEqual(staples.passcodes["lukias"], "1")  # fürs Kartenbild
        self.open("Winrate")
        self.assertTrue(staples.closed)
        self.assertIsNone(self.panel.staples)

    def test_rail_fits_into_a_small_window(self):
        self.panel.win.geometry(f"{self.panel.win.winfo_width()}x500")  # kleiner als das Spiel im Fenster (1600×900)
        self.root.update()
        rail = self.panel.rail
        last = rail.items["Optionen"]
        self.assertGreater(last.y, rail.items["Verlauf"].y + int(rail.TILE * rail.s))  # liegt nicht übereinander
        self.assertLessEqual(last.y + int(rail.TILE * rail.s), 500)

    def test_rail_opens_with_names_and_closes_again(self):
        rail = self.panel.rail
        rail._on_enter(None)
        self.pump(0.6)
        names = rail.open_width - rail._split
        self.assertEqual((rail._fly.state(), rail._fly.winfo_width()), ("normal", names))
        self.assertEqual(rail._fly.winfo_rootx(), rail.winfo_rootx() + rail._split)
        self.assertEqual(rail.winfo_width(), rail.closed_width)  # die Ansicht darunter wird nie neu gezeichnet
        # Zwischen Symbolen und Namen hin und her bleibt sie offen
        rail._on_leave(mock.Mock(widget=rail, x=rail._split, y=60))
        rail._on_leave(mock.Mock(widget=rail._names, x=-1, y=60))
        self.pump(0.3)
        self.assertEqual(rail._open, 1.0)
        for x, y in ((names, 60), (20, 0), (20, rail._height - 1)):  # rechts, oben und unten hinaus
            rail._unfold(1.0)
            self.pump(0.3)
            rail._on_leave(mock.Mock(widget=rail._names, x=x, y=y))
            self.pump(0.3)
            self.assertEqual((rail._open, rail._fly.state()), (0.0, "withdrawn"))

    def test_rail_names_disappear_with_the_window(self):
        rail = self.panel.rail
        rail._unfold(1.0)
        self.pump(0.4)
        self.panel.set_visible(False)  # Alt+Tab
        self.root.update()
        self.assertEqual((rail._open, rail._fly.state()), (0.0, "withdrawn"))
        self.panel.set_visible(True)
        rail._unfold(1.0)
        self.pump(0.4)
        self.assertEqual(rail._fly.state(), "normal")

    def test_rail_names_never_lie_on_the_bright_mark(self):
        rail = self.panel.rail
        rail.select("Matchup")
        self.pump(0.4)
        rail._build_fly()
        names = [f"name{i}" for i in range(len(rail.items))]
        self.assertEqual({rail._names.itemcget(n, "state") for n in names}, {"hidden"})
        for rail._open in (0.05, 0.3, 1.0):
            rail._place_names()  # das Fenster mit den Namen beginnt hinter der Marke, sonst fehlte ihr Anfang
            self.assertTrue(all(rail._names.coords(n)[0] >= 0 for n in names))

    def test_rail_opens_again_after_a_click_when_the_mouse_moves_on(self):
        rail = self.panel.rail
        rail._set_hover("Verlauf")
        rail._collapse()  # wie beim Klick; die Maus bleibt auf der Leiste
        rail._set_hover("Verlauf")
        self.assertIsNone(rail._open_job)
        rail._set_hover("Winrate")
        end = time.time() + 2
        while rail._open < 1 and time.time() < end:
            self.root.update()
            time.sleep(0.01)
        self.assertEqual(rail._current_width(), rail.open_width)

    def test_combos_need_a_scan_and_replace_staples(self):
        import mdm_combos
        self.panel.toggle_combos()
        self.assertIsNone(self.panel.combos)
        self.assertIn("Erst das Deck scannen", self.panel.status_label.cget("text"))
        self.panel.set_scan(self.scan)
        self.open("Staples")
        staples = self.panel.staples
        with mock.patch.object(mdm_combos, "fetch", side_effect=AssertionError("kein Netz im Test")):
            self.open("Combos")
        self.assertTrue(staples.closed)  # gleicher Platz
        combos = self.panel.combos
        self.assertEqual((combos.main["lukias"], sum(combos.extra.values()), combos.archetypes), (3, 1, []))
        self.assertIn("Keine Archetypen", combos.status_label.cget("text"))
        self.panel.set_visible(False)
        self.assertEqual(float(self.panel.win.wm_attributes("-alpha")), 0.0)
        self.open("Winrate")
        self.assertTrue(combos.closed)
        self.assertIsNone(self.panel.combos)

    def test_side_profiles_only_swap_the_scanned_unchanged_deck(self):
        import extras_panel
        swaps = []
        self.panel.on_side_swap = lambda target, label: swaps.append((target, label))
        self.open("Side")
        self.assertIsNone(self.panel.side)
        self.assertIn("erst das Deck scannen", self.panel.status_label.cget("text"))
        self.panel.set_scan(self.scan)
        self.open("Side")
        side = self.panel.side
        self.assertEqual((side.deck["1"], side.zones["1"], side.unknown), (3, "Main", 0))
        self.panel._deck_name = "Elfnote"
        self.panel._show_title()
        self.assertEqual(self.panel.title_label.cget("text"), "Side")  # Deckname nur in der Deck-Ansicht
        with mock.patch.object(extras_panel, "current_changes", return_value=None):
            self.panel._side_swap(["1"], "Zweiter")
        self.assertEqual(swaps, [(["1"], "Zweiter")])
        # Deck im Editor inzwischen geändert → nicht tauschen (die Kontrolle würde die Änderung rückgängig machen)
        with mock.patch.object(extras_panel, "current_changes", return_value="Main #1 ist eine andere Karte"):
            self.panel._side_swap(["1"], "Zweiter")
        self.assertEqual(len(swaps), 1)
        self.assertIn("Neu scannen", self.panel.status_label.cget("text"))
        # Unsicher erkannte Karte → kein Tausch möglich
        self.open("Ash-Prio")  # schließt Side (gleicher Platz)
        self.assertTrue(side.closed)
        unsure = self.scan._replace(cards=[self.scan.cards[0]._replace(
            match=self.scan.cards[0].match._replace(sure=False))] + self.scan.cards[1:])
        self.panel.set_scan(unsure)
        self.open("Side")
        self.assertEqual(self.panel.side.unknown, 1)

    def test_view_clicked_during_a_scan_opens_afterwards(self):
        for name in ("Side", "Staples"):
            self.panel.set_scanning()
            self.open(name)
            self.assertEqual(self.panel._open_view()[0], "Deck")
            self.panel.set_scan(self.scan)
            self.assertEqual(self.panel._open_view()[0], name)
        # Inzwischen etwas anderes angeklickt oder Scan gescheitert → nichts springt mehr auf
        self.panel.set_scanning()
        self.open("Side")
        self.open("Winrate")
        self.panel.set_scan(self.scan)
        self.assertEqual(self.panel._open_view()[0], "Winrate")
        self.panel.set_scanning()
        self.open("Side")
        self.panel.show_error("kein Deck")
        self.panel.set_scan(self.scan)
        self.assertEqual(self.panel._open_view()[0], "Deck")

    def test_side_for_a_deck_from_the_history_scans_the_deck_in_game_first(self):
        self.panel.on_rescan = self.panel.set_scanning
        self.panel.set_scan(self.scan, live=False)
        self.panel.read_method.set("ocr")  # Texterkennung bewegt die Maus: nicht ungefragt
        self.open("Side")
        self.assertFalse(self.panel.scanning)
        self.assertIn("Neu scannen", self.panel.status_label.cget("text"))
        self.panel.read_method.set("memory")
        self.open("Side")
        self.assertTrue(self.panel.scanning)
        self.panel.set_scan(self.scan)
        self.assertIsNotNone(self.panel.side)
        self.panel.on_rescan = lambda: None  # Import läuft gerade → kein Scan möglich
        self.open("Deck")
        self.panel.set_scan(self.scan, live=False)
        self.open("Side")
        self.assertIn("Neu scannen", self.panel.status_label.cget("text"))
        self.panel.set_scan(self.scan)
        self.assertIsNone(self.panel.side)

    def test_ash_prio_without_factory_falls_back_to_card_texts(self):
        import ash_prio
        self.panel.set_scan(self.scan)
        with mock.patch.object(ash_prio, "load", return_value=(None, [], "Keine Starthände.")):
            self.open("Ash-Prio")  # Button gibt es immer (auch ohne Factory)
            for _ in range(60):
                self.pump(0.05)
                if self.panel.ash_prio.text_rows:
                    break
            self.pump(0.3)  # das Ergebnis erscheint erst im nächsten Takt der Anzeige
        panel = self.panel.ash_prio
        self.assertIs(panel.db, self.db)
        self.assertIn("Kartentexten", panel.info_label.cget("text"))

    def test_ash_prio_for_the_shown_deck(self):
        import ash_prio
        self.panel.set_scan(self.scan)
        with mock.patch.object(ash_prio, "load", return_value=(None, [], "nicht durchgerechnet")) as load:
            self.open("Ash-Prio")
            self.pump(0.3)
        self.assertEqual(load.call_args.args[0]["1"], 3)  # Deck mit Kopien
        self.assertTrue(self.panel.ash_prio.info_label.cget("text").startswith("nicht durchgerechnet"))
        self.open("Deck")
        self.assertIsNone(self.panel.ash_prio)

    def test_matchup_for_the_shown_deck(self):
        self.panel.set_scan(self.scan)
        self.open("Matchup")
        matchup = self.panel.matchup
        from tests.test_matchup import wait_for_matchup
        wait_for_matchup(self.root, matchup)
        self.assertEqual(matchup.deck_name, self.db.deck_name(c.match.cid for c in self.scan.cards))
        self.assertIn("Match History", matchup.info_label.cget("text"))  # noch keine Gegner-Decks
        self.open("Verlauf")
        self.assertTrue(matchup.closed)

    def test_hover_is_raised_above_other_topmost_windows(self):
        import hover_card
        self.panel.set_scan(self.scan)
        with mock.patch.object(hover_card.win_api, "raise_topmost") as raise_topmost:
            self.cursor = FRAME.point(*self.scan.zones[0][1][1])
            self.pump(0.3)
        raise_topmost.assert_called_once_with(self.panel.hover._hwnd)

    def test_hover_shows_stats_with_growing_bars(self):
        self.panel.set_scan(self.scan)
        self.cursor = FRAME.point(*self.scan.zones[0][1][1])  # 2. Karte: Lukias
        self.pump(0.9)
        self.assertEqual(self.panel._highlighted, "1")
        content = self.panel.hover.content
        self.assertEqual(content.title, "Lukias")
        self.assertIn("33,8 %", [row.value for row in content.rows])
        self.assertNotIn("2. Zug", [row.label for row in content.rows])  # nur mit Option
        self.assertEqual([text for text, _ in content.badges], ["Starter"])
        self.assertIn("sucht 1 Karte", content.note)
        item, x, _, width, _, share = self.panel.hover._bars[0]
        self.assertAlmostEqual(self.panel.hover.canvas.coords(item)[2], x + width * share, delta=1)  # voll ausgefahren
        self.assertFalse(self.panel.watcher.active())  # Hover-Fenster liegt evtl. über dem Deck → keine Prüfung
        self.cursor = (1500, 500)  # weg vom Deck
        self.pump(0.15)
        self.assertTrue(self.panel.hover.visible)  # kurze Lücke: bleibt noch stehen
        self.pump(0.4)
        self.assertFalse(self.panel.hover.visible)

    def test_hover_survives_broken_stats(self):
        card = self.panel.hover
        card.show((10, 10, 50, 80), "Lukias", mock.Mock(side_effect=ValueError("kaputt")))
        self.assertEqual(card.content.title, "Lukias")
        self.assertIn("kaputt", card.content.warning)
        card.hide()

    def test_quick_sweeps_do_not_open_the_window(self):
        import extras_panel
        self.panel.set_scan(self.scan)
        clock = [100.0]
        with mock.patch.object(self.panel.hover, "show") as show, \
                mock.patch.object(self.panel.hover, "hide") as hide, \
                mock.patch.object(extras_panel.time, "monotonic", lambda: clock[0]):
            for i in range(8):  # schnell über die erste Reihe wischen: 50 ms pro Karte
                self.cursor = FRAME.point(*self.scan.zones[0][1][i])
                self.panel._update_hover()
                clock[0] += 0.05
                self.panel._update_hover()
            show.assert_not_called()
            clock[0] += 0.1  # liegen geblieben → jetzt erst
            self.panel._update_hover()
            show.assert_called_once()
            # über die Lücke zur nächsten Karte: Fenster bleibt, springt nur um
            x, y = self.scan.zones[0][1][7]
            self.cursor = FRAME.point(x + md_layout.COLUMN_PITCH / 2, y)
            clock[0] += 0.1
            self.panel._update_hover()
            hide.assert_not_called()

    def test_no_reason_for_non_starters(self):
        self.panel.set_scan(self.scan)
        ash = self.panel.analysis.entry_at("Main", 3)
        content = self.panel._hover_content(ash)
        self.assertEqual([text for text, _ in content.badges], ["Handtrap"])
        self.assertIn("abwerfen", content.note)
        self.assertNotIn("Handtrap", [text for text, _ in self.panel._hover_content(
            self.panel.analysis.entry_at("Main", 0)).badges])

    def test_second_turn_chances_are_an_option(self):
        saved = []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.panel.set_scan(self.scan)
        self.assertEqual(self.panel.wall.item("1").card.chance, "34 %")
        self.panel.options_view.invoke("Chancen für den 2. Zug")
        card = self.panel.wall.item("1").card
        self.assertEqual((card.chance, card.tip), ("34 / 39", "Lukias: 1. Zug 33,8 %, 2. Zug 39,4 %"))
        self.assertTrue(self.panel._counts_text().endswith(". Als Zweiter 39,4 % Starter, 100,0 % Handtrap"))
        self.assertEqual(saved, [{"DECK_SHOW_SECOND_TURN": True, "DECK_HOVER_ANIMATION": True,
                                  "DECK_HOVER_SCAN_ENABLED": True}])

    def test_read_method_can_be_switched_in_options(self):
        saved = []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.panel.options_view.invoke("Speicher lesen")
        self.assertEqual(saved[-1]["READ_METHOD"], "memory")
        self.panel.options_view.invoke("Texterkennung")
        self.assertEqual(saved[-1]["READ_METHOD"], "ocr")

    def test_close_to_tray_option_only_with_tray_and_saved(self):
        saved = []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.open("Optionen")
        self.assertNotIn("✕ versteckt im Tray", self.panel.options_view.toggles)  # ohne Tray nicht anbieten
        self.open("Deck")
        self.panel.has_tray = True
        self.open("Optionen")
        self.panel.options_view.invoke("✕ versteckt im Tray")
        self.assertTrue(saved[-1]["CLOSE_TO_TRAY"])
        self.assertTrue(self.panel.options_view.toggles["✕ versteckt im Tray"].on)

    def test_autostart_option_mirrors_registry_and_reports_errors(self):
        state = {"on": False}
        view = self.panel.options_view
        with mock.patch("autostart.is_enabled", lambda: state["on"]), \
                mock.patch("autostart.set_enabled", lambda on: state.update(on=on)):
            self.open("Optionen")
            self.assertFalse(view.toggles["Mit Windows starten"].on)
            view.invoke("Mit Windows starten")
            self.assertEqual((state["on"], view.toggles["Mit Windows starten"].on), (True, True))
            self.open("Deck")
            state["on"] = False  # im Tray-Menü ausgeschaltet → beim nächsten Öffnen aus
            self.open("Optionen")
            self.assertFalse(view.toggles["Mit Windows starten"].on)
        with mock.patch("autostart.is_enabled", return_value=False), \
                mock.patch("autostart.set_enabled", return_value="gesperrt"):
            view.invoke("Mit Windows starten")
            self.assertFalse(view.toggles["Mit Windows starten"].on)  # Schalter spiegelt den echten Zustand
            self.assertIn("gesperrt", self.panel.note_label.cget("text"))  # Grund steht im Kopf der Ansicht

    def test_calculator_replaces_the_overview_and_is_remembered(self):
        saved = []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.panel.set_scan(self.scan)
        self.assertTrue(self.panel._strip_values)
        self.panel.toggle_calculator()
        self.assertFalse(self.panel._strip_values)
        self.assertTrue(self.panel.calc_result.winfo_exists())
        self.assertTrue(saved[-1]["DECK_CALC_OPEN"])
        self.panel.toggle_calculator()
        self.assertTrue(self.panel._strip_values)
        self.assertFalse(saved[-1]["DECK_CALC_OPEN"])

    def test_hover_scan_can_be_disabled_in_options(self):
        saved = []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.assertTrue(self.panel.hover_scan_enabled.get())
        self.panel.options_view.invoke("Hover-Scan")
        self.assertFalse(self.panel.hover_scan_enabled.get())
        self.assertEqual(saved[-1]["DECK_HOVER_SCAN_ENABLED"], False)

    def test_options_view_switches_rows_and_stays_open(self):
        self.panel.save_settings = lambda: None
        self.open("Optionen")
        self.root.update()
        view = self.panel.options_view
        self.assertEqual(set(view.toggles), {"Hover-Scan", "Chancen für den 2. Zug", "Animation", "Mit Windows starten"})
        self.assertEqual(set(view.buttons), {"Starter online laden", "Automatisch", "Von Hand"})
        self.assertEqual(set(view.choices), {"Speicher lesen", "Texterkennung", "Schnell", "Normal", "Langsam",
                                             "Auto", "60 Hz", "90 Hz", "120 Hz", "144 Hz", *COLOR_NAMES.values()})
        for line in view.lines:  # kein Umschalter verdeckt seine Beschriftung
            boxes = [line.bbox(i) for i in line.find_all() if line.type(i) == "text"]
            if line.type(line.control) == "window":
                self.assertLess(max(box[2] for box in boxes), line.bbox(line.control)[0])
        self.addCleanup(motion.set_rate, "auto")
        view.choices["120 Hz"].invoke("120")
        self.assertEqual(self.panel.settings[motion.RATE_KEY], "120")
        self.assertEqual(view.choices["Texterkennung"].value, "ocr")
        view.choices["Speicher lesen"].invoke("memory")
        self.assertTrue(view.is_open)
        self.assertEqual((view.choices["Speicher lesen"].value, self.panel.read_method.get()), ("memory", "memory"))
        view.invoke("Animation")  # war an → aus
        self.assertEqual((view.toggles["Animation"].on, motion.enabled()), (False, False))
        row = view.toggles["Animation"].canvas  # die ganze Zeile reagiert beim Drücken, schaltet beim Loslassen
        looks = [row.itemcget(row.mark, "image")]
        for event in ("<Enter>", "<ButtonPress-1>"):
            row.event_generate(event, x=5, y=5)
            looks.append(row.itemcget(row.mark, "image"))
        self.assertEqual((len(set(looks)), self.panel.animation.get()), (3, False))
        row.event_generate("<ButtonRelease-1>", x=5, y=-20)  # daneben losgelassen = abgebrochen
        self.assertFalse(self.panel.animation.get())
        row.event_generate("<ButtonPress-1>", x=5, y=5)
        row.event_generate("<ButtonRelease-1>", x=5, y=5)
        self.assertEqual((view.toggles["Animation"].on, self.panel.animation.get()), (True, True))
        self.assertEqual({w.total for w in view.buttons.values()} & {row.total}, {row.total})  # gemeinsame Fläche
        self.open("Deck")
        self.assertFalse(view.is_open)

    def test_choosing_colors_is_saved_and_offers_the_restart(self):
        saved, restarts = [], []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.panel.on_restart = lambda: restarts.append(True)
        self.open("Optionen")
        view, label = self.panel.options_view, "Neu starten und Farben übernehmen"
        self.assertNotIn(label, view.buttons)
        view.choices["Glut"].invoke("glut")
        self.assertEqual(saved[-1]["COLORS"], "glut")
        self.assertTrue(view.is_open)
        view.invoke(label)
        self.assertEqual(restarts, [True])
        view.choices["Blutmond"].invoke("blutmond")   # zweite Zeile: nur dort sitzt jetzt die Marke
        self.assertEqual((saved[-1]["COLORS"], view.choices["Blutmond"].value), ("blutmond", "blutmond"))
        self.assertEqual(view.choices["Glut"]._mark, [0.0, 0.0])
        view.choices["Standard"].invoke("standard")   # die Farben, die gerade laufen: nichts zu übernehmen
        self.assertNotIn(label, view.buttons)

    def test_second_click_on_options_returns_to_the_view_before(self):
        panel = self.panel
        self.open("Verlauf")
        before = panel.history
        self.open("Optionen")
        self.assertEqual((panel.rail.current, panel.stage.place_slaves()), ("Optionen", [panel.options_view.win]))
        self.open("Optionen")
        self.assertIs(panel.history, before)  # dieselbe Ansicht, Suche und Scrollstand bleiben
        self.assertEqual((panel.rail.current, panel.title_label.cget("text"), panel.stage.place_slaves()),
                         ("Verlauf", "Verlauf", [before.win]))
        self.open("Optionen")
        self.open("Verlauf")  # Klick auf die Ansicht darunter schließt sie nicht
        self.assertEqual((panel.rail.current, panel.history, panel.options), ("Verlauf", before, None))
        self.open("Optionen")
        self.open("Winrate")
        self.assertEqual((panel.rail.current, panel.history, panel.options), ("Winrate", None, None))
        self.open("Optionen")
        self.open("Deck")
        self.pump(0.05)
        self.assertEqual((panel.rail.current, panel.winrate, panel.options), ("Deck", None, None))
        self.open("Optionen")
        self.open("Optionen")
        self.assertEqual((panel.rail.current, panel.stage.place_slaves()), ("Deck", [panel.deck_body]))

    def test_view_under_the_options_follows_the_read_method(self):
        self.panel.save_settings = lambda: None
        self.panel.set_scan(self.scan)
        for name, text in (("Winrate", "nur mit „Speicher lesen“"), ("Side", "Mit „Speicher lesen“")):
            self.panel.read_method.set("ocr")
            self.open(name)
            view = self.panel._open_view()[1]
            self.assertIn(text, view.info_label.cget("text"))
            self.open("Optionen")
            self.panel.options_view.invoke("Speicher lesen")
            self.open("Optionen")
            self.assertIs(self.panel._open_view()[1], view)
            self.assertNotIn(text, view.info_label.cget("text"))

    def test_calibration_buttons_in_options_call_overlay_and_close_the_view(self):
        auto, manual = mock.Mock(), mock.Mock()
        self.panel.on_auto_calibrate, self.panel.on_calibrate_manual = auto, manual
        view = self.panel.options_view
        self.open("Optionen")
        view.invoke("Automatisch")
        auto.assert_called_once_with()
        self.assertFalse(view.is_open)  # schließt sich vor der Kalibrierung
        self.open("Optionen")
        view.buttons["Von Hand"].invoke()
        manual.assert_called_once_with()
        self.assertFalse(view.is_open)

    def test_update_button_in_both_modes_after_duel_option_only_with_memory(self):
        import extras_panel
        checks, saved = [], []
        panel = extras_panel.ExtrasPanel(self.root, self.db, "", on_rescan=lambda: None, on_close=lambda: None,
                                         save_settings=lambda: saved.append(dict(panel.settings)),
                                         on_check_update=lambda: checks.append(True))
        try:
            panel.toggle_options()
            view = panel.options_view
            self.assertIn("Nach Update suchen", view.buttons)               # Texterkennung: Knopf ja …
            self.assertNotIn("Nach Duell auf Update prüfen", view.toggles)  # … Schalter nein
            view.invoke("Nach Update suchen")
            self.assertEqual(checks, [True])
            view.invoke("Speicher lesen")
            self.assertIn("Nach Update suchen", view.buttons)
            view.invoke("Nach Duell auf Update prüfen")
            self.assertTrue(saved[-1][extras_panel.UPDATE_AFTER_DUEL_KEY])
        finally:
            panel.close()

    def test_speed_option_only_with_text_recognition(self):
        saved = []
        self.panel.save_settings = lambda: saved.append(dict(self.panel.settings))
        self.panel.settings["SPEED_PROFILE"] = "fast"
        self.open("Optionen")
        view = self.panel.options_view
        self.assertEqual(view.choices["Schnell"].value, "fast")  # Texterkennung ist Standard: Tempo sichtbar
        view.invoke("Langsam")
        self.assertEqual((saved[-1]["SPEED_PROFILE"], view.choices["Langsam"].value), ("slow", "slow"))
        view.invoke("Speicher lesen")
        self.assertNotIn("Langsam", view.choices)
        self.assertEqual(self.panel.settings["SPEED_PROFILE"], "slow")  # Wert bleibt erhalten
        view.invoke("Texterkennung")
        self.assertIn("Langsam", view.choices)
        self.open("Deck")
        self.panel.settings["SPEED_PROFILE"] = "normal"  # Overlay-Knopf ändert denselben Wert
        self.open("Optionen")
        self.assertEqual(view.choices["Normal"].value, "normal")

    def test_animation_can_be_switched_off(self):
        self.panel.set_scan(self.scan)
        self.panel.options_view.invoke("Animation")  # aus
        self.assertFalse(self.panel.settings["DECK_HOVER_ANIMATION"])
        self.cursor = FRAME.point(*self.scan.zones[0][1][1])
        card = self.panel.hover
        with mock.patch.object(card, "show", wraps=card.show) as show:
            self.pump(0.3)
        card.show(*show.call_args.args)
        item, x, _, width, _, share = card._bars[0]
        self.assertAlmostEqual(card.canvas.coords(item)[2], x + width * share, delta=1)  # Balken sofort voll
        self.assertEqual(self.panel.hover.content.title, "Lukias")

    def test_starter_can_be_changed_by_click(self):
        self.panel.set_scan(self.scan)
        self.pick("1")["starter"].invoke(False)
        self.assertFalse(self.db.starter("1").starter)
        self.assertEqual((self.panel.wall.item("1").card.role, self.panel.starter_kpi.copies), (None, 0))

    def test_unknown_rating_is_shown_as_such(self):
        self.panel.set_scan(self.scan)
        analysis = self.panel.analysis
        lukias = analysis.entry_at("Main", 0)
        with mock.patch.object(analysis, "starter", return_value=StarterInfo(None, "", False)):
            self.panel._rerate(lukias)
            self.assertEqual(self.panel.wall.item("1").card.role, "unknown")
            self.assertIsNone(self.pick("1")["starter"].value)  # weder Ja noch Nein gewählt

    def test_card_picture_replaces_the_placeholder(self):
        Image.new("RGB", (268, 391), (0, 0, 255)).save(os.path.join(self.images, "1.jpg"))
        self.panel.set_scan(self.scan)
        wall = self.panel.wall
        self.assertEqual(self.shown(wall, "1"), str(wall._photos[("", wall.size, 0)]))      # erst Platzhalter
        self.pump(0.5)
        self.assertEqual(self.shown(wall, "1"), str(wall._photos[("1", wall.size, 0)]))     # echtes Bild
        other = self.panel.analysis.entries("Main")[2].key
        self.assertEqual(self.shown(wall, other), str(wall._photos[("", wall.size, 0)]))   # Bild fehlt

    def shown(self, wall, key):
        return wall.canvas.itemcget(wall.item(key).images[-1], "image")

    def test_art_is_prepared_in_background_and_close_while_loading_is_clean(self):
        import deck_wall
        Image.new("RGB", (268, 391), (0, 0, 255)).save(os.path.join(self.images, "1.jpg"))
        threads = []
        real = deck_wall.ImageTk.PhotoImage

        def photo(*args, **kwargs):
            threads.append(threading.current_thread())
            return real(*args, **kwargs)
        with mock.patch.object(deck_wall.ImageTk, "PhotoImage", side_effect=photo):
            self.panel.set_scan(self.scan)
            self.pump(0.5)
            self.assertEqual(set(threads), {threading.main_thread()})  # PhotoImage nie im Hintergrund
            self.panel.wall._pictures.clear()
            self.panel.wall._start_pictures()
            self.panel.close()  # Bilder warten noch in der Queue
        self.pump(0.2)

    def test_missing_images_are_downloaded_once_and_then_shown(self):
        gate = threading.Event()
        written = []

        def download(passcodes, folder):
            gate.wait(5)
            Image.new("RGB", (268, 391), (200, 50, 50)).save(os.path.join(folder, f"{passcodes[0]}.jpg"))
            written.append(passcodes[0])
            return 1
        self.download.side_effect = download
        self.panel.set_scan(self.scan)
        self.panel.set_scan(self.scan)  # läuft schon ein Download: kein zweiter
        self.pump(0.2)
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.download.call_args.kwargs["folder"], self.images)
        self.assertNotIn("?", "".join(self.download.call_args.args[0]))
        gate.set()
        self.pump(0.4)
        wall = self.panel.wall
        self.assertEqual(self.shown(wall, written[0]), str(wall._photos[(written[0], wall.size, 0)]))

    def test_card_under_the_mouse_in_the_game_is_lifted_and_scrolled_into_view(self):
        self.panel.set_scan(self.scan)
        self.pump(0.1)
        wall = self.panel.wall
        key = wall._order()[-1].card.key
        self.panel._highlight(key)
        self.pump(0.6)  # Bewegung: bis 0,15 s Warten auf den Aufbau (motion.SETTLE) + 0,16 s
        item = wall.item(key)
        self.assertEqual(item.lift, 1.0)
        self.assertEqual(len(wall.canvas.find_withtag("spot")), 1)
        top, bottom = (f * wall.content_height for f in wall.canvas.yview())
        self.assertTrue(top <= item.y < bottom)
        self.panel._highlight(None)
        self.pump(0.6)
        self.assertEqual((item.lift, wall.canvas.find_withtag("spot")), (0.0, ()))

    def test_change_warning(self):
        self.panel.set_scan(self.scan)
        self.panel.watcher.count_reason = "Main Deck hat jetzt 41 statt 40 Karten"
        self.pump(0.1)
        self.assertIn("bitte neu scannen", self.panel.status_label.cget("text"))

    def test_calculator_buttons_stop_at_the_limits(self):
        var = self.panel.calc_vars["min"]
        self.panel.toggle_calculator()
        for _ in range(9):
            self.panel._step(var, 1, 1, 5)
        self.assertEqual(var.get(), 5)

    def test_calculator(self):
        self.panel.toggle_calculator()
        for key, value in (("deck", 40), ("copies", 3), ("hand", 5), ("min", 1)):
            self.panel.calc_vars[key].set(value)
        self.panel._update_calculator()
        self.assertEqual(self.panel.calc_result.cget("text"), "33,8 %")

    def test_starters_can_be_loaded_from_guides(self):
        import extras_panel
        from starter_guides import Verdict
        self.panel.set_scan(self.scan)
        cards = [e.key for e in self.panel.analysis.entries("Main")][:3]
        self.assertIn("1", cards)
        self.db._fetch = lambda ids: {cid: info(cid, "lukias")._replace(
            name="Lukias" if cid == "1" else f"Dracotail {cid}", archetype="Dracotail") for cid in ids if cid in cards}
        lukias = next(e for e in self.panel.analysis.entries() if e.key == "1")
        self.assertTrue(self.panel.analysis.starter(lukias).starter)
        found = Verdict("Lukias", False, "Lukias isn't a starter on his own.", "Dracotail Guide")
        with mock.patch.object(extras_panel.starter_guides, "lookup", return_value=[found]) as lookup:
            self.panel.options_view.invoke("Starter online laden")
            self.panel._guide_thread.join(5)
            self.pump(0.15)
        self.assertEqual(lookup.call_args.args[0], ["Dracotail"])  # Archetyp mit 3 verschiedenen Karten im Deck
        self.assertFalse(self.panel.analysis.starter(lukias).starter)
        self.assertIn("Dracotail Guide", self.panel.status_label.cget("text"))

    def test_guides_need_a_scan_first(self):
        self.panel.load_guides()
        self.assertIsNone(self.panel._guide_thread)
        self.assertIn("Erst das Deck scannen", self.panel.status_label.cget("text"))

    def test_close_button(self):
        self.panel.close()
        self.assertEqual(self.closed, [True])


@unittest.skipUnless(HAS_TK, "Tkinter nicht verfügbar")
class RailTest(unittest.TestCase):
    """Visuelle und interaktive Eigenschaften der Reiterleiste (unsichtbar getestet)."""

    def setUp(self):
        from ui_parts import Rail
        self._was_enabled = motion.enabled()
        motion.set_enabled(False)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("300x520")
        items = [
            ("Deck", "\uE8A9", lambda: None),
            ("Combos", "\uE71B", lambda: None),
            ("Side", "\uE8AB", lambda: None),
            ("Ash-Prio", "\uEA18", lambda: None),
            None,
            ("Matchup", "\uE716", lambda: None),
            ("Staples", "\uE734", lambda: None),
            ("Winrate", "\uE9D2", lambda: None),
            ("Verlauf", "\uE81C", lambda: None),
            ("Optionen", "\uE713", lambda: None),
        ]
        self.rail = Rail(self.root, items, scale=1.0)
        self.rail.place(x=0, y=0, relheight=1)
        self.rail.select("Deck")
        self.root.update_idletasks()
        # Layout-Höhe explizit setzen, da withdrawn-Fenster unter Windows keine <Configure>-Events senden
        self.rail._on_configure(mock.Mock(height=520))

    def tearDown(self):
        motion.set_enabled(self._was_enabled)
        self.root.destroy()

    def test_pills_and_dividers_stretch_with_open_rail(self):
        rail = self.rail
        rail._set_hover("Side")
        # Zugeklappt: Pill hat Kachelbreite, Trennlinien sind schmal
        self.assertEqual(rail._images["mark"].width(), rail.closed_width - 12)
        self.assertEqual(rail._images["hover"].width(), rail.closed_width - 12)
        closed_divs = [rail.coords(item) for item in rail.find_withtag("divider")]
        self.assertEqual(len(closed_divs), 2)  # Gruppentrennlinie + Trennlinie über Optionen
        self.assertTrue(all(x2 == rail.closed_width - 12 for _, _, x2, _ in closed_divs))

        # Aufgeklappt: aktive Pill, Hover-Pill und beide Trennlinien wachsen über die volle Breite mit
        rail._unfold(1.0)
        self.assertEqual(rail._current_width(), rail.open_width)
        self.assertEqual(rail._images["mark"].width(), rail.open_width - 12)
        self.assertEqual(rail._images["hover"].width(), rail.open_width - 12)
        open_divs = [rail.coords(item) for item in rail.find_withtag("divider")]
        self.assertEqual(len(open_divs), 2)
        self.assertTrue(all(x2 == rail.open_width - 12 for _, _, x2, _ in open_divs))
        for tag in ("mark", "hover", "divider"):  # dieselben Flächen und Linien laufen im Fenster mit den Namen weiter
            self.assertEqual([v - (0 if i % 2 else rail._split) for i, v in enumerate(rail.coords(tag))],
                             rail._names.coords(tag))

    def test_active_differs_clearly_from_hover_and_inactive(self):
        from window_style import FONT, FONT_STRONG, MUTED, TEXT
        rail = self.rail
        rail._unfold(1.0)
        rail._set_hover("Side")

        # Aktiv ("Deck" = Index 0): linker Indikator sichtbar, fette Schrift, TEXT-Farbe
        self.assertEqual(rail.itemcget("mark", "state"), "normal")
        self.assertEqual(rail.itemcget("mark_bar", "state"), "normal")
        names = rail._names
        self.assertIn(FONT_STRONG, names.itemcget("name0", "font"))
        self.assertEqual(names.itemcget("name0", "fill"), TEXT)
        self.assertEqual(rail.itemcget("icon0", "fill"), TEXT)

        # Hover ("Side" = Index 2): ruhigere Hover-Pill, reguläre Schrift, weichere Farbe als Aktiv
        self.assertEqual(rail.itemcget("hover", "state"), "normal")
        self.assertIn(FONT, names.itemcget("name2", "font"))
        self.assertNotIn(FONT_STRONG, names.itemcget("name2", "font"))
        self.assertEqual(names.itemcget("name2", "fill"), rail._hover_fg)
        self.assertNotEqual(names.itemcget("name2", "fill"), TEXT)
        self.assertNotEqual(names.itemcget("name2", "fill"), MUTED)

        # Inaktiv ("Combos" = Index 1): reguläre Schrift, gedämpfte Farbe
        self.assertIn(FONT, names.itemcget("name1", "font"))
        self.assertEqual(names.itemcget("name1", "fill"), MUTED)

        # Hover auf aktivem Punkt blendet die Hover-Pill aus
        rail._set_hover("Deck")
        self.assertEqual(rail.itemcget("hover", "state"), "hidden")

    def test_edge_moves_to_the_names_when_unfolded(self):
        rail = self.rail
        self.assertEqual(len(rail.find_withtag("edge")), 1)
        rail._unfold(1.0)
        self.assertEqual(len(rail.find_withtag("edge")), 0)
        self.assertEqual(rail._names.coords("edge")[0], rail.open_width - rail._split - 1)
        rail._unfold(0.0)
        self.assertEqual(len(rail.find_withtag("edge")), 1)


if __name__ == "__main__":
    unittest.main()


class OverlayWindowStyleTest(unittest.TestCase):
    """Overlay-Fenster: nie in der Taskleiste und nie aktiv – auch nach dem Aus- und Einblenden über die Deckkraft."""

    def styles(self, window):
        import win32con
        import win32gui
        window.update_idletasks()
        ex = win32gui.GetWindowLong(int(window.wm_frame(), 16), win32con.GWL_EXSTYLE)
        return bool(ex & 0x80), bool(ex & 0x08000000)   # WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE

    def test_styles_survive_alpha_changes(self):
        import tkinter as tk
        from window_style import no_activate, set_alpha
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.wm_attributes("-alpha", 1.0)   # wie das Deck-Fenster: voll deckend, dann aus- und eingeblendet
        win.geometry("100x100+10+10")
        no_activate(win)
        for alpha in (0.0, 1.0, 0.0):
            set_alpha(win, alpha)
            self.assertEqual(self.styles(win), (True, True), alpha)
