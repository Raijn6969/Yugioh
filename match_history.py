"""
Winrate-Tracker: erfasst die eigenen Duelle aus Master Duel (nur Speicher-Modus, nur lesend).

Master Duel hält Server-Antworten im Speicher (ClientWork, siehe md_memory). Der Wächter schaut regelmäßig nur,
welches Menü vorne ist, und liest Daten ausschließlich auf Menü-Bildschirmen – nie während eines Duells:
  - Deck-Auswahl: Beim Durchblättern der Decks liegen ihre Karten in "DeckList", Namen in "Deck/list". Jedes Deck
    wird mit seiner ID gemerkt (Datenbank, md_decks) – welches gewählt ist, steht nur als ID ("Deck/maindeck_id").
    Ein Deck muss also nur einmal in der Deck-Auswahl angesehen werden; danach reicht die ID.
  - Münzwurf (DuelStartViewController): "Duel" sagt, wer den Münzwurf gewonnen hat ("choice"); nach der Wahl kommt
    "pvp_choice" aus eigener Sicht: 1 = man ist Zweiter, 0 = man fängt an – egal, wer gewählt hat und welche
    Spieler-Nummer man hat (live geprüft: gewonnen/verloren, myid 0 und 1). Kurz vor dem Duell (oft nur Bruchteile
    einer Sekunde, nicht immer zu sehen) ersetzt das Spiel
    "Duel" durch die Duell-Einstellungen: "FirstPlayer" (wer anfängt – auch wenn man selbst gewählt hat), "Choice"
    (Münzwurf-Gewinner), "MyID", "did" (Duell-ID) und das eigene Deck ("Deck"[MyID], Konami-IDs). Darum wird dort
    häufiger nachgesehen.
  - Ergebnis-Bildschirm: "DuelResult" mit Duell-ID, Modus und Ergebnis → Match wird gespeichert ("live").
  - Match History (falls man sie öffnet): die letzten Duelle vollständig (Zugzahl, beide Decks, wer angefangen hat).
    Gelesen alle CHECK_INTERVAL, solange sie offen ist (die Server-Antwort kommt erst nach dem Öffnen), und einmal
    beim Verlassen (nicht, wenn danach ein Duell läuft).
    Ergänzt fehlende Duelle und ersetzt Live-Einträge derselben Duell-ID.
Solange "DuelClient" offen ist, wird nichts gelesen (außer auf dem Ergebnis-Bildschirm darüber).
Das eigene Deck wird nach seinen Archetypen benannt wie im Verlauf, dazu der Name in Master Duel.
"""

import threading
import time
from collections import Counter
from typing import Callable, Dict, List, NamedTuple, Optional

from debug_log import clear_changed, dlog, dlog_changed
from replay_recorder import is_replay

HISTORY_VIEW = "ColosseumHistoryViewController"  # Menü "Match History"
COIN_TOSS_VIEW = "DuelStartViewController"        # Münzwurf vor dem Duell (noch Menü)
RESULT_VIEW = "DuelResultViewController"          # Ergebnis nach dem Duell
EDITOR_VIEW = "DeckEditViewController2"           # Deck-Editor (andere View darüber = verdeckt)
DUEL_VIEWS = ("DuelClient",)                      # das Duell selbst: dann nichts lesen
CHECK_INTERVAL = 1.5   # Sekunden zwischen zwei Blicken auf die offenen Menüs
FAST_INTERVAL = 0.25   # … solange das Overlay sichtbar ist: eine Ansicht über dem Editor soll es schnell ausblenden
COIN_TOSS_INTERVAL = 0.2  # … solange der Münzwurf vorne ist (nach der Wahl bleibt er manchmal < 1 s)
HISTORY_SIZE = 20     # so viele Duelle zeigt die Match History in Master Duel
REMIND_AT = (15, 18)  # Erinnerung, die Match History zu öffnen (ab HISTORY_SIZE nach jedem Duell)
PENDING_MAX_AGE = 3 * 3600.0  # Münzwurf-Info gilt höchstens so lange für das nächste Ergebnis
SAME_TOSS = 120.0  # Sekunden: so lange gehört eine schon gelesene Wahl noch zum selben Münzwurf
OFFLINE_PAUSE = 600.0  # Sekunden: nach einem Netzfehler beim Nachschlagen neuer Karten nicht gleich wieder versuchen

