# Design-Feedback zum MD Importer

Alle Rückmeldungen zum Aussehen und zur Bedienung, an einer Stelle. Vor jeder Arbeit an der Oberfläche lesen, nach jeder
neuen Rückmeldung ergänzen: Regel oben anpassen, Eintrag unten im Verlauf. Widerspricht Neues einer alten Regel, gilt das
Neue, und die alte Regel wird ersetzt.

Stand: 29.12.2026

## Was gilt

### Karten und Bilder
- Bilder statt reinem Text: Staples, Combos, Ash-Prio und Verlauf sollen auf einen Blick erkennbar sein.
- Karten nicht einrahmen. Nur der Text darunter bekommt Farbe: Starter grün, Handtrap blau.
- Die Kartenansicht im Deck-Fenster bleibt, wie sie ist. Lebendiger werden darf nur, was darum herum liegt.
- Fehlende Kartenbilder sind ein Fehler, kein Stil.

### Knöpfe
- Deutlich umrandet, klar vom Hintergrund und voneinander getrennt. Das gilt auch für Reiter.
- Man muss sehen, dass etwas anklickbar ist. Groß genug, um nicht den falschen Knopf zu treffen.
- Knöpfe nebeneinander: etwa gleich groß und auf gleicher Höhe.
- Eine Auswahl zeigt alle Möglichkeiten nebeneinander, statt sich bei jedem Klick weiterzuschalten.
- Höchstens ein heller Hauptknopf je Ansicht.
- Die Schrift bleibt beim Klicken lesbar (sie wurde einmal schwarz).
- Selten gebrauchte Knöpfe gehören in die Optionen. Was niemand braucht, kommt ganz weg.

### Farben
- Dunkel, in allen Fenstern gleich, auch in Meldungen, Menüs und Scrollleisten.
- Grün, Blau, Gelb und Rot haben feste Bedeutungen und sind keine Dekoration.
- Die Farbe des Decks prägt Köpfe, Verlauf und Leiste.
- Weiche Farbübergänge und Leuchten gefallen, aber nur als Wahl: „Plasma-Pink“, „Glut“, „Goldener Olymp“, „Äther“ und
  „Blutmond“ stehen in den Optionen, „Standard“ bleibt die Voreinstellung.
- Im Verlauf folgt der Maus ein weiches Licht in der Deckfarbe; der Text darauf bleibt gut lesbar (Kontrast ≥ 4,5).

### Tray-Menü
- Nur Symbole, keine Kartenbilder, keine kräftigen Farben.
- Einzelne umrandete Knöpfe, vorn das Symbol auf einer kleinen Karte wie in den Optionen (Entwurf A vom 29.12.2026).
- „Beenden“ ist rot.
- Ein Schalter legt sich animiert um, das Menü bleibt dabei offen.

### Yu-Gi-Oh-Stil
- Erwünscht, aber dezent: Symbole auf kleinen Karten in den Farben der Kartenarten (Entwurf Y1).
- Folienglanz wie auf einer Secret Rare auf den Bildern des gerade gewählten Decks, immer und nur dort: gewählte Zeile im
  Verlauf und Kopf jeder Ansicht. Das Licht läuft einmal durch, folgt der Maus und ruht sonst.
  Dezent statt grell: das Kartenbild bleibt klar erkennbar (`foil.POWER` 0,6; volle Stärke war „etwas zu grell“).
  Reaktiv: Das Licht folgt der Maus sofort und bei jedem Pixel, die Farben wechseln dabei deutlich mit.
- Nicht gewählt: Schalter als umklappende Karte (Y2), Duellfeld mit Beschwörungskreis (Y3).

### Text und Zahlen
- Unnötigen Text weglassen und Platz sparen, aber gut lesbar bleiben.
- Zahlen müssen sich selbst erklären; „was bedeuten die Zahlen?“ darf keine Frage sein.
- Balken müssen genau zu den Prozenten passen.
- Hinweise sind dezent, ohne Klickpflicht, und verschwinden wieder. Nur Warnungen und Fehler bleiben stehen.
- Muss der Nutzer im Spiel etwas tun, steht der Hinweis genau dort, wo er gerade hinsieht (z. B. direkt über dem gewählten
  Deck im Duell-Menü, wie bei untapped.gg), bis es erledigt ist. Er verdeckt nichts und lässt Klicks durch.

