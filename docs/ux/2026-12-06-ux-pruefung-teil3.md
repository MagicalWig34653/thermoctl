# UX-Prüfung, Teil 3: Ladezustände, Screenreader, Bilder U1–U5, Nachträge PR #44 (Karte AF73E832)

Ergänzt [`2026-12-05-ux-pruefung.md`](2026-12-05-ux-pruefung.md) (Teil 1) und dessen Teil 2 (PR #54, U11–U24).
Stand `ce89c7d6` (`origin/main`). Wegwerf-Instanz mit den erfundenen Demodaten aus
`tools/screenshot_seed.py`, nichts an der echten Anlage. Reine Prüfarbeit: keine Testsuite gelaufen.
Die Befunde dieses Teils beginnen bei **U25**; U11–U24 stehen in Teil 2 (PR #54, noch offen).

## S5: Ladezustand einzelner Seiten

**Verfahren.** Angemeldet, dann jede der 26 Seiten der Navigation (plus Raum „Bad“) direkt aufgerufen. Jeder
`ui-api`-Aufruf außer `bootstrap` wird gehalten; nach 1,5 s Aufnahme und Messung (Ladezustand). Danach werden die
Aufrufe **freigegeben**, bis nichts mehr lädt, und noch einmal gemessen und aufgenommen (Übergang, in jeder der vier Varianten): Dokumenthöhe,
Lage der Überschrift, übrig gebliebene Ladeanzeigen (`.animate-pulse`, `aria-busy`, „Lade“/„geladen“ im Text) und die
Summe der Layoutsprünge des Browsers (`layout-shift`, im Bericht „CLS“; ab 0,1 gilt als merklich, ab 0,25 als schlecht).
Vier Varianten: 1280 px hell und dunkel, 390 px hell und dunkel (Handy, grober Zeiger). Dazu der Kiosk (Cookie
eingelöst, `kiosk-api` angehalten) und die Anmeldung (`bootstrap` angehalten), je in denselben vier Varianten. Das ist
der Zustand, den Teil 2 nicht erreichte (dort traf die Verzögerung schon die Anmeldung, siehe U16).
Nicht abgedeckt: die Einrichtungsseite (`/app/setup`, nur bei leerer Datenbank erreichbar).

**Belege liegen im Repo:** `bilder/laden/` (246 Bilder, JPEG; Namen `<hell|dunkel|mobil-hell|mobil-dunkel>-<seite>`
für den Ladezustand, `fertig-<variante>-<seite>` für den Zustand nach der Freigabe, dazu `laden.json`,
`laden-kiosk-anmeldung.json`, `a11y.json`). Erzeugt von `tools/ux_belege_laden.py` (Aufruf im Kopf der Datei), also
wiederholbar. Gemessen ist der Übergang für alle 28 Seiten, den Kiosk und die Anmeldung in allen vier Varianten. **Angesehen**
(Bild geöffnet) sind die 28 Seiten nur teilweise: der Ladezustand von Verbindungen, Verlauf und Anmeldung in mehreren
Varianten, Kiosk dunkel am Handy sowie Übergang Verlauf (Desktop und Handy); die übrigen Bilder sind gemessen, nicht
einzeln betrachtet. Die Layoutsprung-Werte (CLS) schwanken von Lauf zu Lauf (Verlauf 0,23 bis 0,35, Verbindungen 0,27 bis 0,51 am
Desktop, zwei Läufe); sie sind Größenordnungen, keine genauen Zahlen.

**Ergebnis.**

- Übergang Laden → Inhalt: **Auf allen 28 Seiten verschwindet die Ladeanzeige vollständig.** Nach der Freigabe stehen
  0 `animate-pulse`, 0 `aria-busy`; kein Dauerlader, keine Seite hängt. Übrig bleibt nur ein Satz auf der Raumseite
  („Verlauf wird geladen, sobald die Karte sichtbar ist.“): Der Verlauf lädt erst, wenn die Karte im Bild ist, das ist
  gewollt. Die Lesehinweise im `role="status"` (z. B. „Keine Änderungen“) sind Inhalt, keine Ladereste.
- Die Seite springt: Sie wächst von der Fensterhöhe auf bis zu 15 744 px (Hilfe), Betrieb 2160 px, Räume
  2053 px. **Am Desktop** (hell wie dunkel) ist der Sprung gemessen an Überschrift und Bedienelementen darunter auf 26 von
  28 Seiten unauffällig (CLS 0 bis 0,05); die Überschrift bleibt bei 92 px stehen. Ausreißer: Verlauf und Verbindungen
  (U29, U30). **Am Handy (390 px) ist es deutlich schlechter:** Verlauf 0,75 und Verbindungen 0,72 (hell) bzw. 0,89 (dunkel), dazu
  rund zehn weitere Seiten über 0,1 (Außenfühler, Regelvorgaben, Fenster, Meldungen, Betrieb, Bediengeräte,
  Gerätekarte, Räume, Notbetrieb; höchster Wert 0,14), zusammen 11 Seiten über 0,1: **U34** (Karte `docs/ux/karten/u34.md`). Dunkel und hell unterscheiden sich sonst nicht. Auf der
  Raumseite fehlt die Überschrift beim Laden und erscheint bei 145 px (Desktop) bzw. 140 px (Handy) (U28). Die
  Ladeanzeige verschwindet in allen vier Varianten auf allen Seiten (0 `animate-pulse`, 0 `aria-busy`, kein Hänger);
  übrig bleibt nur der gewollte Satz der Raumseite (am Handy auch auf der Startseite) „… geladen, sobald die Karte
  sichtbar ist“.
- Rahmen, Beschreibung und Überschrift sind beim Laden auf 27 der 28 Seiten sofort da, nur der Inhalt ersetzt ein
  Ladewort; **auf der Raumseite fehlt die Überschrift** (U28). Seitentitel (Tab) stimmt auf allen Seiten, `lang="de"` ist
  gesetzt. Hell, dunkel und 390 px unterscheiden sich nicht; nichts ragt heraus, kein waagerechtes Scrollen.
- **Kiosk:** Beim Laden stehen Überschrift „Zuhause“ und Knopf „Anzeige“ sofort, darunter „Lade …“ (`role="status"`).
  Nach der Freigabe CLS 0 bis 0,001 und nichts bleibt stehen, in allen vier Varianten gemessen. **Anmeldung:** Beim Laden
  steht nur ein Wort „Lade …“ oben links auf leerer Fläche (kein Logo, keine Überschrift, keine H1); danach erscheint die
  zentrierte Karte. Gemessen CLS 0 (die Fläche ist leer, es gibt nichts, das springt), in allen vier Varianten. Das
  ist wie die Raumseite (U28) eine Seite ohne Überschrift beim Laden und wird deshalb ein eigener Befund: **U33**.
- Jede Ladeanzeige ist ein `role="status"` mit Text; kein Dauer-Spinner ohne Text. Verlauf trägt zusätzlich
  `aria-busy`.
- Befunde: U27 bis U30, U33 und U34.

| Nr | Schwere | Ort | Beobachtung | Bild | Stand |
|---|---|---|---|---|---|
| U27 | Nit | Ladeanzeige, 14 Seiten | Drei Schreibweisen für dasselbe: „Lade …“ (Betrieb, Meldungen, Verbindungen, Verbund, Regelvorgaben, Notbetrieb, Fenster, Sonne, Außenfühler), „Wird geladen …“ (Geräte, Konto, Personen, Tokens, Kiosk, Urlaub, Zigbee, Anlagenbild, Modi) und „<Ding> wird geladen …“ (Räume, Wochenplan, Dashboard, Glossar, Verlauf). Auf „Verbindungen“ stehen drei einzelne „Lade …“ untereinander ohne Hinweis, was lädt. | `bilder/u27-markiert.png` | offen |
| U28 | Nit | Raumseite beim Laden | Es gibt keine Überschrift, bis der Raum geladen ist (auch am Handy, 390 px); der Tab-Titel heißt „Raum“. Die Brotkrumen zeigen wie überall den Gruppennamen („Übersicht“), das ist folgerichtig. Irreführend ist nur der **hervorgehobene Menüpunkt „Übersicht“** (das Dashboard): Man steht auf einer Raumseite, die Navigation markiert die Startseite. Wer die Seite per Screenreader öffnet, findet vor dem Laden keine Überschrift der Ebene 1. | `bilder/u28-markiert.png` | offen |
| U29 | Mittel | Verlauf („Temperatur & Heizzeit“), Hinweisband | Beim Laden steht die Zeile „Raum / 24 Std. / 7 Tage / 30 Tage“ bei y = 185. Kommt der Hinweis „Die Anlage steuert derzeit nichts“ (Trockenlauf), erscheint er darüber und schiebt die Zeile um 74 px nach unten (CLS 0,23 bis 0,35). **Am Handy sind es 116 px (CLS 0,75)**; dort liegen Raumwahl und Zeitraum unter dem Daumen. Wer gerade einen Zeitraum antippen wollte, trifft das falsche Ziel. | `bilder/u29-markiert.png`, `bilder/u29-handy-markiert.png` | offen |
| U30 | Mittel | Verbindungen, Ladeansicht | Beim Laden eine Spalte mit drei einzelnen „Lade …“ und der Karte „Matter“; fertig ein Zweispalten-Raster aus acht Karten. Die Seite wächst von 800 auf 4503 px und der Inhalt wird umgebaut, nicht nur gefüllt (CLS 0,27 bis 0,51 am Desktop, 0,72 bis 0,89 am Handy, der höchste Wert). | `bilder/u30-markiert.png` | offen |
| U33 | Nit | Anmeldung beim Laden | Beim Laden steht nur „Lade …“ oben links auf leerer Fläche: kein Logo, kein „thermoctl“, keine Überschrift. Nach dem Laden erscheint die zentrierte Karte. Gleichartig zu U28 (Raumseite ohne Überschrift beim Laden). Der Tab-Titel heißt schon „thermoctl“. | `bilder/u33-markiert.png` | offen |

Soll U27: ein Wort, „Wird geladen …“, mit dem Ding davor, wenn mehrere Bereiche laden („Zigbee2MQTT wird
geladen …“). Soll U29: Das Hinweisband hat vom ersten Bild an seinen Platz, oder es steht unter Raumwahl und Zeitraum; die Raumwahl bleibt, wo sie war. Soll U30: Die Ladeansicht hat dieselbe Rasterform wie die fertige Seite (zweispaltig, Platzhalter in Kartengröße), der Inhalt füllt nur. Soll U33: Logo und „thermoctl“ stehen auch beim Laden da, „Lade …“ ersetzt nur das Formular. Soll U28: Während des Ladens steht „Raum“ als Überschrift (wie im Tab-Titel), und im Menü ist kein Punkt
hervorgehoben, der eine andere Seite meint; der Raumname ersetzt die Überschrift, sobald er da ist.

## S6: Screenreader über den Accessibility-Tree

**Grenze, ehrlich.** Geprüft ist der Accessibility-Tree von Chromium (CDP `Accessibility.getFullAXTree`,
Playwright-`aria_snapshot`), **nicht** mit VoiceOver, NVDA oder TalkBack gehört. Er belegt Namen, Rollen,
Überschriften, Sprungmarken. Er belegt nicht, ob eine Ansage tatsächlich kommt. Offen deshalb: Werden die
`role="status"`-Ladehinweise vorgelesen? Sie stehen schon mit Text im DOM, wenn sie erscheinen; viele
Screenreader sprechen nur Inhalte, die in eine bereits vorhandene Live-Region *hineinkommen*. Das braucht einen
Hörtest mit VoiceOver (Mac, Safari) und ist hier **nicht** geprüft.

**Verfahren.** Zwei Durchgänge, beide mit `tools/ux_belege_laden.py` bzw. dem Vorläufer in der Sitzung:
(a) alle 26 /app-Seiten (Navigation plus Raum „Bad“), geschlossen, je: Rollen ohne Namen (Schaltfläche, Link, Feld,
Auswahl, Schalter, Reiter, Bild, Tabelle), Überschriftenfolge, Sprungmarken, gleichnamige Bedienelemente, Fokus und
Titel nach Seitenwechsel innerhalb der Anwendung;
(b) **seit der Nachforderung zusätzlich geöffnet:** die Dialoge „Benutzer anlegen“, „Kiosk-Zugang ausstellen“ und
„Raum anlegen“ (Name, Fokus beim Öffnen, Tab, Esc, Fokus nach dem Schließen, Schalter benannt), das Hilfe-Popover (Knopf
„Hilfe zu Fenster-Alarm“: `aria-expanded`, Fokus, Esc), der Kiosk (Baum, dazu der Raumdialog nach Antippen einer Kachel)
und die Anmeldung (Baum, dazu die Fehlermeldung nach falschem Passwort). Rohdaten: `bilder/laden/a11y.json` (Schlüssel `benutzer-anlegen`, `kiosk-zugang-ausstellen`, `raum-anlegen`, `hilfe-popover`, `kiosk`, `kiosk-raumdialog`, `anmeldung`, `anmeldung-fehler`), Bilder `bilder/laden/dialog-*.jpg`, `popover-hilfe.jpg`, `anmeldung-fehler.jpg`.

**Umfang, ehrlich.** Geprüft sind **26 /app-Seiten, 3 Dialoge, 1 Popover, der Kiosk samt Raumdialog und die Anmeldung** (alles am Desktop 1280 px, hell; nicht am Handy).
Nicht geprüft: das Gruppen-Popover „Hilfe“ an anderen Stellen, die übrigen Dialoge (etwa „Gruppe anlegen“, Token ausstellen, Zeitplan-Inspektor, Bestätigungsdialoge),
die Einrichtungsseite und Zustände, die nur mit anderen Daten entstehen (Fehlerseiten, leere Listen). Die Aussagen
unten gelten für diesen Umfang, nicht für „die Anwendung“.

**Ohne Befund.**

- **Kein Bedienelement ohne zugänglichen Namen** auf den 26 Seiten, in den drei Dialogen, im Popover, im Kiosk und in
  der Anmeldung (Schaltflächen, Links, Felder, Schalter, Reiter; Symbolschaltflächen haben ein `aria-label`, etwa
  „Darstellung ändern“, „Kurvenpunkt 1 entfernen“, „Sollwert Bad um 0,5 Grad senken“).
- **Dialoge:** Jeder hat Rolle `dialog` mit Namen („Benutzer anlegen“, „Kiosk-Zugang ausstellen“, „Raum anlegen“), eine
  Überschrift der Ebene 2, der Fokus liegt beim Öffnen im Dialog, Esc schließt, und der Fokus kehrt auf den auslösenden
  Knopf zurück. Der Schalter „Das Tablett darf Sollwerte ändern“ hat seinen Namen (Hauptbefund aus Runde 2 von
  f-ddce05e6: in Ordnung). Abweichung: U32.
- **Hilfe-Popover:** Der Knopf trägt `aria-label` „Hilfe zu …“ und `aria-expanded` (`true` offen); der Fokus geht in das
  Popover (Knopf „Schließen“), Esc schließt es, der Fokus kehrt zum Knopf zurück. Bei geöffnetem Popover beginnt die Überschriftenliste mit einer Überschrift der Ebene 3 („Fenster-Alarm“) vor der H1 der Seite; vermutlich hängt das Popover im DOM vor `main` (nicht geklärt, beim Hörtest mitprüfen). Das Popover hat nicht die Rolle
  `dialog` (der Baum listet keinen), es ist über Fokus und Knopf erreichbar; ob ein Screenreader es als Fenster
  ansagt, ist ungehört (siehe Grenze).
- **Kiosk-Raumdialog** (Kachel „Bad“ angetippt, Panel-Ansicht; `a11y.json` → `kiosk-raumdialog`, Bild `bilder/laden/dialog-kiosk-raum.jpg`): Rolle `dialog` mit Namen „Bad“, der Fokus liegt beim Öffnen auf „Zurück zur Übersicht“, Esc schließt, Sollwert-Knöpfe haben Namen, der Streifen „Übersteuert bis Mi., 09.12., 18:00 Uhr“ steht im Dialog (U1 am heutigen Stand bestätigt). Hinweis zum Hörtest: Der Baum nennt den Link „Quelltext (AGPL-3.0)“ zweimal (im Dialog und auf der Seite dahinter); ob der Hintergrund für den Screenreader ausgeblendet ist, ist offen.
- **Kiosk:** Titel „Kiosk – thermoctl“, `main`, eine H1 („Zuhause“), je Raum eine Region mit Überschrift Ebene 2, Knöpfe
  „Sollwert Bad um 0,5 Grad senken/anheben“, „Ansicht“-Gruppe mit `aria-pressed`. Keine gleichnamigen Bedienelemente.
- **Anmeldung:** H1 „thermoctl“, H2 „Anmelden“, beschriftete Felder, die Fehlermeldung ist `role="alert"` und beide
  Felder stehen auf `invalid`. Abweichung: U31.
- Jede /app-Seite hat Seitenleiste, Kopfzeile, `main`, zwei benannte Navigationen („Hauptnavigation“, „Pfad“) und
  genau eine Überschrift der Ebene 1; keine übersprungenen Ebenen (die Seite „Hilfe“ nannte der erste Lauf
  falsch, die Reihenfolge stimmt im Baum).
- Nach einem Seitenwechsel springt der Fokus auf `main#content`, der Tab-Titel wechselt („thermoctl · Räume“).
- Diagramme tragen Textfassungen („Tagesverlauf: 00:00 bis 06:00 Nacht 17,0 °C …“, „Bad: 3 Beteiligte,
  2 Verbindungen“), Reiter haben `tablist`/`tabpanel` mit Namen, eine leere Live-Region für die
  Verbindungsmeldung ist schon da.
- Nicht gezählt: „Show date picker“ und „Show time picker“ sind die Beschriftungen der Datums- und
  Zeitfelder des Browsers selbst, hier in der englischen Chromium-Fassung; die Anwendung setzt sie nicht.

**Befunde.**

| Nr | Schwere | Ort | Beobachtung | Bild | Stand |
|---|---|---|---|---|---|
| U25 | Mittel | Überschriften mit Hilfe-Knopf, rund 15 Stellen (Raum, Fenster, Außenfühler, Betrieb, Sonne, Verlauf, Verschleiß …) | Der Hilfe-Knopf sitzt *in* der Überschrift. Der Screenreader liest sie als „Fenster-Alarm Hilfe zu Fenster-Alarm“; dieselbe Fassung ist der Name der umgebenden Region. In der Überschriftenliste steht jeder Titel doppelt. (`OpsHelp.svelte:14`, `HelpTip.svelte:14`) | `bilder/u25-markiert.png` | offen |
| U26 | Mittel | Personen & Rechte, Temperaturmodi, Anlagenbild | Gleichnamige Aktionen ohne Bezug im eigenen Namen: je Benutzer „Vorschau“ (3×), „Sperren“ (3×), „Passwort setzen“ (2×), Auswahl „Gruppe“ (3×); je Modus „Name“, „Kürzel“, „Reihenfolge“, „Speichern“ (4–5×, die Formulare tragen keinen Namen); Anlagenbild: Link „Zuordnung ändern“ (6×). In der Formular- oder Schaltflächenliste ist nicht zu erkennen, wen oder was „Sperren“ trifft. Zum Vergleich gut gelöst: „Kurvenpunkt 1 entfernen“. | `bilder/u26-markiert.png` | offen |
| U31 | Nit | Anmeldung, nach falschem Passwort | Das Passwortfeld wird geleert, „Anmelden“ ist ausgegraut, der Fokus liegt danach auf `body`. Wer mit der Tastatur anmeldet, muss von vorn durch die Seite tabben; die Meldung selbst wird als `alert` angesagt. | `bilder/u31-markiert.png` | offen |
| U32 | Nit | Dialog „Raum anlegen“ | Der Fokus beginnt auf dem Knopf „Schließen“ (×) oben rechts, nicht im ersten Feld. Bei „Benutzer anlegen“ und „Kiosk-Zugang ausstellen“ beginnt er im ersten Eingabefeld. Ein Screenreader liest zuerst „Schließen“. | `bilder/u32-markiert.png` | offen |

Soll U25: Der Hilfe-Knopf steht neben der Überschrift, nicht darin (Überschrift „Fenster-Alarm“, daneben der
Knopf „Hilfe zu Fenster-Alarm“). Soll U31: Nach einem Fehlversuch steht der Fokus im Passwortfeld. Soll U32: Der Fokus beginnt im Feld „Technischer Name“. Soll U26: Der Name nennt das Ziel („Benutzer Demo-Wohnung sperren“, „Modus Tag:
Speichern“; Formulare tragen den Namen des Eintrags), über `aria-label` oder `aria-labelledby` auf die
Zeilenüberschrift, sichtbarer Text bleibt kurz.

## S8: Bilder U1, U2, U3, U5

Die Bilder aus Teil 1 zeigten ganze Seiten ohne Markierung. Neu je Befund **ein** Bild mit Überschrift, „Hier
prüfen“, Soll, rot markiertem Vorher (hell links, dunkel rechts) und grün markiertem Nachher auf `main` (hell,
dann dunkel). Die alten Dateien bleiben als Rohmaterial liegen. `u1-kiosk-nachher.png` stammte aus der Zeit vor
den Kiosk-Änderungen (A9957BC1); das neue Nachher ist auf dem heutigen `main` aufgenommen.

| Nr | Bild | Hier prüfen |
|---|---|---|
| U1 | `bilder/u1-markiert.png` | Streifen „Übersteuert bis …“ im Raumdialog des Kiosk: der Tag steht dabei |
| U2 | `bilder/u2-markiert.png` | Reiter „Benutzer / Gruppen und Rechte / Übersichten“ bei 390 px: nichts läuft ineinander |
| U3 | `bilder/u3-markiert.png` | Schalter in „Meldungsarten“ am Handy: liegende Pille, Ein/Aus erkennbar |
| U5 | `bilder/u5-markiert.png` | Abzeichen an den Verbindungs-Karten: deutsche Wörter |

## S9: Nachträge aus PR #44

PR #44 („Schalter am Handy, Reiter bei 390 px, Tag der Übersteuerung am Kiosk“) ist gemergt (`a167e793`),
ohne Review. Erledigt: **`docs/entscheidungen.md`**, zwei Einträge (44-px-Trefferfläche über `::after` statt
`min-height` für Schalter und Kästchen; `flex-auto` statt `flex-1` bei den Reitern).

**Aus diesem Auftrag ausgekoppelt (Entscheidung des Brain, nach der Abnahme):** Der **U1-Browsertest** („Übersteuert
bis <Tag>“ am Kiosk; `browser_tests/test_kiosk.py` kennt es nicht, der vorhandene Test ist ein Einheitentest,
`frontend/tests/gap-kiosk.test.ts`) und das **Kreuzreview #44 mit Testsuite** (`CLAUDE.md`: „Jedes Review führt die
Testsuite selbst aus“) verlangen die Testsuite, die dieser Auftrag verbot. Beides kommt als **eigene Karte** und wird
hier nicht gebaut. Das Gegenlesen ohne Testsuite (Lesen von `touch.css`, `tabs-trigger.svelte`, `logic.ts`,
`KioskApp.svelte` und beiden Frontendtests) zählt **nicht** als Review im Sinne der Projektregel; es fand die Logik
stimmig (`formatInstant` nimmt Anlagen-Zeitzone und Serverzeit `snapshot.now`, ungültige Zeitpunkte ergeben
„Übersteuert“ wie vorher) und zwei Kleinigkeiten für die eigene Karte: (1) Die Trefferfläche der Kontrollkästchen ist 40 px
breit (16 px Kästchen plus je `-inset-x-3`), 44 px hoch; aus dem Quelltext gelesen, nicht gemessen. (2) Bleibt ein Kiosk
lange offline, bleibt `snapshot.now` stehen; ein Tageswechsel wird erst mit dem nächsten Abruf richtig beschriftet.

## Neue Karten

| Nr | Titel | Schwere | Bild |
|---|---|---|---|
| U25 | Hilfe-Knopf steckt in der Überschrift, Screenreader liest den Titel doppelt | Mittel | `bilder/u25-markiert.png` |
| U26 | Gleichnamige Aktionen ohne Bezug: Sperren, Speichern, Zuordnung ändern | Mittel | `bilder/u26-markiert.png` |
| U27 | Ladeanzeige: ein Wort, dazu das Ding, das lädt | Nit | `bilder/u27-markiert.png` |
| U28 | Raumseite beim Laden: keine Überschrift, Menüpunkt „Übersicht“ hervorgehoben | Nit | `bilder/u28-markiert.png` |
| U29 | Verlauf: Hinweisband schiebt Raumwahl und Zeitraum um 74 px nach unten | Mittel | `bilder/u29-markiert.png` |
| U30 | Verbindungen: Ladeansicht einspaltig, fertige Seite zweispaltig (CLS 0,51) | Mittel | `bilder/u30-markiert.png` |
| U31 | Anmeldung: nach falschem Passwort liegt der Fokus auf `body` | Nit | `bilder/u31-markiert.png` |
| U32 | „Raum anlegen“: Fokus beginnt auf „Schließen“ statt im ersten Feld | Nit | `bilder/u32-markiert.png` |
| U33 | Anmeldung beim Laden: nur „Lade …“ auf leerer Fläche, keine Überschrift | Nit | `bilder/u33-markiert.png` |
| U34 | Layoutsprünge am Handy (390 px): 11 Seiten über CLS 0,1, Verlauf und Verbindungen am stärksten | Mittel | – (Messwerte, `docs/ux/karten/u34.md`) |
| – | Test: Browsertest für „Übersteuert bis <Tag>“ am Kiosk (Nachtrag U1), samt Kreuzreview #44 mit Testsuite | Nit | – |
| – | Hörtest mit VoiceOver: Ladehinweise, Dialoge, Popover (S6-Rest) | Mittel | – |

U25–U34 sind **offen**, nichts davon behoben. Die Rohbilder `u1…u5-*.png` (Teil 1) sind **überholt** durch die
`*-markiert.png`; sie bleiben nur als Rohmaterial im Ordner und gehören nicht mehr an eine Karte.