# Spielmodi (Enum GameMode des Spiels)
FREE, RANKED, ROOM, RATING = 1, 3, 10, 19
GAME_MODES = {1: "Frei", 3: "Ranked", 4: "Turnier", 10: "Raum", 11: "Exhibition", 12: "Duelist Cup", 13: "Event",
              14: "Team", 15: "Duel Trial", 16: "WCS", 17: "Versus", 18: "WCS-Finale", 19: "Rating", 20: "RDC",
              21: "Dice Rally", 27: "Event"}
MAIN_DECK_MODES = (FREE, RANKED, ROOM)  # Modi mit dem normal gewählten Deck (andere: Event-/Leih-Decks)
# Ergebnis (Enum ResultType) und Spielende (Enum FinishType, Auswahl)
WIN, LOSS, DRAW = 1, 2, 3
FINISH_SURRENDER = 4
PVP_SECOND = 1  # pvp_choice.choice aus eigener Sicht: 1 = Zweiter, 0 = Erster


class MatchRecord(NamedTuple):
    """Ein Duell (Karten als Konami-IDs)."""
    did: str
    played_at: float
    mode: int
    result: int                # WIN, LOSS, DRAW
    first: Optional[bool]      # selbst angefangen? None = unbekannt
    turns: int                 # 0 = unbekannt (live erfasst)
    finish: int
    my_main: List[int]
    my_extra: List[int]
    opp_main: List[int]        # leer = unbekannt (live erfasst)
    opp_extra: List[int]
    md_deck: str = ""          # Name des eigenen Decks in Master Duel
    source: str = "history"    # "live" oder "history"
    coin: Optional[bool] = None  # Münzwurf gewonnen? None = unbekannt (nur live erfasst, nicht in der Match History)


def mode_name(mode: int) -> str:
    return GAME_MODES.get(mode, f"Modus {mode}")


def _ints(values) -> List[int]:
    return [int(v) for v in values or [] if isinstance(v, int) and v > 0]


def _cards(deck, part: str) -> List[int]:
    return _ints(((deck or {}).get(part) or {}).get("CardIds"))


def parse_history(data) -> List[MatchRecord]:
    """ClientWork["DuelHistory"] = {Saison/Event: {Nr.: Duell}} → Matches, jedes Duell einmal."""
    records: Dict[str, MatchRecord] = {}
    for group in (data or {}).values():
        if not isinstance(group, dict):
            continue  # z.B. "replay_limit_ts"
        for entry in group.values():
            try:
                did, me = entry.get("did"), entry.get("myid")
                decks = entry.get("deck") or []
                if did is None or me not in (0, 1) or len(decks) != 2 or entry.get("invalid"):
                    continue
                first_player = entry.get("first_player")
                records[str(did)] = MatchRecord(
                    str(did), float(entry.get("time") or 0), int(entry.get("mode") or 0), int(entry.get("res") or 0),
                    first_player == me if first_player in (0, 1) else None, int(entry.get("turn") or 0),
                    int(entry.get("finish") or 0), _cards(decks[me], "Main"), _cards(decks[me], "Extra"),
                    _cards(decks[1 - me], "Main"), _cards(decks[1 - me], "Extra"))
            except (AttributeError, TypeError, ValueError):
                continue  # unerwarteter Eintrag (Spiel-Update?) → überspringen
    return sorted(records.values(), key=lambda r: r.played_at)


class CoinToss(NamedTuple):
    coin: Optional[bool]               # Münzwurf gewonnen?
    first: Optional[bool]              # selbst angefangen? (None = noch nicht gewählt)
    did: Optional[str] = None          # Duell-ID (erst in den Duell-Einstellungen)
    main: Optional[List[int]] = None   # eigenes Deck (Konami-IDs, aus den Duell-Einstellungen)
    extra: Optional[List[int]] = None


