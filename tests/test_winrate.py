"""Winrate-Tracker: Match History aus dem Speicher lesen, Matches speichern, Winrate anzeigen."""

import json
import os
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

import match_history as mh
import md_memory
from card_stats import CardInfo, CardStatsDB
from tests.test_memory import FakeReader
from winrate_panel import coin_note, coin_streak, day_summary, period_start, summary, trend

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    HAS_TK = True
except Exception:
    HAS_TK = False

# Konami-ID → (Passcode, Name, Archetyp, Rahmen)
CARDS = {
    101: ("1001", "Ryzeal Detonator", "Ryzeal", "effect"),
    102: ("1002", "Mitsurugi no Saji", "Mitsurugi", "effect"),
    103: ("1003", "Ash Blossom & Joyous Spring", "", "effect"),
    104: ("1004", "Ryzeal Duo Drive", "Ryzeal", "xyz"),
    201: ("2001", "Snake-Eye Ash", "Snake-Eye", "effect"),
    202: ("2002", "Snake-Eyes Doomed Dragon", "Snake-Eye", "fusion"),
}
MY_MAIN = [101, 101, 101, 102, 102, 102, 103]
MY_EXTRA = [104]
OPP_MAIN = [201, 201, 201]
OPP_EXTRA = [202]


def deck(main, extra):
    return {"Main": {"CardIds": main, "Rare": [1] * len(main)}, "Extra": {"CardIds": extra, "Rare": [1] * len(extra)}}


def entry(did, time_, res, myid=1, first_player=1, turn=2, mode=3, finish=1, **extra):
    decks = [deck(OPP_MAIN, OPP_EXTRA), deck(MY_MAIN, MY_EXTRA)]
    if myid == 0:
        decks.reverse()
    return {"mode": mode, "did": did, "time": time_, "myid": myid, "deck": decks, "res": res, "turn": turn,
            "finish": finish, "first_player": first_player, "invalid": False, **extra}


entry_ = entry


def make_db():
    db = CardStatsDB(os.path.join(tempfile.mkdtemp(), "stats.db"), base_path=None, fetch=lambda ids: {})
    with db._connect() as con:
        con.executemany("INSERT INTO konami VALUES (?, ?, ?)",
                        [(code, kid, name) for kid, (code, name, _, _) in CARDS.items()])
        con.executemany("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [(*CardInfo(code, name, "Effect Monster", frame, "Warrior", 4, arch, ""), 0)
                         for code, name, arch, frame in CARDS.values()])
    return db


class ParseHistoryTest(unittest.TestCase):
    def test_first_or_second_and_decks_of_both_players(self):
        data = {"58": {"1": entry(7001, 300, mh.WIN, myid=1, first_player=1),
                       "2": entry(7000, 200, mh.LOSS, myid=0, first_player=1, finish=mh.FINISH_SURRENDER)},
                "replay_limit_ts": 123}
        first, second = mh.parse_history(data)  # ältestes zuerst
        self.assertEqual((second.did, second.result, second.first, second.turns), ("7001", mh.WIN, True, 2))
        self.assertEqual((first.did, first.result, first.first, first.finish), ("7000", mh.LOSS, False, 4))
        # Eigenes Deck je nach myid – auch wenn man Spieler 0 war
        self.assertEqual((first.my_main, first.my_extra, first.opp_main), (MY_MAIN, MY_EXTRA, OPP_MAIN))
        self.assertEqual((second.my_main, second.opp_extra), (MY_MAIN, OPP_EXTRA))

    def test_same_duel_in_two_groups_once_and_broken_entries_skipped(self):
        data = {"58": {"1": entry(1, 100, mh.WIN)}, "Cup": {"1": entry(1, 100, mh.WIN), "2": entry(2, 110, mh.WIN,
                invalid=True), "3": {"did": 3, "myid": 5}, "4": "kaputt"}}
        self.assertEqual([r.did for r in mh.parse_history(data)], ["1"])
        self.assertEqual(mh.parse_history(None), [])

    def test_unknown_first_player(self):
        record, = mh.parse_history({"1": {"1": entry(1, 100, mh.WIN, first_player=None)}})
        self.assertIsNone(record.first)


