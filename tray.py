"""
Tray-Icon im Infobereich der Taskleiste mit Fehlerbericht, Neustart, Beenden und (bei einer neueren Version) dem
Update-Hinweis.

pystray hat eine eigene Nachrichtenschleife; sie läuft in einem Daemon-Thread, damit ein
vergessenes stop() das Programm nie am Beenden hindert. Die Menü-Aktionen kommen aus diesem
Thread – der Aufrufer muss sie selbst in den Tk-Thread weiterreichen.

Rechtsklick: Das native Windows-Menü lässt sich weder dunkel färben noch in der Zeilenhöhe ändern. Mit `on_menu`
fängt eine pystray.Icon-Unterklasse WM_RBUTTONUP ab und ruft on_menu(x, y) (Tray-Thread) statt das native Menü zu
zeigen; das Overlay ruft dann im Tk-Thread show_menu() auf (DarkMenu). Ohne on_menu oder auf einem anderen
pystray-Backend bleibt das native Menü.
"""

import threading
import tkinter as tk
from typing import Callable, Optional

import autostart
import win_api
from app_icon import create_icon_image
from dark_menu import DarkMenu
from window_style import BAD, DANGER, GOOD, SIZE_TEXT, font

try:
    import pystray
except ImportError:  # Ohne pystray läuft das Programm einfach ohne Tray-Icon
    pystray = None

WM_RBUTTONUP = 0x0205
QUIT_HOVER = DANGER         # "Beenden" hovert rot mit weißem Text (wie Schließen)
UPDATE_BG = "#1e2a22"
UPDATE_HOVER = "#26362b"
UPDATE_BORDER = "#3a5c44"


def _split_title(title: str):
    """'MD Importer 9.7' → ('MD Importer', '9.7'), sonst (title, '')."""
    parts = title.rsplit(" ", 1)
    if len(parts) == 2 and parts[1] and parts[1][0].isdigit():
        return parts[0], parts[1]
    return title, ""


def _icon_class(on_menu: Callable[[int, int], None]):
    """pystray.Icon, die den Rechtsklick an on_menu(x, y) gibt, statt das native Menü zu zeigen."""
    base = pystray.Icon
    if not hasattr(base, "_on_notify"):  # nicht das Win32-Backend → natives Menü behalten
        return base

    class Icon(base):
        def _on_notify(self, wparam, lparam):
            if lparam == WM_RBUTTONUP:
                on_menu(*win_api.get_cursor_pos())
            else:
                super()._on_notify(wparam, lparam)
    return Icon


class TrayIcon:
    def __init__(self, title: str, on_restart: Callable[[], None], on_quit: Callable[[], None],
                 on_update: Optional[Callable[[], None]] = None, on_report: Optional[Callable[[], None]] = None,
                 on_diagnose: Optional[Callable[[], None]] = None,
                 on_menu: Optional[Callable[[int, int], None]] = None):
        self._icon = None
        self._menu: Optional[DarkMenu] = None
        self._title, self._on_restart, self._on_quit = title, on_restart, on_quit
        self._on_update, self._on_report, self._on_diagnose = on_update, on_report, on_diagnose
        self._update_version: Optional[str] = None  # neuere Version gefunden → Menüpunkt "Update installieren"
        if pystray is None:
            return
        items = [pystray.MenuItem(title, None, enabled=False),
                 # Nur sichtbar, wenn der Update-Hinweis (update_check) eine neuere Version gefunden hat
                 pystray.MenuItem(lambda item: f"Update auf {self._update_version} installieren",
                                  lambda icon, item: on_update and on_update(),
                                  visible=lambda item: self._update_version is not None),
                 pystray.Menu.SEPARATOR]
        if on_report is not None:
            items.append(pystray.MenuItem("Fehlerbericht erstellen", lambda icon, item: on_report()))
        if on_diagnose is not None:
            items.append(pystray.MenuItem("Diagnose kopieren", lambda icon, item: on_diagnose()))
        items += [pystray.MenuItem("Mit Windows starten", lambda icon, item: self._toggle_autostart(),
                                   checked=lambda item: autostart.is_enabled()),
                  pystray.MenuItem("Neustart", lambda icon, item: on_restart()),
                  pystray.MenuItem("Beenden", lambda icon, item: on_quit())]
        icon_class = _icon_class(on_menu) if on_menu else pystray.Icon
        self._icon = icon_class("md_importer", create_icon_image(64), title, pystray.Menu(*items))
        threading.Thread(target=self._icon.run, daemon=True, name="tray").start()

    def show_menu(self, master, x: int, y: int) -> None:
        """Dunkles Tray-Menü mit der unteren rechten Ecke bei (x, y). Nur im Tk-Thread aufrufen."""
        if self._menu is not None:
            self._menu.close()
        scale = max(1.0, master.winfo_screenheight() / 1080.0)
        menu = self._menu = DarkMenu(master, font=font(SIZE_TEXT, scale), row_pady=int(6 * scale), scale=scale)
        name, version = _split_title(self._title)
        menu.add_label(name, badge=version)
        if self._update_version is not None and self._on_update:
            menu.add_command(f"Update auf {self._update_version} installieren", self._on_update,
                             icon="\uE896", fg=GOOD, hover=UPDATE_HOVER, fill=UPDATE_BG, border=UPDATE_BORDER)
        menu.add_separator()
        if self._on_report is not None:
            menu.add_command("Fehlerbericht erstellen", self._on_report, icon="\uEBE8")
        if self._on_diagnose is not None:
            menu.add_command("Diagnose kopieren", self._on_diagnose, icon="\uE8C8")
        if self._on_report is not None or self._on_diagnose is not None:
            menu.add_separator()
        starts = tk.BooleanVar(master=master, value=autostart.is_enabled())

        def toggle_autostart() -> None:
            self._toggle_autostart()
            starts.set(autostart.is_enabled())  # hat es nicht geklappt, springt der Schalter zurück
        menu.add_checkbutton("Mit Windows starten", starts, toggle_autostart, icon="\uE770")
        menu.add_separator()
        menu.add_command("Neustart", self._on_restart, icon="\uE72C")
        menu.add_command("Beenden", self._on_quit, icon="\uE7E8", fg=BAD, hover=QUIT_HOVER, hover_fg="#ffffff")
        menu.popup_at(x, y)

    def _toggle_autostart(self) -> None:
        """Eintrag umschalten (Registry ist die Wahrheit); ein Fehler kommt als Benachrichtigung."""
        error = autostart.set_enabled(not autostart.is_enabled())
        if error:
            self.notify(error, "MD Importer")

    def set_update(self, version: str) -> None:
        """Menüpunkt "Update auf <version> installieren" einblenden."""
        self._update_version = version
        if self._icon is None:
            return
        try:
            self._icon.update_menu()
        except Exception:
            pass  # Icon noch nicht fertig gestartet – der Punkt erscheint beim nächsten Öffnen des Menüs

    def notify(self, text: str, title: str = "") -> None:
        """Windows-Benachrichtigung am Tray-Icon (z.B. neue Matches übernommen)."""
        if self._icon is None:
            return
        try:
            self._icon.notify(text, title)
        except Exception:
            pass  # Benachrichtigungen aus/nicht unterstützt – nur Zusatz

    def stop(self) -> None:
        if self._menu is not None:
            self._menu.close()
        if self._icon is None:
            return
        try:
            self._icon.stop()
        except Exception:
            pass  # Icon war evtl. noch nicht fertig gestartet; der Daemon-Thread endet mit dem Programm
        self._icon = None