def coin_toss(duel) -> Optional[CoinToss]:
    """
    ClientWork["Duel"] beim Münzwurf → wer gewonnen hat und wer anfängt; None ohne Münzwurf.
    Duell-Einstellungen (kurz vor dem Duell): "FirstPlayer", "Choice", "MyID", "did", "Deck".
    Vorher: "choice" = Münzwurf-Gewinner, "pvp_choice"/"choice" = ob man selbst Zweiter ist (1) oder anfängt (0).
    """
    if not isinstance(duel, dict):
        return None
    me = duel.get("MyID")
    if me in (0, 1) and duel.get("FirstPlayer") in (0, 1):
        chooser = duel.get("Choice")
        decks = duel.get("Deck") if isinstance(duel.get("Deck"), list) else []
        mine = decks[me] if len(decks) == 2 and isinstance(decks[me], dict) else {}
        main, extra = _cards(mine, "Main"), _cards(mine, "Extra")
        did = duel.get("did")
        return CoinToss(chooser == me if chooser in (0, 1) else None, duel["FirstPlayer"] == me,
                        str(did) if did is not None else None, main or None, extra if main else None)
    me, chooser = duel.get("myid"), duel.get("choice")
    if me not in (0, 1) or chooser not in (0, 1):
        return None
    pick = (duel.get("pvp_choice") or {}).get("choice")
    if not isinstance(pick, int):
        return CoinToss(chooser == me, None)
    return CoinToss(chooser == me, pick != PVP_SECOND)


def md_decks(deck_list, deck_names) -> list:
    """ClientWork["DeckList"] (Karten) + ["Deck"]["list"] (Namen) → [MdDeck]."""
    from card_stats import MdDeck
    names = {str(k): (v or {}).get("name", "") for k, v in (deck_names or {}).items() if isinstance(v, dict)}
    result = []
    for deck_id, deck in (deck_list or {}).items():
        if isinstance(deck, dict) and isinstance(deck.get("m"), dict):
            result.append(MdDeck(str(deck_id), names.get(str(deck_id), ""), _ints(deck["m"].get("ids")),
                                 _ints((deck.get("e") or {}).get("ids"))))
    return result


def live_record(result, deck, first: Optional[bool], now: float,
                coin: Optional[bool] = None) -> Optional[MatchRecord]:
    """ClientWork["DuelResult"] + gewähltes Deck (MdDeck oder None) → Match; None ohne Duell-ID/Ergebnis."""
    if not isinstance(result, dict):
        return None
    did = (result.get("replayButton") or {}).get("did")
    outcome = (result.get("resultInfo") or {}).get("result")
    if did is None or outcome not in (WIN, LOSS, DRAW):
        return None
    return MatchRecord(str(did), now, int(result.get("mode") or 0), outcome, first, 0, 0,
                       deck.main if deck else [], deck.extra if deck else [], [], [],
                       deck.name if deck else "", "live", coin)


def history_reminder(unconfirmed: int) -> str:
    """Hinweis, die Match History zu öffnen ("" = noch nicht nötig): Sie zeigt nur die letzten HISTORY_SIZE Matches,
    ältere bekommen danach nie mehr Gegner-Deck und Zugzahl."""
    if unconfirmed >= HISTORY_SIZE:
        return (f"Match History öffnen: {unconfirmed} Matches seit dem letzten Mal – bei den ältesten fehlt das "
                f"Gegner-Deck schon (sie zeigt nur die letzten {HISTORY_SIZE}).")
    if unconfirmed in REMIND_AT:
        return (f"Bitte bald die Match History öffnen: {unconfirmed} Matches seit dem letzten Mal, sie zeigt nur die "
                f"letzten {HISTORY_SIZE} (sonst fehlen die Gegner-Decks).")
    return ""


def _describe(db, passcodes: Dict[int, str], main: List[int], extra: List[int], ensure=None):
    """(Deckname, .ydk-Code) zu Konami-IDs; unbekannte fehlen darin (siehe repair_matches)."""
    from deck_export import build_ydk  # erst hier: zieht Bildschirm-Module nach
    main, extra = [passcodes[k] for k in main if k in passcodes], [passcodes[k] for k in extra if k in passcodes]
    if not main + extra:
        return "", ""
    (ensure or db.ensure)(main + extra)
    return db.deck_name(main + extra), build_ydk(main, extra)


def _pack(main: List[int], extra: List[int]) -> str:
    return f"{','.join(map(str, main))}|{','.join(map(str, extra))}"


def _unpack(text: str) -> List[List[int]]:
    return [[int(k) for k in part.split(",") if k] for part in text.split("|")]