### Bewegung
- Kleine, weiche Animationen beim Bedienen; Reaktion schon beim Drücken. Abschaltbar, ab Werk an.
- Schnell: Effekte starten sofort und sind in etwa einer Viertelsekunde vorbei (Folienglanz 0,24 s; 0,9 s war „viel zu
  langsam“).
- Die ganze App läuft mit 144 Hz: jede Bewegung zeigt bei jedem Takt ein neues Bild, keine festen Zwischenstufen.
- Kein Flackern, Aufblitzen oder Ruckeln beim Öffnen und Wechseln; das Overlay verschwindet sofort, wenn es soll.
- Keine Dauerschleifen.
- Ein Klick, der nichts ändert, bewegt auch nichts: Was schon da steht, wird nicht neu aufgebaut.

### Gesamteindruck
- **Nie der Claude-Standardlook**, weder im Importer noch in Entwürfen und Vorschaubildern. Dazu zählen: cremefarbener Grund
  mit Serifenschrift und Terrakotta; fast schwarze Seite mit gleichförmigen runden Kästen im Raster und einer Akzentfarbe;
  kleine Buchstaben- oder Nummernschilder vor Überschriften; Verläufe und weiche Schatten als bloße Deko.
  Stattdessen vom Spiel ausgehen: Karten, Kartenarten, Folie, Duellfeld. Vorschauen zeigen die echten Fenster ohne Beiwerk.
- Hochwertig und lebendig, nicht „zu KI-mäßig“.
- Vorbilder, die gefallen: Pinger (Animationen), Apple (Gruppen, Reaktion beim Drücken), Entwürfe aus Google Antigravity,
  die Farben aus der DESIGN.md „Luro“.
- Layout auch bei Master Duel im Fenster mit 1600 × 900 prüfen; dort war schon ein Knopf abgeschnitten.

### So wird entschieden
- Entwürfe als Bild neben dem heutigen Stand zeigen, meist drei Varianten, gern auch ganz andere Richtungen.
- Erst nach der Wahl einbauen. Passende Design-Skills dabei benutzen.
- Bei Tests keine sichtbaren Fenster.

## Entscheidungen

| Datum | Gewählt | Nicht gewählt oder entfernt |
|---|---|---|
| 22.12.2026 | Kartenwand mit Symbolleiste links, größere Karten | andere Grundstile |
| 23.12.2026 | Richtung „Artwork“ für Köpfe, Verlauf, Winrate und Leiste | Spielmatte, Turnierliste |
| 23.12.2026 | Fünf Ideen aus Pinger, neue Sieg/Niederlage-Anzeige | |
| 23.12.2026 | Tray-Menü J1 mit zwei Apple-Ideen | Entwürfe A–I und K–N |
| 23.12.2026 | Optionen O1: Gruppen mit gedämpften Farbkacheln | O2, O3 |
| 23.12.2026 | Y1: Symbole auf kleinen Karten | Y2, Y3 |
| 23.12.2026 | Grüne Meldungen verschwinden nach 10 Sekunden | „Diagnose kopieren“ entfernt |
| 23.12.2026 | G2 als „Plasma-Pink“, G3 als „Glut“, beide wählbar | G1 |
| 23.12.2026 | Folienglanz (Idee B) immer für das gewählte Deck | nur für das beste Deck ab 10 Matches |
| 29.12.2026 | Tray-Menü A: Knöpfe mit kleiner Karte, „Beenden“ rot | B wie die Optionen, C Menü als Karte, „Beenden“ schwarz |

## Verlauf der Rückmeldungen

- **26.09.2026** Tempo: Auswahl statt Durchschalten, größer, erkennbar anklickbar.
- **02.10.2026** Alle Fenster und Knöpfe umranden, einheitliche Umrandung, Fehlerfenster dunkel. Animation abschaltbar. „2. Zug“
  nur auf Wunsch einblenden.
