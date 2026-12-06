# UX-Prüfung, Teil 3: Ladezustände, Screenreader, Bilder U1–U5, Nachträge PR #44 (Karte AF73E832)

Ergänzt [`2026-12-05-ux-pruefung.md`](2026-12-05-ux-pruefung.md) (Teil 1) und dessen Teil 2 (PR #54, U11–U24).
Stand `ce89c7d6` (`origin/main`). Wegwerf-Instanz mit den erfundenen Demodaten aus
`tools/screenshot_seed.py`, nichts an der echten Anlage. Reine Prüfarbeit: keine Testsuite gelaufen.
Die Befunde dieses Teils beginnen bei **U25**; U11–U24 stehen in Teil 2 (PR #54, noch offen).

## S5: Ladezustand einzelner Seiten

**Verfahren.** Angemeldet, dann jede der 26 Seiten der Navigation (plus Raum „Bad“) direkt aufgerufen. Jeder
`ui-api`-Aufruf außer `bootstrap` wird gehalten und nie beantwortet; nach 1,5 s Aufnahme und Text der Seite.
Hell und dunkel 1280 px, hell 390 px (Handy, grober Zeiger). Das ist der Zustand, den Teil 2 nicht
erreichte (dort traf die Verzögerung schon die Anmeldung, siehe U16).

**Ergebnis.**

- Jede Seite zeigt Rahmen, Überschrift und Beschreibung sofort; nur der Inhalt ersetzt ein Ladewort. Seitentitel
  (Tab) stimmt auf allen Seiten, `lang="de"` ist gesetzt. Hell, dunkel und 390 px unterscheiden sich nicht;
  nichts ragt heraus, kein waagerechtes Scrollen.
- Jede Ladeanzeige ist ein `role="status"` mit Text; kein Dauer-Spinner ohne Text. Verlauf trägt zusätzlich
  `aria-busy`.
- Die Seiten ändern beim Laden ihre Höhe sprunghaft (ein Satz Text → Inhalt). Das wurde gesehen, nicht gemessen.
- Befunde: U27 und U28.

| Nr | Schwere | Ort | Beobachtung | Bild | Stand |
|---|---|---|---|---|---|
| U27 | Nit | Ladeanzeige, 14 Seiten | Drei Schreibweisen für dasselbe: „Lade …“ (Betrieb, Meldungen, Verbindungen, Verbund, Regelvorgaben, Notbetrieb, Fenster, Sonne, Außenfühler), „Wird geladen …“ (Geräte, Konto, Personen, Tokens, Kiosk, Urlaub, Zigbee, Anlagenbild, Modi) und „<Ding> wird geladen …“ (Räume, Wochenplan, Dashboard, Glossar, Verlauf). Auf „Verbindungen“ stehen drei einzelne „Lade …“ untereinander ohne Hinweis, was lädt. | `bilder/u27-markiert.png` | offen |
| U28 | Nit | Raumseite beim Laden | Es gibt keine Überschrift, bis der Raum geladen ist (auch am Handy, 390 px). Brotkrumen und Menüpunkt heißen „Übersicht“, der Tab-Titel „Raum“. Wer die Seite per Screenreader öffnet, findet vor dem Laden keine Überschrift der Ebene 1. | `bilder/u28-markiert.png` | offen |

Soll U27: ein Wort, „Wird geladen …“, mit dem Ding davor, wenn mehrere Bereiche laden („Zigbee2MQTT wird
geladen …“). Soll U28: Während des Ladens steht „Raum“ als Überschrift (wie im Tab-Titel) und Brotkrumen wie Menü
nennen die Raumseite; der Raumname ersetzt es, sobald er da ist.

## S6: Screenreader über den Accessibility-Tree

**Grenze, ehrlich.** Geprüft ist der Accessibility-Tree von Chromium (CDP `Accessibility.getFullAXTree`,
Playwright-`aria_snapshot`), **nicht** mit VoiceOver, NVDA oder TalkBack gehört. Er belegt Namen, Rollen,
Überschriften, Sprungmarken. Er belegt nicht, ob eine Ansage tatsächlich kommt. Offen deshalb: Werden die
`role="status"`-Ladehinweise vorgelesen? Sie stehen schon mit Text im DOM, wenn sie erscheinen; viele
Screenreader sprechen nur Inhalte, die in eine bereits vorhandene Live-Region *hineinkommen*. Das braucht einen
Hörtest mit VoiceOver (Mac, Safari) und ist hier **nicht** geprüft.

**Verfahren.** Alle 26 Seiten, je: Rollen ohne Namen (Schaltfläche, Link, Feld, Auswahl, Schalter, Reiter,
Bild, Dialog, Tabelle), Überschriftenfolge, Sprungmarken, gleichnamige Bedienelemente, Fokus und Titel nach
Seitenwechsel innerhalb der Anwendung.

**Ohne Befund.**

- **Kein einziges Bedienelement ohne zugänglichen Namen** auf den 26 Seiten (Schaltflächen, Links, Felder,
  Schalter, Reiter; Symbolschaltflächen haben ein `aria-label`, etwa „Darstellung ändern“, „Kurvenpunkt 1 entfernen“).
- Jede Seite hat Seitenleiste, Kopfzeile, `main`, zwei benannte Navigationen („Hauptnavigation“, „Pfad“) und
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

Soll U25: Der Hilfe-Knopf steht neben der Überschrift, nicht darin (Überschrift „Fenster-Alarm“, daneben der
Knopf „Hilfe zu Fenster-Alarm“). Soll U26: Der Name nennt das Ziel („Benutzer Demo-Wohnung sperren“, „Modus Tag:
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
ohne Review. Nachgeholt:

- **`docs/entscheidungen.md`**: zwei Einträge (44-px-Trefferfläche über `::after` statt `min-height` für
  Schalter und Kästchen; `flex-auto` statt `flex-1` bei den Reitern).
- **Kreuzreview, nachträglich, nur Lesen** (ich habe #44 nicht geschrieben): `touch.css`, `tabs-trigger.svelte`,
  `logic.ts`, `KioskApp.svelte` und die beiden Frontendtests gelesen. Die Logik stimmt: `formatInstant` nimmt die
  Zeitzone der Anlage und die Serverzeit `snapshot.now`, ungültige Zeitpunkte ergeben „Übersteuert“ ohne Zeit
  wie vorher. **Nicht ausgeführt:** Testsuite, Ruff, mypy, MariaDB (Auftrag: keine Testsuite). Die Projektregel
  „Jedes Review führt die Testsuite selbst aus“ ist damit für dieses Gegenlesen **nicht** erfüllt; die CI auf
  `main` war grün.
  Zwei Kleinigkeiten, beide nicht blockierend: (1) Die Trefferfläche der Kontrollkästchen ist 40 px breit
  (16 px Kästchen plus je `-inset-x-3`), nur 44 px hoch; aus dem Quelltext abgelesen, nicht gemessen. (2) Bleibt
  ein Kiosk lange offline, bleibt `snapshot.now` stehen; ein Tageswechsel wird erst mit dem nächsten Abruf
  richtig beschriftet.
- **U1-Browsertest fehlt.** Der Test für U1 ist ein Einheitentest (`frontend/tests/gap-kiosk.test.ts`), kein
  Browsertest; `browser_tests/test_kiosk.py` kennt „Übersteuert bis“ nicht. Das ist Prüf-, kein Doku-Auftrag
  und gehört in eine eigene Karte (siehe unten).

## Neue Karten

| Nr | Titel | Schwere |
|---|---|---|
| U25 | Hilfe-Knopf steckt in der Überschrift, Screenreader liest den Titel doppelt | Mittel |
| U26 | Gleichnamige Aktionen ohne Bezug: Sperren, Speichern, Zuordnung ändern | Mittel |
| U27 | Ladeanzeige: ein Wort, dazu das Ding, das lädt | Nit |
| U28 | Raumseite beim Laden: keine Überschrift, Brotkrumen „Übersicht“ | Nit |
| – | Test: Browsertest für „Übersteuert bis <Tag>“ am Kiosk (Nachtrag U1) | Nit |
| – | Hörtest mit VoiceOver: Ladehinweise und Dialoge (S6-Rest) | Mittel |

U25–U28 sind **offen**, nichts davon behoben.