class StoreMatchesTest(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        data = {"58": {"1": entry(1, 100, mh.WIN, first_player=1), "2": entry(2, 200, mh.LOSS, first_player=0),
                       "3": entry(3, 300, mh.WIN, first_player=0), "4": entry(4, 400, mh.WIN, mode=1)}}
        self.records = mh.parse_history(data)

    def test_stores_new_matches_once_with_deck_names_and_codes(self):
        self.assertEqual(len(mh.store_matches(self.db, self.records)), 4)
        self.assertEqual(mh.store_matches(self.db, self.records), [])  # Match History noch einmal gelesen
        latest = self.db.matches()[0]
        self.assertEqual((latest.did, latest.deck_name, latest.opp_name), ("4", "Ryzeal / Mitsurugi", "Snake-Eye"))
        self.assertIn("#main\n1001\n1001\n1001\n1002", latest.deck_code)
        self.assertIn("#extra\n1004\n!side", latest.deck_code)

    def test_reminder_counts_live_duels_since_the_last_match_history(self):
        mh.store_matches(self.db, self.records)  # Match History: letztes Duell bei 400
        live = lambda did, at: (mh.MatchRecord(str(did), at, mh.RANKED, mh.WIN, True, 0, 0, [], [], [], [],  # noqa
                                               "", "live"), "Ryzeal", "", "", "")
        # 99: älter als die History
        self.db.add_matches([live(1000 + i, 500 + i) for i in range(14)] + [live(999, 100)])
        self.assertEqual(self.db.unconfirmed_matches(), 14)
        self.assertEqual(mh.history_reminder(14), "")
        self.db.add_matches([live(1014, 514)])
        self.assertIn("bald die Match History öffnen: 15 Matches", mh.history_reminder(self.db.unconfirmed_matches()))
        self.assertEqual(mh.history_reminder(16), "")
        self.assertIn("öffnen: 18 Matches", mh.history_reminder(18))
        self.assertIn("fehlt das Gegner-Deck schon", mh.history_reminder(21))  # ab 20 nach jedem Duell
        # Match History geöffnet: die Duelle sind bestätigt
        mh.store_matches(self.db, mh.parse_history({"58": {"1": entry(1014, 520, mh.WIN)}}))
        self.assertEqual(self.db.unconfirmed_matches(), 0)

    def test_duels_without_a_turn_are_stored_but_not_counted(self):
        # Gegner vor dem Start weg: Match History führt es als Niederlage ohne Zug und ohne Duell-ID
        records = self.records + mh.parse_history({"58": {"9": entry(0, 500, mh.LOSS, turn=0, first_player=None)}})
        mh.store_matches(self.db, records)
        self.assertIn("0", self.db.match_sources(["0"]))  # gespeichert
        self.assertEqual(self.db.win_stats(mode=mh.RANKED).matches, 3)
        self.assertNotIn("0", [m.did for m in self.db.matches()])
        self.assertEqual(sum(o.stats.matches for o in self.db.opponent_stats()), 4)
        # Live erfasst (Zugzahl noch unbekannt) zählt dagegen
        live = mh.MatchRecord("10", 600, mh.RANKED, mh.WIN, None, 0, 0, [], [], [], [], "", "live")
        self.db.add_matches([(live, "Ryzeal / Mitsurugi", "", "", "")])
        self.assertEqual(self.db.win_stats(mode=mh.RANKED).matches, 4)

    def test_win_rates_overall_first_second_and_per_deck(self):
        mh.store_matches(self.db, self.records)
        ranked = self.db.win_stats(mode=mh.RANKED)
        self.assertEqual((ranked.matches, ranked.wins, ranked.losses), (3, 2, 1))
        self.assertEqual((ranked.first, ranked.first_wins, ranked.second, ranked.second_wins), (1, 1, 2, 1))
        self.assertEqual(summary(ranked), "67 % · 2–1 · Erster 100 % · Zweiter 50 %")
        self.assertEqual(self.db.win_stats().matches, 4)  # alle Modi
        decks = self.db.deck_win_stats(mh.RANKED)
        self.assertEqual([(d.deck_name, d.stats.matches) for d in decks], [("Ryzeal / Mitsurugi", 3)])
        self.assertEqual(decks[0].stats.last_played, 300)
        self.assertEqual(self.db.win_stats("Snake-Eye").matches, 0)


class RepairMatchesTest(unittest.TestCase):
    """Artworks, die nur Master Duel kennt: erst gemerkt, nach dem Lernen nachgetragen."""

    def setUp(self):
        self.db = make_db()
        self.record = mh.MatchRecord("1", 1000.0, mh.RANKED, mh.WIN, True, 5, 1, MY_MAIN, MY_EXTRA,
                                     [201, 201, 3000], OPP_EXTRA, "Mein Deck", "history", True)

    def opp(self):
        return self.db.match_codes(["1"])["1"][1].splitlines().count("2001")

    def test_unknown_cards_are_kept_and_filled_in_later(self):
        mh.store_matches(self.db, [self.record])
        self.assertEqual((self.opp(), len(self.db.match_raw())), (2, 1))
        self.assertEqual(mh.repair_matches(self.db), 0)  # noch nicht gelernt
        self.db.learn_konami_alias(3000, "2001")
        self.assertEqual(mh.repair_matches(self.db), 1)
        self.assertEqual((self.opp(), self.db.match_raw()), (3, []))
        match, = self.db.matches()
        self.assertEqual((match.md_deck, match.coin), ("Mein Deck", True))
        self.assertEqual(mh.repair_matches(self.db), 0)

    def test_old_match_without_raw_ids_is_filled_in_from_its_replay(self):
        mh.store_matches(self.db, [self.record])
        self.db.delete_match_raw("1")  # vor dieser Version gespeichert
        decks = [{"main": MY_MAIN, "extra": MY_EXTRA}, {"main": [201, 201, 3000], "extra": OPP_EXTRA}]
        with self.db._connect() as con:
            con.execute("INSERT INTO replays (start, my_id, decks) VALUES (1000, 0, ?)", (json.dumps(decks),))
        self.db.learn_konami_alias(3000, "2001")
        self.assertEqual(mh.repair_matches(self.db), 1)
        self.assertEqual(self.opp(), 3)


def add(db, did, played_at, result, opp="", deck="Ryzeal", mode=mh.RANKED, first=None):
    record = mh.MatchRecord(str(did), played_at, mode, result, first, 0, 0, [], [], [], [], "", "live")
    db.add_matches([(record, deck, "#main", opp, "")])


class PeriodTest(unittest.TestCase):
    def test_period_start(self):
        import datetime
        at = lambda *args: datetime.datetime(*args).timestamp()  # noqa: E731
        night, day = at(2026, 10, 8, 3, 0), at(2026, 10, 8, 18, 30)
        self.assertEqual(period_start("today", day), at(2026, 10, 8, 5, 0))
        self.assertEqual(period_start("today", night), at(2026, 10, 7, 5, 0))  # nach Mitternacht: noch "gestern"
        self.assertEqual(period_start("season", day), at(2026, 10, 1))
        self.assertEqual(period_start("week", day), day - 7 * 86400)
        self.assertIsNone(period_start("all", day))

    def test_time_filter_opponents_and_day_summary(self):
        db = make_db()
        now = time.time()
        add(db, 1, now - 10 * 86400, mh.WIN, "Snake-Eye")  # vor 10 Tagen
        add(db, 2, now - 60, mh.LOSS, "Snake-Eye", first=True)
        add(db, 3, now - 50, mh.WIN, "Snake-Eye", first=False)
        add(db, 4, now - 40, mh.WIN, "Yubel")
        add(db, 5, now - 30, mh.WIN)  # Gegner unbekannt
        add(db, 6, now - 20, mh.LOSS, "Yubel", mode=mh.FREE)
        week = now - 7 * 86400
        self.assertEqual(db.win_stats(mode=mh.RANKED).matches, 5)
        self.assertEqual(db.win_stats(mode=mh.RANKED, since=week).matches, 4)
        self.assertEqual([m.did for m in db.matches(mode=mh.RANKED, since=week)], ["5", "4", "3", "2"])
        self.assertEqual(len(db.deck_win_stats(mh.RANKED, now + 1)), 0)
        opponents = db.opponent_stats(mode=mh.RANKED, since=week)
        self.assertEqual([(o.opp_name, o.stats.matches, o.stats.wins) for o in opponents],
                         [("Snake-Eye", 2, 1), ("Yubel", 1, 1)])
        self.assertEqual(summary(opponents[0].stats), "50 % · 1–1 · Erster 0 % · Zweiter 100 %")
        self.assertEqual(len(db.opponent_stats()), 2)  # alle Modi, alle Zeit: Yubel 2×
        start = period_start("today", now)
        db = make_db()
        add(db, 6, start - 60, mh.WIN)  # vor 5 Uhr: zählt zu gestern
        self.assertEqual(day_summary(db, mh.RANKED, start + 3600), "")
        add(db, 7, start + 60, mh.WIN)
        add(db, 8, start + 120, mh.LOSS, mode=mh.FREE)
        self.assertEqual(day_summary(db, mh.RANKED, start + 3600), "Heute 1–0")
        self.assertEqual(day_summary(db, None, start + 3600), "Heute 1–1")
        self.assertEqual(day_summary(make_db(), mh.RANKED, now), "")

    def test_trend_is_running_win_rate_oldest_first(self):
        db = make_db()
        results = [mh.WIN, mh.LOSS] * 6 + [mh.WIN, mh.WIN]  # 14 Matches, das älteste zuerst
        for i, result in enumerate(results):
            add(db, i, 1000 + i, result)
        points = trend(db.matches())
        self.assertEqual([m.did for m, _ in points][:3], ["0", "1", "2"])
        self.assertEqual([round(rate, 2) for _, rate in points[:3]], [1.0, 0.5, 0.67])
        self.assertEqual(points[-1][1], 8 / 14)  # alle Matches: wie die Kachel GESAMT


class OldTableTest(unittest.TestCase):
    def test_table_of_first_version_is_extended(self):
        import sqlite3
        path = os.path.join(tempfile.mkdtemp(), "stats.db")
        with sqlite3.connect(path) as con:
            con.execute("""CREATE TABLE matches (did TEXT PRIMARY KEY, played_at REAL, mode INTEGER, result INTEGER,
                           first INTEGER, turns INTEGER, finish INTEGER, deck_name TEXT, deck_code TEXT,
                           opp_name TEXT, opp_code TEXT, added_at REAL)""")
            con.execute("INSERT INTO matches VALUES ('1', 100, 3, 1, 1, 2, 1, 'Ryzeal', '#main', 'Snake-Eye', '', 5)")
        con.close()
        db = CardStatsDB(path, base_path=None, fetch=lambda ids: {})
        self.assertEqual(db.match_sources(["1"]), {"1": "history"})
        record = mh.MatchRecord("2", 200, 3, mh.LOSS, False, 0, 0, [], [], [], [], "Ryzeal Mitsu", "live")
        db.add_matches([(record, "Ryzeal", "#main", "", "")])
        latest, old = db.matches()
        self.assertEqual((latest.did, latest.md_deck, latest.first), ("2", "Ryzeal Mitsu", False))
        self.assertEqual((old.did, old.md_deck, old.opp_name, old.coin), ("1", "", "Snake-Eye", None))
        self.assertEqual(latest.coin, None)

    def test_indexes_are_added_to_an_existing_database(self):
        import sqlite3
        path = os.path.join(tempfile.mkdtemp(), "stats.db")
        CardStatsDB(path, base_path=None, fetch=lambda ids: {})
        with sqlite3.connect(path) as con:
            con.execute("DROP INDEX matches_by_deck")
            con.execute("DROP INDEX matches_by_time")
        con.close()
        CardStatsDB(path, base_path=None, fetch=lambda ids: {})
        with sqlite3.connect(path) as con:
            names = {row[1] for row in con.execute("PRAGMA index_list(matches)")}
        con.close()
        self.assertLessEqual({"matches_by_deck", "matches_by_time"}, names)

    def test_md_decks_are_only_written_when_changed(self):
        from card_stats import MdDeck
        db = CardStatsDB(os.path.join(tempfile.mkdtemp(), "stats.db"), base_path=None, fetch=lambda ids: {})

        def seen():
            with db._connect() as con:
                return con.execute("SELECT seen_at FROM md_decks WHERE deck_id = '13'").fetchone()[0]
        deck = MdDeck("13", "Ryzeal", [1, 2], [3])
        db.remember_md_decks([deck])
        first = seen()
        with mock.patch("card_stats.time.time", return_value=first + 100):
            db.remember_md_decks([deck])
            self.assertEqual(seen(), first)  # unverändert: nichts geschrieben
            db.remember_md_decks([deck._replace(main=[1, 2, 2])])
            self.assertEqual(seen(), first + 100)
        self.assertEqual(db.md_deck("13").main, [1, 2, 2])


class FakeIl2Cpp:
    NAMES = {0x10: "Dictionary`2", 0x20: "List`1", 0x30: "String", 0x40: "Int64", 0x50: "Boolean", 0x60: "ClientWork"}
    FIELDS = {0x10: {"_entries": 0x18, "_count": 0x20}, 0x20: {"_items": 0x10, "_size": 0x18}, 0x60: {"s_data": 0}}

    def __init__(self, reader):
        self.r = reader

    def class_name(self, klass):
        return self.NAMES[klass]

    def fields(self, klass):
        return self.FIELDS[klass]

    def field(self, obj, name):
        return self.FIELDS[self.r.u64(obj)][name]


class FakeHeap:
    """Legt .NET-Objekte (Dictionary<string, object>, List, String, Int64, Boolean) im FakeReader an."""

    def __init__(self, reader):
        self.r, self.next = reader, 0x10000

    def alloc(self, data: bytes) -> int:
        addr, self.next = self.next, self.next + (len(data) + 0x1F) // 0x10 * 0x10 + 0x10
        self.r.put(addr, data)
        return addr

    def obj(self, value) -> int:
        if isinstance(value, bool):
            return self.alloc(struct.pack("<QQ?", 0x50, 0, value))
        if isinstance(value, int):
            return self.alloc(struct.pack("<QQq", 0x40, 0, value))
        if isinstance(value, str):
            return self.alloc(struct.pack("<QQi", 0x30, 0, len(value)) + value.encode("utf-16-le"))
        if isinstance(value, list):
            items = self.alloc(bytes(md_memory.ARRAY_DATA) + b"".join(struct.pack("<Q", self.obj(v)) for v in value))
            return self.alloc(struct.pack("<QQQi", 0x20, 0, items, len(value)))
        if isinstance(value, dict):
            entries = [(0, -1, self.obj(k), self.obj(v)) for k, v in value.items()]
            entries.insert(1, (-1, -1, 0, 0))  # gelöschter Eintrag
            data = bytes(md_memory.ARRAY_DATA) + b"".join(struct.pack("<iiQQ", *e) for e in entries)
            # Klasse, Monitor, _buckets (+0x10), _entries (+0x18), _count (+0x20)
            return self.alloc(struct.pack("<QQQQi", 0x10, 0, 0, self.alloc(data), len(entries)))
        raise TypeError(value)


class ClientWorkTest(unittest.TestCase):
    def test_reads_nested_server_data(self):
        r = FakeReader()
        heap = FakeHeap(r)
        history = {"58": {"1": {"did": 7709189150730376408, "res": 1, "invalid": False, "date": "10 4 2026",
                                "deck": [{"Main": {"CardIds": [9279, 12950]}}]}}}
        root = heap.obj({"DuelHistory": history, "User": {"name": "Raijn"}})
        r.put(0x60, struct.pack("<Q", 0x60))                                   # Klasse ClientWork
        r.put(0x60 + md_memory.CLASS_STATIC_FIELDS, struct.pack("<Q", 0x70))   # → statische Felder
        r.put(0x70, struct.pack("<Q", root))                                   # s_data
        memory = md_memory.DeckEditorMemory(r, FakeIl2Cpp(r))
        memory.client_work_klass = 0x60
        self.assertEqual(memory.client_work("DuelHistory"), history)
        self.assertEqual(memory.client_work("User", "name"), "Raijn")
        self.assertIsNone(memory.client_work("Fehlt"))


class CoinTossTest(unittest.TestCase):
    def test_coin_toss_and_who_goes_first(self):
        # (Münzwurf gewonnen?, selbst angefangen?) – beide Fälle live gesehen:
        # Münzwurf verloren (Gegner = Spieler 0 wählt), Gegner fängt an → Zweiter
        self.assertEqual(mh.coin_toss({"myid": 1, "choice": 0, "pvp_choice": {"choice": 1}})[:2], (False, False))
        # Münzwurf gewonnen, selbst "Erster" gewählt
        self.assertEqual(mh.coin_toss({"myid": 1, "choice": 1, "pvp_choice": {"choice": 0, "cnt": 0}})[:2],
                         (True, True))
        # Als Spieler 0 gewonnen und "Erster" gewählt: pvp_choice gilt aus eigener Sicht
        self.assertEqual(mh.coin_toss({"myid": 0, "choice": 0, "pvp_choice": {"choice": 0, "cnt": 0}})[:2],
                         (True, True))
        self.assertEqual(mh.coin_toss({"myid": 0, "choice": 1, "pvp_choice": {"choice": 1, "cnt": 5}})[:2],
                         (False, False))
        # Noch nicht gewählt: Münzwurf schon bekannt; kein Münzwurf bzw. kein Duell
        self.assertEqual(mh.coin_toss({"myid": 1, "choice": 0})[:2], (False, None))
        self.assertIsNone(mh.coin_toss({"myid": 1}))
        self.assertIsNone(mh.coin_toss(None))

    def test_duel_settings_before_the_duel(self):
        # Wie live gelesen (Münzwurf verloren, Gegner fängt an): Duell-Einstellungen mit FirstPlayer und eigenem Deck
        toss = mh.coin_toss(setup(did=79, me=1, chooser=0, first=0))
        self.assertEqual(toss, mh.CoinToss(False, False, "79", MY_MAIN, MY_EXTRA))
        # Münzwurf gewonnen und selbst gewählt: steht nur hier (kein pvp_choice)
        self.assertEqual(mh.coin_toss(setup(did=80, me=1, chooser=1, first=1))[:3], (True, True, "80"))
        self.assertEqual(mh.coin_toss(setup(did=81, me=0, chooser=0, first=1))[:3], (True, False, "81"))

    def test_coin_stats_and_streak(self):
        db = make_db()
        coins = [(1, True, mh.WIN), (2, True, mh.LOSS), (3, False, mh.WIN), (4, False, mh.LOSS), (5, None, mh.WIN),
                 (6, False, mh.LOSS)]
        db.add_matches([(mh.MatchRecord(str(did), did, mh.RANKED, result, None, 0, 0, [], [], [], [], "", "live",
                                        coin), "", "", "", "") for did, coin, result in coins])
        stats = db.win_stats()
        self.assertEqual((stats.coin_won, stats.coin_won_wins, stats.coin_lost, stats.coin_lost_wins), (2, 1, 3, 1))
        matches = db.matches()
        self.assertEqual([m.coin for m in matches], [False, None, False, False, True, True])
        streak = coin_streak(matches)  # das unbekannte Match dazwischen unterbricht die Serie nicht
        self.assertEqual(streak, (False, 3))
        self.assertEqual(coin_note(stats, streak), "Münzwurf zuletzt 3× in Folge verloren")
        self.assertEqual(coin_note(stats, (True, 1)), "")  # keine Serie
        self.assertIsNone(coin_streak([]))
        self.assertEqual(coin_note(make_db().win_stats(), None), "")  # gar keine Matches


class FakeMemory:
    """ClientWork als dict; merkt sich, was gelesen wurde."""

    def __init__(self, views, data):
        self.views, self.data, self.reads = views, data, []

    def open_views(self):
        return self.views

    card_view = False

    def card_view_open(self):
        return self.card_view

    def client_work(self, *path):
        self.reads.append("/".join(path))
        node = self.data
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        return node


def setup(did, me, chooser, first):
    """ClientWork["Duel"] kurz vor dem Duell (Duell-Einstellungen, wie live gelesen)."""
    decks = [deck([], []), deck([], [])]
    decks[me] = deck(MY_MAIN, MY_EXTRA)
    return {"Choice": chooser, "Deck": decks, "FirstPlayer": first, "GameMode": 3, "MyID": me, "did": did,
            "name": ["Gegner", "Raijn"]}


def duel_result(did, result):
    return {"mode": mh.RANKED, "replayButton": {"did": did}, "resultInfo": {"result": result}}


class MatchWatcherTest(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.memory = FakeMemory(["HomeViewController"], {"Deck": {"maindeck_id": 13, "list": {
            "13": {"name": "Ryzeal Mitsu"}, "14": {"name": "Snake-Eye"}}}})
        self.new = []
        self.watcher = mh.MatchWatcher(lambda: self.db, self.new.append, connected=lambda: True,
                                       memory=lambda: self.memory, clock=lambda: 1000.0)

    def step(self, views, **data):
        self.memory.views = views
        self.memory.data.update(data)
        self.memory.reads.clear()
        return self.watcher.check()

    def test_history_completing_live_match_reports_update_once(self):
        now = time.time()
        live = mh.MatchRecord("5", now - 60, mh.RANKED, mh.WIN, True, 0, 0, [], [], [], [], "", "live", False)
        mh.store_matches(self.db, [live])
        updated = []
        history = mh.parse_history({"58": {"5": entry(5, now - 60, mh.WIN)}})
        self.assertEqual(mh.store_matches(self.db, history, updated=updated), [])  # nicht neu …
        self.assertEqual([r.did for r in updated], ["5"])  # … aber ergänzt
        calls = []
        self.watcher.on_updated = lambda: calls.append(1)
        self.db.add_matches([(r, "", "", "", "") for r in [live._replace(did="6", played_at=now - 30)]])
        self.memory.data["DuelHistory"] = {"58": {"6": entry(6, now - 30, mh.WIN)}}
        self.step(["HomeViewController", mh.HISTORY_VIEW])
        self.assertEqual(calls, [1])
        self.step(["HomeViewController", mh.HISTORY_VIEW])  # nichts mehr zu ergänzen
        self.assertEqual((calls, self.new), ([1], []))

    def test_history_is_read_every_pass_while_open_and_once_on_leaving(self):
        menu = ["HomeViewController"]
        updated = []
        self.watcher.on_updated = lambda: updated.append(1)
        self.step(menu)  # Start: nichts da
        self.step(menu + [mh.HISTORY_VIEW], DuelHistory={})  # Server hat noch nicht geantwortet
        self.assertEqual(self.new, [])
        self.step(menu + [mh.HISTORY_VIEW], DuelHistory={"58": {"1": entry_(91, 500, mh.WIN)}})
        self.assertEqual(len(self.db.matches()), 1)
        with mock.patch.object(self.db, "add_matches") as add:  # dieselben Daten: nichts zu schreiben
            self.step(menu + [mh.HISTORY_VIEW])
            self.step(menu)  # Verlassen: liest noch einmal
            add.assert_not_called()
        self.assertEqual((len(self.new), updated), (1, []))
        self.step(menu + [mh.HISTORY_VIEW], DuelHistory={"58": {"1": entry_(91, 500, mh.WIN)}})
        self.step(menu, DuelHistory={"58": {"1": entry_(91, 500, mh.WIN), "2": entry_(92, 600, mh.LOSS)}})
        self.assertEqual(len(self.db.matches()), 2)  # beim Verlassen übernommen

    def test_unfinished_decks_are_repaired_on_the_first_pass(self):
        record = mh.MatchRecord("1", 1000.0, mh.RANKED, mh.WIN, True, 5, 1, [], [], [3000], [])
        mh.store_matches(self.db, [record])
        self.db.learn_konami_alias(3000, "2001")
        updated = []
        self.watcher.on_updated = lambda: updated.append(1)
        self.step(["HomeViewController"])
        self.step(["HomeViewController"])
        self.assertEqual((updated, self.db.match_raw()), ([1], []))

    def test_nothing_is_read_below_the_duel_except_on_the_result_screen(self):
        menu = ["HomeViewController"]
        self.step(menu)
        self.step(menu + ["DuelClient", "DuelMenuViewController"], DuelResult=duel_result(5, mh.WIN))
        self.assertEqual((self.memory.reads, self.new), ([], []))
        self.step(menu)  # zurück im Menü: trotzdem erfasst
        self.assertEqual(len(self.new), 1)
        self.step(menu + ["DuelClient", mh.RESULT_VIEW], DuelResult=duel_result(6, mh.WIN))
        self.assertEqual(len(self.new), 2)

    def test_result_found_at_start_gets_no_deck(self):
        self.db.remember_md_decks(mh.md_decks({"13": {"m": {"ids": MY_MAIN}}}, {"13": {"name": "Heute gewählt"}}))
        self.step(["HomeViewController"], DuelResult=duel_result(80, mh.WIN))
        match, = self.db.matches()
        self.assertEqual((match.deck_name, match.deck_code, match.md_deck), ("", "", ""))

    def test_history_is_not_read_when_leaving_into_a_duel(self):
        menu = ["HomeViewController"]
        self.step(menu)
        self.step(menu + [mh.HISTORY_VIEW], DuelHistory={})
        self.step(menu + ["DuelClient"], DuelHistory={"58": {"1": entry_(91, 500, mh.WIN)}})
        self.assertEqual((self.memory.reads, self.db.matches()), ([], []))

    def test_persistent_read_error_is_logged_once(self):
        self.watcher._wake = mock.Mock()
        self.watcher._stop = mock.Mock(is_set=mock.Mock(side_effect=[False, False, False, True]))
        with mock.patch.object(self.watcher, "check", side_effect=RuntimeError("MD lädt")), \
                mock.patch("debug_log._last_seen", {}), \
                self.assertLogs("md_importer", "INFO") as logs:
            self.watcher._run()
        self.assertEqual(logs.output, ["INFO:md_importer:[MATCHES] nicht gelesen: MD lädt"])

    def test_deck_from_deck_selection_first_from_coin_toss_result_from_result_screen(self):
        menu = ["HomeViewController", "ColosseumViewController"]
        self.assertEqual(self.step(menu), 0)
        # Deck-Auswahl: Decks werden mit ID gemerkt (auch über einen Neustart hinweg – Datenbank)
        self.step(menu + ["DeckSelectViewController2"], DeckList={
            "13": {"m": {"ids": MY_MAIN}, "e": {"ids": MY_EXTRA}}, "14": {"m": {"ids": OPP_MAIN}, "e": {"ids": []}}})
        self.assertEqual(self.db.md_deck("13").name, "Ryzeal Mitsu")
        # Münzwurf verloren, Gegner fängt an
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 0, "pvp_choice": {"choice": 1}})
        # Im Duell: nur die Menüs, keine Daten
        self.step(menu + ["DuelClient"], Duel={"myid": 1, "choice": 0})
        self.assertEqual(self.memory.reads, [])
        # Ergebnis-Bildschirm: Daten kommen erst etwas später
        self.assertEqual(self.step(menu + [mh.RESULT_VIEW]), 0)
        self.assertEqual(self.step(menu + [mh.RESULT_VIEW], DuelResult=duel_result(77, mh.WIN)), 1)
        match = self.new[0][0]
        self.assertEqual((match.did, match.result, match.coin, match.first, match.md_deck, match.source),
                         ("77", mh.WIN, False, False, "Ryzeal Mitsu", "live"))
        entry, = self.db.matches()
        self.assertEqual((entry.deck_name, entry.opp_name, entry.played_at, entry.coin),
                         ("Ryzeal / Mitsurugi", "", 1000.0, False))
        # Die Match History ergänzt den Eintrag, der Münzwurf bleibt
        history = {"58": {"1": entry_(77, 500, mh.WIN, first_player=0, turn=4)}}
        self.step(menu + [mh.HISTORY_VIEW], DuelHistory=history)
        entry, = self.db.matches()
        self.assertEqual((entry.turns, entry.opp_name, entry.coin), (4, "Snake-Eye", False))
        self.assertEqual(self.step(menu), 0)  # dasselbe Ergebnis zählt nur einmal

    def test_view_above_the_editor_covers_it_after_one_pass(self):
        editor = ["HomeViewController", mh.EDITOR_VIEW]
        self.step(editor)
        self.assertFalse(self.watcher.editor_covered)
        with mock.patch.object(mh, "dlog") as log:
            self.step(editor + ["CardInfoViewController"])  # unbekannte View oben: ein Durchgang genügt
            self.assertTrue(self.watcher.editor_covered)
            self.step(editor + ["CardInfoViewController"])
        log.assert_called_once()
        self.assertIn("CardInfoViewController", log.call_args.args[0])
        self.step(editor)
        self.assertFalse(self.watcher.editor_covered)
        self.step(["HomeViewController"])  # kein Editor: nichts verdeckt
        self.assertFalse(self.watcher.editor_covered)
        self.assertLessEqual(mh.FAST_INTERVAL + 0.3, 0.55)  # + Fokus-Schleife (300 ms)

    def test_reshown_overlay_wakes_the_slow_wait_so_the_next_card_view_hides_it_fast(self):
        """Nach dem Ausblenden wartet der Thread CHECK_INTERVAL; das Wiederzeigen muss ihn wecken (3 Zyklen)."""
        editor = ["HomeViewController", mh.EDITOR_VIEW]
        self.memory.views = editor
        self.memory.card_view = False
        self.watcher.enabled = True
        stop = threading.Event()
        shown = [True]
        hide_delays, show_delays = [], []

        def focus_loop():  # wie Overlay._check_window_focus: alle 20 ms sichtbar = nicht verdeckt
            while not stop.wait(0.02):
                shown[0] = not self.watcher.editor_covered
                self.watcher.fast = shown[0] or self.watcher.editor_covered  # wie Overlay

        with mock.patch.object(mh, "FAST_INTERVAL", 0.02), mock.patch.object(mh, "CHECK_INTERVAL", 1.0), \
                mock.patch.object(mh, "dlog"):
            threading.Thread(target=focus_loop, daemon=True).start()
            self.watcher.start()
            time.sleep(0.1)
            for _ in range(3):
                self.memory.card_view = True
                opened = time.monotonic()
                while shown[0] and time.monotonic() - opened < 2:
                    time.sleep(0.005)
                hide_delays.append(time.monotonic() - opened)
                self.memory.card_view = False
                closed = time.monotonic()
                while not shown[0] and time.monotonic() - closed < 4:
                    time.sleep(0.005)
                show_delays.append(time.monotonic() - closed)
                time.sleep(0.05)  # kurz nach dem Wiederzeigen öffnet der Nutzer die nächste Karte
            stop.set()
            self.watcher.stop()
        self.assertLess(max(hide_delays), 0.5, hide_delays)
        self.assertLess(max(show_delays), 0.5, show_delays)

    def test_card_view_in_the_editor_covers_it_and_is_logged_per_change(self):
        editor = ["HomeViewController", mh.EDITOR_VIEW]
        self.step(editor)
        self.memory.card_view = True
        with mock.patch.object(mh, "dlog") as log:
            self.step(editor)
            self.step(editor)
            self.assertTrue(self.watcher.editor_covered)
            self.memory.card_view = False
            self.step(editor)
        self.assertEqual([c.args[0] for c in log.call_args_list],
                         ["[MATCHES] Kartenansicht offen", "[MATCHES] Kartenansicht zu"])
        self.assertFalse(self.watcher.editor_covered)

    def test_unreadable_card_view_counts_as_closed_and_is_logged_once(self):
        editor = ["HomeViewController", mh.EDITOR_VIEW]
        self.memory.card_view_open = mock.Mock(side_effect=KeyError("mainViewActivated"))
        with mock.patch.object(mh, "dlog_changed") as log:
            self.step(editor)
            self.step(editor)
        self.assertFalse(self.watcher.editor_covered)
        self.assertEqual([c.args[1] for c in log.call_args_list], ["[MATCHES] Kartenansicht nicht lesbar: "
                                                                  "KeyError('mainViewActivated')"] * 2)

    def test_fast_interval_is_not_used_in_a_duel(self):
        waits = []
        self.watcher._wake = mock.Mock(wait=waits.append)
        self.watcher._stop = mock.Mock(is_set=lambda: len(waits) > 1)
        self.watcher.fast = True
        self.memory.views = ["HomeViewController", "DuelClient"]
        self.watcher.check()
        self.watcher._run()
        self.assertEqual(waits[0], mh.CHECK_INTERVAL)  # im Duell nicht öfter als sonst lesen

    def test_logs_windows_above_the_duel_once_per_change(self):
        menu = ["HomeViewController", "ColosseumViewController"]
        with mock.patch.object(mh, "dlog") as log:
            self.step(menu + ["DuelClient"])                        # gewöhnliches Duell: nichts
            self.step(menu + ["DuelClient", "DuelMenuViewController"])
            self.step(menu + ["DuelClient", "DuelMenuViewController"])  # unverändert: kein zweiter Eintrag
            self.step(["HomeViewController", "ColosseumHistoryViewController", "DuelClient"])  # Replay: nichts
        log.assert_called_once()
        self.assertIn("DuelMenuViewController", log.call_args.args[0])

    def test_network_error_pauses_card_lookup_for_ten_minutes_but_matches_are_stored(self):
        now = [1000.0]
        self.watcher.clock = lambda: now[0]
        self.db.ensure = mock.Mock(side_effect=OSError("kein Netz"))
        history = {"58": {"1": entry_(91, 500, mh.WIN)}}
        self.step(["HomeViewController", mh.HISTORY_VIEW], DuelHistory=history)
        self.assertEqual(self.db.ensure.call_count, 1)             # zweites Deck (Gegner) wird gar nicht erst versucht
        self.assertEqual(len(self.db.matches()), 1)                # gespeichert wurde trotzdem
        self.step(["HomeViewController"])
        now[0] += 599
        history["58"]["2"] = entry_(92, 600, mh.LOSS)
        self.step(["HomeViewController", mh.HISTORY_VIEW], DuelHistory=history)
        self.assertEqual(self.db.ensure.call_count, 1)             # noch in der Pause
        self.assertEqual(len(self.db.matches()), 2)
        self.step(["HomeViewController"])
        now[0] += 2
        history["58"]["3"] = entry_(93, 700, mh.WIN)
        self.step(["HomeViewController", mh.HISTORY_VIEW], DuelHistory=history)
        self.assertEqual(self.db.ensure.call_count, 2)             # nach 10 Minuten wieder ein Versuch

    def test_coin_toss_survives_a_failed_save(self):
        menu = ["HomeViewController"]
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 1, "pvp_choice": {"choice": 0}})
        self.step(menu + ["DuelClient"], Duel={})
        self.memory.data.pop("Duel")
        with mock.patch.object(mh, "store_matches", side_effect=OSError("database is locked")):
            with self.assertRaises(OSError):
                self.step(menu + [mh.RESULT_VIEW], DuelResult=duel_result(95, mh.WIN))
        self.assertEqual(self.step(menu + [mh.RESULT_VIEW]), 1)    # nächster Durchgang speichert
        match = self.new[0][0]
        self.assertEqual((match.coin, match.first), (True, True))  # Münzwurf-Info ging nicht verloren

    def test_choice_read_after_the_coin_toss_result(self):
        menu = ["HomeViewController"]
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 1})  # gewonnen, wählt noch
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 1, "pvp_choice": {"choice": 0}})
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 1, "pvp_choice": {}})  # Wahl schon weg
        self.step(menu + ["DuelClient"], Duel={})
        self.memory.data.pop("Duel")
        self.step(menu + [mh.RESULT_VIEW], DuelResult=duel_result(78, mh.LOSS))
        match = self.new[0][0]
        self.assertEqual((match.coin, match.first), (True, True))

    def test_choice_of_an_aborted_duel_is_not_reused(self):
        now = [1000.0]
        self.watcher.clock = lambda: now[0]
        menu = ["HomeViewController"]
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 1, "pvp_choice": {"choice": 0}})
        self.step(menu + ["DuelClient"], Duel={})  # Duell bricht ab, kein Ergebnis-Bildschirm
        now[0] += 600
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 1})  # neues Duell, Wahl nicht lesbar
        self.memory.data.pop("Duel")
        self.step(menu + [mh.RESULT_VIEW], DuelResult=duel_result(81, mh.WIN))
        self.assertEqual((self.new[0][0].coin, self.new[0][0].first), (True, None))

    def test_duel_settings_give_first_player_and_deck_without_deck_selection(self):
        menu = ["HomeViewController"]
        self.step(menu)
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel={"myid": 1, "choice": 1})  # gewonnen, eigene Wahl unsichtbar
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel=setup(did=79, me=1, chooser=1, first=0))  # Zweiter gewählt
        self.step(menu + ["DuelClient"])
        self.step(menu + [mh.RESULT_VIEW], Duel={"name": ["Gegner", "Raijn"], "result": 1},
                  DuelResult=duel_result(79, mh.WIN))
        match = self.new[0][0]
        self.assertEqual((match.coin, match.first, match.my_main), (True, False, MY_MAIN))
        entry, = self.db.matches()
        self.assertEqual(entry.deck_name, "Ryzeal / Mitsurugi")  # Deck nie in der Deck-Auswahl angesehen

    def test_coin_toss_of_another_duel_is_not_used(self):
        menu = ["HomeViewController"]
        self.step(menu + [mh.COIN_TOSS_VIEW], Duel=setup(did=90, me=1, chooser=1, first=1))
        self.step(menu + ["DuelClient"])
        self.step(menu + [mh.RESULT_VIEW], DuelResult=duel_result(91, mh.WIN))  # anderes Duell
        self.assertEqual((self.new[0][0].coin, self.new[0][0].first), (None, None))

    def test_old_duel_data_at_start_is_not_used_for_the_coin_toss(self):
        self.step(["HomeViewController"], DuelResult=duel_result(80, mh.WIN),
                  Duel={"myid": 1, "choice": 1, "pvp_choice": {"choice": 1}})
        match = self.new[0][0]
        self.assertEqual((match.coin, match.first), (None, None))

    def test_coin_toss_screen_is_checked_more_often(self):
        waits = []

        self.watcher._wake = mock.Mock(wait=waits.append)
        self.watcher._stop = mock.Mock(is_set=lambda: len(waits) > 2)
        self.memory.views = ["HomeViewController", mh.COIN_TOSS_VIEW]
        self.watcher._run()
        self.assertEqual(waits, [mh.CHECK_INTERVAL, mh.COIN_TOSS_INTERVAL, mh.COIN_TOSS_INTERVAL])

    def test_match_history_completes_live_entry_without_counting_it_again(self):
        menu = ["HomeViewController"]
        self.step(menu, DuelResult=duel_result(77, mh.LOSS))  # beim Start: letztes Ergebnis
        self.assertEqual(len(self.new), 1)
        history = {"58": {"1": entry(77, 500, mh.LOSS, first_player=0, turn=4)}}
        self.assertEqual(self.step(menu + [mh.HISTORY_VIEW], DuelHistory=history), 0)
        match, = self.db.matches()
        self.assertEqual((match.first, match.turns, match.opp_name, match.played_at), (False, 4, "Snake-Eye", 500))
        self.assertEqual(len(self.new), 1)

    def test_same_duel_live_and_in_history_at_start_counts_once(self):
        self.memory.data["DeckList"] = {"13": {"m": {"ids": MY_MAIN}, "e": {"ids": MY_EXTRA}}}
        history = {"58": {"1": entry(77, 500, mh.LOSS, first_player=0, turn=4)}}
        self.assertEqual(self.step(["HomeViewController"], DuelResult=duel_result(77, mh.LOSS),
                                   DuelHistory=history), 1)
        match, = self.db.matches()
        self.assertEqual((match.turns, match.md_deck, match.opp_name), (4, "", "Snake-Eye"))  # Start: ohne Deck

    def test_nothing_without_memory_mode(self):
        self.watcher.enabled = False
        self.assertEqual(self.watcher.check(), 0)
        self.assertEqual(self.memory.reads, [])