def repair_matches(db, ensure: Optional[Callable[[list], object]] = None) -> int:
    """
    Decks nachtragen, in denen beim Speichern Karten unbekannt waren (Artworks, die nur Master Duel kennt und die
    erst später beim Import gelernt werden): aus den gemerkten Roh-IDs, bei älteren Matches aus dem Replay-Mitschnitt.
    Returns: Anzahl der ergänzten Decks.
    """
    raw = {did: [_unpack(mine), _unpack(opp)] for did, mine, opp in db.match_raw()}
    replays = db.replay_match_decks()
    codes = db.match_codes({*raw, *replays})
    passcodes = db.konami_passcodes()
    repaired = 0
    for did, old_codes in codes.items():
        sides = raw.get(did) or replays[did]
        for side, code, (main, extra) in zip(("deck", "opp"), old_codes, sides):
            old = Counter(line for line in code.splitlines() if line.isdigit())
            new = Counter(passcodes[k] for k in main + extra if k in passcodes)
            # Replay: nur ein vorhandenes Deck vervollständigen, nie durch ein anderes ersetzen
            if did not in raw and not (old and old <= new):
                continue
            if new.total() > old.total():
                db.set_match_deck(did, side, *_describe(db, passcodes, main, extra, ensure))
                repaired += 1
        if did in raw and all(k in passcodes for main, extra in sides for k in main + extra):
            db.delete_match_raw(did)
    if repaired:
        dlog(f"[MATCHES] {repaired} unvollständige(s) Deck(s) ergänzt.")
    return repaired


def store_matches(db, records: List[MatchRecord], ensure: Optional[Callable[[list], object]] = None,
                  updated: Optional[list] = None) -> List[MatchRecord]:
    """
    Matches speichern (Decks als Passcodes, benannt nach ihren Archetypen). Neue Duell-IDs kommen dazu; ein
    Live-Eintrag wird durch denselben Eintrag aus der Match History ersetzt. Returns: die neuen Duelle.
    ensure: Karten nachschlagen (Standard db.ensure); fehlt die Info, werden die Matches trotzdem gespeichert.
    updated: bekommt die Live-Einträge, die durch die Match History ergänzt wurden (nicht in der Rückgabe).
    """
    unique: Dict[str, MatchRecord] = {}
    for record in records:  # dasselbe Duell live und aus der Match History → die vollständige Fassung
        if record.did not in unique or record.source == "history":
            live = unique.get(record.did, record)  # Münzwurf und MD-Deckname kennt nur der Live-Eintrag
            unique[record.did] = record._replace(md_deck=record.md_deck or live.md_deck,
                                                 coin=live.coin if record.coin is None else record.coin)
    records = list(unique.values())
    known = db.match_sources(r.did for r in records)
    todo = [r for r in records if r.did not in known or (known[r.did] == "live" and r.source == "history")]
    if not todo:
        return []
    passcodes = db.konami_passcodes()
    rows, raw = [], []
    for r in todo:
        rows.append((r, *_describe(db, passcodes, r.my_main, r.my_extra, ensure),
                     *_describe(db, passcodes, r.opp_main, r.opp_extra, ensure)))
        complete = all(k in passcodes for k in r.my_main + r.my_extra + r.opp_main + r.opp_extra)
        raw.append((r.did, None, None) if complete
                   else (r.did, _pack(r.my_main, r.my_extra), _pack(r.opp_main, r.opp_extra)))
    db.add_matches(rows, raw)
    if updated is not None:
        updated += [r for r in todo if r.did in known]
    return [r for r in todo if r.did not in known]