- **03.10.2026** Optionen nach Thema sortieren, Knöpfe nebeneinander. Fenster zum Fortsetzen hatte falsche Farben.
- **04.10.2026** Staples lieber mit Bildern. Ruckler beim Öffnen des Matchup-Fensters.
- **08.10.2026** Startmeldung dezent am unteren Rand statt mit Knopf.
- **11.–13.10.2026** Ash-Prio und Combos mit Bildern. Scrollleiste in jedem Fenster anpassen. „x3“ bei der Starthand unnötig.
- **14.10.2026** Combos-Knopf auf kleinem Bildschirm abgeschnitten, Pfeile verrutscht. Fenster ging dreimal kurz auf und zu.
- **16.10.2026** Platz sparen, Text kürzen, lesbarer machen. Menü dunkel, Knöpfe größer, umrandet und etwa gleich groß.
  „Kalibrieren“ in die Optionen.
- **01.11.2026** Reiter und alle Knöpfe einrahmen. Drei Vorschläge mit Vorschau zur Auswahl.
- **22.12.2026** Karten nicht einrahmen, Balken und Prozente stimmten nicht überein, Schrift wurde beim Klick schwarz. Reiter
  weicher, kleine Animationen. Kartenwand gefällt, Artwork gefällt, Kartenansicht bleibt.
- **23.12.2026** Zahlen im Verlauf nicht selbsterklärend. Klick auf „Side“ hakte. Tray: Menü offen lassen, Schalter
  animieren, Knöpfe klarer trennen, nur Symbole, keine so starken Farben. Mehr Yu-Gi-Oh-Stil. Statustext blieb stehen.
  Farbübergänge aus „Luro“ gefallen. Von sechs Yu-Gi-Oh-Ideen (A–F) ist B, Folienglanz auf der Titelkarte, „schon cool“.
  Der Claude-Standardlook ist ganz tabu. Glanz „für das jeweils ausgewählte Deck immer“, aber
  „viel zu langsam“, mindestens 200 % schneller. Die ganze App soll auf 144 Hz laufen.
  Danach: Glanz „okay, aber etwas zu grell“, auf 60 % gedämpft. Dann „noch etwas
  reaktiver“: folgt der Maus ohne Verzögerung, Farben wechseln schneller.
  Wunsch: Hinweis über dem Deck im Duell-Menü, bis der Deck-Editor einmal offen war (Vorbild untapped.gg).
- **24.12.2026** 144 Hz „bitte hinkriegen“, also auch beim Öffnen der Ansichten und beim Klick im Verlauf. Danach Vorschläge,
  was sich von den Mandifip-Designs (`C:\Designs\Vorlagen\Mandifip`) sinnvoll einbauen lässt.
- **24.12.2026** Mandifip-Vorschläge: „dein vorschlag ist nice“. Eingebaut: Paletten „Goldener Olymp“, „Äther“, „Blutmond“
  und das Licht unter der Maus im Verlauf. Nicht eingebaut: Goldschrift, zwei Ringe für die Winrate.
- **24.12.2026** Symbolleiste, die mit den Namen aufklappt: „sehr cool, aber nicht flüssig genug“. Die Namen stehen jetzt in einem
  eigenen Fenster, die Ansicht darunter wird nicht mehr neu gezeichnet. „Plasma-Pink funktioniert maybe nicht?“: Der nötige
  Neustart war zu unauffällig, seine Zeile in den Optionen sieht jetzt aus wie ein Hauptknopf.
- **24.12.2026** Klick auf eine Extra-Deck-Karte lud die Statistik unten sichtbar neu: „Das muss nicht sein“. Bleibt jetzt stehen.
- **24.12.2026** Text zur Handtrap: „funktionieren nicht alle nur im zug des gegners“. Jetzt „in beiden Zügen“ bzw. „nur im Zug
  des Gegners“, je nach Kartentext.
- **29.12.2026** „auch im tray menü das karten-thema benutzen“, vorher eine Vorschau. Gewählt: „a bitte, beenden rot“.

## Offen

- Referenzen für starke Yu-Gi-Oh-Designs: `C:\Designs\Yugioh_Referenzen.md`; die besten sollen in einen Design-Skill (B, Folienglanz,
  ist eingebaut; Auswahl aus A und C–F offen).
- React Bits und Canvas UI liegen als Ideenquelle in `C:\Designs\Bibliotheken` (Web-Code, nicht direkt in Tkinter
  nutzbar; Lizenz MIT mit Commons Clause: Bausteine nicht weiterverkaufen oder weitergeben, auch nicht umgeschrieben).