@unittest.skipUnless(HAS_TK, "kein Tk")
class WinratePanelTest(unittest.TestCase):
    def setUp(self):
        from winrate_panel import WinratePanel
        self.root = tk.Tk()
        self.root.withdraw()
        self.db = make_db()
        now = time.time()
        mh.store_matches(self.db, mh.parse_history({"58": {
            "1": entry(1, now - 30, mh.WIN), "2": entry(2, now - 20, mh.LOSS, first_player=0),
            "3": entry(3, now - 10, mh.WIN, mode=1)}}))
        self.settings, self.opened = {}, []
        self.panel = WinratePanel(self.root, self.db, self.settings, lambda: None,
                                  on_open=lambda *a: self.opened.append(a), on_close=lambda: None, tracking=True)

    def tearDown(self):
        self.panel.close()
        self.root.destroy()

    def texts(self, widget):
        """Texte aller Labels, Zeilen und Tabellen darin."""
        result = []
        for child in widget.winfo_children():
            if isinstance(child, tk.Label):
                result.append(child.cget("text"))
            elif hasattr(child, "texts"):  # CardRow, Table
                result += child.texts()
            result += self.texts(child)
        return result

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.01)

    def bar(self, key):
        value, record, _ = self.panel.bars.values[key]
        return value.cget("text"), record.cget("text")

    def test_more_matches_button(self):
        now = time.time()
        self.db.add_matches([(mh.MatchRecord(str(100 + i), now - 1000 + i, mh.RANKED, mh.WIN, True, 0, 0, [], [],
                                             [], [], "", "live", False), "Ryzeal", "#main", "", "")
                             for i in range(43)])  # 45 Ranked mit den 2 aus setUp
        self.panel._set_list("matches")

        def state():
            return len(self.panel.rows), [t for t in self.texts(self.panel.inner) if "weitere" in t]
        self.panel.refresh()
        self.assertEqual(state(), (20, ["20 weitere (noch 25)"]))
        self.assertEqual(self.panel.list_segment.labels["matches"], "Matches 45")
        self.panel.more_btn.invoke()
        self.assertEqual(state(), (40, ["5 weitere (noch 5)"]))
        self.panel.more_btn.invoke()
        self.assertEqual(state(), (45, []))
        self.panel._set_mode("all")
        self.assertEqual(self.panel.match_limit, 20)

    def test_pending_live_match_shows_hint(self):
        record = mh.MatchRecord("77", time.time() + 5, mh.RANKED, mh.LOSS, False, 0, 0, [], [], [], [], "", "live",
                                False)
        self.db.add_matches([(record, "", "#main", "", "")])
        self.panel._pending = self.db.unconfirmed_dids()
        match = next(m for m in self.db.matches(None, None, 5) if m.did == "77")
        texts = self.panel._match_row(match).texts()
        self.assertIn("Details folgen", texts)
        self.assertTrue(any(t.endswith("Münze verloren, Match History öffnen") for t in texts), texts)
        old = next(m for m in self.db.matches(None, None, 5) if m.did != "77")  # aus der History: kein Hinweis
        texts = self.panel._match_row(old).texts()
        self.assertFalse(any("Match History öffnen" in t or t == "Details folgen" for t in texts))

    def test_replay_button_full_size(self):
        from rounded_button import RoundedButton
        match = self.db.matches(None, None, 5)[0]
        self.panel._replay_by_match = {match.did: 1}
        row = self.panel._match_row(match)
        row.pack()
        self.root.update()
        button = row.button
        self.assertIsInstance(button, RoundedButton)
        self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth())
        self.assertGreaterEqual(button.winfo_height(), button.winfo_reqheight())

    def test_coin_toss_line_and_match_details(self):
        self.assertIn("nicht erfasst", self.panel.coin_label.cget("text"))  # Matches aus der Match History
        self.assertEqual(self.bar("coin_won"), ("–", "keine Matches"))
        for did in ("8", "9"):
            record = mh.MatchRecord(did, time.time() + int(did), mh.RANKED, mh.WIN if did == "9" else mh.LOSS,
                                    False, 0, 0, [], [], [], [], "", "live", False)
            self.db.add_matches([(record, "Ryzeal / Mitsurugi", "#main", "", "")])
        self.panel._set_list("matches")
        self.panel.refresh()
        self.assertEqual(self.bar("coin_won"), ("–", "keine Matches"))
        self.assertEqual(self.bar("coin_lost"), ("50 %", "1–1"))
        self.assertEqual(self.panel.coin_label.cget("text"),
                         "Münzwurf 0 von 2 Mal gewonnen (0 %). Zuletzt 2× in Folge verloren")
        self.assertTrue(any("Münze verloren" in text for text in self.texts(self.panel.inner)))

    def test_ranked_rates_decks_and_matches(self):
        self.pump(0.6)  # die Zahl zählt hoch
        self.assertEqual((self.panel.hero.value.cget("text"), self.panel.hero.summary),
                         ("50 %", "1 Sieg, 1 Niederlage"))
        self.assertRegex(self.panel.note.get(), r"^2 Matches, zuletzt .+$")
        self.assertEqual((self.bar("first"), self.bar("second")), (("100 %", "1–0"), ("0 %", "0–1")))
        self.assertEqual(self.panel.info_label.winfo_manager(), "")  # nichts zu melden
        self.panel._set_list("decks")
        self.assertIn("Ryzeal / Mitsurugi", self.texts(self.panel.inner))
        self.panel._set_list("matches")
        texts = self.texts(self.panel.inner)
        self.assertIn("Ryzeal / Mitsurugi gegen Snake-Eye", texts)
        self.assertEqual((texts.count("S"), texts.count("N")), (1, 1))
        # Alle Modi
        self.panel.mode_segment.invoke("all")
        self.assertEqual(self.settings["WINRATE_MODE"], "all")
        self.assertEqual(self.panel.hero.summary, "2 Siege, 1 Niederlage")

    def test_deck_row_filters_and_button_clears_it(self):
        self.panel._set_list("decks")
        self.panel.rows[0].command()
        self.assertEqual(self.panel.selected, "Ryzeal / Mitsurugi")
        self.assertEqual(self.panel.filter_btn.winfo_manager(), "pack")
        self.panel.filter_btn.invoke()
        self.assertIsNone(self.panel.selected)
        self.assertEqual(self.panel.filter_btn.winfo_manager(), "")

    def test_opponent_table_fades_few_matches(self):
        texts = self.panel.table.texts()
        self.assertEqual(texts[:4], ["Bilanz", "Gesamt", "Erster", "Zweiter"])
        self.assertIn("Snake-Eye", texts)
        self.assertIn("Erst 2 von 5 Matches", self.panel.table.lines[0].faded)

    def test_period_trend_and_result_squares(self):
        self.panel.mode_segment.invoke("all")
        self.pump(0.8)
        self.assertEqual(self.panel.chart.winfo_manager(), "pack")
        chart = self.panel.chart
        chart._on_motion(mock.Mock(x=chart.winfo_width() - 5, y=20))
        tip = [chart.itemcget(i, "text") for i in chart.find_withtag("hover") if chart.type(i) == "text"]
        self.assertTrue(tip and tip[0].startswith("Sieg gegen Snake-Eye"), tip)
        self.assertEqual([m.did for m in self.panel.results.matches], ["1", "2", "3"])  # links das älteste
        # Zeitraum
        self.panel.period_segment.invoke("week")
        self.assertEqual(self.settings["WINRATE_PERIOD"], "week")
        mh.store_matches(self.db, mh.parse_history({"58": {"9": entry(9, time.time() - 30 * 86400, mh.WIN)}}))
        self.panel.refresh()
        self.assertEqual(self.panel.hero.summary, "2 Siege, 1 Niederlage")  # ohne das alte Match
        self.panel.period_segment.invoke("all")
        self.assertEqual(self.panel.hero.summary, "3 Siege, 1 Niederlage")

    def test_empty_period_shows_last_day_and_the_way_to_all_matches(self):
        db = make_db()
        old = time.time() - 40 * 86400
        mh.store_matches(db, mh.parse_history({"58": {
            "1": entry(1, old, mh.WIN), "2": entry(2, old - 60, mh.LOSS), "3": entry(3, old - 5 * 86400, mh.WIN)}}))
        self.panel.db = db
        self.panel.period_segment.invoke("week")
        self.assertEqual(self.panel.hero.line.cget("text"), "Diese Woche noch kein Match")
        self.assertIn("1 Sieg, 1 Niederlage", self.panel.hero.note.cget("text"))  # nur der letzte Spieltag
        self.assertEqual(len(self.panel.results.matches), 2)
        self.assertEqual(self.panel.details.winfo_manager(), "")
        self.panel.all_btn.invoke()
        self.assertEqual((self.panel.period, self.panel.all_btn.winfo_manager()), ("all", ""))
        self.assertEqual(self.panel.hero.summary, "2 Siege, 1 Niederlage")
        self.panel.db = make_db()  # noch gar nichts erfasst
        self.panel.refresh()
        self.assertEqual((self.panel.hero.line.cget("text"), self.panel.all_btn.winfo_manager()),
                         ("Noch keine Matches", ""))

    def test_show_deck_in_deck_window(self):
        self.panel._open(self.db.deck_win_stats(mh.RANKED)[0])
        name, code = self.opened[0]
        self.assertEqual(name, "Ryzeal / Mitsurugi")
        self.assertIn("#main", code)

    def replay_buttons(self):
        from rounded_button import RoundedButton
        found = []

        def walk(widget):
            for child in widget.winfo_children():
                if isinstance(child, RoundedButton) and child.cget("text") == "Replay":
                    found.append(child)
                walk(child)
        walk(self.panel.inner)
        return found

    def test_replay_button_in_match_row_opens_replay_only_from_the_button(self):
        from unittest import mock
        import duel_view
        import replay_recorder as rr
        from tests.test_replay import DUEL
        self.panel._set_list("matches")
        now = time.time()  # fünf Matches innerhalb von 30 Minuten: nur eins gehört zur Aufnahme
        mh.store_matches(self.db, mh.parse_history({"58": {
            "11": entry(11, now - 1500, mh.WIN), "12": entry(12, now - 1200, mh.LOSS),
            "13": entry(13, now - 900, mh.WIN)}}))
        self.panel.refresh()
        self.assertEqual([m.did for m in self.panel._shown_matches], ["2", "1", "13", "12", "11"])
        self.assertEqual(self.replay_buttons(), [])                    # noch kein Mitschnitt
        frames = [{"cards": [], "lp": {}, "turn": "", "phase": "", "t": 0}]
        start = int(self.panel._shown_matches[3].played_at) - 5       # kurz vor dem mittleren Match (did 12)
        self.db.save_replay(rr.replay_info({**DUEL, "time": start}), frames)
        self.panel.refresh()
        self.root.update()
        buttons = self.replay_buttons()
        self.assertEqual(len(buttons), 1)                              # nur das zugeordnete Match
        with mock.patch.object(duel_view.card_images, "download", return_value=0):
            self.panel.view_duel(2, replay=True)                       # Nachbar im Zeitfenster: keine Aufnahme
            self.assertIsNone(self.panel.duel.replay)
        with mock.patch.object(duel_view.card_images, "download", return_value=0):
            buttons[0].master.event_generate("<Button-1>", x=0, y=0)   # Klick auf die Zeile: nur die Decklisten
            self.root.update()
            duel = self.panel.duel
            self.assertEqual(duel.index, 3)
            self.assertIsNone(duel.replay)
            self.assertEqual(duel.controls.winfo_manager(), "")
            with mock.patch.object(self.panel, "view_duel", wraps=self.panel.view_duel) as view:
                buttons[0].event_generate("<ButtonPress-1>", x=0, y=0)
                buttons[0].event_generate("<ButtonRelease-1>", x=0, y=0)
            view.assert_called_once_with(3, replay=True)               # nicht zusätzlich der Zeilen-Klick
            self.assertIsNot(self.panel.duel, duel)
            self.assertIsNotNone(self.panel.duel.replay)
            self.assertEqual((self.panel.duel.mode, self.panel.duel.controls.winfo_manager()), ("replay", "pack"))

    def test_hint_without_memory_mode(self):
        self.panel.tracking = False
        self.panel.refresh()
        self.assertIn("Speicher lesen", self.panel.info_label.cget("text"))


class RefreshWinrateTest(unittest.TestCase):
    def test_refresh_winrate_redraws_open_winrate_and_matchup(self):
        from types import SimpleNamespace
        import extras_panel
        fake = SimpleNamespace(closed=False, winrate=mock.Mock(), matchup=mock.Mock(), _show_deck_winrate=mock.Mock())
        extras_panel.ExtrasPanel.refresh_winrate(fake)
        fake.winrate.refresh.assert_called_once()
        fake.matchup.refresh.assert_called_once()


if __name__ == "__main__":
    unittest.main()