class MatchWatcher:
    """
    Hintergrund-Thread: Solange der Speicher-Modus verbunden ist (connected), schaut er alle CHECK_INTERVAL
    Sekunden, welches Menü vorne ist, und liest dann die passenden Daten (siehe oben). on_new(neue Matches) kommt aus
    diesem Thread. Bewusst ohne Verweis aufs Overlay (wie EditorWatcher).
    """

    def __init__(self, get_db: Callable[[], object], on_new: Callable[[List[MatchRecord]], None],
                 connected: Callable[[], bool], memory: Callable[[], object], clock: Callable[[], float] = time.time,
                 on_updated: Optional[Callable[[], None]] = None):
        self.get_db = get_db
        self.on_new = on_new
        self.on_updated = on_updated  # Live-Matches durch die Match History ergänzt (auch aus dem Thread)
        self.connected = connected   # Speicher-Verbindung steht (md_memory.is_ready)
        self.memory = memory         # md_memory.shared
        self.clock = clock
        self.enabled = True
        self._fast = False           # Overlay sichtbar: öfter schauen (setzt das Overlay)
        self._wake = threading.Event()  # weckt die Wartezeit, sobald fast auf True springt
        self._started = False        # Daten vom Programmstart (letzte Match History, letztes Ergebnis) übernommen?
        self._views: List[str] = []
        self._card_view = False      # Kartenansicht im Editor offen (Popup ohne neue View im Stapel)
        self._pending: Optional[CoinToss] = None  # vom Münzwurf, bis zum Ergebnis
        self._pending_deck = None                  # gewählte Deck-ID beim Münzwurf
        self._pending_at = 0.0
        self._offline_until = 0.0                  # bis dahin keine Online-Nachschlagen neuer Karten (Netzfehler)
        self._stop = threading.Event()

    @property
    def fast(self) -> bool:
        return self._fast

    @fast.setter
    def fast(self, value: bool) -> None:
        # Ohne Wecken säße der Thread nach dem Wiederzeigen noch bis zu CHECK_INTERVAL in der langen Wartezeit:
        # eine sofort wieder geöffnete Kartenansicht würde viel zu spät erkannt
        if value and not self._fast:
            self._wake.set()
        self._fast = value

    @property
    def in_duel(self) -> bool:
        """Läuft gerade ein Duell (kein Replay)? Stand der letzten Prüfung (nur im Speicher-Modus bekannt)."""
        views = self._views
        return DUEL_VIEWS[0] in views and not is_replay(views)

    @property
    def editor_covered(self) -> bool:
        """Liegt über dem Deck-Editor eine andere Master-Duel-View (Kartenansicht, Filter …)? Letzter Stand."""
        views = self._views
        return EDITOR_VIEW in views and (views[-1] != EDITOR_VIEW or self._card_view)

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="matches").start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        while True:
            self._wake.wait(COIN_TOSS_INTERVAL if self._views[-1:] == [COIN_TOSS_VIEW]
                            else FAST_INTERVAL if self.fast and not self.in_duel else CHECK_INTERVAL)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self.check()
                clear_changed("matches")
            except Exception as e:  # Spiel lädt gerade, Menü im Aufbau … → beim nächsten Mal
                dlog_changed("matches", f"[MATCHES] nicht gelesen: {e}")

    def check(self) -> int:
        """Ein Durchgang. Returns: Anzahl neu erfasster Matches."""
        if not (self.enabled and self.connected()):
            # nichts bekannt (Spiel zu, Texterkennung): kein altes "im Duell" stehen lassen
            self._views, self._card_view = [], False
            return 0
        memory = self.memory()
        views = memory.open_views()
        top = views[-1] if views else ""
        was_history = self._views[-1:] == [HISTORY_VIEW]  # gerade verlassen? Dann noch einmal lesen
        changed, self._views = views != self._views, views
        if changed and DUEL_VIEWS[0] in views and top not in DUEL_VIEWS and not is_replay(views):
            # Nur zum Beobachten (kein Verhalten): liegt etwas über dem Duell (Pausenmenü o. Ä.)? Nur die Namen.
            dlog(f"[MATCHES] Fenster über dem Duell: {' > '.join(views)}")
        if changed and EDITOR_VIEW in views:  # Name der Ansicht über dem Editor (blendet das Overlay aus)
            dlog(f"[MATCHES] Fenster im Editor: {' > '.join(views)}")
        card_view = False
        if top == EDITOR_VIEW and DUEL_VIEWS[0] not in views:
            try:
                card_view = memory.card_view_open()
                clear_changed("card-view")
            except Exception as e:  # Editor im Aufbau / Spiel-Update: wie "zu" (einmal je Fehlertext ins Log)
                dlog_changed("card-view", f"[MATCHES] Kartenansicht nicht lesbar: {e!r}")
        if card_view != self._card_view:
            dlog(f"[MATCHES] Kartenansicht {'offen' if card_view else 'zu'}")
        self._card_view = card_view
        if not top or (DUEL_VIEWS[0] in views and top != RESULT_VIEW):
            return 0  # im Duell bzw. Ladebildschirm: nichts lesen
        if top == COIN_TOSS_VIEW:
            toss = coin_toss(memory.client_work("Duel"))
            if toss is not None:
                old = self._pending
                if old is not None and self.clock() - self._pending_at <= SAME_TOSS and old.did in (None, toss.did):
                    # derselbe Münzwurf (nicht der eines abgebrochenen Duells): Bekanntes nicht wieder vergessen
                    toss = toss._replace(coin=old.coin if toss.coin is None else toss.coin,
                                         first=old.first if toss.first is None else toss.first)
                if old is None or old[:3] != toss[:3]:
                    dlog(f"[MATCHES] Münzwurf {({True: 'gewonnen', False: 'verloren'}).get(toss.coin, '?')}"
                         + {True: ", Erster", False: ", Zweiter"}.get(toss.first, "")
                         + (f" (Duell {toss.did})" if toss.did else ""))
                self._pending, self._pending_at = toss, self.clock()
                self._pending_deck = memory.client_work("Deck", "maindeck_id")
            return 0
        db = self.get_db()
        if db is None:
            return 0
        first_pass = not self._started
        if changed or not self._started:
            decks = md_decks(memory.client_work("DeckList"), memory.client_work("Deck", "list"))
            if decks:
                db.remember_md_decks(decks)
        records = []
        saved = self._pending, self._pending_deck  # _live_record verbraucht sie – bei einem Fehler zurücklegen
        if top == RESULT_VIEW or changed or not self._started:
            # Beim Start liegt evtl. noch ein altes Ergebnis vor: welches Deck das war, ist nicht bekannt
            record = self._live_record(memory, db, first_pass and top != RESULT_VIEW and self._pending is None)
            if record is not None:
                records.append(record)
        if not self._started or top == HISTORY_VIEW or was_history:
            records += parse_history(memory.client_work("DuelHistory"))
        self._started = True
        updated: list = []
        try:
            new = store_matches(db, records, lambda ids: self._ensure(db, ids), updated) if records else []
        except Exception:  # z.B. Datenbank gesperrt: im nächsten Durchgang mit derselben Münzwurf-Info nochmal
            self._pending, self._pending_deck = saved
            raise
        repaired = 0
        if first_pass or new or updated:
            try:
                repaired = repair_matches(db, lambda ids: self._ensure(db, ids))
            except Exception as e:  # Zusatz: die neuen Matches sind schon gespeichert
                dlog(f"[MATCHES] Decks nicht ergänzt: {e}")
        if updated:
            dlog(f"[MATCHES] {len(updated)} Match(es) aus der Match History ergänzt.")
        if new:
            dlog(f"[MATCHES] {len(new)} neue(s) Match(es) erfasst.")
            self.on_new(new)  # aktualisiert die Ansichten ohnehin
        elif (updated or repaired) and self.on_updated:
            self.on_updated()
        return len(new)

    def _ensure(self, db, ids) -> None:
        """Neue Karten online nachschlagen – nach einem Netzfehler OFFLINE_PAUSE lang nicht mehr (der Match-Thread
        sähe sonst bei jedem Deck bis zum Zeitlimit nichts mehr vom Münzwurf/Ergebnis)."""
        if self.clock() < self._offline_until:
            return
        try:
            db.ensure(ids, raise_errors=True)
        except Exception as e:
            self._offline_until = self.clock() + OFFLINE_PAUSE
            dlog(f"[MATCHES] Karten nicht nachgeschlagen ({e}) – {OFFLINE_PAUSE / 60:.0f} Min. kein neuer Versuch.")

    def _live_record(self, memory, db, deck_unknown: bool = False) -> Optional[MatchRecord]:
        result = memory.client_work("DuelResult")
        did = ((result or {}).get("replayButton") or {}).get("did") if isinstance(result, dict) else None
        if did is None or str(did) in db.match_sources([str(did)]):
            return None
        mode = int(result.get("mode") or 0)
        toss, deck_id = CoinToss(None, None), None
        pending = self._pending
        if (pending is not None and self.clock() - self._pending_at <= PENDING_MAX_AGE
                and pending.did in (None, str(did))):  # mit Duell-ID: sicher dieses Duell
            toss, deck_id = pending, self._pending_deck
        self._pending = None  # gehört zu diesem Duell (bzw. zu einem abgebrochenen)
        if toss.coin is None or toss.first is None:
            dlog(f"[MATCHES] Münzwurf für Duell {did} nicht vollständig gelesen "
                 f"(Münzwurf {toss.coin}, Erster {toss.first})")
        if mode == RATING:
            deck_id = memory.client_work("Deck", "ratedeck_id")
        elif mode in MAIN_DECK_MODES and deck_id is None:
            deck_id = memory.client_work("Deck", "maindeck_id")
        deck = db.md_deck(str(deck_id)) if deck_id and mode in MAIN_DECK_MODES + (RATING,) else None
        if toss.main:  # Karten aus den Duell-Einstellungen: auch ohne Blick in die Deck-Auswahl bekannt
            from card_stats import MdDeck
            deck = MdDeck(str(deck_id or ""), deck.name if deck else "", toss.main, toss.extra or [])
        return live_record(result, None if deck_unknown else deck, toss.first, self.clock(), toss.coin)
