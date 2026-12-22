"""
Ash-Prio (Button "Ash-Prio" im Deck-Fenster): Spickzettel je Starthand – an welcher Stelle der Combo eine Handtrap
am meisten schadet und was danach noch steht (aus der Factory, siehe ash_prio). Oben die Handtrap wählen (Ash,
Imperm, …), Klick auf eine Hand zeigt die ganze Linie mit der gefährlichen Stelle und wie man danach weiterspielt.
Weiß man, wo Ash trifft, kann man vorher einen anderen Effekt anbieten oder genau diesen Schritt schützen.

Gibt es für das Deck keine Starthände (keine Factory und nicht im mitgelieferten Schnappschuss), zeigt das Fenster
eine Einschätzung aus den Kartentexten (handtrap_targets): welche Karten des Decks die gewählte Handtrap treffen
kann und mit welchem Effekt, Starter zuerst – ohne die Reihenfolge der Combo.

Oben die Ash-Prio auf einen Blick als Kartenbilder: die Karten, die die gewählte Handtrap am häufigsten trifft (in
wie vielen Starthänden, Ø Schaden am Board). Klick auf eine Karte zeigt darunter nur die Hände, in denen sie es ist.
Je Hand stehen rechts die Unterbrechungen am Zugende ohne und mit der Handtrap, dazu als Kästchen, was übrig bleibt.
"""

import threading
import tkinter as tk
from typing import Callable, Dict, List, Optional

import ash_prio
import card_images
import handtrap_targets
from card_grid import CardGrid
from card_list import CardRow, ROW_CARD, Row
from debug_log import dlog
from rounded_button import shared_body
from ui_parts import EDGE_PAD, ScrollFrame, Skeleton
from window_style import (BAD, BG, EDGE, GOOD, HIGHLIGHT, MUTED, PANEL, RADIUS, SIZE_SMALL, SIZE_TEXT, TEXT,
                          TRACK, WARN, font)

POLL_MS = 100
CARD_SIZE = (61, 89)   # getroffene Karten
COLUMNS = 7
MAX_CARDS = 14         # zwei Reihen
PICKER_CARD = (28, 41)
# Bilder der wählbaren Handtraps
PICTURES = {"ash": "14558127", "imperm": "10045474", "nibiru": "27204311", "droll": "94145021", "ogre": "59438930"}


def hand_cards(sheet: ash_prio.HandSheet) -> List[str]:
    """'Karte A + Karte B' → die einzelnen Karten."""
    return sheet.hand.split(" + ")


