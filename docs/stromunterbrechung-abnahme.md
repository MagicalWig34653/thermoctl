# Stromunterbrechungstest am Muster

Abnahmeplan für den Punkt „Stromunterbrechungen unter Schreiblast“ aus
[konzept-gateway-updates.md](konzept-gateway-updates.md) (Karte 4CAA4342). **Vorbereitet, noch nicht ausgeführt.**
Voraussetzung: das gelieferte CM5-Muster aus Spike BAC55EB3 läuft mit dem Abbild, das die Anlage später bekommt.

## Was geprüft wird

Ob die eMMC `fsync` ehrlich beantwortet. Der SIGKILL-Test in der Testsuite
(`tests/test_sqlite_stromausfall.py`) deckt nur SQLites Wiederherstellung nach einem abgebrochenen Prozess ab; ein
echter Stromzug zeigt, ob eine bestätigte Transaktion auch auf dem Speicher ankam.

**Bestanden:** mindestens 50 Runden, keine davon mit Befund. Befund heißt: `integrity_check` nicht `ok`, `synchronous`
nicht `FULL`, `journal_mode` nicht `wal`, ein bestätigter Stapel fehlt, ein Stapel steht nur zum Teil oder mit
falschem Inhalt in der Datenbank, oder die Datenbank endet vor der Stapelnummer, die ein Beobachter außerhalb des Geräts gesehen hat. **Nicht bestanden:** ein Befund in irgendeiner Runde. Dann ersetzt man das
eMMC-Modul, nicht die Datenbank (Konzept, Risiko R9).

## Werkzeug

`tools/stromunterbrechung_pruefung.py` (Befehle `schreiben`, `pruefen`, `bericht`; Test
`tests/test_stromunterbrechung_pruefung.py`). Es benutzt `create_engine_from_settings`, also das
festgeschriebene Profil (`SQLITE_PROFILE`), und liest `synchronous` und `journal_mode` von der echten Verbindung
zurück. Nach jedem Commit schreibt der Schreiber die Stapelnummer in `<datenbank>.stromprobe-ledger` und zwingt
sie mit `fsync` auf den Speicher: Was dort steht, war für SQLite bestätigt und muss nach dem Stromzug da sein. Ein
Stapel in der Datenbank ohne Eintrag ist erlaubt, ein halber nie. Jede Prüfung hängt eine Zeile an
`<datenbank>.stromprobe-protokoll.jsonl` (Runde, Zeit, Werte, Befund); das ist das Messprotokoll.
**Eine Runde zählt nur, wenn der Schreiber seit der vorigen Runde neue Stapel bestätigt hat** (`gueltig`); sonst
ist nichts unter Last unterbrochen worden. `pruefen` endet dann mit 2, der `bericht` zählt die Runde nicht. 50
Aufrufe ohne Stromzug ergeben also kein „bestanden“.

## Ablauf

1. **Vorbereiten.** Werkzeug in den laufenden Container kopieren
   (`docker cp tools/stromunterbrechung_pruefung.py <container>:/data/`). Eine **eigene** Datenbankdatei auf dem
   Datenträger der Anlage verwenden (`/data/stromprobe.sqlite`), nicht `thermoctl.sqlite`. Die Anlage selbst nicht
   anrühren: Das Muster darf für diesen Test an keiner laufenden Anlage hängen.
2. **Schreiblast starten:** `python /data/stromunterbrechung_pruefung.py schreiben --datenbank /data/stromprobe.sqlite`.
   Die Ausgabe (eine Stapelnummer je Commit) **am Host mitschreiben**, nicht auf dem Gerät, etwa
   `docker exec … schreiben … | tee stapel.log` oder über `ssh`/serielle Konsole. Sie ist der Zeuge außerhalb des Prüflings.
   Läuft die Last, die Last kurz halten (1 bis 3 Minuten je Runde): Die Tabelle wächst um etwa 15 KB je Commit, jede
   Prüfung liest sie ganz.
