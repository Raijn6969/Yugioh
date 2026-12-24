"""
Overlay-Fenster des Master Duel Deck Importers (Import, Export, Deck-Fenster, Kalibrierung, Tempo, Timer).
Fertige Importe kommen in den Verlauf (Deck-Fenster → „Verlauf“). Im Speicher-Modus erfasst match_history die
eigenen Duelle (Deck-Fenster → „Winrate“, Meldung übers Tray-Icon).
Sichtbar nur, wenn Master Duel vorne ist und den Deck-Editor zeigt (editor_watch), während eines Imports/Exports
oder wenn ein Fenster des Importers selbst vorne ist.
"""

import ctypes
from collections import Counter, deque
import tkinter as tk
import tkinter.font as tkfont
import threading
import re
import time
import os
import shutil
import subprocess
import sys
import traceback
import json
import pyperclip
import win32gui
import win32process
from PIL import ImageTk

try:
    # System-DPI-aware (echte Hardware-Pixel). So hat es früher pyautogui beim Import gesetzt – danach lehnt Windows
    # jede Änderung ab (auch SetProcessDpiAwareness). Die Kalibrierung hängt daran: nicht auf PerMonitor ändern.
    ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

from auto_calibration import auto_calibrate
from calibration import CalibrationWizard
from card_stats import CardStatsDB, deck_archetypes, take_recovery_notice
from deck_analysis import current_changes
from deck_export import DeckExporter, save_ydk
from extras_panel import CLOSE_TO_TRAY_KEY, READ_METHOD_KEY, READ_METHODS, ExtrasPanel
from import_engine import DeckImporterCore
from match_history import LOSS, RANKED, WIN, MatchWatcher
from replay_recorder import ReplayRecorder
from app_paths import APP_DIR, APP_VERSION, CONFIG_FILE, LOG_FILE, TESSERACT_CMD
from app_icon import create_icon_image
from dark_dialog import ask_choice, show_message, show_toast
from dark_menu import DarkMenu
from debug_log import append, clear_changed, dlog, dlog_changed, start_run
from editor_hint import EditorHint
from editor_watch import EditorWatcher
from hang_watch import HangWatch
from window_style import BAD, BG, GOOD, INFO, SIZE_TEXT, TEXT, WARN, apply_frame, font, no_activate
from rounded_button import RoundedButton
from status_bar import StatusBar
from ui_parts import add_tip
from tray import TrayIcon
from update_flow import UPDATE_RETRY_MS, UpdateFlow
from utils import DeckCodeError, parse_clipboard, parse_deck_code
from window_automation import find_md_window, get_md_window_size, is_md_process
import bug_report
import md_layout
import md_memory
import motion
import resume_state
import season_review
import single_instance
import update_check
import whats_new
import win_api

MEMORY_RETRY = 30.0  # Sekunden bis zum nächsten Vorlade-Versuch, wenn Master Duel noch nicht bereit war
MEMORY_RETRY_MAX = 600.0  # jeder weitere Fehlversuch verdoppelt die Wartezeit bis hierhin (neues Spiel: zurück)
MEMORY_CHANGED_TEXT = ("Master Duel wurde vermutlich aktualisiert – der Speicher-Modus passt noch nicht dazu. "
                       "Bis zu einem Importer-Update bitte die Texterkennung nutzen.")
# Der Aufbau der Speicher-Verbindung durchsucht den Speicher des Spiels – nie während eines Duells. So lange (Sekunden)
# kann noch keins laufen (Anmeldung, Menü, Gegnersuche): seit ein neu gestartetes Spiel zum ersten Mal vorne ist …
NO_DUEL_FRESH = 120.0
NO_DUEL_KNOWN = 60.0  # … bzw. seit dem Spielstart oder seit der Importer (Neustart, Update) zuletzt keins gesehen hat
NO_DUEL_KEY = "NO_DUEL"  # Config: [Prozess von Master Duel, Zeit] beim Beenden außerhalb eines Duells
MEMORY_WARN_AFTER = 4  # so viele Fehlversuche (mit Master Duel vorne) bis zum Hinweis
STARTED_TOAST_MS = 5000  # Startmeldung "läuft jetzt" über der Taskleiste
REMINDER_DELAY_MS = 6000  # erst das Ergebnis zeigen, dann die Erinnerung an die Match History
MEMORY_ALERT = "Nach Spiel-Update: Speicher nicht lesbar"
SHORT_REMINDER = "Bitte Match History öffnen"
READY = "Bereit für Import"
DONE_MS = 10000  # so lange steht eine grüne Meldung ("kopiert", "erfolgreich" …), dann wieder READY
REMINDER_CHECK_MS = 3000  # so oft prüfen, ob die Match History inzwischen geöffnet wurde (solange der Hinweis steht)
STATUS_DECK_CHARS = 14  # längere MD-Decknamen in der Statuszeile kürzen (Platz neben dem ✕)
MD_FRONT_RETRY_MS = 1000  # Dialoge ohne Zutun des Nutzers warten, bis Master Duel nicht mehr vorne liegt
TOAST_GAP_MS = 300  # Pause zwischen zwei Hinweisen über der Taskleiste
MD_START_CHECK_S = 3  # so oft wird nach dem Start von Master Duel gesucht (für die Startmeldung)
MD_START_NOTICE_DELAY_S = 15  # startet das Spiel erst nach dem Importer: so lange nach dem Erscheinen warten
REVIEW_NOTICE_DELAY_MS =STARTED_TOAST_MS + 2000  # so lange nach dem Start wird der Rückblick-Hinweis geprüft

# Tempo-Profile für die Auswahl: (Config-Wert, Anzeige, Farbe, Menü-Eintrag)
SPEED_PROFILES = [
    ("fast", "Schnell", WARN, "Schnell"),
    ("normal", "Normal", TEXT, "Normal"),
    ("slow", "Langsam", INFO, "Langsam"),
]


def validate_config(raw):
    """
    Prüft Konfigurationswerte auf Gültigkeit und liefert bereinigte Werte sowie Warnungen.
    Verändert ungültige Werte defensiv zu Standardwerten.
    """
    warnings = []
    cleaned = dict(raw)

    speed = cleaned.get("SPEED_PROFILE")
    if speed is not None and speed not in [p[0] for p in SPEED_PROFILES]:
        warnings.append(f"Ungültiges SPEED_PROFILE '{speed}', Fallback auf 'normal'.")
        cleaned["SPEED_PROFILE"] = "normal"

    method = cleaned.get("READ_METHOD")
    if method is not None and method not in READ_METHODS:
        warnings.append(f"Ungültige READ_METHOD '{method}', Fallback auf 'memory'.")
        cleaned["READ_METHOD"] = "memory"

    for coord_key in ("SEARCH_BAR", "FIRST_CARD", "TRASH_BTN", "TRASH_CONFIRM", "UNOWNED_BTN"):
        coord = cleaned.get(coord_key)
        if coord is not None:
            if not (isinstance(coord, (list, tuple)) and len(coord) == 2
                    and all(isinstance(v, (int, float)) for v in coord)):
                warnings.append(f"Koordinate {coord_key} fehlerhaft: {coord}")

    return cleaned, warnings


def fix_tk_scaling(root) -> None:
    """Punktschriften immer so groß wie bei 100 % Windows-Skalierung: Die Maße der Fenster richten sich nach der
    Größe von Master Duel (Pixel), nicht nach der Windows-Skalierung (Tk rechnet Schriften sonst mit dem DPI)."""
    root.tk.call("tk", "scaling", 96 / 72)


