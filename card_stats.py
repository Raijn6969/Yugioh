"""
Lokale Mini-Datenbank für Karten-Stats (SQLite).

- md_card_stats_base.db: alle Karten (Text, Typ, Stufe, Archetyp) und die festen Starter-Einstufungen aus
  starter_list.json, wird mit der exe ausgeliefert (build_card_db.py erzeugt sie beim Bauen). Nur lesend –
  damit geht alles ab dem ersten Start offline.
- md_card_stats.db neben dem Programm: Karten, die neuer sind als die Grunddatenbank (einmalig online
  bei YGOPRODeck nachgeschlagen), Starter-Einstufungen aus den Guides von Master Duel Meta (im Deck-Fenster
  über Optionen nachgeladen), eigene Starter-/Handtrap-Korrekturen aus dem Deck-Fenster (haben Vorrang),
  der Verlauf der importierten Decks, die erfassten Duelle mit den gemerkten Decks aus Master Duel
  (match_history) und die Auswertung der Top-Listen je Archetyp (staple_analysis).

Ob eine Karte ein Starter bzw. eine Handtrap ist, wird aus dem gespeicherten Kartentext abgeleitet
(starter_rules, handtrap_rules).
"""

import json
import os
import re
import shutil
import sqlite3
import threading
import time
from contextlib import ExitStack, closing, contextmanager
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple
from urllib.request import pathname2url

from lazy_requests import requests

import db_backup
from app_paths import BUNDLE_DIR, DATA_DIR
from debug_log import dlog
from handtrap_rules import classify_handtrap
from starter_rules import EXTRA_FRAMES, RULES_VERSION, classify
from utils import YGOPRO_API_URL

DB_FILE = os.path.join(DATA_DIR, "md_card_stats.db")
BASE_DB_NAME = "md_card_stats_base.db"
BASE_DB_FILE = os.path.join(BUNDLE_DIR, BASE_DB_NAME)
BATCH = 50  # IDs pro Anfrage (YGOPRODeck erlaubt mehrere IDs, der Link bleibt kurz genug)
COLUMNS = "id, name, type, frame, race, level, archetype, desc"
HISTORY_MIN_COPIES = 3  # Archetyp zählt für den Deck-Namen ab so vielen Karten
ARCHETYPE_MIN_CARDS = 3   # so viele verschiedene Karten machen einen Archetyp zum Deck-Typ (siehe deck_archetypes)
NAMES_VERSION = "2"       # erhöhen, wenn sich die Namensregel (_describe) ändert: rename_decks läuft dann einmal
ARCHETYPES_MAX = 3        # höchstens so viele Deck-Typen (Mischdeck)
_recover_lock = threading.Lock()  # Match-, Review- und UI-Thread öffnen die Datenbank evtl. gleichzeitig
_checked: set = set()             # Pfade, deren Integrität in diesem Programmlauf schon geprüft wurde
recovery_notice: Optional[Tuple[str, Optional[str]]] = None  # (beiseitegelegte Datei, Datum der Sicherung)


class CardInfo(NamedTuple):
    cid: str
    name: str
    card_type: str   # z.B. "Effect Monster", "Spell Card"
    frame: str       # z.B. "effect", "spell", "fusion"
    race: str        # Monstertyp bzw. Zauber-/Fallenart ("Quick-Play", "Field" …)
    level: Optional[int]
    archetype: str
    desc: str


class StarterInfo(NamedTuple):
    starter: Optional[bool]  # None = unbekannt bzw. Extra Deck
    reason: str
    manual: bool              # True = von Hand im Extras-Menü gesetzt


class HandtrapInfo(NamedTuple):
    handtrap: Optional[bool]  # None = unbekannt bzw. Extra Deck
    reason: str
    manual: bool               # True = von Hand im Deck-Fenster gesetzt


class HistoryEntry(NamedTuple):
    id: int
    code: str            # Deck-Code wie kopiert (YDKE-Link oder .ydk-Text) → erneut importierbar
    name: str            # aus den Archetypen gebildet
    archetypes: str
    main: int
    extra: int
    imported_at: float
    times: int           # wie oft importiert
    result: str          # "ok" oder "Lücken"


class MatchEntry(NamedTuple):
    did: str
    played_at: float
    mode: int
    result: int               # 1 Sieg, 2 Niederlage, 3 Unentschieden (match_history)
    first: Optional[bool]     # selbst angefangen?
    turns: int
    finish: int
    deck_name: str            # aus den Archetypen ("" = Deck unbekannt)
    deck_code: str            # .ydk-Text → im Deck-Fenster anzeigbar
    opp_name: str             # "" = unbekannt (live erfasst, Match History noch nicht gelesen)
    opp_code: str
    md_deck: str              # Name des Decks in Master Duel ("" = unbekannt)
    coin: Optional[bool] = None  # Münzwurf gewonnen? (None = unbekannt)


class WinStats(NamedTuple):
    matches: int = 0
    wins: int = 0
    draws: int = 0
    first: int = 0            # davon als Erster
    first_wins: int = 0
    second: int = 0
    second_wins: int = 0
    last_played: float = 0.0
    coin_won: int = 0         # Münzwurf gewonnen (nur Matches, bei denen er bekannt ist)
    coin_won_wins: int = 0
    coin_lost: int = 0
    coin_lost_wins: int = 0

    @property
    def coin_known(self) -> int:
        return self.coin_won + self.coin_lost

    @property
    def losses(self) -> int:
        return self.matches - self.wins - self.draws


class DeckWinStats(NamedTuple):
    deck_name: str
    stats: WinStats
    deck_code: str            # Deck des letzten Matches
    md_deck: str              # MD-Name des Decks beim letzten Match ("" = unbekannt)


class OpponentStats(NamedTuple):
    opp_name: str             # Gegner-Deck (nach Archetypen benannt)
    stats: WinStats           # eigene Bilanz gegen dieses Deck


class SideProfile(NamedTuple):
    """Side-Deck-Profil eines Decks: diese Karten raus, jene rein (Passcode → Kopien)."""
    deck_name: str
    name: str                 # z.B. "Zweiter"
    cards_out: Dict[str, int]
    cards_in: Dict[str, int]


class Replay(NamedTuple):
    """Replay-Mitschnitt (replay_recorder): Kopfdaten und die Schritte."""
    start: int                 # Startzeit des Duells → gehört zum Match mit dieser Zeit
    replay_did: str
    my_id: int
    first_player: Optional[int]
    names: List[str]
    decks: List[dict]
    frames: List[dict]


class MdDeck(NamedTuple):
    """Ein Deck in Master Duel (aus der Deck-Auswahl gemerkt): Karten als Konami-IDs."""
    deck_id: str
    name: str
    main: List[int]
    extra: List[int]