3. **Strom ziehen**, hart, am Netzteil. Zeitpunkt variieren (mal kurz nach dem Start, mal nach Minuten, mal
   unmittelbar nach einem Checkpoint: ein Commit schreibt etwa 8 WAL-Seiten, die Grenze `wal_autocheckpoint=1000`
   ist also nach rund 125 Commits erreicht).
4. **Wieder einstecken, Gerät starten lassen, dann einmal:**
   `python /data/stromunterbrechung_pruefung.py pruefen --datenbank /data/stromprobe.sqlite --extern-hoechster-stapel <N>`
   mit der höchsten Nummer aus dem Host-Mitschnitt für `<N>`. Ausgang 0 heißt ohne Befund und gültig, 1 Befund, 2
   keine neuen Stapel. Die Ausgabe (JSON) ebenfalls am Host sichern. Danach weiter bei 2 (der Schreiber setzt hinter dem höchsten Stapel fort).
5. **Nach 50 Runden:** `... bericht --datenbank ...`. Das Messprotokoll (`.jsonl`) zur Karte legen.

Bei einem Befund nicht weitermachen und die Datenbankdatei samt `-wal` und `-shm` sichern, bevor jemand das Gerät
neu startet oder die Datei öffnet (ein zweiter Start kann den WAL-Stand wegschreiben, der den Befund erklärt).

## Vorab ohne Hardware: Stromschnitt auf Blockebene
`tools/power_cut_simulation.sh [Runden] [OFF|NORMAL]` (als root in einem privilegierten Linux-Container, z. B. `python:3.14-slim`
mit `dmsetup` und `e2fsprogs`) schneidet je Runde mit dm-flakey (`drop_writes`) das Gerät unter Schreiblast ab: Alles, was der Kern
noch nicht an das Gerät geschrieben hat, geht verloren, anders als bei SIGKILL. Danach wird ext4 neu eingehängt und
`pruefen` mit dem Zeugen außerhalb des Geräts ausgeführt. Lauf vom 22.12.2026: 60 Runden, 0 Befunde, `integrity_check` immer `ok`.
Gegenprobe mit `synchronous=NORMAL`: bestätigte Stapel fehlen (Befund in Runde 1); mit `OFF` war die Datenbank unlesbar.
Grenze: Das Modell kennt keinen Schreibcache im Laufwerk, der bei Stromverlust lügt; das belegt nur der Lauf am Muster.

## Mitzulesen

- Die Lebensdauerwerte der eMMC vor der ersten und nach der letzten Runde (R9); 50 Runden unter Dauerlast sind
  ein messbarer Schreibposten.
- Ob das Modul einen Schreibcache mit Pufferung für Stromverlust hat (Datenblatt); steht im Protokoll neben dem Ergebnis.
- Den Dateisystemtyp und die Mount-Optionen von `/data` (`barrier`/`nobarrier`, `data=`): Sie entscheiden mit, ob
  `fsync` bis zum Speicher durchgereicht wird.

## Grenzen

- Bestätigungsdatei, Protokoll und Datenbank liegen auf demselben Modul. Bestätigt das Modul `fsync`, ohne zu speichern,
  gehen alle drei im selben Cache verloren, und die Prüfung sieht einen konsistenten älteren Stand. Das erkennt nur der
  Zeuge außerhalb des Geräts (`--extern-hoechster-stapel`); ohne ihn belegt der Lauf nur die Wiederherstellung und die Ordnung.

- Ein Lauf ohne Befund beweist die Ehrlichkeit des Moduls nicht, er macht eine Täuschung unwahrscheinlicher. 50 Runden
  sind die Abnahmeschwelle der Entscheidung vom 2.12., keine Garantie.
- Es wird nur eine Datenbank mit dem Profil der Anwendung geprüft, nicht das Update-Verhalten
  (A/B-Wechsel); Stromzug in den Phasen des Updates bleibt ein eigener Punkt der Abnahme.
