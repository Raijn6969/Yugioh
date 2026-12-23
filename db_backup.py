"""
Tägliche Sicherung der eigenen Datenbank (md_card_stats.db: Matches, Münzwürfe, Side-Profile, Deck-Verlauf).

Einmal pro Tag (beim Start bzw. wenn das Programm über Mitternacht läuft) eine Kopie nach backups/, die letzten
KEEP Kopien bleiben. Kopiert wird mit der Backup-Funktion von SQLite: Die Kopie ist auch dann in sich stimmig, wenn
gerade ein Match gespeichert wird (eine einfache Dateikopie könnte mitten in einem Schreibvorgang landen).
"""

import datetime
import os
import sqlite3
from typing import List, Optional
from urllib.request import pathname2url

from debug_log import dlog

KEEP = 7
PREFIX = "md_card_stats_"
CHECK_INTERVAL_MS = 60 * 60 * 1000  # stündlich nachsehen, ob heute schon gesichert wurde


def folder_for(db_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), "backups")


def backups(folder: str) -> List[str]:
    """Vorhandene Sicherungen, die älteste zuerst."""
    try:
        names = [n for n in os.listdir(folder) if n.startswith(PREFIX) and n.endswith(".db")]
    except OSError:
        return []
    return [os.path.join(folder, n) for n in sorted(names)]


def backup(db_path: str, folder: Optional[str] = None, today: Optional[datetime.date] = None,
           keep: int = KEEP) -> Optional[str]:
    """
    Heute noch nicht gesichert → Kopie anlegen und alte über `keep` hinaus löschen.
    Returns: Pfad der neuen Sicherung, None wenn nichts zu tun war oder es nicht ging.
    """
    if not os.path.exists(db_path):
        return None
    folder = folder or folder_for(db_path)
    today = today or datetime.date.today()
    target = os.path.join(folder, f"{PREFIX}{today.isoformat()}.db")
    if os.path.exists(target):
        return None
    if not copy_database(db_path, target):
        return None
    for old in backups(folder)[:-keep]:
        try:
            os.remove(old)
        except OSError:
            pass
    return target


def copy_database(db_path: str, target: str) -> bool:
    """In sich stimmige Kopie nach target; False (mit Log), wenn es nicht ging."""
    partial = target + ".tmp"
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        uri = f"file:{pathname2url(os.path.abspath(db_path))}?mode=ro"  # sonst schneidet z.B. "#" den Pfad ab
        source = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            copy = sqlite3.connect(partial)
            try:
                source.backup(copy)
                if not copy.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]:
                    raise sqlite3.DatabaseError("die Kopie enthält keine Tabellen")
            finally:
                copy.close()
        finally:
            source.close()
        os.replace(partial, target)  # erst die fertige Kopie bekommt ihren Namen
    except (OSError, sqlite3.Error) as e:
        dlog(f"[SICHERUNG] Datenbank nicht gesichert: {e}")
        try:
            os.remove(partial)
        except OSError:
            pass
        return False
    dlog(f"[SICHERUNG] Datenbank gesichert: {target}")
    return True