class MasterDuelImporter:
    def __init__(self, root, tray: bool = False):
        fix_tk_scaling(root)
        self.root = root
        self.tray = None
        self.is_running = False
        self.is_visible = True  # Status für den Smart Visibility Tracker
        self._seen_other_fg = False  # war seit dem Start schon einmal ein fremdes Fenster vorne?
        self._hidden_by_x = False  # ✕ hat das Overlay im Tray versteckt (bis der Deck-Editor wieder auftaucht)
        self._import_t0 = None  # Startzeit des laufenden Imports (für den Timer)
        self._status_base = READY  # Statustext ohne Laufzeit
        self._status_done = False  # steht gerade eine grüne Meldung, die wieder verschwindet?
        self._moved = False  # Wurde das Fenster seit dem letzten Klick verschoben?
        self._position_warning = False  # Zeigt der Status gerade die Warnung "verdeckt …"?
        self._drag_offset = None  # Mausposition im Fenster beim Start des Verschiebens
        self.extras = None       # Extras-Menü (über der Kartenliste), None = zu
        self._import_code = ""   # Deck-Code des laufenden Imports (kommt danach in den Verlauf)
        self._swap_label = None  # Name des laufenden Side-Tauschs (None = normaler Import)
        self._core = None        # laufender bzw. letzter Import
        self.card_stats = None   # Lokale Karten-Datenbank (erst beim ersten Öffnen der Extras)
        self._last_scan = None   # Letzter Deck-Scan der Extras (wird übernommen, wenn das Deck gleich ist)
        self._memory_thread = None    # Vorladen für den Speicher-Modus (läuft im Hintergrund)
        self._memory_preload_at = float("-inf")  # letzter Versuch (time.monotonic, ab Hochfahren); -inf = noch nie
        self._memory_pid = 0  # Prozess von Master Duel beim letzten Versuch (neu gestartet → Wartezeit zurücksetzen)
        self._md_front_pid, self._no_duel_until = 0, float("-inf")  # siehe NO_DUEL_FRESH (time.monotonic)
        self._memory_structure_pid = 0  # Prozess, für den die Meldung "Spiel aktualisiert" schon kam
        self._memory_warned = False  # Hinweis "Speicher-Modus nicht verfügbar" schon gezeigt (einmal pro Sitzung)
        # Tkinter ist nicht thread-sicher: Der Import-Thread legt UI-Aufträge nur in diese
        # Warteschlange, der Haupt-Thread arbeitet sie regelmäßig ab.
        self._ui_queue = deque()
        self._ui_lock = threading.Lock()
        self._closing = False
        self._toast_free_at = time.monotonic()
        self._toast_count = 0
        self._md_notice_pid = 0  # Prozess von Master Duel, für den die Startmeldung schon kam (einmal je Spielstart)
        self._review_notice_planned = False  # Rückblick-Hinweis: einmal je Lauf, nach der ersten Startmeldung
        self._md_check_at = 0.0  # nächste Suche nach dem Spiel (time.monotonic)
        self._md_found_at = None  # seit wann das Spiel läuft (None = läuft nicht bzw. noch nicht gesucht)
        self._md_checked = False  # schon einmal gesucht? (lief das Spiel schon beim Start des Importers?)
        self._report_running = False  # Fehlerbericht wird gerade erstellt
        # Ist der Deck-Editor zu sehen? (Hintergrund-Thread, prüft nur, solange Master Duel vorne ist)
        self.editor_watch = EditorWatcher(TESSERACT_CMD)
        self.editor_hint = EditorHint(self.root)
        # Hänger-Wächter: schreibt ins Log, wo der Haupt-Thread hängt (Herzschlag in _check_window_focus)
        self.hang_watch = HangWatch(lambda text: append(LOG_FILE, text))
        # Winrate-Tracker: erfasst Duelle am Ergebnis-Bildschirm von Master Duel (Speicher-Modus, nur lesend)
        # Replay-Mitschnitt: liest das Feld nur während eines Replays aus der Match History (replay_recorder)
        self.replay_watch = ReplayRecorder(self._stats_db, connected=md_memory.is_ready, memory=md_memory.shared,
                                           on_saved=lambda info, steps: self._run_on_ui(self._on_replay_saved, info,
                                                                                        steps))
        self.match_watch = MatchWatcher(self._stats_db, lambda new: self._run_on_ui(self._on_new_matches, new),
                                        connected=md_memory.is_ready, memory=md_memory.shared,
                                        on_updated=lambda: self._run_on_ui(self._on_matches_updated))
        # IDs der wiederkehrenden Tk-Timer, damit sie beim Schließen gestoppt werden können
        self._after_ids = {}
        self.updates = UpdateFlow(
            root=root, get_config=lambda: self.config, save_config=self._save_config_safely, status=self.update_status,
            run_on_ui=self._run_on_ui, after_ids=self._after_ids, get_tray=lambda: self.tray,
            busy=lambda: self.is_running, md_in_front=self._md_in_front, md_retry_ms=MD_FRONT_RETRY_MS,
            in_duel=self._in_duel, set_buttons=self._set_buttons, show_overlay=self._show_for_update,
            close=self.close)
        self._focus_errors = set()  # Fehlertypen der Fokus-Schleife, die schon im Log stehen
        self.config = self.load_config()
        self._build_main_ui()
        self._process_ui_queue()
        if self.config.get(READ_METHOD_KEY) not in READ_METHODS:
            # Erster Start: Lesemethode wählen lassen (danach in den Optionen des Deck-Fensters umschaltbar)
            self._after_ids["read_method"] = self.root.after(300, self._ask_read_method)
        self._after_ids["news"] = self.root.after(1200, self._show_news)  # dann steht das Deckbild fest
        if tray:
            # Menü-Aktionen kommen aus dem Tray-Thread → über die UI-Warteschlange in den Tk-Thread
            self.tray = TrayIcon(f"MD Importer {APP_VERSION}",
                                 on_restart=lambda: self._run_on_ui(self.restart),
                                 on_quit=lambda: self._run_on_ui(self.close),
                                 on_update=lambda: self._run_on_ui(self.updates.ask_when_idle),
                                 on_report=lambda: self._run_on_ui(self._create_report),
                                 on_menu=lambda x, y: self._run_on_ui(self._show_tray_menu, x, y))

        # Starte den unsichtbaren Radar für den Fenster-Fokus
        self.editor_watch.start()
        self.hang_watch.start()
        self.match_watch.start()
        self.replay_watch.start()
        self._check_window_focus()
        self._backup_database()
        self.updates.start_check()
        self._run_on_ui(self.updates.show_failed_marker)

    def _check_md_started(self):
        """Startmeldung (bei jedem Start von Master Duel) und Rückblick-Hinweis (einmal je Lauf) kommen erst, wenn das
        Spiel läuft (der Importer kann mit Windows still starten). Läuft es schon, gleich beim ersten Aufruf der
        Fokus-Schleife; sonst alle paar Sekunden nachsehen und erst MD_START_NOTICE_DELAY_S nach dem Erscheinen melden –
        in beiden Fällen erst, wenn Master Duel vorne liegt."""
        now = time.monotonic()
        if now < self._md_check_at:
            return
        self._md_check_at = now + MD_START_CHECK_S
        first, self._md_checked = not self._md_checked, True
        hwnd = find_md_window()
        pid = win_api.window_pid(hwnd) if hwnd else 0
        if not pid:
            self._md_found_at = None
            return
        if pid == self._md_notice_pid:  # an der Prozess-ID: ein neu angelegtes Fenster desselben Spiels zählt nicht
            return
        if self._md_found_at is None:
            self._md_found_at = now
        if not first and now - self._md_found_at < MD_START_NOTICE_DELAY_S:
            return  # Spiel startet gerade (Ladebild, Wechsel ins Vollbild): die Meldung ginge darin unter
        if not self._md_in_front():
            return  # lädt im Hintergrund: erst, wenn man das Spiel nach vorne holt
        self._md_notice_pid, self._md_found_at = pid, None
        dlog("[START] Startmeldung gezeigt (Master Duel läuft).")
        self._queue_toast(started_text())
        if not self._review_notice_planned:
            self._review_notice_planned = True
            # Erst nach der Startmeldung: dann sind Datenbank und Fenster längst bereit
            self._after_ids["review_notice"] = self.root.after(REVIEW_NOTICE_DELAY_MS, self._start_review_notice)

    def _show_config_broken(self, message: str):
        if self._dialog_blocked():
            self._after_ids["config_broken"] = self.root.after(MD_FRONT_RETRY_MS,
                                                               lambda: self._show_config_broken(message))
            return
        show_message(self.root, "Konfiguration beschädigt", message, kind="warning")

    def _queue_toast(self, text):
        """Hinweis über der Taskleiste. Mehrere (Startmeldung, Update, Rückblick) kommen nacheinander,
        nicht übereinander (alle säßen an derselben Stelle)."""
        now = time.monotonic()
        start = max(now, self._toast_free_at)
        self._toast_free_at = start + (STARTED_TOAST_MS + TOAST_GAP_MS) / 1000
        self._toast_count += 1
        key = f"toast{self._toast_count}"
        self._after_ids[key] = self.root.after(int((start - now) * 1000), lambda: self._show_queued_toast(key, text))

    def _show_queued_toast(self, key, text):
        self._after_ids.pop(key, None)
        win = show_toast(self.root, text, duration_ms=STARTED_TOAST_MS)
        self._after_ids["toast_check"] = self.root.after(1000, lambda: self._log_toast_on_top(win))

    def _log_toast_on_top(self, win):
        """Nur zur Fehlersuche: Liegt der Hinweis wirklich oben (Startmeldung kam laut Log, war aber nicht zu sehen)?"""
        self._after_ids.pop("toast_check", None)
        try:
            x, y = win.winfo_rootx() + win.winfo_width() // 2, win.winfo_rooty() + win.winfo_height() // 2
            at = win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), 2)  # GA_ROOT: das Fenster selbst
            state = "oben" if at == int(win.wm_frame(), 16) else f"verdeckt von {win32gui.GetClassName(at)!r}"
            dlog(f"[HINWEIS] Hinweis bei ({x}, {y}) {state}, Master Duel vorne: {self._md_in_front()}.")
        except Exception:  # Hinweis schon weg o. Ä.: nur Diagnose, nichts tun
            pass

    # --- RÜCKBLICK-HINWEIS (einmal pro neuem Monat) ---
    def _start_review_notice(self):
        """Gab es im Vormonat Duelle und wurde auf den Rückblick noch nicht hingewiesen? (Hintergrund-Thread)"""
        self._after_ids.pop("review_notice", None)
        threading.Thread(target=self._review_worker, daemon=True, name="review").start()

    def _review_worker(self):
        db = self._stats_db()
        if db is None:
            return
        try:
            month = season_review.pending_notice(db, self.config.get(season_review.NOTICE_KEY))
        except Exception as e:  # Datenbank gesperrt – dann eben nächstes Mal
            append(LOG_FILE, f"[RÜCKBLICK] Hinweis nicht geprüft: {e}")
            return
        if month:
            self._run_on_ui(self._on_review_ready, *month)

    def _on_review_ready(self, year, month):
        self.config[season_review.NOTICE_KEY] = season_review.month_key(year, month)
        self._save_config_safely()
        self._queue_toast(f"Rückblick für {season_review.MONTHS[month - 1]} ist fertig – Deck → Winrate → Rückblick")

    def _show_tray_menu(self, x: int, y: int):
        if not self.tray:  # kann zwischen Rechtsklick und Tk-Thread beendet worden sein
            return
        self.tray.show_menu(self.root, x, y)
        grabbed = self.root.grab_current()
        if grabbed is not None:  # der Griff einer offenen Meldung schluckte sonst die Klicks im Menü
            grabbed.grab_release()
            menu = self.tray._menu.window

            def regrab(event):
                if event.widget is menu and grabbed.winfo_exists():
                    grabbed.grab_set()
            menu.bind("<Destroy>", regrab, add="+")

    def _dialog_blocked(self) -> bool:
        """Fenster ohne Zutun des Nutzers warten: Master Duel vorne oder schon eine Meldung offen."""
        return self.root.grab_current() is not None or self._md_in_front()

    # --- FEHLERBERICHT (Tray-Menü) ---
    def _create_report(self):
        """ZIP mit Log, Einstellungen und Systeminfos in den Downloads-Ordner (im Hintergrund)."""
        if self._report_running:
            return
        self._report_running = True
        self.update_status("Fehlerbericht wird erstellt …", INFO)
        db = self._stats_db()

        def work():
            try:
                result = (bug_report.create(db), "")
            except Exception as e:  # Ordner nicht beschreibbar, Platte voll …
                result = (None, str(e))
            self._run_on_ui(self._on_report_done, *result)

        threading.Thread(target=work, daemon=True, name="report").start()

    def _on_report_done(self, path, error):
        self._report_running = False
        if path is None:
            append(LOG_FILE, f"[BERICHT] Fehlerbericht nicht erstellt: {error}")
            self.update_status("Fehlerbericht fehlgeschlagen", BAD)
            if self.tray:
                self.tray.notify(f"Fehlerbericht nicht erstellt: {error}", "MD Importer")
            return
        self.update_status("Fehlerbericht gespeichert", GOOD)
        if self.tray:
            self.tray.notify(f"Fehlerbericht gespeichert: {os.path.basename(path)} (Downloads)", "MD Importer")
        bug_report.reveal(path)

    def _backup_database(self):
        """Einmal am Tag die eigene Datenbank sichern (im Hintergrund; danach stündlich nachsehen, falls das
        Programm über Mitternacht läuft)."""
        import card_stats
        import db_backup

        def work():
            db_backup.backup(card_stats.DB_FILE)
            try:
                card_stats.CardStatsDB().rename_decks()  # nur nach einer neuen Namensregel
            except Exception as e:  # gesperrt …: beim nächsten Mal
                dlog(f"[DATENBANK] Decks nicht umbenannt: {e}")
        threading.Thread(target=work, daemon=True, name="backup").start()
        self._after_ids["backup"] = self.root.after(db_backup.CHECK_INTERVAL_MS, self._backup_database)

    def load_config(self):
        base_config = {
            "SEARCH_BAR": [1404, 245], "FIRST_CARD": [1390, 400],
            "TRASH_BTN": [1246, 127], "TRASH_CONFIRM": [1167, 665],
            "UNOWNED_BTN": [1786, 209],
            "OFFSET_X": 88, "OFFSET_Y": 140,
            "CLICK_SPEED": 0.03,
            "LANGUAGE": "en",
            "IS_CALIBRATED": False,
            # Skaliert kritische Wait-Zeiten für schwächere PCs.
            # "fast" = 0.85x (high-end), "normal" = 1.0x (default), "slow" = 1.5x (alter/langsamer PC)
            "SPEED_PROFILE": "normal",
            "DECK_HOVER_SCAN_ENABLED": True
        }
        loaded = base_config.copy()
        needs_save = True

        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    file_data = json.load(f)
                    for key, val in file_data.items():
                        loaded[key] = val
                needs_save = any(k not in file_data for k in base_config)
            except Exception as e:
                # Beschädigte Config NICHT mit Defaults überschreiben (sonst ist die Kalibrierung weg).
                # Sicherungskopie anlegen, damit sie auch nach einer Neu-Kalibrierung erhalten bleibt.
                needs_save = False
                backup = CONFIG_FILE + ".defekt.bak"
                try:
                    shutil.copyfile(CONFIG_FILE, backup)
                except Exception:
                    backup = "(Sicherung fehlgeschlagen)"
                message = (f"{CONFIG_FILE} konnte nicht gelesen werden:\n{e}\n\n"
                           f"Die Datei wurde NICHT überschrieben. Sicherung: {backup}\n\n"
                           "Bitte den Fehler in der Datei korrigieren und neu starten oder neu kalibrieren.")
                self._after_ids["config_broken"] = self.root.after(0, lambda: self._show_config_broken(message))

        loaded, config_warnings = validate_config(loaded)
        for w in config_warnings:
            dlog(f"[CONFIG] {w}")
        self.config = loaded
        if needs_save:
            self.save_config()
        return loaded

    def save_config(self):
        # Atomar speichern: erst Temp-Datei, dann ersetzen → Config nie halb geschrieben
        tmp_path = CONFIG_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self.config, f, indent=4)
        os.replace(tmp_path, CONFIG_FILE)

    def _build_main_ui(self):
        self.root.withdraw()  # Erst nach dem Aufbau zeigen (Breite hängt vom Inhalt ab)
        self.root.title(f"MD IMPORTER {APP_VERSION}")
        # App-Icon auch für Dialoge (Fortsetzen?, Ergebnis); Referenz halten, sonst räumt Python es weg
        self._icon_photo = ImageTk.PhotoImage(create_icon_image(64), master=self.root)
        self.root.iconphoto(True, self._icon_photo)
        self.root.overrideredirect(True)
        self.root.wm_attributes("-topmost", True)
        self.root.wm_attributes("-alpha", 0.95)
        self.root.configure(bg=BG)

        # --- DYNAMISCHE SKALIERUNG & 0-PIXEL POSITIONIERUNG ---
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()

        scale = max(1.0, screen_h / 1080.0)
        motion.set_rate(self.config.get(motion.RATE_KEY, "auto"))
        motion.set_enabled(self.config.get("DECK_HOVER_ANIMATION", True))  # Option "Animation" im Deck-Fenster

        self.root.bind("<ButtonPress-1>", self.start_move)
        self.root.bind("<B1-Motion>", self.do_move)
        self.root.bind("<ButtonRelease-1>", self.end_move)

        font_main = font(SIZE_TEXT, scale, bold=True)
        self._scale = scale

        # Zustand, ✕ und Knöpfe liegen auf dem Bild des zuletzt importierten Decks (status_bar)
        self.bar = StatusBar(self.root, scale, self._on_close_clicked)
        self.bar.pack(fill=tk.BOTH, expand=True)
        self.status_label, self.meter = self.bar.status, self.bar.meter
        self.status_label.config(text=READY)

        btn_frame = self.bar
        btn_size = dict(font=font_main, padx=int(14 * scale), pady=int(5 * scale))

        # Importieren, Exportieren und Deck gleich breit: so breit wie der breiteste Text
        measure = tkfont.Font(font=font_main).measure
        same_w = max(measure(text) + 2 * btn_size["padx"] for text in ("Importieren", "Exportieren"))
        # Lesemethode (Speicher oder Texterkennung) steht in den Optionen des Deck-Fensters
        self.start_btn = RoundedButton(btn_frame, text="Importieren", command=self.start_import_thread,
                                       role="primary", min_width=same_w, **btn_size)
        self.export_btn = RoundedButton(btn_frame, text="Exportieren", command=self.start_export_thread,
                                        role="neutral", min_width=same_w, **btn_size)
        self.extras_btn = RoundedButton(btn_frame, text="Deck", command=self.toggle_extras, role="neutral",
                                        min_width=same_w, **btn_size)

        # Tempo-Auswahl ganz rechts: Button mit ▾, öffnet ein Auswahlmenü (nach oben, da das
        # Fenster am unteren Bildschirmrand sitzt). Die aktuelle Wahl ist im Menü markiert.
        # Feste Breite für den längsten Eintrag, damit der Button beim Umschalten nicht springt.
        self.speed_var = tk.StringVar(value=SPEED_PROFILES[self._current_speed_index()][0])
        longest = max(measure(f"Tempo: {label} ▾") for _, label, _, _ in SPEED_PROFILES)
        self.speed_btn = RoundedButton(btn_frame, role="neutral", min_width=longest + 2 * btn_size["padx"], **btn_size)
        # große Zeilen gegen Fehlklicks
        self.speed_menu = DarkMenu(self.root, font=font(SIZE_TEXT, scale), row_pady=int(8 * scale), scale=scale)
        for key, _, _, menu_text in SPEED_PROFILES:
            self.speed_menu.add_radiobutton(label=menu_text, value=key, variable=self.speed_var,
                                            command=self._on_speed_selected)
        self.speed_btn.config(menu=self.speed_menu)
        self._refresh_speed_button()
        self._build_memory_alert(btn_size)
        self.bar.fit([self.start_btn])
        self._show_buttons()

        # Fenstergröße nach Inhalt: mindestens wie bisher, breiter falls die Buttons mehr brauchen
        self.root.update_idletasks()
        win_w = self._content_width()
        # So flach wie möglich: Höhe nach Inhalt (Statuszeile + Buttons), damit das Overlay am
        # unteren Rand nicht in die Kartenliste von Master Duel ragt
        win_h = self.root.winfo_reqheight()

        # Position: Mittig auf der X-Achse, 0 Pixel Abstand zum unteren Rand
        # (bezogen auf das Master-Duel-Fenster, falls es läuft: im Fenstermodus nicht am Bildschirmrand darunter)
        frame = md_layout.md_frame()
        left, top, width, height = tuple(frame) if frame else (0, 0, screen_w, screen_h)
        x_pos = min(int((width - win_w) / 2) + int(width * 0.25) + left, screen_w - win_w)
        y_pos = min(int(top + height - win_h), screen_h - win_h)

        # Zuletzt gemerkte Position verwenden, sofern sie noch auf einem Bildschirm liegt
        saved_pos = self.config.get("WINDOW_POS")
        if self._is_position_visible(saved_pos, win_w, win_h):
            x_pos, y_pos = int(saved_pos[0]), self._snap_to_bottom(int(saved_pos[1]), win_h)

        self.root.geometry(f"{win_w}x{win_h}+{x_pos}+{y_pos}")
        self.root.deiconify()
        apply_frame(self.root)
        no_activate(self.root)  # Klicks lassen Master Duel aktiv (sonst Taskleiste über dem Spiel)
        self.root.update_idletasks()
        self._check_overlay_position()  # gemerkte Position könnte über dem Deck liegen
        self._after_ids["bar_deck"] = self.root.after(300, self._show_deck)  # erst die Leiste, dann ihr Bild

    # --- SPEICHER NICHT LESBAR: Auswege direkt in der Leiste ---
    def _build_memory_alert(self, btn_size: dict):
        """Ersatz für die Knopfzeile, solange der Speicher-Modus nach einem Spiel-Update nicht geht."""
        self._alert_buttons, self._alert_shown = [], False
        for text, command, role, tip in (
                ("Texterkennung nutzen", lambda: self._set_read_method("ocr"), "primary",
                 "Karten vom Bildschirm lesen. Zurück geht es unter Deck, Optionen"),
                ("Fehlerbericht", self._create_report, "neutral", "Zip-Datei mit Log für den Entwickler, in Downloads"),
                ("Später", self._hide_memory_alert, "neutral", "Hinweis ausblenden")):
            button = RoundedButton(self.bar, text=text, command=command, role=role, **btn_size)
            self._alert_buttons.append(button)
            add_tip(button, tip, self._scale)

    def _main_buttons(self):
        """Knöpfe der Leiste. Bei "Speicher lesen" ist Tempo nur noch Reserve → steht in den Optionen."""
        buttons = [self.start_btn, self.export_btn, self.extras_btn]
        return buttons if self._use_memory() else buttons + [self.speed_btn]

    def _show_buttons(self):
        main = [self.start_btn, self.export_btn, self.extras_btn, self.speed_btn]
        shown = self._alert_buttons if self._alert_shown else self._main_buttons()
        self.bar.show_row(shown, [b for b in main + self._alert_buttons if b not in shown])

    def _show_memory_alert(self):
        self._alert_shown = True
        self._show_buttons()

    def _hide_memory_alert(self):
        if self._alert_shown:
            self._alert_shown = False
            self._show_buttons()
            self.update_status(READY, GOOD)

    # --- SMART VISIBILITY TRACKER ---
    @staticmethod
    def _is_md_active(fg_hwnd, fg_pid):
        """Ist das aktive Fenster Master Duel (Vollbild oder Fenster)? Nur über den Prozess – sonst erschien das
        Overlay auch über einem Browser mit einem Master-Duel-Video (Titel enthält "Master Duel")."""
        return is_md_process(fg_pid)

    def _md_in_front(self) -> bool:
        """Liegt Master Duel gerade vorne – oder läuft ein Duell (im Fenstermodus auch, wenn kurz ein anderes Fenster
        vorne ist)? Ein Dialog holt sich den Fokus (im Vollbild kann das Spiel minimieren): Dialoge ohne Zutun des
        Nutzers warten, bis es nicht mehr so ist."""
        watch = getattr(self, "match_watch", None)   # beim Laden der Konfiguration gibt es ihn noch nicht
        if watch is not None and watch.in_duel:
            return True
        try:
            fg_hwnd = win32gui.GetForegroundWindow()
            if not fg_hwnd:
                return False
            _, fg_pid = win32process.GetWindowThreadProcessId(fg_hwnd)
            return fg_pid != os.getpid() and self._is_md_active(fg_hwnd, fg_pid)
        except Exception:
            return False

    def _check_window_focus(self):
        """Loop, der alle 300ms prüft, welches Fenster in Windows gerade vorne liegt (vor dem ersten Erscheinen öfter)."""
        self.hang_watch.beat()
        try:
            self._check_md_started()
            fg_hwnd = win32gui.GetForegroundWindow()
            if fg_hwnd:
                _, fg_pid = win32process.GetWindowThreadProcessId(fg_hwnd)
                my_pid = os.getpid()

                md_active = fg_pid != my_pid and self._is_md_active(fg_hwnd, fg_pid)
                # Editor-Prüfung nur mit Master Duel vorne – und nicht, solange ein eigenes Fenster (Mouseover,
                # Duell-Ansicht …) über der Überschrift "Main Deck" liegt: Sonst läse die OCR unser Fenster
                self.editor_watch.md_front = md_active
                self.editor_watch.paused = (bool(self.extras and self.extras.hover.visible)
                                            or (md_active and self._own_window_over_header()))
                self.match_watch.enabled = self._use_memory()
                self.replay_watch.enabled = self._use_memory()
                if md_active and fg_pid != self._md_front_pid:  # auch bei Texterkennung merken
                    self._no_duel_until = time.monotonic() + self._no_duel_for(fg_pid)
                    self._md_front_pid = fg_pid
                waiting = md_active and self._use_memory() and self._preload_memory()
                self.editor_watch.find_tile = waiting
                self.editor_hint.show(self.editor_watch.tile if waiting else None)
                # Beim Start (Autostart) ist oft das eigene Fenster vorne und bliebe es bis zum nächsten Klick:
                # "eigenes Fenster vorne" zählt erst, nachdem einmal ein anderes Fenster vorne war
                self._seen_other_fg = self._seen_other_fg or fg_pid != my_pid
                if self._should_show(fg_pid == my_pid and self._seen_other_fg, md_active):
                    if not self.is_visible:
                        self.root.wm_attributes("-alpha", 0.95)
                        self.is_visible = True
                        self.bar.appear()
                        self._expire_status()
                        dlog("[UI] gezeigt: Editor")
                else:
                    if self.is_visible:
                        self.root.wm_attributes("-alpha", 0.0)  # Verstecken!
                        self.is_visible = False
                        dlog(f"[UI] ausgeblendet: {self._hide_reason(md_active)}")
                # Kartenansicht über dem Editor: schnell bleiben, damit das Wiedereinblenden nicht träge wirkt
                self.match_watch.fast = self.is_visible or (md_active and self.match_watch.editor_covered)
                if self.extras:
                    self.extras.set_visible(self.is_visible)
        except Exception as e:
            # Läuft alle 300 ms; ein einzelner Fehlschlag (Fenster gerade geschlossen) ist egal – aber jeder
            # Fehlertyp kommt einmal ins Log, sonst bliebe ein dauerhafter Fehler unsichtbar
            if type(e).__name__ not in self._focus_errors:
                self._focus_errors.add(type(e).__name__)
                dlog(f"[FOKUS] Fehler in der Fokus-Prüfung (weitere gleicher Art nicht):\n{traceback.format_exc()}")
        finally:
            soon = self.editor_watch.md_front and self.editor_watch.fast
            self._after_ids["focus"] = self.root.after(50 if soon else 300, self._check_window_focus)

    def _own_window_over_header(self) -> bool:
        """Liegt ein eigenes, sichtbares Fenster (außer dem Overlay) über der Überschrift "Main Deck"?"""
        try:
            frame = md_layout.md_frame()
            if frame is None:
                return False
            r = frame.region(*md_layout.MAIN_HEADER_REGION)
            left, top, right, bottom = r["left"], r["top"], r["left"] + r["width"], r["top"] + r["height"]
            todo = list(self.root.winfo_children())
            while todo:
                w = todo.pop()
                todo.extend(w.winfo_children())
                if not isinstance(w, tk.Toplevel) or not w.winfo_viewable():
                    continue
                if float(w.wm_attributes("-alpha")) <= 0:
                    continue
                x, y = w.winfo_rootx(), w.winfo_rooty()
                if x < right and x + w.winfo_width() > left and y < bottom and y + w.winfo_height() > top:
                    return True
        except tk.TclError:
            pass
        return False

    def _hide_reason(self, md_active: bool) -> str:
        """Nur fürs Log: warum ist das Overlay gerade nicht sichtbar?"""
        if not md_active:
            return "Master Duel nicht vorne"
        if self.match_watch.editor_covered:
            return "Kartenansicht"
        if self.editor_watch.visible is None and self.match_watch.in_duel:
            return "Duell, Editor nicht prüfbar"
        return "kein Deck-Editor" if self.editor_watch.visible is False else "ausgeblendet (✕)"

    def _should_show(self, own_window_in_front: bool, md_in_front: bool) -> bool:
        """
        Sichtbar: ein Fenster des Importers ist vorne (z.B. gerade angeklickt), oder Master Duel ist vorne und
        zeigt den Deck-Editor (noch nicht erkannt: nein; nicht prüfbar: ja, außer im Duell) – während eines Imports
        immer, ebenso während eines Updates (sonst sähe man den Fortschritt nicht).
        """
        show = own_window_in_front or self.updates.running or (
            md_in_front and (self.is_running or (self.editor_watch.visible is not False
                                                 and not (self.editor_watch.visible is None
                                                          and self.match_watch.in_duel)
                                                 and not self.match_watch.editor_covered)))
        if self._hidden_by_x and not (self.is_running or self.updates.running):
            # erst nach einer Pause ohne Overlay (Editor verlassen) wieder zeigen; Kartenansicht darüber ist keine
            self._hidden_by_x = show or self.match_watch.editor_covered
            return False
        return show

    # --- LESEMETHODE: Speicher (nur lesend) oder Texterkennung ---
    def _use_memory(self) -> bool:
        return self.config.get(READ_METHOD_KEY) == "memory"

    def _ask_read_method(self):
        """Beim ersten Start fragen, wie Karten gelesen werden sollen (gilt für Import, Deck-Scan und Export)."""
        self._after_ids.pop("read_method", None)
        if self._dialog_blocked():
            self._after_ids["read_method"] = self.root.after(MD_FRONT_RETRY_MS, self._ask_read_method)
            return
        choice = ask_choice(
            self.root, "Wie sollen Karten gelesen werden?",
            "Speicher lesen (empfohlen): liest die Karten-IDs direkt aus Master Duel – schneller, ohne Lesefehler, "
            "nur lesend. Konami erlaubt das nicht ausdrücklich (wie bei Trackern, z. B. untapped.gg) – auf eigenes "
            "Risiko.\n\n"
            "Texterkennung: liest Kartennamen vom Bildschirm – langsamer, ganz ohne Zugriff aufs Spiel.\n\n"
            "Umschalten: Deck → Optionen.",
            [("Speicher lesen", "memory", "primary"), ("Texterkennung", "ocr", "neutral")])
        if choice is None:
            return  # nichts gewählt: Texterkennung, beim nächsten Start wird wieder gefragt
        self._set_read_method(choice)

    def _show_news(self):
        """Nach einem Update einmal zeigen, was neu ist – nicht über dem Spiel."""
        self._after_ids.pop("news", None)
        if whats_new.is_due(self.config):
            if self._dialog_blocked() or self.is_running:
                self._after_ids["news"] = self.root.after(MD_FRONT_RETRY_MS, self._show_news)
                return
            whats_new.show(self.root, self.bar.codes)
        if self.config.get(whats_new.SEEN_KEY) != APP_VERSION:
            self.config[whats_new.SEEN_KEY] = APP_VERSION
            self._save_config_safely()

    def _set_read_method(self, choice: str):
        self.config[READ_METHOD_KEY] = choice
        self._save_config_safely()
        self._update_speed_button()
        self._hide_memory_alert()
        self.update_status(f"Lesemethode: {READ_METHODS[choice]}", GOOD)

    def _no_duel_for(self, pid: int) -> float:
        """Master Duel ist zum ersten Mal vorne: So viele Sekunden kann darin noch kein Duell laufen (≤ 0: unklar)."""
        age = win_api.process_age(pid)
        if age is None:
            return float("-inf")
        if age < (win_api.process_age(os.getpid()) or 0.0):  # nach dem Importer gestartet
            return NO_DUEL_FRESH
        seen_pid, seen_at = self.config.get(NO_DUEL_KEY) or (0, 0.0)
        return NO_DUEL_KNOWN - (min(age, time.time() - seen_at) if seen_pid == pid else age)

    def _duel_ruled_out(self) -> bool:
        """Läuft sicher kein Duell? Ohne Speicherzugriff: Spiel gerade erst gestartet oder Deck-Editor zu sehen."""
        return time.monotonic() < self._no_duel_until or (
            self.editor_watch.visible is True and not self.editor_watch.paused)

    def _preload_memory(self) -> bool:
        """
        Speicher-Modus schon vorbereiten, sobald Master Duel läuft (Hintergrund-Thread, nur lesend).
        Der Import muss dann nicht erst warten; die Verbindung gilt, solange das Spiel läuft.
        Könnte gerade ein Duell laufen (Importer erst später gestartet), wartet das bis zum Deck-Editor.
        Returns: wartet es gerade darauf?
        """
        if md_memory.is_ready():
            self._hide_memory_alert()  # Verbindung steht wieder
            return False
        if self._memory_thread is not None and self._memory_thread.is_alive():
            return False
        pid = md_memory.master_duel_pid()
        if pid != self._memory_pid:  # Master Duel (neu) gestartet: wieder von vorn versuchen
            self._memory_pid, self._memory_preload_at = pid, float("-inf")
            md_memory.reset_preload_failures()
        if (missing := md_memory.structure_missing()) is not None:  # Fall (a): weiter scannen ist sinnlos
            if self._memory_structure_pid != pid:
                self._memory_structure_pid = pid
                self._warn_memory_changed(missing)
            return False
        failures = md_memory.preload_failures()
        if not self._memory_warned and failures >= MEMORY_WARN_AFTER:
            self._memory_warned = True
            self._warn_memory_unavailable()
        # nach jedem Fehlversuch doppelt so lange warten (30 s, 60 s, … höchstens MEMORY_RETRY_MAX)
        if time.monotonic() - self._memory_preload_at < min(MEMORY_RETRY * 2 ** max(0, failures - 1),
                                                           MEMORY_RETRY_MAX):
            return False
        if not self._duel_ruled_out():
            dlog_changed("memory-wait", "[SPEICHER] Vielleicht läuft ein Duell: Verbindung erst im Deck-Editor.")
            return True
        clear_changed("memory-wait")
        self._memory_preload_at = time.monotonic()
        self._memory_thread = threading.Thread(target=md_memory.preload, daemon=True)
        self._memory_thread.start()
        return False

    def _warn_memory_unavailable(self, status: bool = True):
        """Der Speicher-Modus verbindet sich seit Minuten nicht (meist ein Master-Duel-Update): Der Import weicht
        still auf die Texterkennung aus, der Winrate-Tracker würde aber unbemerkt nichts mehr erfassen."""
        text = ("Speicher-Modus verbindet sich nicht (Master-Duel-Update?). Der Import nutzt die Texterkennung, "
                "Duelle werden gerade nicht für die Winrate erfasst.")
        dlog(f"[MEMORY] {text} Letzter Fehler: {md_memory.last_error()}")
        if status:  # nach einem Vorgang bleibt dessen Ergebnis ("Import Erfolgreich!") in der Statuszeile stehen
            self.update_status(MEMORY_ALERT, WARN)
            self._show_memory_alert()
        if self.tray:
            self.tray.notify(text, "MD Importer")
        self._repair_check("")

    def _warn_memory_changed(self, missing):
        """Master Duel läuft, aber Klassen/Felder fehlen: einmal pro Spiel-Prozess melden."""
        dlog(f"[MEMORY] Spiel-Update vermutet, fehlende Namen: {', '.join(missing)}")
        self.update_status(MEMORY_ALERT, WARN)
        self._show_memory_alert()
        if self.tray:
            self.tray.notify(MEMORY_CHANGED_TEXT, "MD Importer")
        self._repair_check(MEMORY_CHANGED_TEXT)

    def _repair_check(self, text: str):
        """Speicher-Modus kaputt (meist nach einem Master-Duel-Update): gleich nach einer neueren Importer-Version
        sehen – die repariert das in der Regel. Danach der Hinweis mit Update bzw. Texterkennung (Hintergrund-Thread,
        der Fokus-Timer wartet nicht aufs Netz)."""
        def work():
            release = self.updates.release or update_check.find_update(
                APP_VERSION, log=lambda message: append(LOG_FILE, message))
            self._run_on_ui(self._offer_repair, release, text)
        threading.Thread(target=work, daemon=True, name="repair-update").start()

    def _offer_repair(self, release, text: str):
        self.updates.note_release(release)
        self._offer_ocr_when_idle(text)

    def _memory_fell_back(self):
        """Ein Import/Scan/Export musste auf die Texterkennung ausweichen: Hinweis, einmal pro Sitzung – nur,
        wenn die Verbindung fehlt (nicht schon, weil der Deck-Editor gerade zu ist)."""
        if not self._memory_warned and self._use_memory() and not md_memory.is_ready():
            self._memory_warned = True
            self._warn_memory_unavailable(status=False)

    def _offer_ocr_when_idle(self, text: str = ""):
        """Popup "zur Texterkennung wechseln"; nicht mitten in einem Vorgang oder über einem anderen Fenster,
        sondern erst danach (alle UPDATE_RETRY_MS nachsehen)."""
        self._after_ids.pop("ocr_offer", None)
        if not self._use_memory():
            return  # inzwischen schon umgestellt
        if self.is_running or self._dialog_blocked():
            self._after_ids["ocr_offer"] = self.root.after(UPDATE_RETRY_MS, self._offer_ocr_when_idle, text)
            return
        text = text or ("Der Speicher-Modus funktioniert gerade nicht, oft nach einem Master-Duel-Update. "
                        "Du kannst zur Texterkennung wechseln.")
        choices = [("Zur Texterkennung wechseln", "ocr", "primary"), ("Später", None, "neutral")]
        release = self.updates.release
        if release is not None:  # neuere Version da: die passt vermutlich schon zum neuen Master Duel
            text += f"\n\nMD-Importer {release.version} ist da (installiert: {APP_VERSION}) und behebt das vermutlich."
            choices = [("Update installieren", "update", "primary"), ("Zur Texterkennung wechseln", "ocr", "neutral"),
                       ("Später", None, "neutral")]
        choice = ask_choice(self.root, "Speicher-Modus nicht verfügbar", text, choices, kind="warning")
        if choice == "update":
            if self.updates.can_self_update(release):
                self.updates.start(release)
            else:
                self.updates.open_page(release.page)
        elif choice:
            self._set_read_method(choice)

    # --- FENSTER LOGIK ---
    def start_move(self, event):
        # Nur am Fensterhintergrund ziehen, nicht an Buttons
        self._drag_offset = None if isinstance(event.widget, RoundedButton) else (
            event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def do_move(self, event):
        if self._drag_offset is not None:
            self._moved = True
            dx, dy = self._drag_offset
            self.root.geometry(f"+{self.root.winfo_pointerx() - dx}+{self.root.winfo_pointery() - dy}")

    def end_move(self, event):
        # Nach dem Verschieben die neue Position speichern (einmal pro Loslassen, nicht pro Pixel)
        if self._moved:
            self._moved = False
            snapped = self._snap_to_bottom(self.root.winfo_y(), self.root.winfo_height())
            if snapped != self.root.winfo_y():
                self.root.geometry(f"+{self.root.winfo_x()}+{snapped}")
                self.root.update_idletasks()
            self.config["WINDOW_POS"] = [self.root.winfo_x(), snapped]
            self._save_config_safely()
            self._check_overlay_position()

    def _snap_to_bottom(self, y, height):
        """
        Fast am unteren Bildschirmrand → genau an den Rand: knapp darüber losgelassen und auch knapp darunter
        (ragt ein Stück über den Rand hinaus). Gilt auch für Positionen vom früheren, höheren Overlay.
        """
        screen_h = self.root.winfo_screenheight()
        snap = int(40 * max(1.0, screen_h / 1080.0))
        bottom_gap = screen_h - (y + height)  # negativ = ragt unten über den Rand
        return screen_h - height if abs(bottom_gap) <= snap else y

    def _covered_area(self):
        """Welchen Klickbereich von Master Duel verdeckt das Overlay? None = keinen (oder Spiel nicht offen)."""
        frame = md_layout.md_frame()
        if frame is None:
            return None
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        for name, area in md_layout.CLICK_AREAS.items():
            r = frame.region(*area)
            if x < r["left"] + r["width"] and r["left"] < x + w and y < r["top"] + r["height"] and r["top"] < y + h:
                return name
        return None

    def _content_width(self):
        """So breit wie die Knöpfe – auch die beim Speicher-Hinweis (die Leiste springt dann nicht)."""
        return max(int(400 * self._scale), *map(self.bar.row_width, (self._alert_buttons, self._main_buttons())))

    def _update_speed_button(self):
        """Tempo-Button nur bei Texterkennung; das Overlay passt seine Breite an (rechte Kante bleibt)."""
        self._show_buttons()
        if self._content_width() == self.root.winfo_width():
            return
        right = self.root.winfo_x() + self.root.winfo_width()
        width = self._content_width()
        x = max(0, min(right - width, self.root.winfo_screenwidth() - width))
        self.root.geometry(f"{width}x{self.root.winfo_height()}+{x}+{self.root.winfo_y()}")

    def _on_settings_changed(self):
        """Einstellung im Deck-Fenster geändert (Lesemethode, Tempo, …): speichern und Overlay anpassen."""
        self._save_config_safely()
        self.speed_var.set(SPEED_PROFILES[self._current_speed_index()][0])
        self._refresh_speed_button()
        self._update_speed_button()
        if not self._use_memory():
            self._hide_memory_alert()

    def _check_overlay_position(self):
        """Warnt im Status, wenn das Overlay dort liegt, wo Import/Export klicken (Klicks träfen das Overlay)."""
        if self.is_running:
            return
        covered = self._covered_area()
        if covered:
            self.update_status(f"⚠ Overlay verdeckt {covered} – bitte verschieben", WARN)
        elif self._position_warning:
            self.update_status(READY, GOOD)
        self._position_warning = bool(covered)

    def _save_config_safely(self):
        try:
            self.save_config()
        except OSError as e:
            self.update_status("Einstellung nicht gespeichert!", WARN)
            dlog(f"[CONFIG] Einstellungen nicht gespeichert: {e}")

    @staticmethod
    def _is_position_visible(pos, win_w, win_h):
        """Prüft, ob eine gespeicherte Position komplett auf dem (virtuellen) Desktop liegt.
        Schützt davor, dass das Fenster nach Abstecken eines zweiten Monitors unsichtbar wird."""
        if not (isinstance(pos, list) and len(pos) == 2 and all(isinstance(v, int) for v in pos)):
            return False
        vx, vy, vw, vh = win_api.virtual_screen_rect()
        x, y = pos
        return vx <= x and vy <= y and x + win_w <= vx + vw and y + win_h <= vy + vh

    # --- TEMPO-AUSWAHL ---
    def _current_speed_index(self):
        keys = [p[0] for p in SPEED_PROFILES]
        current = self.config.get("SPEED_PROFILE", "normal")
        return keys.index(current) if current in keys else keys.index("normal")

    def _refresh_speed_button(self):
        _, label, color, _ = SPEED_PROFILES[self._current_speed_index()]
        self.speed_btn.config(text=f"Tempo: {label} ▾", fg=color, activeforeground=color)

    def _on_speed_selected(self):
        key = self.speed_var.get()
        if key == self.config.get("SPEED_PROFILE"):
            return
        self.config["SPEED_PROFILE"] = key
        self._refresh_speed_button()
        self._save_config_safely()
        label = SPEED_PROFILES[self._current_speed_index()][1]
        self.update_status(f"Tempo: {label}", GOOD)

    # --- UI-WARTESCHLANGE (thread-sicher) ---
    @staticmethod
    def _is_progress(args):
        return (len(args) == 2 and args[1] in (INFO, GOOD) and isinstance(args[0], str)
                and (args[0].startswith("-> ") or bool(re.search(r"\d+/\d+", args[0]))))

    def _run_on_ui(self, func, *args):
        """Aus beliebigem Thread aufrufbar: führt func(*args) im Tk-Haupt-Thread aus."""
        with self._ui_lock:
            # Nur benachbarte Kartenschritte bündeln. Warnungen und Abschlussmeldungen behalten.
            if (self._ui_queue and func in (self.update_status, self._extras_status)
                    and self._ui_queue[-1][0] == func and self._is_progress(args)
                    and self._is_progress(self._ui_queue[-1][1])):
                self._ui_queue[-1] = (func, args)
            else:
                self._ui_queue.append((func, args))

    def _schedule_ui_queue(self):
        """Den nächsten Takt planen; ein schon geplanter wird ersetzt (es läuft immer nur einer)."""
        waiting = self._after_ids.pop("ui_queue", None)
        if waiting is not None:
            self.root.after_cancel(waiting)
        delay = 2 if self._ui_queue else (12 if self.is_running else 50)
        self._after_ids["ui_queue"] = self.root.after(delay, self._process_ui_queue)

    def _process_ui_queue(self):
        deadline = time.perf_counter() + 0.002
        if not self._closing:
            # Vor den Aufträgen: Eine Meldung, die dort auf den Nutzer wartet, hält sonst Tray und Meldungen an
            self._schedule_ui_queue()
        try:
            while not self._closing:
                with self._ui_lock:
                    if not self._ui_queue:
                        break
                    func, args = self._ui_queue.popleft()
                try:
                    func(*args)
                except tk.TclError as err:
                    dlog_changed("ui-queue", f"[UI] TclError in Queue abgefangen: {err}")
                if time.perf_counter() >= deadline:
                    break
        finally:
            if not self._closing:
                self._schedule_ui_queue()

    # --- IMPORT-TIMER ---
    @staticmethod
    def _format_duration(seconds):
        minutes, secs = divmod(int(seconds), 60)
        return f"{minutes}:{secs:02d}"

    def _on_import_started(self):
        self._import_t0 = time.perf_counter()
        self._tick_timer()

    def _tick_timer(self):
        if self._import_t0 is None:
            return
        self.status_label.config(text=self._status_text())
        if self.is_running:
            self._after_ids["timer"] = self.root.after(250, self._tick_timer)

    @staticmethod
    def _restart_command():
        """Befehl, der das Programm genauso neu startet, wie es gestartet wurde (.exe, .pyw oder .py)."""
        if getattr(sys, "frozen", False):
            return [sys.executable] + sys.argv[1:]
        return [sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:]

    def restart(self):
        """Neue Instanz starten und diese komplett schließen. Ein laufender Import wird abgebrochen
        (sein Fortschritt ist gespeichert und kann beim nächsten Start fortgesetzt werden)."""
        try:
            subprocess.Popen(self._restart_command(), cwd=APP_DIR, env=single_instance.restart_env())
        except OSError as e:
            show_message(self.root, "Neustart fehlgeschlagen", str(e), kind="error")
            return
        self.close()

    def _on_close_clicked(self):
        """✕ der Hauptleiste: beendet das Programm – mit Option und Tray-Icon nur verstecken."""
        if self.config.get(CLOSE_TO_TRAY_KEY) and self.tray:
            self._hidden_by_x = True
        else:
            self.close()

    def close(self):
        """Alles schließen: Tray-Icon, wiederkehrende Timer, Fenster."""
        self._closing = True
        if self._use_memory() and self._in_duel() is False:  # nach einem Neustart gleich wieder verbinden
            self.config[NO_DUEL_KEY] = [md_memory.master_duel_pid(), time.time()]
            self._save_config_safely()
        self._close_extras()
        self.editor_watch.stop()
        self.hang_watch.stop()
        self.match_watch.stop()
        self.replay_watch.stop()
        if self.tray:
            self.tray.stop()
            self.tray = None
        for after_id in self._after_ids.values():
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass
        self._after_ids.clear()
        self.root.destroy()

    def _status_text(self):
        """Statuszeile; während Import/Export/Scan steht rechts dahinter die Laufzeit ("Importiere … · 0:42")."""
        if self._import_t0 is None or not self.is_running:
            return self._status_base
        return f"{self._status_base} · {self._format_duration(time.perf_counter() - self._import_t0)}"

    def update_status(self, text, color=TEXT, detail=""):
        """detail: ruhiger Zusatz hinter dem Text."""
        updates = getattr(self, "updates", None)  # beim Laden der Konfiguration gibt es ihn noch nicht
        if updates is not None and updates.running and not str(text).startswith("Update"):
            return
        self._status_base = str(text).removeprefix("-> ")
        kind = None if self.is_running or text == READY else {GOOD: "good", WARN: "warning", BAD: "error"}.get(color)
        if text == SHORT_REMINDER:
            kind, missing = "bell", self._unconfirmed_matches()
            detail = f"{missing} Gegner-Deck{'s fehlen' if missing != 1 else ' fehlt'}"
        self.bar.state(self._status_text(), color, kind, detail)
        self._show_progress()
        self._status_done = kind == "good"
        self._expire_status()

    def _expire_status(self):
        """Grüne Meldungen verschwinden nach DONE_MS; Warnungen und Fehler bleiben. Ist die Leiste gerade ausgeblendet,
        zählt die Zeit erst ab dem Wiedereinblenden."""
        waiting = self._after_ids.pop("status", None)
        if waiting is not None:
            self.root.after_cancel(waiting)
        if self._status_done and self.is_visible:
            self._after_ids["status"] = self.root.after(DONE_MS, self._clear_status)

    def _clear_status(self):
        self._after_ids.pop("status", None)
        if self.is_visible:
            self.update_status(*((MEMORY_ALERT, WARN) if self._alert_shown else (READY, GOOD)))

    def _show_progress(self):
        """Linie unter dem Text: Anteil der abgearbeiteten Karten (Import) bzw. gelesenen Plätze (Scan, "12/40")."""
        if not self.is_running:
            return
        found = re.search(r"(\d+)/(\d+)", self._status_base)
        core = getattr(self, "_core", None)
        share = int(found[1]) / max(1, int(found[2])) if found else core.share if core is not None else 0.0
        self.bar.progress(share, lambda: self.is_running)

    def _end_progress(self):
        if self._core is not None:
            self._core.share = 0.0  # der nächste Vorgang kann ein Scan sein
        self.bar.end()

    def _show_deck(self, card_ids=None):
        """Karten eines Decks als Bild der Leiste; None = das zuletzt importierte."""
        from history_panel import covers
        db = self._stats_db()
        try:
            archetypes = None
            if card_ids is None:
                last = db.history(limit=1)
                card_ids, archetypes = (parse_deck_code(last[0].code), last[0].archetypes) if last else ([], "")
            copies = Counter(str(c) for c in card_ids if c)
            infos = db.infos(copies)
            if archetypes is None:
                archetypes = ",".join(deck_archetypes((infos[c], n) for c, n in copies.items() if c in infos))
            self.bar.show_deck(covers(copies, archetypes, infos))
        except Exception as e:  # nur Schmuck: Datenbank fehlt oder ist gesperrt, Deck-Code beschädigt
            dlog_changed("bar-deck", f"[LEISTE] Kein Deckbild: {type(e).__name__}: {e}")

    def _deck_scanned(self, scan):
        self._last_scan = scan
        self._show_deck([c.match.cid for c in scan.cards])

    def _in_duel(self):
        """Läuft ein Duell? None, solange keine Speicher-Verbindung besteht (dann ist es unbekannt)."""
        return self.match_watch.in_duel if md_memory.is_ready() else None

    def _show_for_update(self):
        """Während des Updates sichtbar bleiben (sonst sähe man den Fortschritt nicht)."""
        try:
            self.root.wm_attributes("-alpha", 0.95)
        except tk.TclError:
            pass
        self.is_visible = True

    def _set_buttons(self, state):
        for button in (self.start_btn, self.export_btn, self.extras_btn, self.speed_btn):
            button.config(state=state)
        if state == tk.NORMAL:
            self._end_progress()

    # --- AUTOMATISCHE KALIBRIERUNG ---
    def start_auto_calibration(self, then=None):
        """Kalibriert im Hintergrund (Texterkennung dauert kurz). `then`: danach ausführen, wenn es geklappt hat."""
        self._close_extras()
        self._set_buttons(tk.DISABLED)
        self.update_status("Kalibriere automatisch...", INFO)

        def work():
            try:
                new_config, message = auto_calibrate(self.config, TESSERACT_CMD)
            except Exception as e:  # Bildschirmaufnahme/Texterkennung fällt aus: sonst blieben die Knöpfe gesperrt
                dlog(f"[KALIBRIERUNG] Automatisch fehlgeschlagen: {type(e).__name__}: {e}")
                new_config, message = None, f"Fehler: {e}"
            self._run_on_ui(self._on_auto_calibration_done, new_config, message, then)

        threading.Thread(target=work, daemon=True).start()

    def _on_auto_calibration_done(self, new_config, message, then):
        if new_config is None:
            # Nicht sicher genug → Assistent wie bisher
            self.update_status("Automatisch nicht möglich", WARN)
            show_message(self.root, "Automatische Kalibrierung",
                         f"{message}\n\nDer Kalibrierungs-Assistent startet jetzt.", kind="warning")
            if not self._closing:  # bei offener Meldung im Tray beendet
                self.open_calibration()
            return
        self.on_calibration_done(new_config)
        self.update_status(message, GOOD)
        if then:
            then()

    def open_calibration(self):
        self._close_extras()  # Der Assistent braucht Klicks auf die Kartenliste
        self._set_buttons(tk.DISABLED)
        CalibrationWizard(self.root, self.config, self.on_calibration_done, self.on_calibration_cancel)

    def on_calibration_cancel(self):
        self.update_status("Kalibrierung abgebrochen", WARN)
        self._set_buttons(tk.NORMAL)

    def on_calibration_done(self, new_config):
        self.config = new_config
        self.config["IS_CALIBRATED"] = True
        # Fenstergröße merken: Ändert sie sich später, meldet die Start-Prüfung "neu kalibrieren"
        size = get_md_window_size()
        if size:
            self.config["CALIBRATED_SIZE"] = list(size)
        frame = md_layout.md_frame()  # Ursprung: Wird das Fenster verschoben, verschiebt der Import die Punkte mit
        if frame:
            self.config["CALIBRATED_ORIGIN"] = [frame.left, frame.top]
        self._save_config_safely()
        self.update_status("Kalibrierung aktiv!", GOOD)
        self._set_buttons(tk.NORMAL)

    def start_import_thread(self, memory=None, card_ids=None, swap_label=None):
        """
        memory=True: Karten per ID aus dem Speicher lesen (nur lesend); None = wie in den Optionen eingestellt.
        card_ids + swap_label: Side-Tausch (side_profiles) – Ziel-Deck statt Zwischenablage, Deck wird nicht geleert
        (alles gilt als eingefügt), die Kontrolle am Ende entfernt bzw. sucht die getauschten Karten.
        """
        if self._update_blocks():
            return
        if memory is None:
            memory = self._use_memory()
        if not self.config.get("IS_CALIBRATED", False):
            # Erst automatisch versuchen und dann direkt importieren; klappt das nicht → Assistent
            self.start_auto_calibration(then=lambda: self.start_import_thread(memory, card_ids, swap_label))
            return

        if not self.is_running:
            if card_ids is not None:
                resume = {"done": dict(Counter(card_ids))}
            else:
                # Abgebrochener Import mit demselben Deck-Code? Dann Fortsetzen anbieten.
                try:
                    resume = resume_state.load_progress(parse_clipboard())
                except DeckCodeError:
                    resume = None  # Der Import meldet den beschädigten Code selbst
            if resume and card_ids is None:
                answer = ask_choice(
                    self.root, "Import fortsetzen?",
                    f"Letzter Import mit diesem Deck abgebrochen "
                    f"({len(resume['done'])} Karten eingefügt, {resume['saved_at']}).\n"
                    "Fortsetzen: dort weitermachen, ohne das Deck zu leeren (seitdem nicht ändern).\n"
                    "Neu starten: Deck leeren, alles neu.",
                    [("Fortsetzen", True, "primary"), ("Neu starten", False, "neutral"),
                     ("Abbrechen", None, "neutral")])
                if answer is None:
                    return
                if not answer:
                    resume_state.clear_progress()
                    resume = None

            self.is_running = True
            self._swap_label = swap_label
            self._close_extras()  # Import klickt in Deck und Kartenliste
            try:
                # Side-Tausch: nicht in den Verlauf (kein neues Deck, sonst landen Varianten in der Statistik)
                self._import_code = "" if card_ids is not None else pyperclip.paste() or ""
            except Exception:  # Zwischenablage gerade belegt – der Import liest sie gleich selbst
                self._import_code = ""
            self._last_scan = None  # Import verändert das Deck
            self._set_buttons(tk.DISABLED)
            try:
                self._show_deck(card_ids or parse_deck_code(self._import_code))
            except DeckCodeError:  # meldet der Import selbst
                pass
            self.bar.begin_import()

            self._import_t0 = None

            # Tkinter ist nicht thread-sicher: Alle UI-Änderungen aus dem Import-Thread
            # laufen über die UI-Warteschlange in den Haupt-Thread.
            def status_cb(text, color=TEXT):
                self._run_on_ui(self.update_status, text, color)

            def finish_cb(success, has_errors, failed_cards, message="", notes=None, scan=None):
                self._run_on_ui(self._on_import_finished, success, has_errors, failed_cards, message, notes, scan)
                if core.memory_fallback:
                    self._run_on_ui(self._memory_fell_back)

            def start_cb():
                self._run_on_ui(self._on_import_started)

            core = DeckImporterCore(self.config, TESSERACT_CMD, status_cb, finish_cb,
                                    start_callback=start_cb, resume=resume, memory=memory, card_ids=card_ids)
            self._core = core
            threading.Thread(target=core.execute_import, daemon=True).start()

    def _on_import_finished(self, success, has_errors, failed_cards, message="", notes=None, scan=None):
        self.is_running = False
        if scan is not None:
            self._deck_scanned(scan)  # Die Kontrolle am Ende hat das Deck gelesen → gilt als gescannt
        self._set_buttons(tk.NORMAL)
        self._import_t0 = None  # Timer aus: die Dauer steht nur während des Laufs in der Statuszeile
        # Die Engine kann Einstellungen ergänzt haben (z.B. gemerkte Fenstergröße)
        self._save_config_safely()
        swap, self._swap_label = self._swap_label, None
        if swap:
            self._on_swap_finished(swap, success, has_errors, failed_cards, message, notes)
            return
        if success:
            self._add_to_history("ok" if not (failed_cards or has_errors) else "Lücken")
            if failed_cards or has_errors:
                self.update_status("Mit Lücken fertig!", WARN)
                show_message(self.root, "Deck-Audit – bitte prüfen",
                             "Import fertig, aber bei diesen Karten stimmt die Anzahl nicht oder ist unsicher – "
                             "bitte im Deck prüfen:",
                             kind="warning", items=failed_cards, notes=notes, pictures=self._deck_pictures())
            else:
                count = len(getattr(self._core, "_card_ids", None) or ())
                self.update_status("Import Erfolgreich!", GOOD, f"{count} Karten eingefügt" if count else "")
                if notes:
                    show_message(self.root, "Import erfolgreich", "", kind="info", notes=notes)
        else:
            self.update_status("Abbruch / Fehler", BAD)
            if message:
                show_message(self.root, "Import abgebrochen", message, kind="error")

    def _deck_pictures(self):
        """Kartenname → Passcode des gerade importierten Decks (Bilder in der Meldung)."""
        names = getattr(self._core, "deck_names", None)
        return {str(name): str(cid) for cid, name in names.items()} if isinstance(names, dict) else {}

    def _update_blocks(self) -> bool:
        """Während eines Updates kein Import/Export: Das Update beendet das Programm mitten im Klicken."""
        if self.updates.running:
            self.update_status("Update läuft – bitte warten", WARN)
        return self.updates.running

    def start_side_swap(self, card_ids, label):
        """Side-Profil anwenden bzw. zurücktauschen (aus dem Deck-Fenster): card_ids = Ziel-Deck."""
        if self.is_running:
            return
        self.update_status(f"Side-Tausch: {label}", INFO)
        self.start_import_thread(card_ids=list(card_ids), swap_label=label)

    def _on_swap_finished(self, label, success, has_errors, failed_cards, message, notes):
        if success and not (failed_cards or has_errors):
            self.update_status(f"Getauscht: {label}", GOOD)
        elif success:
            self.update_status("Tausch mit Lücken – bitte prüfen", WARN)
            show_message(self.root, "Side-Tausch – bitte prüfen",
                         f"„{label}“ fertig, aber bei diesen Karten stimmt die Anzahl nicht oder ist unsicher – "
                         "bitte im Deck prüfen:",
                         kind="warning", items=failed_cards, notes=notes, pictures=self._deck_pictures())
        else:
            self.update_status("Side-Tausch abgebrochen", BAD)
            if message:
                show_message(self.root, "Side-Tausch abgebrochen", message, kind="error")

    # --- DECK-EXPORT ---
    def start_export_thread(self):
        if self.is_running or self._update_blocks():
            return
        self.is_running = True
        # Schon gescannt (Deck-Fenster oder letzter Export) und Deck seitdem unverändert? Dann nicht neu lesen
        flagged = self.extras.change_reason() if self.extras else None
        self._close_extras()
        scan = self._last_scan if self._last_scan and not flagged and not current_changes(self._last_scan) else None
        self._set_buttons(tk.DISABLED)
        self._import_t0 = None
        if scan:
            self.update_status("Deck unverändert – letzter Scan wird exportiert", INFO)

        def status_cb(text, color=TEXT):
            self._run_on_ui(self.update_status, text, color)

        def finish_cb(result, error=""):
            self._run_on_ui(self._on_export_finished, result, error)
            if exporter.memory_fallback:
                self._run_on_ui(self._memory_fell_back)

        def start_cb():
            self._run_on_ui(self._on_import_started)  # Timer läuft auch beim Export (ab Ende des Countdowns)

        exporter = DeckExporter(self.config, TESSERACT_CMD, status_cb, finish_cb, start_callback=start_cb, scan=scan,
                                memory=self._use_memory())
        threading.Thread(target=exporter.execute, daemon=True).start()

    def _on_export_finished(self, result, error=""):
        self.is_running = False
        self._set_buttons(tk.NORMAL)
        self._import_t0 = None
        if result is None:
            self.update_status("Export abgebrochen", BAD)
            show_message(self.root, "Export abgebrochen", error, kind="error")
            return
        if result.scan is not None:
            self._deck_scanned(result.scan)  # Deck-Fenster muss danach nicht neu scannen

        found = len(result.cards) - result.missing
        message = (f"{found} von {len(result.cards)} Karten erkannt "
                   f"(Main {result.main_count}, Extra {result.extra_count}).\n"
                   f"Die .ydk liegt in der Zwischenablage.")
        if result.reused:
            message += "\n(Deck unverändert – letzter Scan übernommen, nicht neu gelesen.)"
        problems = result.problems
        if problems:
            message += "\n\nBitte prüfen (nicht erkannte Karten fehlen in der .ydk):"
            self.update_status("Export mit Hinweisen", WARN)
        else:
            self.update_status("Deck exportiert!", GOOD)

        def download():
            try:
                return f"Gespeichert: {save_ydk(result.ydk)}"
            except OSError as e:
                return f"Speichern fehlgeschlagen: {e}"

        show_message(self.root, "Deck exportiert", message, kind="warning" if problems else "info",
                     items=problems, actions=[("Download als .ydk", download)])


    # --- VERLAUF der importierten Decks ---
    def _stats_db(self):
        """Lokale Karten-Datenbank (auch für den Verlauf); None, wenn sie nicht angelegt werden kann."""
        if self.card_stats is None:
            try:
                self.card_stats = CardStatsDB()
            except Exception as e:  # z.B. Ordner schreibgeschützt
                dlog_changed("stats-db", f"[DATENBANK] Karten-Datenbank nicht verfügbar: {type(e).__name__}: {e}")
        notice = take_recovery_notice()  # auch wenn ein Import sie als Erster wiederhergestellt hat
        if notice:
            self._run_on_ui(self._show_db_recovered, *notice)
        return self.card_stats

    def _show_db_recovered(self, broken, date):
        """Einmal Bescheid geben: die Datenbank war beschädigt (siehe card_stats.recover_database)."""
        if self._dialog_blocked():
            self._after_ids["db_recovered"] = self.root.after(
                MD_FRONT_RETRY_MS, lambda: self._show_db_recovered(broken, date))
            return
        if date:
            day = time.strftime("%d.%m.%Y", time.strptime(date, "%Y-%m-%d"))
            outcome = (f"Wiederhergestellt aus der Sicherung vom {day}. Duelle, Decks und Replays seit diesem Tag "
                       "fehlen.")
        else:
            outcome = "Es gab keine Sicherung – die Datenbank wurde leer neu angelegt (Winrate, Verlauf, Replays weg)."
        show_message(self.root, "Datenbank beschädigt",
                     f"Datenbank (Winrate, Verlauf, Replays) war beschädigt.\n{outcome}\n"
                     f"Die defekte Datei liegt als {os.path.basename(broken)} daneben.", kind="warning", wait=False)

    def _add_to_history(self, result):
        card_ids = getattr(self._core, "_card_ids", None)
        if not card_ids or not self._import_code.strip():
            return
        db = self._stats_db()
        if db is None:
            return
        try:
            db.add_history(self._import_code, card_ids, getattr(self._core, "deck_names", {}).values(), result)
        except Exception as e:  # Verlauf ist nur Zusatz – der Import selbst hat geklappt
            print(f"Verlauf nicht gespeichert: {e}")

    def _copy_from_history(self, code):
        pyperclip.copy(code)
        self.update_status("Deck-Code kopiert", GOOD)

    def _import_from_history(self, code):
        """Deck aus dem Verlauf erneut importieren: Deck-Code in die Zwischenablage, dann wie gewohnt starten."""
        if self.is_running or self._update_blocks():
            return
        pyperclip.copy(code)
        self.start_import_thread()

    # --- WINRATE (eigene Duelle aus Master Duel) ---
    def _on_new_matches(self, new):
        if len(new) == 1:
            # Kurz für die Statuszeile (schmal), ausführlich für die Tray-Meldung
            match = new[0]
            short = [{WIN: "Sieg", LOSS: "Niederlage"}.get(match.result, "Unentschieden")]
            text = short[0]
            if match.first is not None:
                short.append("Erster" if match.first else "Zweiter")
                text += " als " + short[-1]
            if match.coin is not None:
                short.append("Münze " + ("gewonnen" if match.coin else "verloren"))
                text += f" (Münzwurf {'gewonnen' if match.coin else 'verloren'})"
            day = self._day_summary()
            if match.md_deck:
                deck = match.md_deck
                if not day:  # Tagesbilanz hat Vorrang, der Deckname steht in der Tray-Meldung
                    short.append(deck if len(deck) <= STATUS_DECK_CHARS else deck[:STATUS_DECK_CHARS - 1] + "…")
                text += f" mit {deck}"
            status, text = " · ".join(short + [day] if day else short), text + " erfasst"
        else:
            wins = sum(1 for m in new if m.result == WIN)
            losses = sum(1 for m in new if m.result == LOSS)
            day = self._day_summary()
            status = f"{len(new)} Matches erfasst" + (f" · {day}" if day else "")
            text = f"{len(new)} Matches erfasst: {wins} Sieg(e), {losses} Niederlage(n)"
        self.update_status(status, GOOD)
        if self.tray:
            self.tray.notify(text + " – Winrate im Deck-Fenster", "MD Importer")
        reminder = self._history_reminder()
        if reminder:
            if self.tray:
                self.tray.notify(reminder, "MD Importer")
            self._after_ids["reminder"] = self.root.after(REMINDER_DELAY_MS, self._show_history_reminder)
        if self.extras:
            self.extras.refresh_winrate()
        self.updates.check_after_duel()

    def _on_matches_updated(self):
        """Live-Matches bekamen ihre History-Daten → offene Winrate-/Matchup-Ansicht neu zeichnen."""
        if self.extras:
            self.extras.refresh_winrate()

    def _on_replay_saved(self, info, steps):
        """Replay mitgeschnitten → kurze Meldung (ansehen: Winrate → Match anklicken)."""
        self.update_status(f"Replay aufgenommen ({steps} Schritte)", GOOD)
        if self.tray:
            self.tray.notify(f"Replay aufgenommen ({steps} Schritte) – "
                             f"ansehen: Deck-Fenster → Winrate → Match anklicken", "MD Importer")
        if self.extras:
            self.extras.refresh_winrate()

    def _show_history_reminder(self):
        """Hinweis in der Statuszeile – nur, solange er stimmt: Wurde die Match History inzwischen geöffnet, kommt er
        gar nicht erst bzw. verschwindet wieder (vorher blieb er stehen, bis zufällig etwas anderes kam)."""
        if not self._unconfirmed_matches():
            return
        self.update_status(SHORT_REMINDER, WARN)
        self._after_ids["reminder"] = self.root.after(REMINDER_CHECK_MS, self._check_history_reminder)

    def _check_history_reminder(self):
        if self.status_label.cget("text") != SHORT_REMINDER:
            return  # inzwischen steht etwas anderes da
        if self._unconfirmed_matches():
            self._after_ids["reminder"] = self.root.after(REMINDER_CHECK_MS, self._check_history_reminder)
            return
        day = self._day_summary()
        self.update_status("Match History übernommen" + (f" · {day}" if day else ""), GOOD)

    def _unconfirmed_matches(self) -> int:
        """Duelle ohne Gegner-Deck seit dem letzten Blick in die Match History (Fehler: 1 = Hinweis bleibt)."""
        db = self._stats_db()
        try:
            return db.unconfirmed_matches() if db is not None else 0
        except Exception:  # Datenbank gerade gesperrt → später nochmal
            return 1

    def _history_reminder(self) -> str:
        """Hinweis, die Match History zu öffnen (sonst fehlen Gegner-Decks), "" wenn nicht nötig."""
        from match_history import history_reminder
        db = self._stats_db()
        try:
            return history_reminder(db.unconfirmed_matches()) if db is not None else ""
        except Exception:  # Datenbank gerade gesperrt – nur Zusatz
            return ""

    def _day_summary(self) -> str:
        """'Heute 5–2' (Modus wie im Winrate-Fenster: Ranked bzw. alle); "" ohne Daten."""
        from winrate_panel import MODE_KEY, day_summary  # erst hier: zieht die Deck-Fenster-Module nach
        db = self._stats_db()
        if db is None:
            return ""
        try:
            return day_summary(db, None if self.config.get(MODE_KEY) == "all" else RANKED)
        except Exception:  # Datenbank gerade gesperrt – nur Zusatz
            return ""

    # --- EXTRAS (Draw-Chance & Starter) ---
    def toggle_extras(self):
        if self.extras:
            self._close_extras()
            return
        if self.is_running:
            return
        self._stats_db()  # fehlt sie (z.B. Ordner schreibgeschützt) → Extras ohne Starter-Infos
        self.extras = ExtrasPanel(self.root, self.card_stats, TESSERACT_CMD, on_rescan=self._start_extras_scan,
                                  on_close=self._on_extras_closed, is_active=lambda: self.is_visible,
                                  settings=self.config, save_settings=self._on_settings_changed,
                                  on_import_code=self._import_from_history, on_copy_code=self._copy_from_history,
                                  on_side_swap=self.start_side_swap,
                                  on_auto_calibrate=self.start_auto_calibration,
                                  on_calibrate_manual=self.open_calibration, has_tray=self.tray is not None,
                                  on_check_update=self.updates.check_now, on_restart=self.restart)
        if not (self._last_scan and self.extras.try_reuse(self._last_scan)):
            self._start_extras_scan()

    def _close_extras(self):
        if self.extras:
            self.extras.close()  # ruft _on_extras_closed

    def _on_extras_closed(self):
        self.extras = None

    def _start_extras_scan(self):
        if self.is_running or not self.extras:
            return
        self.is_running = True
        self._set_buttons(tk.DISABLED)
        self.extras_btn.config(state=tk.NORMAL)  # Extras lassen sich auch während des Scans schließen
        self.extras.set_scanning()

        def status_cb(text, color=TEXT):
            self._run_on_ui(self._extras_status, text, color)

        def finish_cb(scan=None, error=""):
            missing = 0
            if scan is not None and self.card_stats is not None:
                status_cb("Karten-Stats werden nachgeschlagen …", INFO)
                ids = [c.match.cid for c in scan.cards if c.match.cid]
                try:
                    missing = self.card_stats.ensure(ids)
                except Exception as e:  # Datenbank gesperrt o.Ä.: der Scan hat geklappt, sonst bliebe alles gesperrt
                    dlog(f"[STATS] Karten-Stats nicht nachgeschlagen: {type(e).__name__}: {e}")
                    missing = len(ids)
            self._run_on_ui(self._on_extras_scan_done, scan, error, missing)
            if exporter.memory_fallback:
                self._run_on_ui(self._memory_fell_back)

        exporter = DeckExporter(self.config, TESSERACT_CMD, status_cb, finish_cb, memory=self._use_memory())
        exporter.label = "Scan"
        threading.Thread(target=exporter.execute_scan, daemon=True).start()

    def _extras_status(self, text, color):
        if self.extras:  # nur eine Stelle zeigt den Scan-Status: das Deck-Fenster, sonst die Leiste
            self.extras.set_status(text, color)
        else:
            self.update_status(text, color)

    def _on_extras_scan_done(self, scan, error, missing):
        self.is_running = False
        self._set_buttons(tk.NORMAL)
        if scan is not None:
            self._deck_scanned(scan)
        if self.extras:
            if scan is not None:
                self.extras.set_scan(scan, missing)
            else:
                self.extras.show_error(error)
        else:
            self.update_status("Deck gescannt" if scan is not None else "Scan abgebrochen",
                               GOOD if scan is not None else BAD)


def started_text() -> str:
    return f"MD-Importer {APP_VERSION} läuft jetzt."


def report_tk_error(exc, value, tb) -> None:
    """Fehler in Tk-Callbacks ins Log (pythonw hat kein stderr); das Programm läuft weiter."""
    append(LOG_FILE, "[TK-FEHLER]\n" + "".join(traceback.format_exception(exc, value, tb)))


def main():
    if not single_instance.acquire():
        # Schon ein Importer offen: kein zweites Overlay (jedes Duell würde doppelt erfasst), nur kurz Bescheid geben
        root = tk.Tk()
        root.withdraw()
        fix_tk_scaling(root)
        show_toast(root, started_text(), duration_ms=STARTED_TOAST_MS)
        root.after(STARTED_TOAST_MS + 100, root.destroy)
        root.mainloop()
        return
    start_run(LOG_FILE)
    dlog(f"===== Programmstart {time.strftime('%Y-%m-%d %H:%M:%S')} | MD DECK IMPORTER {APP_VERSION} =====")
    root = tk.Tk()
    root.report_callback_exception = report_tk_error
    MasterDuelImporter(root, tray=True)
    root.mainloop()


if __name__ == "__main__":
    main()