def create_tables(con: sqlite3.Connection) -> None:
    con.execute("""CREATE TABLE IF NOT EXISTS cards (
                       id TEXT PRIMARY KEY, name TEXT, type TEXT, frame TEXT, race TEXT,
                       level INTEGER, archetype TEXT, desc TEXT, fetched_at REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS starter_overrides (
                       id TEXT PRIMARY KEY, starter INTEGER NOT NULL, set_at REAL)""")
    # Feste Einstufungen aus starter_list.json (nur in der Grunddatenbank befüllt)
    con.execute("""CREATE TABLE IF NOT EXISTS starter_curated (
                       id TEXT PRIMARY KEY, starter INTEGER NOT NULL, reason TEXT)""")
    # Ergebnis der Textregeln (starter_rules), gültig für die Regel-Version in meta
    con.execute("""CREATE TABLE IF NOT EXISTS starter_auto (
                       id TEXT PRIMARY KEY, starter INTEGER, reason TEXT)""")
    con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    # Konamis interne Karten-ID (steht im Speicher von Master Duel) für jeden Passcode (auch Artworks)
    con.execute("CREATE TABLE IF NOT EXISTS konami (id TEXT PRIMARY KEY, konami_id INTEGER, name TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS konami_by_kid ON konami (konami_id)")
    # Artworks, die nur Master Duel kennt (eigene Konami-ID, YGOPRODeck fehlt sie): im Import gelernt, die
    # Grunddatenbank bringt die aus md_artworks.json mit
    con.execute("CREATE TABLE IF NOT EXISTS konami_alias (konami_id INTEGER PRIMARY KEY, id TEXT)")
    # Aus den Deck-Guides von Master Duel Meta nachgeladen (starter_guides)
    con.execute("""CREATE TABLE IF NOT EXISTS starter_guide (
                       id TEXT PRIMARY KEY, starter INTEGER NOT NULL, reason TEXT, quote TEXT, set_at REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS handtrap_overrides (
                       id TEXT PRIMARY KEY, handtrap INTEGER NOT NULL, set_at REAL)""")
    # Importierte Decks (ein Eintrag pro Deck; erneuter Import desselben Decks rückt es nach oben).
    # cards: Kartennamen fürs Suchen (englisch und in Spielsprache)
    con.execute("""CREATE TABLE IF NOT EXISTS deck_history (
                       id INTEGER PRIMARY KEY AUTOINCREMENT, deck_key TEXT UNIQUE, code TEXT, name TEXT,
                       archetypes TEXT, cards TEXT, main INTEGER, extra INTEGER, imported_at REAL,
                       times INTEGER, result TEXT)""")
    # Duelle aus Master Duel (match_history), eins pro Duell-ID. source: "live" (Ergebnis-Bildschirm) oder
    # "history" (Match History – vollständig: Zugzahl, Gegner-Deck; ersetzt einen Live-Eintrag)
    con.execute("""CREATE TABLE IF NOT EXISTS matches (
                       did TEXT PRIMARY KEY, played_at REAL, mode INTEGER, result INTEGER, first INTEGER,
                       turns INTEGER, finish INTEGER, deck_name TEXT, deck_code TEXT, opp_name TEXT, opp_code TEXT,
                       md_deck TEXT, source TEXT, added_at REAL, coin INTEGER)""")
    # Rohe Konami-IDs ("main|extra") der Matches mit unbekannten Karten: match_history.repair_matches löst sie nach
    con.execute("CREATE TABLE IF NOT EXISTS match_raw (did TEXT PRIMARY KEY, mine TEXT, opp TEXT)")
    # Ältere Tabelle ergänzen (erste Version ohne MD-Deck und Quelle – alte Einträge stammen aus der Match History;
    # bis V9.0 ohne Münzwurf)
    columns = {row[1] for row in con.execute("PRAGMA table_info(matches)")}
    for column, kind in (("md_deck", "TEXT DEFAULT ''"), ("source", "TEXT DEFAULT 'history'"), ("coin", "INTEGER")):
        if column not in columns:
            con.execute(f"ALTER TABLE matches ADD COLUMN {column} {kind}")
    # Für ORDER BY played_at und die Unterabfragen je Deck (deck_win_stats) – sonst Vollscan bei vielen Matches
    con.execute("CREATE INDEX IF NOT EXISTS matches_by_time ON matches (played_at, did)")
    con.execute("CREATE INDEX IF NOT EXISTS matches_by_deck ON matches (deck_name, played_at)")
    # Decks in Master Duel (aus der Deck-Auswahl gelesen): Welches Deck gerade gewählt ist, steht nur als ID im Spiel
    con.execute("""CREATE TABLE IF NOT EXISTS md_decks (
                       deck_id TEXT PRIMARY KEY, name TEXT, main TEXT, extra TEXT, seen_at REAL)""")
    # Auswertung der Top-Listen je Archetyp (staple_analysis, Master Duel Meta) als JSON
    con.execute("CREATE TABLE IF NOT EXISTS staple_cache (archetype TEXT PRIMARY KEY, data TEXT, fetched_at REAL)")
    # Community-Combos je Archetyp (mdm_combos, Master Duel Meta) als JSON
    con.execute("CREATE TABLE IF NOT EXISTS combo_cache (archetype TEXT PRIMARY KEY, data TEXT, fetched_at REAL)")
    # Replay-Mitschnitte (replay_recorder), Schritte als komprimiertes JSON
    con.execute("""CREATE TABLE IF NOT EXISTS replays (start INTEGER PRIMARY KEY, replay_did TEXT, my_id INTEGER,
                       first_player INTEGER, names TEXT, decks TEXT, frames BLOB, steps INTEGER, recorded_at REAL)""")
    # Side-Deck-Profile je Deck (Name nach Archetypen wie im Verlauf), Karten als JSON {Passcode: Kopien}
    con.execute("""CREATE TABLE IF NOT EXISTS side_profiles (deck_name TEXT, name TEXT, cards_out TEXT, cards_in TEXT,
                       saved_at REAL, PRIMARY KEY (deck_name, name))""")


def _intact(path: str) -> bool:
    """Lässt sich die Datei als SQLite-Datenbank öffnen und besteht sie den schnellen Integritätstest?"""
    try:
        con = sqlite3.connect(f"file:{pathname2url(os.path.abspath(path))}?mode=ro", uri=True)
        try:
            return con.execute("PRAGMA quick_check(1)").fetchone() == ("ok",)
        finally:
            con.close()
    except sqlite3.Error:
        return False


def recover_database(path: str) -> Tuple[str, Optional[str]]:
    """
    Beschädigte Datenbank beiseitelegen (nie löschen: <Datei>.defekt-<Zeitstempel>) und die neueste heile Sicherung
    aus backups/ zurückkopieren. Ohne Sicherung fehlt die Datei danach (CardStatsDB legt sie neu an).
    Returns: (beiseitegelegte Datei, Datum der Sicherung "JJJJ-MM-TT" oder None).
    """
    broken = f"{path}.defekt-{time.strftime('%Y%m%d-%H%M%S')}"
    os.replace(path, broken)
    for suffix in ("-journal", "-wal", "-shm"):  # sonst spielte SQLite ein altes Journal in die neue Datei ein
        if os.path.exists(path + suffix):
            os.replace(path + suffix, broken + suffix)
    for backup in reversed(db_backup.backups(db_backup.folder_for(path))):  # neueste zuerst
        if _intact(backup):
            tmp = path + ".tmp"
            shutil.copyfile(backup, tmp)
            os.replace(tmp, path)
            return broken, os.path.basename(backup)[len(db_backup.PREFIX):-len(".db")]
    return broken, None


def take_recovery_notice() -> Optional[Tuple[str, Optional[str]]]:
    """Hinweis auf eine Wiederherstellung (einmal abholen, damit der Nutzer ihn einmal sieht)."""
    global recovery_notice
    notice, recovery_notice = recovery_notice, None
    return notice


def deck_archetypes(cards: Iterable[Tuple[Optional[CardInfo], int]]) -> List[str]:
    """
    Archetypen, die das Deck ausmachen, der stärkste zuerst. cards: (Karteninfo, Kopien) aus Main und Extra Deck.
    Es zählen verschiedene Karten ohne Handtraps: 2× The Fallen & The Virtuous + 1× Albion sind noch kein Branded-Deck.
    """
    copies: Dict[str, int] = {}
    different: Dict[str, set] = {}
    for info, count in cards:
        if info is None or not info.archetype:
            continue
        copies[info.archetype] = copies.get(info.archetype, 0) + count
        if not classify_handtrap(info.card_type, info.frame, info.desc, info.name).handtrap:
            different.setdefault(info.archetype, set()).add(info.name)
    found = [a for a, names in different.items() if len(names) >= ARCHETYPE_MIN_CARDS]
    return sorted(found, key=lambda a: -copies[a])[:ARCHETYPES_MAX]