class HandtrapPicker(tk.Canvas):
    """Fünf Knöpfe mit Bild und Name über die ganze Breite; der gewählte ist hell gefüllt."""

    HEIGHT = 51

    def __init__(self, master: tk.Misc, photos, value: str, command: Callable[[str], None], scale: float):
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, height=int(self.HEIGHT * scale), cursor="hand2")
        self.photos, self.value, self.command, self.s = photos, value, command, scale
        self._hover: Optional[int] = None
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Button-1>", lambda e: self.command(ash_prio.HANDTRAPS[self._at(e.x)][0]))
        self.bind("<Motion>", lambda e: self._set_hover(self._at(e.x)))
        self.bind("<Leave>", lambda e: self._set_hover(None))

    def set(self, value: str) -> None:
        self.value = value
        self.draw()

    def _at(self, x: int) -> int:
        count = len(ash_prio.HANDTRAPS)
        return min(count - 1, max(0, x * count // max(1, self.winfo_width())))

    def _set_hover(self, index: Optional[int]) -> None:
        if index != self._hover:
            self._hover = index
            self.draw()

    def draw(self) -> None:
        self.delete("all")
        s, count, gap = self.s, len(ash_prio.HANDTRAPS), int(7 * self.s)
        width, height = self.winfo_width(), int(self.HEIGHT * s)
        if width < 50:
            return
        cell = (width - gap * (count - 1)) // count
        w, h = self.photos.size
        self._images = []
        for i, (key, name) in enumerate(ash_prio.HANDTRAPS):
            x, on = i * (cell + gap), key == self.value
            fill = HIGHLIGHT if on or i == self._hover else PANEL
            self._images.append(shared_body(self, cell, height, RADIUS, fill, TEXT if on else EDGE, BG))
            self.create_image(x, 0, image=self._images[-1], anchor="nw")
            top = (height - h) // 2
            photo = self.photos.get(PICTURES[key])
            if photo is not None:
                self.create_image(x + top, top, image=photo, anchor="nw")
            self.create_text(x + top + w + int(6 * s), height // 2, text=name.replace("/", "/\n").replace(" ", "\n", 1),
                             fill=TEXT if on or i == self._hover else MUTED, font=font(SIZE_SMALL, s, bold=True),
                             anchor="w")


class AshPrioPanel:
    def __init__(self, master: tk.Misc, deck_name: str, deck: Dict[str, int], on_close: Callable[[], None],
                 path: str = ash_prio.FACTORY_DB, names: Optional[Dict[str, str]] = None, db=None,
                 image_folder: str = card_images.FOLDER):
        self.master = master
        self.deck_name = deck_name
        self.deck = dict(deck)
        self.names = dict(names or {})         # {Passcode: Name}: Alt-Arts der Factory-Variante zuordnen
        self.db = db                           # CardStatsDB: Kartentexte für die Einschätzung ohne Factory
        self.text_rows: List[tuple] = []       # ohne Starthände: (Passcode, Name, Kopien, Starter?, {Handtrap: Effekt})
        self.on_close = on_close
        self.path = path
        self.closed = False
        self.handtrap = "ash"
        self.open_hand: Optional[str] = None   # aufgeklappte Hand
        self._hand_rows: Dict[str, tuple] = {}  # Hand -> (Zeile, Starthand) der angezeigten Liste
        self._line_box: Optional[tk.Frame] = None  # Linie der aufgeklappten Hand
        self.variant: Optional[ash_prio.Variant] = None
        self.sheets: List[ash_prio.HandSheet] = []
        self.focus: Optional[str] = None       # angeklickte Karte der Bildleiste (filtert die Liste)
        self.card_ids: Dict[str, str] = {}     # {Kartenname: Passcode} für die Bilder
        self._result = None                    # vom Hintergrund-Thread
        self._shown = False
        self._poll_job = None
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.image_folder = image_folder
        self.photos, self.row_photos, self.picker_photos = (
            card_images.PhotoCache(master, (int(w * s), int(h * s)), image_folder)
            for w, h in (CARD_SIZE, ROW_CARD, PICKER_CARD))
        self.font_bold = font(SIZE_TEXT, s, bold=True)
        self.font_small = font(SIZE_SMALL, s)
        self.font_small_bold = font(SIZE_SMALL, s, bold=True)
        self.skeleton: Optional[Skeleton] = None

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win, value="Wo eine Handtrap am meisten schadet")
        self.loader = card_images.PictureLoader(self.win, [self.photos, self.row_photos, self.picker_photos],
                                                self._pictures_ready)
        self._build()
        self.loader.want(PICTURES.values())
        self.info_label.config(text="Lese die Ergebnisse der Factory…", fg=MUTED)
        self._thread = threading.Thread(target=self._load, daemon=True, name="ash-prio")
        self._thread.start()
        self._poll()

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        edge = (0, int(EDGE_PAD * s))
        self.picker = HandtrapPicker(self.win, self.picker_photos, self.handtrap, self.choose, s)
        self.picker.pack(fill=tk.X, padx=edge)
        self.info_label = tk.Label(self.win, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w",
                                   justify=tk.LEFT, wraplength=int(450 * s), padx=0, bd=0)
        self.info_label.pack(side=tk.BOTTOM, fill=tk.X, padx=edge, pady=(int(8 * s), 0))
        self.area = ScrollFrame(self.win, s)
        self.area.pack(fill=tk.BOTH, expand=True, pady=(int(2 * s), 0))
        self.canvas = self.area.canvas
        self.strip = CardGrid(self.area.inner, self.photos, s, COLUMNS, scrollable=False)
        self.inner = tk.Frame(self.area.inner, bg=BG)  # Liste der Hände
        self.inner.pack(fill=tk.X)
        self.skeleton = Skeleton(self.win, "rows", s)
        self.skeleton.place(in_=self.area, x=0, y=0, relwidth=1, width=-int(EDGE_PAD * s), relheight=1)

    def _pictures_ready(self) -> None:
        self.picker.draw()
        self.strip.finish()
        for row, _ in self._hand_rows.values():
            row.draw()

    # ── Laden (Factory-Datenbank, im Hintergrund) ──
    def _load(self) -> None:
        try:
            result = ash_prio.load(self.deck, self.path, self.names)
            if result[0] is None:
                self.text_rows = self._text_rows()
                pictures = [row[0] for row in self.text_rows if row[4]]
            else:
                wanted = {t.name for key, _ in ash_prio.HANDTRAPS
                          for t in ash_prio.targets(result[1], key, self.names.values())[:MAX_CARDS]}
                wanted |= {name for sheet in result[1] for name in hand_cards(sheet)}
                self.card_ids = self._card_ids(wanted)
                pictures = list(self.card_ids.values())
            self._pictures = pictures
            self._result = result
        except Exception as e:  # unerwartete Daten (z.B. alter Schnappschuss): sonst bliebe das Fenster bei "Lese …"
            dlog(f"[ASH-PRIO] Laden fehlgeschlagen: {type(e).__name__}: {e}")
            if self._result is None:
                self._result = (None, [], f"Ash-Prio nicht lesbar: {e}")

    def _card_ids(self, names) -> Dict[str, str]:
        """{Kartenname: Passcode} – Artwork wie im Deck; Karten, die nicht im Deck sind, aus der Kartendatenbank."""
        ids: Dict[str, str] = {}
        for cid, name in sorted(self.names.items()):
            if cid in self.deck:
                ids.setdefault(name, cid)
        missing = [name for name in names if name not in ids]
        if missing and self.db is not None:
            try:
                for name, found in self.db.ids_by_name(missing).items():
                    ids[name] = min(found, key=lambda cid: (len(cid), cid))  # das Original (kleinster Passcode)
            except Exception:
                pass  # ohne Bild: die Leiste zeigt dann den Namen
        return ids

    def _text_rows(self) -> List[tuple]:
        """Einschätzung aus den Kartentexten (läuft im Hintergrund-Thread)."""
        if self.db is None:
            return []
        try:
            infos = self.db.infos(self.deck)
        except Exception:
            return []
        rows = []
        for cid, copies in self.deck.items():
            info = infos.get(cid)
            if info is None:
                continue
            try:
                starter = bool(self.db.starter(cid).starter)
            except Exception:
                starter = False
            rows.append((cid, info.name, copies, starter, handtrap_targets.card_targets(info)))
        return sorted(rows, key=lambda r: (not r[3], r[1]))

    def _poll(self) -> None:
        self._poll_job = None
        if self.closed:
            return
        if self._result is not None and not self._shown:
            self._shown = True
            self._show()
        if not self._shown:
            self._poll_job = self.win.after(POLL_MS, self._poll)

    def _show(self) -> None:
        self.skeleton.stop()
        self.variant, self.sheets, hint = self._result
        self.loader.want(getattr(self, "_pictures", ()))
        if self.variant is None and self.text_rows:
            self.info_label.config(
                text=f"{hint} Einschätzung aus den Kartentexten: welche Karten die Handtrap treffen kann.",
                fg=MUTED)
        elif self.variant is None:
            self.info_label.config(text=hint, fg=WARN)
        else:
            self.note.set(f"{len(self.sheets)} Starthände, stärkste zuerst")
            source = f" ({hint})" if hint else ""
            self.info_label.config(
                text=f"Aus „{self.variant.name}“{source}, {self.variant.overlap * 100:.0f} % gleiche Karten. "
                     f"Kästchen: Unterbrechungen, die am Zugende noch stehen. Klick auf eine Hand zeigt die ganze "
                     f"Linie.", fg=MUTED)
        self.render()

    # ── Anzeige ──
    def choose(self, key: str) -> None:
        self.handtrap = key
        self.focus = None  # andere Handtrap trifft andere Karten
        self.render()

    def toggle(self, hand: str) -> None:
        """Hand auf-/zuklappen: nur ihre Zeile und die Linie ändern (alles neu zu bauen dauert über 100 ms)."""
        previous, self.open_hand = self.open_hand, (None if self.open_hand == hand else hand)
        if self._line_box is not None:
            self._line_box.destroy()
            self._line_box = None
        for key in (previous, self.open_hand):
            if key in self._hand_rows:
                self._hand_rows[key][0].select(key == self.open_hand)
        if self.open_hand in self._hand_rows:
            row, sheet = self._hand_rows[self.open_hand]
            self._line(sheet, after=row)

    def pick(self, card: str) -> None:
        """Klick auf ein Bild: nur die Hände, in denen die Handtrap diese Karte trifft (nochmal: alle)."""
        self.focus = None if self.focus == card else card
        self.render()
        self.canvas.yview_moveto(0)

    def render(self) -> None:
        if self.closed:
            return
        self.picker.set(self.handtrap)
        for child in self.inner.winfo_children():
            child.destroy()
        self._hand_rows, self._line_box = {}, None
        self._render_strip()
        if self.variant is None and self.text_rows:
            self._render_text()
            return
        names = list(self.names.values())
        for sheet in self.sheets:
            if self.focus is None or ash_prio.hits(sheet, self.handtrap, self.focus, names):
                self._hand_row(sheet)
                if sheet.hand == self.open_hand:
                    self._hand_rows[sheet.hand][0].select(True)
                    self._line(sheet)
        if not self.inner.winfo_children():  # ein leerer Rahmen behielte sonst die Höhe der vorigen Liste
            self.inner.config(height=1)

    def strip_cards(self) -> List[tuple]:
        """Getroffene Karten: [(Name, Passcode, Teile der Kachel – siehe card_grid.Tile)], die wichtigsten zuerst."""
        if self.variant is None:
            if self.handtrap == "nibiru":
                return []
            return [(name, cid, {"left": f"{copies}×", "right": "Starter" if starter else "", "right_color": GOOD})
                    for cid, name, copies, starter, hit in self.text_rows if self.handtrap in hit][:MAX_CARDS]
        cards = []
        for target in ash_prio.targets(self.sheets, self.handtrap, self.names.values())[:MAX_CARDS]:
            cards.append((target.name, self.card_ids.get(target.name),
                          {"bar": (target.hands / max(1, len(self.sheets)), BAD), "left": f"{target.hands}×",
                           "left_color": TEXT, "right": f"−{ash_prio.number(target.loss)}"}))
        return cards

    def _render_strip(self) -> None:
        """Die Karten mit Ash-Prio als Bilder: Balken und Zahl = Starthände, rechts der Ø Schaden am Board."""
        self.strip.clear()
        cards = self.strip_cards() if self._shown else []
        if cards:
            name = dict(ash_prio.HANDTRAPS)[self.handtrap]
            self.strip.section(f"{name} trifft hier" if self.variant else f"Diese Karten kann {name} treffen",
                               "Hände und Ø Schaden, Klick filtert" if self.variant else "Klick filtert")
            for card, passcode, parts in cards:
                self.strip.card(card, passcode, marked=card == self.focus,
                                on_click=lambda c=card: self.pick(c), **parts)
        self.strip.finish()

    def strip_texts(self) -> List[str]:
        """Texte der Bildleiste (für Tests)."""
        return self.strip.texts()

    def _render_text(self) -> None:
        """Ohne Starthände: Karten, die die gewählte Handtrap treffen kann (mit dem Effekt)."""
        s = self.s
        if self.handtrap == "nibiru":
            tk.Label(self.inner, text="Nibiru trifft ab der 5. Beschwörung im Zug. Aus den Kartentexten lässt sich "
                                      "das nicht abschätzen – nur die Starthände der Factory zeigen, wo er zuschlägt.",
                     fg=MUTED, bg=BG, font=self.font_small, anchor="w", justify=tk.LEFT,
                     wraplength=int(440 * s)).pack(fill=tk.X, pady=int(6 * s))
            return
        hit = [row for row in self.text_rows if self.handtrap in row[4] and self.focus in (None, row[1])]
        safe = [row[1] for row in self.text_rows if self.handtrap not in row[4]]
        name = dict(ash_prio.HANDTRAPS)[self.handtrap]
        if not hit:
            tk.Label(self.inner, text=f"Keine Karte deines Decks bietet {name} eine erkennbare Angriffsfläche.",
                     fg=GOOD, bg=BG, font=self.font_small, anchor="w").pack(fill=tk.X, pady=int(6 * s))
        for cid, card, copies, starter, targets in hit:
            row = CardRow(self.inner, Row(f"{card}  {copies}×", f"{name} trifft: {targets[self.handtrap]}",
                                          pictures=(cid,), right="Starter" if starter else "", text_lines=2),
                          self.row_photos, s)
            row.pack(fill=tk.X)
            self._hand_rows[card] = (row, None)
        if safe:
            tk.Label(self.inner, padx=0, text=f"Ohne Angriffsfläche für {name}: " + ", ".join(sorted(safe)),
                     fg=MUTED, bg=BG, font=self.font_small, anchor="w", justify=tk.LEFT, wraplength=int(460 * s)).pack(
                fill=tk.X, pady=(int(8 * s), 0))

    def _hand_row(self, sheet: ash_prio.HandSheet) -> None:
        threat = sheet.threats.get(self.handtrap)
        after = threat.after if threat is not None and threat.step is not None else sheet.score
        advice = ash_prio.advice(sheet, self.handtrap).split(" → Board", 1)[0]  # die Zahlen stehen rechts
        row = CardRow(self.inner, Row(
            sheet.hand, advice[:1].upper() + advice[1:], text_lines=2,
            pictures=[self.card_ids.get(name) for name in hand_cards(sheet)[:2]],
            right=f"{ash_prio.number(sheet.score)} → {ash_prio.number(after)}",
            draw_right=lambda c, x, y: self._draw_board(c, x, y, sheet.score, after)), self.row_photos, self.s,
            command=lambda: self.toggle(sheet.hand))
        row.pack(fill=tk.X)
        self._hand_rows[sheet.hand] = (row, sheet)

    def _draw_board(self, canvas: tk.Canvas, right: int, y: int, score: float, after: float) -> int:
        """Ein Kästchen je Unterbrechung ohne Handtrap, hell gefüllt so viele, wie danach noch stehen."""
        size, gap = int(9 * self.s), int(3 * self.s)
        count = min(8, max(1, round(score)))
        left = right - count * size - (count - 1) * gap
        for i in range(count):
            x = left + i * (size + gap)
            canvas.create_rectangle(x, y, x + size, y + size, fill=TRACK, width=0)
            part = min(1.0, max(0.0, after - i))
            if part > 0:
                canvas.create_rectangle(x, y, x + max(2, round(size * part)), y + size, fill=TEXT, width=0)
        return left

    def _line(self, sheet: ash_prio.HandSheet, after: Optional[tk.Frame] = None) -> None:
        """Die ganze Linie (unter `after`, sonst am Ende); die Stelle der gewählten Handtrap markiert, danach die beste
        Fortsetzung."""
        s = self.s
        box = self._line_box = tk.Frame(self.inner, bg=PANEL, padx=int(10 * s), pady=int(6 * s))
        box.pack(fill=tk.X, pady=(0, int(4 * s)), **({"after": after} if after is not None else {}))
        threat = sheet.threats.get(self.handtrap)
        hit = threat.step if threat is not None else None
        for index, step in enumerate(sheet.steps):
            marked = index == hit
            text = f"{index + 1}. {ash_prio.short_step(step)}" + (f"   ◀ {threat.name}" if marked else "")
            tk.Label(box, text=text, fg=BAD if marked else TEXT, bg=PANEL,
                     font=self.font_small_bold if marked else self.font_small, anchor="w", justify=tk.LEFT,
                     wraplength=int(420 * s)).pack(fill=tk.X)
        if threat is not None and threat.step is not None and threat.continuation:
            tk.Label(box, text=f"Nach {threat.name} am besten weiter:", fg=TEXT, bg=PANEL,
                     font=self.font_small_bold, anchor="w").pack(fill=tk.X, pady=(int(6 * s), 0))
            for step in threat.continuation:
                tk.Label(box, text=f"• {ash_prio.short_step(step)}", fg=TEXT, bg=PANEL, font=self.font_small,
                         anchor="w", justify=tk.LEFT, wraplength=int(420 * s)).pack(fill=tk.X)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.skeleton.stop()
        self.loader.close()
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self.win.destroy()
        self.on_close()