def name_key(name: str) -> str:
    """Kartenname zum Vergleichen: Guides schreiben z.B. "Maliss P Dormouse" statt "Maliss <P> Dormouse"."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def auto_rows(cards: Iterable[CardInfo]) -> list:
    """Starter-Einstufung nach den Textregeln für jede Karte: [(ID, 1/0/None, Grund)]"""
    rows = []
    for info in cards:
        guess = classify(info.card_type, info.frame, info.desc, info.level, info.race)
        rows.append((info.cid, None if guess.starter is None else int(guess.starter), guess.reason))
    return rows


def store_auto(con: sqlite3.Connection, cards: Iterable[CardInfo]) -> None:
    con.executemany("INSERT OR REPLACE INTO starter_auto VALUES (?, ?, ?)", auto_rows(cards))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('rules_version', ?)", (str(RULES_VERSION),))


def konami_rows(data: List[dict]) -> list:
    """YGOPRODeck-Antwort (mit misc=yes) → [(Passcode, Konami-ID, Name)] für alle Artworks."""
    rows = []
    for card in data:
        kid = next((m.get("konami_id") for m in card.get("misc_info", []) if m.get("konami_id")), None)
        if not kid:
            continue
        ids = {str(card.get("id"))} | {str(img.get("id")) for img in card.get("card_images", [])}
        rows += [(cid, int(kid), card.get("name", "")) for cid in ids]
    return rows


def cards_from_api(data: List[dict], wanted: Optional[set] = None) -> Dict[str, CardInfo]:
    """YGOPRODeck-Antwort → {ID: CardInfo}. Alternativ-Artworks haben eigene IDs, gehören aber zur selben Karte."""
    result: Dict[str, CardInfo] = {}
    for card in data:
        known = {str(card.get("id"))} | {str(img.get("id")) for img in card.get("card_images", [])}
        for cid in (known & wanted) if wanted is not None else known:
            result[cid] = CardInfo(cid, card.get("name", ""), card.get("type", ""), card.get("frameType", ""),
                                   card.get("race", ""), card.get("level"), card.get("archetype") or "",
                                   card.get("desc", ""))
    return result


def fetch_cards(ids) -> Dict[str, CardInfo]:
    """Karteninfos (englisch) von YGOPRODeck. Unbekannte IDs fehlen im Ergebnis."""
    result: Dict[str, CardInfo] = {}
    ids = [str(i) for i in ids]
    for start in range(0, len(ids), BATCH):
        chunk = ids[start:start + BATCH]
        resp = requests.get(YGOPRO_API_URL, params={"id": ",".join(chunk)}, timeout=15)
        if resp.status_code == 400:
            continue  # keine der IDs bekannt
        resp.raise_for_status()
        result.update(cards_from_api(resp.json().get("data", []), set(chunk)))
    return result


class CardStatsDB:
    def __init__(self, path: str = DB_FILE, fetch=fetch_cards, base_path: Optional[str] = BASE_DB_FILE):
        self.path = path
        self._fetch = fetch
        self.base_path = base_path if base_path and os.path.exists(base_path) else None
        self._info_cache: Dict[str, Optional[CardInfo]] = {}
        self._konami_names_cache: Optional[Dict[int, str]] = None
        self._konami_passcodes_cache: Optional[Dict[int, str]] = None
        self._names_cache: Optional[Dict[str, List[str]]] = None  # name_key → IDs (ids_by_name)
        self._shared = threading.local()  # siehe one_connection
        try:
            self._create()
        except sqlite3.OperationalError:
            raise  # gesperrt / nicht zu öffnen: keine Datenbank beiseitelegen
        except sqlite3.DatabaseError:
            self._recover()

    def _create(self) -> None:
        with self._connect() as con:
            if self.path not in _checked and con.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("Integritätsprüfung fehlgeschlagen")
            create_tables(con)
        _checked.add(self.path)

    def _recover(self) -> None:
        """Datenbank beschädigt: beiseitelegen, Sicherung zurückholen (siehe recover_database), Hinweis merken."""
        global recovery_notice
        with _recover_lock:
            try:
                self._create()  # ein anderer Thread war schneller
                return
            except sqlite3.OperationalError:
                raise
            except sqlite3.DatabaseError:
                pass
            broken, date = recover_database(self.path)
            recovery_notice = (broken, date)
            dlog(f"[DATENBANK] Beschädigt, beiseitegelegt als {os.path.basename(broken)}; "
                 + (f"Sicherung vom {date} zurückgeholt." if date else "keine Sicherung vorhanden, neu angelegt."))
            self._create()

    @contextmanager
    def one_connection(self):
        """In diesem Block teilen sich alle Abfragen dieses Threads eine Verbindung je Datei: Öffnen und Schema lesen
        dauert länger als die Abfrage selbst. Nur für kurze Blöcke, die Datei bleibt so lange offen."""
        shared = self._shared.__dict__
        if "connections" in shared:  # verschachtelt: der äußere Block räumt auf
            yield
            return
        shared["connections"] = {}
        try:
            yield
        finally:
            for con in shared.pop("connections").values():
                con.close()

    @contextmanager
    def _connect(self, base: bool = False):
        shared = getattr(self._shared, "connections", None)
        if shared is None:
            with closing(self._open(base)) as con, con:  # Commit bzw. Rollback
                yield con
            return
        if base not in shared:
            shared[base] = self._open(base)
        with shared[base] as con:
            yield con

    def _open(self, base: bool) -> sqlite3.Connection:
        # Eigene Verbindung pro Aufruf: Die Datenbank wird aus dem UI- und dem Lese-Thread benutzt.
        # Die Grunddatenbank nur lesend öffnen (liegt in der exe ggf. in einem schreibgeschützten Ordner).
        if base:
            uri = "file:" + pathname2url(os.path.abspath(self.base_path)) + "?mode=ro"
            return sqlite3.connect(uri, uri=True, timeout=5)
        return sqlite3.connect(self.path, timeout=5)

    def _sources(self):
        return [False, True] if self.base_path else [False]  # eigene Datei zuerst (neuere Daten)

    # ── Karteninfos ──
    def info(self, cid: str) -> Optional[CardInfo]:
        cid_str = str(cid)
        if cid_str in self._info_cache:
            return self._info_cache[cid_str]
        for base in self._sources():
            with self._connect(base) as con:
                row = con.execute(f"SELECT {COLUMNS} FROM cards WHERE id = ?", (cid_str,)).fetchone()
            if row:
                card_info = CardInfo(*row)
                self._info_cache[cid_str] = card_info
                return card_info
        self._info_cache[cid_str] = None
        return None

    def infos(self, ids: Iterable[str]) -> Dict[str, CardInfo]:
        """Karteninfos vieler Karten auf einmal (unbekannte fehlen) – schneller als info() je Karte."""
        wanted = sorted({str(i) for i in ids if i})
        result: Dict[str, CardInfo] = {}
        todo = []
        for cid in wanted:
            if cid in self._info_cache:
                cached = self._info_cache[cid]
                if cached is not None:
                    result[cid] = cached
            else:
                todo.append(cid)
        if not todo:
            return result
        for base in self._sources():
            missing = [cid for cid in todo if cid not in result]
            if not missing:
                break
            with self._connect(base) as con:
                for start in range(0, len(missing), 500):
                    chunk = missing[start:start + 500]
                    for row in con.execute(
                        f"SELECT {COLUMNS} FROM cards WHERE id IN ({','.join('?' * len(chunk))})", chunk
                    ).fetchall():
                        card_info = CardInfo(*row)
                        result[row[0]] = card_info
                        self._info_cache[row[0]] = card_info
        for cid in todo:
            if cid not in result:
                self._info_cache[cid] = None
        return result

    def search_cards(self, text: str, limit: int = 8) -> List[Tuple[str, str]]:
        """Karten in Master Duel, deren Name den Text enthält: [(Passcode, Name)], Namensanfang zuerst."""
        text = text.strip()
        if len(text) < 2:
            return []
        pattern = "%" + text.replace("%", "").replace("_", "") + "%"
        found: Dict[str, str] = {}  # Name → Passcode (Alternativ-Artworks haben eigene Passcodes: der kleinste)
        for base in self._sources():
            with self._connect(base) as con:
                for cid, name in con.execute(
                        """SELECT id, name FROM cards WHERE name LIKE ?
                             AND EXISTS (SELECT 1 FROM konami WHERE konami.id = cards.id)
                           ORDER BY name LIKE ? DESC, length(name) LIMIT ?""", (pattern, text + "%", limit * 3)):
                    if name not in found or int(cid) < int(found[name]):
                        found[name] = cid
        start = text.lower()
        ordered = sorted(found.items(), key=lambda item: (not item[0].lower().startswith(start), len(item[0])))
        return [(cid, name) for name, cid in ordered[:limit]]

    def missing(self, ids: Iterable[str]) -> list:
        ids = sorted({str(i) for i in ids if i})
        known = set()
        for base in self._sources():
            if not ids:
                break
            with self._connect(base) as con:
                known |= {row[0] for row in con.execute(
                    f"SELECT id FROM cards WHERE id IN ({','.join('?' * len(ids))})", ids)}
        return [cid for cid in ids if cid not in known]

    def ensure(self, ids: Iterable[str], raise_errors: bool = False) -> int:
        """
        Lädt alle noch unbekannten Karten (neuer als die Grunddatenbank) online nach und speichert sie.
        Returns: Anzahl der Karten, die danach immer noch fehlen (offline oder unbekannt).
        raise_errors: Netzfehler weiterreichen statt nur zu loggen (wer sich „offline“ merken will).
        """
        missing = self.missing(ids)
        if not missing:
            return 0
        try:
            found = self._fetch(missing)
        except Exception as e:
            dlog(f"[STATS] Karteninfos nicht geladen ({e}) – {len(missing)} Karte(n) ohne Stats.")
            if raise_errors:
                raise
            return len(missing)
        now = time.time()
        self._info_cache.update(found)
        self._names_cache = None
        with self._connect() as con:
            con.executemany("INSERT OR REPLACE INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            [(*info, now) for info in found.values()])
            if self._auto_current(con):
                store_auto(con, found.values())
        dlog(f"[STATS] {len(found)} Karte(n) online nachgeschlagen und lokal gespeichert.")
        return len(missing) - len(found)

    def refresh(self, ids: Iterable[str]) -> int:
        """Karten neu von YGOPRODeck laden (z.B. geänderte Kartentexte) und neu einstufen. Returns: Anzahl."""
        found = self._fetch(sorted({str(i) for i in ids if i}))
        now = time.time()
        self._info_cache.update(found)
        self._names_cache = None
        with self._connect() as con:
            con.executemany("INSERT OR REPLACE INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            [(*info, now) for info in found.values()])
            if self._auto_current(con):
                store_auto(con, found.values())
        return len(found)

    def ids_by_name(self, names: Iterable[str]) -> Dict[str, List[str]]:
        """{Name: [IDs]} – alle Artworks einer Karte, Schreibweise wie in name_key()."""
        if self._names_cache is None:  # Vollscan + name_key je Karte (21 ms): einmal merken
            index: Dict[str, List[str]] = {}
            for base in self._sources():
                with self._connect(base) as con:
                    for cid, name in con.execute("SELECT id, name FROM cards"):
                        ids = index.setdefault(name_key(name or ""), [])
                        if cid not in ids:
                            ids.append(cid)
            self._names_cache = index
        return {n: list(self._names_cache[name_key(n)]) for n in names if name_key(n) in self._names_cache}

    def store_guide(self, verdicts) -> Dict[str, bool]:
        """Einstufungen aus Guides speichern (starter_guides.Verdict). Returns: {ID: Starter ja/nein}"""
        ids = self.ids_by_name(v.name for v in verdicts)
        rows, now = [], time.time()
        for v in verdicts:
            for cid in ids.get(v.name, []):
                rows.append((cid, int(v.starter), f"laut Guide „{v.guide.strip()}“", v.quote, now))
        with self._connect() as con:
            con.executemany("INSERT OR REPLACE INTO starter_guide VALUES (?, ?, ?, ?, ?)", rows)
        return {row[0]: bool(row[1]) for row in rows}

    # ── Konami-IDs (Speicher-Modus) ──
    def konami_ids(self, passcodes: Iterable[str]) -> Dict[str, int]:
        """{Passcode: Konami-ID}; unbekannte werden einmal online nachgeschlagen (YGOPRODeck, misc=yes)."""
        wanted = sorted({str(p) for p in passcodes if p})
        result = self._konami_lookup("id", wanted)
        missing = [p for p in wanted if p not in result]
        if missing:
            try:
                rows = []
                for start in range(0, len(missing), BATCH):
                    resp = requests.get(YGOPRO_API_URL, params={"id": ",".join(missing[start:start + BATCH]),
                                                                "misc": "yes"}, timeout=15)
                    if resp.status_code != 400:
                        resp.raise_for_status()
                        rows += konami_rows(resp.json().get("data", []))
                with self._connect() as con:
                    con.executemany("INSERT OR REPLACE INTO konami VALUES (?, ?, ?)", rows)
                if rows:
                    self._konami_names_cache = None
                    self._konami_passcodes_cache = None
                result.update({cid: kid for cid, kid, _ in rows if cid in missing})
            except Exception as e:
                dlog(f"[SPEICHER] Konami-IDs nicht nachgeladen ({e}).")
        return result

    def konami_names(self) -> Dict[int, str]:
        """{Konami-ID: englischer Name} aller bekannten Karten (inkl. gelernter Artworks)."""
        if self._konami_names_cache is not None:
            return dict(self._konami_names_cache)
        names: Dict[int, str] = {}
        for base in reversed(self._sources()):  # eigene Datei zuletzt → überschreibt
            try:
                with self._connect(base) as con:
                    names.update(con.execute("SELECT konami_id, name FROM konami"))
            except sqlite3.OperationalError:
                pass
        aliases = self.konami_aliases()
        base_ids = self._konami_lookup("id", sorted(set(aliases.values())))
        names.update({kid: names[base_ids[cid]] for kid, cid in aliases.items() if base_ids.get(cid) in names})
        self._konami_names_cache = names
        return dict(names)

    def konami_passcodes(self) -> Dict[int, str]:
        """{Konami-ID: Passcode} aller bekannten Karten (bei mehreren Artworks der kleinste Passcode)."""
        if self._konami_passcodes_cache is not None:
            return dict(self._konami_passcodes_cache)
        result: Dict[int, str] = {}
        for base in reversed(self._sources()):
            try:
                with self._connect(base) as con:
                    result.update(con.execute("SELECT konami_id, MIN(id) FROM konami GROUP BY konami_id"))
            except sqlite3.OperationalError:
                pass
        result.update(self.konami_aliases())
        self._konami_passcodes_cache = result
        return dict(result)

    def konami_aliases(self) -> Dict[int, str]:
        """{Konami-ID: Passcode} der Artworks, die nur Master Duel kennt (mitgeliefert und im Import gelernt)."""
        result: Dict[int, str] = {}
        for base in reversed(self._sources()):  # eigene Datei zuletzt → überschreibt
            try:
                with self._connect(base) as con:
                    result.update(con.execute("SELECT konami_id, id FROM konami_alias"))
            except sqlite3.OperationalError:  # ältere Grunddatenbank ohne Tabelle
                pass
        return result

    def learn_konami_alias(self, konami_id: int, passcode: str) -> None:
        """Ein Artwork aus Master Duel (eigene Konami-ID) einer Karte zuordnen – gilt ab dem nächsten Import."""
        with self._connect() as con:
            con.execute("INSERT OR REPLACE INTO konami_alias VALUES (?, ?)", (int(konami_id), str(passcode)))
        self._konami_names_cache = None
        self._konami_passcodes_cache = None

    def _konami_lookup(self, column: str, values: List[str]) -> Dict[str, int]:
        result: Dict[str, int] = {}
        for base in self._sources():
            if not values:
                break
            try:
                with self._connect(base) as con:
                    for start in range(0, len(values), 500):
                        chunk = values[start:start + 500]
                        result.update(con.execute(f"SELECT {column}, konami_id FROM konami WHERE {column} IN "
                                                  f"({','.join('?' * len(chunk))})", chunk))
            except sqlite3.OperationalError:  # ältere Datenbank ohne Tabelle
                continue
        return result

    # ── Starter ──
    def starter(self, cid: str) -> StarterInfo:
        with ExitStack() as stack:  # je Datei eine Verbindung für alle Abfragen (statt bis zu 6 je Karte)
            own = stack.enter_context(self._connect())
            base = stack.enter_context(self._connect(True)) if self.base_path else None
            row = own.execute("SELECT starter FROM starter_overrides WHERE id = ?", (str(cid),)).fetchone()
            if row is not None:
                return StarterInfo(bool(row[0]), "von dir festgelegt", True)
            guide = self._query(own, "SELECT starter, reason FROM starter_guide WHERE id = ?", cid)
            if guide is not None:
                return StarterInfo(bool(guide[0]), guide[1], False)
            if base is not None:
                curated = self._query(base, "SELECT starter, reason FROM starter_curated WHERE id = ?", cid)
                if curated is not None:
                    return StarterInfo(bool(curated[0]), curated[1], False)
            # Gespeichertes Ergebnis der Textregeln (eigene Datei: online nachgeladene Karten, dann Grunddatenbank)
            for con in (own, base):
                stored = con and self._query(con, "SELECT starter, reason FROM starter_auto WHERE id = ?", cid,
                                             current=True)
                if stored:
                    return StarterInfo(None if stored[0] is None else bool(stored[0]), stored[1], False)
        info = self.info(cid)
        if info is None:
            return StarterInfo(None, "keine Kartendaten (offline?)", False)
        guess = classify(info.card_type, info.frame, info.desc, info.level, info.race)
        return StarterInfo(guess.starter, guess.reason, False)

    def _query(self, con: sqlite3.Connection, sql: str, cid: str, current: bool = False):
        """Eine Zeile zur Karte; current=True: nur, wenn die gespeicherten Ergebnisse zur Regel-Version passen."""
        try:
            if current and not self._auto_current(con):
                return None
            return con.execute(sql, (str(cid),)).fetchone()
        except sqlite3.OperationalError:  # ältere Datenbank ohne diese Tabelle
            return None

    @staticmethod
    def _auto_current(con: sqlite3.Connection) -> bool:
        """Gespeicherte Starter-Ergebnisse stammen von den aktuellen Regeln (sonst neu berechnen)."""
        row = con.execute("SELECT value FROM meta WHERE key = 'rules_version'").fetchone()
        if row is None:
            # Neue eigene Datei ohne Einträge: ab jetzt mit der aktuellen Version befüllen
            if con.execute("SELECT COUNT(*) FROM starter_auto").fetchone()[0] == 0:
                return True
            return False
        return row[0] == str(RULES_VERSION)

    def set_starter(self, cid: str, value: Optional[bool]) -> None:
        """Eigene Einstufung speichern; None = wieder automatisch."""
        with self._connect() as con:
            if value is None:
                con.execute("DELETE FROM starter_overrides WHERE id = ?", (str(cid),))
            else:
                con.execute("INSERT OR REPLACE INTO starter_overrides VALUES (?, ?, ?)",
                            (str(cid), int(bool(value)), time.time()))

    # ── Handtraps ──
    def handtrap(self, cid: str) -> HandtrapInfo:
        with self._connect() as con:
            row = con.execute("SELECT handtrap FROM handtrap_overrides WHERE id = ?", (str(cid),)).fetchone()
        if row is not None:
            return HandtrapInfo(bool(row[0]), "von dir festgelegt", True)
        info = self.info(cid)
        if info is None:
            return HandtrapInfo(None, "keine Kartendaten (offline?)", False)
        guess = classify_handtrap(info.card_type, info.frame, info.desc, info.name)
        return HandtrapInfo(guess.handtrap, guess.reason, False)

    def set_handtrap(self, cid: str, value: Optional[bool]) -> None:
        """Eigene Einstufung speichern; None = wieder automatisch."""
        with self._connect() as con:
            if value is None:
                con.execute("DELETE FROM handtrap_overrides WHERE id = ?", (str(cid),))
            else:
                con.execute("INSERT OR REPLACE INTO handtrap_overrides VALUES (?, ?, ?)",
                            (str(cid), int(bool(value)), time.time()))

    # ── Verlauf der importierten Decks ──
    def add_history(self, code: str, card_ids: Iterable[str], names: Iterable[str] = (), result: str = "ok",
                    now: Optional[float] = None) -> int:
        """
        Importiertes Deck merken. Dasselbe Deck (gleiche Karten, egal in welcher Reihenfolge) noch einmal →
        derselbe Eintrag rückt nach oben. Name = Archetypen des Decks. Returns: ID des Eintrags.
        """
        card_ids = [str(c) for c in card_ids]
        key = ",".join(sorted(card_ids))
        name, archetypes, main, extra, english = self._describe(card_ids)
        cards = "\n".join(sorted({n for n in [*english, *names] if n}))
        now = time.time() if now is None else now
        with self._connect() as con:
            con.execute("""INSERT INTO deck_history (deck_key, code, name, archetypes, cards, main, extra,
                                                     imported_at, times, result)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                           ON CONFLICT(deck_key) DO UPDATE SET code = excluded.code, cards = excluded.cards,
                               imported_at = excluded.imported_at, times = times + 1, result = excluded.result""",
                        (key, code.strip(), name, archetypes, cards, main, extra, now, result))
            return con.execute("SELECT id FROM deck_history WHERE deck_key = ?", (key,)).fetchone()[0]

    def history(self, search: str = "", limit: int = 200) -> List[HistoryEntry]:
        """Importierte Decks, das letzte zuerst. search: alle Wörter müssen in Name, Archetyp oder Karten vorkommen."""
        words = search.lower().split()
        where = " AND ".join(r"LOWER(name || ' ' || archetypes || ' ' || cards) LIKE ? ESCAPE '\'"
                             for _ in words) or "1"
        like = ["%" + w.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%" for w in words]
        with self._connect() as con:
            rows = con.execute(f"""SELECT id, code, name, archetypes, main, extra, imported_at, times, result
                                   FROM deck_history WHERE {where} ORDER BY imported_at DESC, id DESC LIMIT ?""",
                               (*like, limit)).fetchall()
        return [HistoryEntry(*row) for row in rows]

    def delete_history(self, entry_id: int) -> None:
        with self._connect() as con:
            con.execute("DELETE FROM deck_history WHERE id = ?", (entry_id,))

    def deck_name(self, card_ids: Iterable[str]) -> str:
        """Name eines Decks aus seinen Archetypen (wie im Verlauf)."""
        return self._describe([str(c) for c in card_ids])[0]

    def rename_decks(self) -> int:
        """Decknamen in Verlauf, Matches und Side-Profilen nach der heutigen Namensregel neu bilden – einmal je
        NAMES_VERSION, vorher eine eigene Sicherung (ohne sie bleibt alles, wie es ist). Returns: geänderte Decks."""
        with self._connect() as con:
            if con.execute("SELECT 1 FROM meta WHERE key = 'names_version' AND value = ?", (NAMES_VERSION,)).fetchone():
                return 0
            decks = con.execute("""SELECT name, code FROM deck_history UNION SELECT deck_name, deck_code FROM matches
                                   UNION SELECT opp_name, opp_code FROM matches""").fetchall()
        changed = {}  # (alter Name, Code) → neuer Name
        for name, code in decks:
            ids = [line.strip() for line in (code or "").splitlines() if line.strip().isdigit()]
            if name and self.infos(ids):  # ohne Code oder Kartendaten bleibt der Name
                new = self.deck_name(ids)
                if new != name:
                    changed[(name, code)] = new
        if changed:
            target = os.path.join(db_backup.folder_for(self.path),
                                  f"vor_umbenennung_{time.strftime('%Y-%m-%d_%H%M%S')}.db")
            if not db_backup.copy_database(self.path, target):
                return 0
        with self._connect() as con:  # alles oder nichts
            for (name, code), new in changed.items():
                con.execute("UPDATE deck_history SET name = ? WHERE name = ? AND code = ?", (new, name, code))
                con.execute("UPDATE matches SET deck_name = ? WHERE deck_name = ? AND deck_code = ?", (new, name, code))
                con.execute("UPDATE matches SET opp_name = ? WHERE opp_name = ? AND opp_code = ?", (new, name, code))
            # Side-Profile kennen nur den Namen; heißt eins unter dem neuen Decknamen schon so, bleibt das alte stehen
            own = {row[0] for row in con.execute("SELECT name FROM deck_history UNION SELECT deck_name FROM matches")}
            for (name, _), new in changed.items():
                if name not in own and new in own:
                    con.execute("UPDATE OR IGNORE side_profiles SET deck_name = ? WHERE deck_name = ?", (new, name))
            con.execute("INSERT OR REPLACE INTO meta VALUES ('names_version', ?)", (NAMES_VERSION,))
        if changed:
            dlog(f"[DATENBANK] {len(changed)} Decks nach der neuen Regel umbenannt.")
        return len(changed)

    # ── Matches (Winrate-Tracker) ──
    def unconfirmed_dids(self) -> set:
        """Duell-IDs der live erfassten Duelle seit dem letzten Blick in die Match History."""
        with self._connect() as con:
            return {r[0] for r in con.execute("""SELECT did FROM matches WHERE source = 'live' AND played_at >
                                      COALESCE((SELECT MAX(played_at) FROM matches WHERE source = 'history'), 0)""")}

    def unconfirmed_matches(self) -> int:
        """Live erfasste Duelle seit dem letzten Blick in die Match History (ohne Gegner-Deck und Zugzahl). Die Match
        History zeigt nur die letzten Duelle (match_history.HISTORY_SIZE) – was darüber hinausgeht, bleibt ohne."""
        return len(self.unconfirmed_dids())

    def match_sources(self, dids: Iterable[str]) -> Dict[str, str]:
        """{Duell-ID: "live"/"history"} der schon gespeicherten Matches."""
        dids = sorted({str(d) for d in dids})
        if not dids:
            return {}
        with self._connect() as con:
            return dict(con.execute(
                f"SELECT did, source FROM matches WHERE did IN ({','.join('?' * len(dids))})", dids))

    def add_matches(self, rows, raw=()) -> None:
        """
        rows: [(MatchRecord, Deck-Name, Deck-Code, Gegner-Deck-Name, Gegner-Deck-Code)]. Neue Duelle kommen dazu;
        ein Live-Eintrag wird durch denselben Eintrag aus der Match History ersetzt (MD-Deckname und Münzwurf bleiben).
        raw: [(Duell-ID, eigene Roh-IDs, Roh-IDs des Gegners)]; None = alles aufgelöst, alte Zeile löschen.
        """
        now = time.time()
        with self._connect() as con:
            for r, name, code, opp_name, opp_code in rows:
                old = con.execute("SELECT md_deck, coin FROM matches WHERE did = ?", (r.did,)).fetchone()
                coin = r.coin if r.coin is not None else (old[1] if old else None)
                # Spalten mit Namen: in einer ergänzten Tabelle (siehe create_tables) stehen sie anders
                con.execute("""INSERT OR REPLACE INTO matches (did, played_at, mode, result, first, turns, finish,
                                   deck_name, deck_code, opp_name, opp_code, md_deck, source, added_at, coin)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (r.did, r.played_at, r.mode, r.result, None if r.first is None else int(r.first),
                             r.turns, r.finish, name, code, opp_name, opp_code,
                             r.md_deck or (old[0] if old else "") or "", r.source, now,
                             None if coin is None else int(coin)))
            for did, mine, opp in raw:
                if mine is None:
                    con.execute("DELETE FROM match_raw WHERE did = ?", (did,))
                else:
                    con.execute("INSERT OR REPLACE INTO match_raw VALUES (?, ?, ?)", (did, mine, opp))

    def match_raw(self) -> List[Tuple[str, str, str]]:
        """[(Duell-ID, eigene Roh-IDs, Roh-IDs des Gegners)] der Matches mit unbekannten Karten."""
        with self._connect() as con:
            return con.execute("SELECT did, mine, opp FROM match_raw").fetchall()

    def delete_match_raw(self, did: str) -> None:
        with self._connect() as con:
            con.execute("DELETE FROM match_raw WHERE did = ?", (did,))

    def match_codes(self, dids: Iterable[str]) -> Dict[str, Tuple[str, str]]:
        """{Duell-ID: (eigener Deck-Code, Deck-Code des Gegners)}"""
        dids = sorted(dids)
        with self._connect() as con:
            rows = con.execute(f"SELECT did, deck_code, opp_code FROM matches "
                               f"WHERE did IN ({','.join('?' * len(dids))})", dids).fetchall()
        return {did: (mine or "", opp or "") for did, mine, opp in rows}

    def set_match_deck(self, did: str, side: str, name: str, code: str) -> None:
        """Name und Code eines Decks nachtragen; side: "deck" (eigenes) oder "opp"."""
        column = {"deck": "deck", "opp": "opp"}[side]
        with self._connect() as con:
            con.execute(f"UPDATE matches SET {column}_name = ?, {column}_code = ? WHERE did = ?", (name, code, did))

    def remember_md_decks(self, decks: Iterable[MdDeck]) -> None:
        """Nur geänderte oder neue Decks schreiben (der Wächter ruft das bei jedem Fensterwechsel auf)."""
        rows = [(d.deck_id, d.name, ",".join(map(str, d.main)), ",".join(map(str, d.extra))) for d in decks]
        with self._connect() as con:
            known = {row[0]: row for row in con.execute("SELECT deck_id, name, main, extra FROM md_decks")}
            con.executemany("INSERT OR REPLACE INTO md_decks VALUES (?, ?, ?, ?, ?)",
                            [(*row, time.time()) for row in rows if known.get(row[0]) != row])

    def md_deck(self, deck_id: str) -> Optional[MdDeck]:
        with self._connect() as con:
            row = con.execute("SELECT deck_id, name, main, extra FROM md_decks WHERE deck_id = ?",
                              (str(deck_id),)).fetchone()
        if row is None:
            return None
        ids = lambda text: [int(k) for k in text.split(",") if k]  # noqa: E731
        return MdDeck(row[0], row[1], ids(row[2]), ids(row[3]))

    # ── Replay-Mitschnitte ──
    REPLAY_BEFORE = 1800   # Live erfasste Matches tragen die Zeit des Ergebnisses: Start bis 30 Min. davor
    REPLAY_AFTER = 10      # Match History: Startzeit (wenige Sekunden Abweichung)

    def save_replay(self, info, frames: List[dict], partial: bool = False) -> bool:
        """
        Mitschnitt speichern. partial: beim Beenden mitten im Replay abgebrochen (steht als "partial" im letzten
        Schritt). Eine unvollständige Aufnahme ersetzt nie eine vorhandene, eine vorhandene unvollständige ersetzt
        jede vollständige. Sonst gewinnt der längere (gleich lang: der neue); mit Duell-Protokoll ("log") zählt der
        neue schon ab 80 % der alten Schritte, ohne Protokoll gegen eine alte mit Protokoll erst ab 125 %.
        Returns: gespeichert?
        """
        import zlib
        with self._connect() as con:
            old = con.execute("SELECT steps, frames FROM replays WHERE start = ?", (info.start,)).fetchone()
            try:
                old_frames = None if old is None else json.loads(zlib.decompress(old[1]).decode())
            except (zlib.error, ValueError):
                old_frames = None   # unlesbar: zählt als nicht vorhanden
            if old_frames is not None:
                if partial:
                    return False
                if not (old_frames and old_frames[-1].get("partial")):
                    has_log = lambda fs: any("log" in f for f in fs)  # noqa: E731
                    old_log, new_log = has_log(old_frames), has_log(frames)
                    if old_log == new_log:
                        keep = len(frames) < old[0]
                    else:
                        keep = len(frames) < (0.8 if new_log else 1.25) * old[0]
                    if keep:
                        return False
            if partial and frames:
                frames = frames[:-1] + [dict(frames[-1], partial=True)]
            con.execute("INSERT OR REPLACE INTO replays VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (info.start, info.replay_did, info.my_id, info.first_player, json.dumps(info.names),
                         json.dumps(info.decks), zlib.compress(json.dumps(frames, separators=(",", ":")).encode()),
                         len(frames), time.time()))
        return True

    def replay_at(self, start: int) -> Optional[Replay]:
        """Mitschnitt mit dieser Startzeit (zum Match: replay_starts_by_match)."""
        import zlib
        with self._connect() as con:
            row = con.execute("""SELECT start, replay_did, my_id, first_player, names, decks, frames FROM replays
                                 WHERE start = ?""", (start,)).fetchone()
        if row is None:
            return None
        try:
            frames = json.loads(zlib.decompress(row[6]).decode())
        except (zlib.error, ValueError):
            return None
        return Replay(row[0], row[1], row[2], row[3], json.loads(row[4]), json.loads(row[5]), frames)

    def _replay_assignment(self) -> list:
        """
        [(Start des Mitschnitts, my_id, decks-JSON, Duell-ID des Matches)]. Ein Mitschnitt gehört zum ersten noch freien
        Match in seinem Zeitfenster (live erfasste Matches tragen die Zeit des Ergebnisses, bis 30 Min.
        nach dem Start; Match History: Startzeit) – jeder Mitschnitt und jedes Match höchstens einmal, damit nichts
        doppelt zählt. Die Schritte (frames) werden dafür nicht gelesen.
        """
        from bisect import bisect_left
        with self._connect() as con:
            replays = con.execute("SELECT start, my_id, decks FROM replays ORDER BY start").fetchall()
            matches = con.execute("SELECT did, played_at FROM matches ORDER BY played_at").fetchall()
        times = [played_at for _, played_at in matches]
        taken, result = set(), []
        for start, my_id, decks in replays:
            i = bisect_left(times, start - self.REPLAY_AFTER)
            while i < len(matches) and times[i] <= start + self.REPLAY_BEFORE:
                if matches[i][0] not in taken:
                    taken.add(matches[i][0])
                    result.append((start, my_id, decks, matches[i][0]))
                    break
                i += 1
        return result

    def replay_starts_by_match(self) -> Dict[str, int]:
        """{Duell-ID: Start des Mitschnitts} für alle Matches, zu denen ein Mitschnitt gehört."""
        return {did: start for start, _, _, did in self._replay_assignment()}

    def replay_opponent_decks(self) -> Dict[str, dict]:
        """
        Vollständige Gegner-Decks aus den Mitschnitten: {Duell-ID des Matches: {"main": [Konami-IDs], "extra": [...]}}.
        Das Gegner-Deck ist das des Spielers, der nicht my_id ist (Zuordnung zum Match: _replay_assignment).
        """
        result: Dict[str, dict] = {}
        for _, my_id, decks, did in self._replay_assignment():
            try:
                deck = json.loads(decks)[1 - my_id]
            except (TypeError, ValueError, IndexError):
                continue
            if isinstance(deck, dict) and deck.get("main"):
                result[did] = {"main": list(deck["main"]), "extra": list(deck.get("extra") or [])}
        return result

    def replay_match_decks(self) -> Dict[str, list]:
        """{Duell-ID: [eigenes Deck, Gegner-Deck]} je (Main, Extra) als Konami-IDs, aus den Mitschnitten."""
        result = {}
        for _, my_id, decks, did in self._replay_assignment():
            try:
                both = json.loads(decks)
                result[did] = [(list(both[i]["main"]), list(both[i]["extra"])) for i in (my_id, 1 - my_id)]
            except (TypeError, ValueError, IndexError, KeyError):
                continue
        return result

    def opponent_names(self) -> List[str]:
        """Spielernamen der Gegner aus den Mitschnitten (nicht die Deck-Namen der Matches) – für den Fehlerbericht."""
        with self._connect() as con:
            rows = con.execute("SELECT my_id, names FROM replays").fetchall()
        found = set()
        for my_id, names in rows:
            try:
                players = json.loads(names)
            except (TypeError, ValueError):
                continue
            found.update(n.strip() for i, n in enumerate(players) if i != my_id and isinstance(n, str) and n.strip())
        return sorted(found)

    # ── Side-Deck-Profile ──
    def side_profiles(self, deck_name: Optional[str]) -> List[SideProfile]:
        """Profile eines Decks (None = aller Decks), das älteste zuerst."""
        with self._connect() as con:
            rows = con.execute("SELECT deck_name, name, cards_out, cards_in FROM side_profiles "
                               "WHERE ? IS NULL OR deck_name = ? ORDER BY saved_at", (deck_name, deck_name)).fetchall()
        result = []
        for deck, name, cards_out, cards_in in rows:
            try:
                result.append(SideProfile(deck, name, json.loads(cards_out), json.loads(cards_in)))
            except ValueError:
                continue  # beschädigter Eintrag
        return result

    def save_side_profile(self, profile: SideProfile) -> None:
        with self._connect() as con:
            con.execute("INSERT OR REPLACE INTO side_profiles VALUES (?, ?, ?, ?, ?)",
                        (profile.deck_name, profile.name, json.dumps(profile.cards_out),
                         json.dumps(profile.cards_in), time.time()))

    def delete_side_profile(self, deck_name: str, name: str) -> None:
        with self._connect() as con:
            con.execute("DELETE FROM side_profiles WHERE deck_name = ? AND name = ?", (deck_name, name))

    # ── Top-Listen (Staple-Analyse) ──
    def staples(self, archetype: str) -> Optional[dict]:
        with self._connect() as con:
            row = con.execute("SELECT data FROM staple_cache WHERE archetype = ?", (archetype.lower(),)).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def store_staples(self, archetype: str, data: dict) -> None:
        with self._connect() as con:
            con.execute("INSERT OR REPLACE INTO staple_cache VALUES (?, ?, ?)",
                        (archetype.lower(), json.dumps(data), data.get("fetched_at", time.time())))

    # ── Community-Combos (mdm_combos) ──
    def combos(self, archetype: str) -> Optional[dict]:
        with self._connect() as con:
            row = con.execute("SELECT data FROM combo_cache WHERE archetype = ?", (archetype.lower(),)).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def store_combos(self, archetype: str, data: dict) -> None:
        with self._connect() as con:
            con.execute("INSERT OR REPLACE INTO combo_cache VALUES (?, ?, ?)",
                        (archetype.lower(), json.dumps(data), data.get("fetched_at", time.time())))

    @staticmethod
    def _match_filter(deck_name: Optional[str], mode: Optional[int], since: Optional[float] = None,
                      until: Optional[float] = None):
        # Duelle ohne einen Zug (Gegner vor dem Start weg: Master Duel führt sie trotzdem, ohne Duell-ID) zählen
        # nicht – gespeichert bleiben sie. Live erfasste Duelle haben noch keine Zugzahl (0 = unbekannt).
        where, args = ["NOT (source = 'history' AND turns = 0)"], []
        if deck_name is not None:
            where.append("deck_name = ?")
            args.append(deck_name)
        if mode is not None:
            where.append("mode = ?")
            args.append(mode)
        if since is not None:
            where.append("played_at >= ?")
            args.append(since)
        if until is not None:
            where.append("played_at < ?")
            args.append(until)
        return " AND ".join(where) or "1", args

    def first_played(self) -> Optional[float]:
        """Zeitpunkt des ältesten gespeicherten Matches (None ohne Matches)."""
        with self._connect() as con:
            return con.execute("SELECT MIN(played_at) FROM matches").fetchone()[0]

    def matches(self, deck_name: Optional[str] = None, mode: Optional[int] = None,
                limit: int = 200, since: Optional[float] = None, until: Optional[float] = None) -> List[MatchEntry]:
        """Gespeicherte Matches, das letzte zuerst (optional nur ein Deck, ein Modus bzw. von/bis zu einem
        Zeitpunkt)."""
        where, args = self._match_filter(deck_name, mode, since, until)
        with self._connect() as con:
            rows = con.execute(f"""SELECT did, played_at, mode, result, first, turns, finish, deck_name, deck_code,
                                          opp_name, opp_code, md_deck, coin FROM matches WHERE {where}
                                   ORDER BY played_at DESC LIMIT ?""", (*args, limit)).fetchall()
        flag = lambda value: None if value is None else bool(value)  # noqa: E731
        return [MatchEntry(*row[:4], flag(row[4]), *row[5:-1], flag(row[-1])) for row in rows]

    def win_stats(self, deck_name: Optional[str] = None, mode: Optional[int] = None,
                  since: Optional[float] = None, until: Optional[float] = None) -> WinStats:
        where, args = self._match_filter(deck_name, mode, since, until)
        with self._connect() as con:
            row = con.execute(f"""{self._STATS_SQL} FROM matches WHERE {where}""", args).fetchone()
        return WinStats(*(value or 0 for value in row))

    def deck_win_stats(self, mode: Optional[int] = None, since: Optional[float] = None,
                       until: Optional[float] = None) -> List[DeckWinStats]:
        """Winrate je Deck (nach Name), das zuletzt gespielte zuerst."""
        where, args = self._match_filter(None, mode, since, until)
        with self._connect() as con:
            rows = con.execute(f"""{self._STATS_SQL}, deck_name,
                                       (SELECT deck_code FROM matches AS m WHERE m.deck_name = matches.deck_name
                                        ORDER BY played_at DESC LIMIT 1),
                                       (SELECT md_deck FROM matches AS m WHERE m.deck_name = matches.deck_name
                                        AND md_deck != '' ORDER BY played_at DESC LIMIT 1)
                                   FROM matches WHERE {where} GROUP BY deck_name ORDER BY MAX(played_at) DESC""",
                               args).fetchall()
        return [DeckWinStats(row[-3], WinStats(*(value or 0 for value in row[:-3])), row[-2] or "", row[-1] or "")
                for row in rows]

    def opponent_stats(self, deck_name: Optional[str] = None, mode: Optional[int] = None,
                       since: Optional[float] = None, until: Optional[float] = None) -> List[OpponentStats]:
        """Eigene Bilanz je Gegner-Deck (nur Matches mit bekanntem Gegner), das häufigste zuerst."""
        where, args = self._match_filter(deck_name, mode, since, until)
        with self._connect() as con:
            rows = con.execute(f"""{self._STATS_SQL}, opp_name FROM matches WHERE {where} AND opp_name != ''
                                   GROUP BY opp_name ORDER BY COUNT(*) DESC, MAX(played_at) DESC""",
                               args).fetchall()
        return [OpponentStats(row[-1], WinStats(*(value or 0 for value in row[:-1]))) for row in rows]

    _STATS_SQL = """SELECT COUNT(*), SUM(result = 1), SUM(result = 3), SUM(first = 1), SUM(first = 1 AND result = 1),
                           SUM(first = 0), SUM(first = 0 AND result = 1), MAX(played_at),
                           SUM(coin = 1), SUM(coin = 1 AND result = 1), SUM(coin = 0), SUM(coin = 0 AND result = 1)"""

    def _describe(self, card_ids: List[str]):
        """(Name, Archetypen, Main, Extra, englische Kartennamen) aus den gespeicherten Kartendaten."""
        weight: Dict[str, int] = {}
        staples = set()  # Archetypen von Handtraps (Mulcharmy, "C" …)
        main = extra = 0
        names = []
        for cid in card_ids:
            info = self.info(cid)
            if info is None:
                main += 1
                continue
            names.append(info.name)
            if (info.frame or "").lower().startswith(EXTRA_FRAMES):
                extra += 1
            else:
                main += 1
            if info.archetype:
                weight[info.archetype] = weight.get(info.archetype, 0) + 1
                if classify_handtrap(info.card_type, info.frame, info.desc, info.name).handtrap:
                    staples.add(info.archetype)
        ranked = sorted(weight, key=lambda a: -weight[a])
        # Name: höchstens zwei Archetypen des Decks. Hat keiner genug verschiedene Karten, der mit den meisten Kopien
        # (mind. HISTORY_MIN_COPIES), aber ohne Handtraps (3× Maxx "C" macht noch kein „"C"“-Deck)
        main_types = (deck_archetypes((self.info(cid), 1) for cid in card_ids)
                      or [a for a in ranked if weight[a] >= HISTORY_MIN_COPIES and a not in staples])[:2]
        if main_types:
            name = " / ".join(main_types)
        elif names:
            name = max(set(names), key=lambda n: (names.count(n), n))  # häufigste Karte
        else:
            name = f"Deck mit {len(card_ids)} Karten"
        return name, ", ".join(ranked), main, extra, names
