// Kurzfassung für die Entscheidung. Langfassung: konzept-wasserzaehler.md
// Bauen: typst compile --root docs docs/konzept-wasserzaehler.typ
#set document(title: "Wasserzähler in thermoctl")
#set page(paper: "a4", margin: (x: 18mm, y: 17mm), numbering: "1 / 1", footer-descent: 6mm)
#set text(font: ("Helvetica Neue", "Arial"), size: 10pt, lang: "de", hyphenate: false)
#set par(leading: 0.62em, spacing: 0.9em)
#show heading.where(level: 1): it => { set text(size: 17pt, weight: "bold"); block(below: 9pt, it.body) }
#show heading.where(level: 2): it => { set text(size: 12pt, weight: "bold"); block(above: 13pt, below: 6pt, it.body) }
#let img(n, w: 100%) = box(stroke: 0.6pt + luma(190), radius: 3pt, clip: true, image("bilder/wasserzaehler/" + n + ".png", width: w))
#let cap(t) = text(size: 8.5pt, fill: luma(70), t)
#let pic(n, t, w: 100%) = stack(spacing: 4pt, img(n, w: w), cap(t))
// Rote Markierung: Lage in Anteilen des Bildes (x, y, Breite, Höhe).
#let marked(n, m, t, w: 100%) = stack(spacing: 4pt, layout(s => {
  let iw = s.width * w
  let ih = iw * 1125 / 1600
  box(width: iw, height: ih, {
    img(n)
    place(top + left, dx: iw * m.at(0), dy: ih * m.at(1), rect(width: iw * m.at(2), height: ih * m.at(3), stroke: 1.6pt + rgb("#d4007a"), radius: 3pt))
  })
}), cap(t))
#let row(cols, ..c) = grid(columns: cols, gutter: 8mm, ..c)

= Wasserzähler in thermoctl: Konzept
#text(fill: luma(80))[24.12.2026, dritte Fassung · Karte F5A3ABA8 · Es ist noch nichts gebaut. Alle Werte und Zählernummern sind erfunden. Die Bilder sind Entwürfe, eingesetzt in die echte thermoctl-Oberfläche.]

Du siehst in thermoctl, wie viel Kalt- und Warmwasser die Wohnung verbraucht, und bekommst einen Hinweis, wenn Wasser ohne Pause läuft. Die Werte kommen vom Zähler-Board, das schon läuft. Am Board ändert sich für den Start nichts.

== Deine Antwort (24.12., 01:41)
#block(fill: luma(240), inset: 8pt, radius: 4pt, width: 100%)[„Passt, mein Gateway wird das Board direkt per USB dran gesteckt damit es auch ohne MQTT auskommt. Für jetzt reicht der Weg über MQTT“]
*Jetzt:* Bau über MQTT. *Später:* Board per USB am Gateway, dann auch ohne MQTT (Seite 9). \
_So habe ich dich verstanden (nicht dein Wortlaut):_ Die acht Empfehlungen unten gelten, es kommt keine neue Fragerunde.

== Was gilt
#set table(stroke: 0.5pt + luma(200), inset: 6pt)
#table(columns: (auto, 1.25fr, 2fr), fill: (_, y) => if y == 0 { luma(235) },
  [], [*Frage*], [*Gilt* und verworfene Alternative],
  [1], [Wo erscheint das Wasser?], [*Seite „Wasser“ unter Auswertung, dazu eine Kachel in der Übersicht* (Seite 2). Sonst: eigener Hauptpunkt „Verbrauch“ oder nur beim Raum (Seite 3).],
  [2], [Wer sieht den Verbrauch?], [*Eigenes Recht „Verbrauch sehen“.* Du vergibst es unter „Personen & Rechte“, vorgeschlagen für die Bewohner. Sonst: alle, die Räume sehen.],
  [3], [Jetzt bauen oder auf Rust warten?], [*Jetzt, klein, in Python.* Oberfläche und Datenbank bleiben beim Rust-Umbau, nur der Serverteil wird übertragen. Sonst: erst mit Rust-Stufe 3, die ist beauftragt, hat aber keinen Termin (Seite 10).],
  [4], [Wie lange aufheben?], [*Stunden 30 Tage, Tage 3 Jahre, Monate dauerhaft*, einstellbar unter „Zähler“. Sonst: nur Tage und Monate, dann ohne Tagesverlauf.],
  [5], [Ab wann ist es ein Dauerlauf?], [*Nach 6 Stunden ohne Pause*, einstellbar und abschaltbar. Sonst: 3 Stunden (früher, aber öfter Fehlalarm) oder 12 Stunden.],
  [6], [Was geht an Fleet?], [*Keine Verbrauchswerte*, nur „Zähler-Empfang in Ordnung oder gestört“. Sonst: gar nichts über Zähler.],
  [7], [Welche Zähler zuerst?], [*Nur Kalt- und Warmwasser.* Wärmezähler folgen als eigener Schritt, Heizkostenverteiler erst, wenn das Board sie lesen kann.],
  [8], [Woher kommen die Werte?], [*Aus den MQTT-Nachrichten, die das Board schon sendet* (Seite 9). Sonst: direkte Abfrage des Boards oder später das Board per USB am Gateway.],
)
== Was nicht dazugehört
Keine Abrechnung. thermoctl zeigt Werte zur Information und schreibt das auch dazu. Für eine Abrechnung gelten eigene Regeln, vor allem die Eichfrist der Zähler und die Heizkostenverordnung. Dieses Konzept hat das nicht geprüft und sagt dazu nichts zu.

#pagebreak()
= 1. Wo das Wasser erscheint
Eine Seite für alles zum Verbrauch, eine Kachel als Abkürzung dorthin.
#v(3pt)
#marked("verbrauch-desktop-hell", (0.032, 0.363, 0.16, 0.047), [*Rechner, hell.* Hier prüfen: Findest du „Wasser“ links unter Auswertung, und verstehst du die zwei großen Zahlen sofort?])
#v(8pt)
#marked("uebersicht-desktop-dunkel", (0.219, 0.402, 0.456, 0.17), [*Rechner, dunkel.* Hier prüfen: Reicht dir die Kachel „Wasser heute“ in der Übersicht? Sie lässt sich wie jede Kachel verschieben oder ausblenden.], w: 88%)

#pagebreak()
= Die Alternativen
#marked("variante-b", (0.009, 0.316, 0.183, 0.05), [*B: eigener Hauptpunkt „Verbrauch“.* Schneller zu finden, aber ein Menüpunkt mehr mit nur einer Seite. Lohnt sich, wenn Wärme dazukommt.], w: 74%)
#v(6pt)
#marked("variante-c-raum-desktop-hell", (0.219, 0.282, 0.402, 0.17), [*C: nur beim Raum.* Passt, wenn jeder Raum eigene Zähler hat. Misst ein Zähler die ganze Wohnung, steht er hier am falschen Ort.], w: 74%)
#v(6pt)
#table(columns: (1.1fr, 1fr, 1fr, 1fr), fill: (_, y) => if y == 0 { luma(235) },
  [], [*A: Auswertung + Kachel*], [*B: Hauptpunkt*], [*C: beim Raum*],
  [Auf dem Handy erreichbar], [1 Tipp (Kachel)], [2 Tipps (Menü)], [2 Tipps (Raum)],
  [Verbrauch der ganzen Wohnung], [ja], [ja], [nein, nur je Raum],
  [Platz für Wärme später], [eigene Seite daneben], [gut], [schlecht],
  [Neuer Menüpunkt], [einer, unter Auswertung], [einer, ganz oben], [keiner])

#pagebreak()
= 2. Auf dem Handy
#row((1fr, 1fr, 1fr),
  pic("uebersicht-handy-hell", [*Übersicht, hell.* Hier prüfen: Kachel „Wasser heute“ an der richtigen Stelle?]),
  pic("verbrauch-handy-hell", [*Verbrauch, hell.* Hier prüfen: Ist der Monat ohne Erklärung lesbar?]),
  pic("verbrauch-handy-dunkel", [*Verbrauch, dunkel.* Schraffiert: Tage ohne Empfang, nur die Aufteilung ist geschätzt.]))

#pagebreak()
= 3. Wenn etwas nicht stimmt
#row((1fr, 1fr, 1fr),
  pic("dauerlauf-handy-hell", [*Dauerlauf.* Hier prüfen: Weißt du, was zu tun ist? „Alles in Ordnung“ beendet den Hinweis, bis das Wasser einmal stand.]),
  pic("uebersicht-dauerlauf-handy-dunkel", [*Dauerlauf in der Übersicht, dunkel.* Der Hinweis steht auch in der Kachel.]),
  pic("kein-empfang-handy-hell", [*Kein Empfang.* Hier prüfen: Ist klar, ab wann Werte fehlen? Grau: dafür sind noch keine Werte da, auch Summe und Zählerstand enden gestern um 14:20 Uhr.]))
#v(4pt)
- *Dauerlauf:* Der Zählerstand steigt 6 Stunden lang ohne eine Stunde Pause. Mit einer Adresse unter „Meldungen“ kommt der Hinweis auch dorthin.
- *Kein Empfang:* Es wird nichts geschätzt, solange Werte fehlen. Die Kachel zeigt dann „Heute sind noch keine Werte angekommen“. Der Hinweis kommt, wenn sich ein Zähler 24 Stunden nicht meldet oder das Board eine Stunde weg ist.
- *thermoctl dreht kein Wasser ab.* Es ist ein Hinweis, kein Schutz vor einem Wasserschaden.
- Ob 6 und 24 Stunden gut passen, zeigt erst der Betrieb: Wie oft die Zähler senden und wie fein sie zählen, ist noch nicht über längere Zeit gemessen.

#pagebreak()
= 4. Zähler zuordnen und tauschen
#pic("zaehler-desktop-dunkel", [*Unter Geräte, dunkel, nur für die Verwaltung.* Hier prüfen: Findest du alles an einem Ort: übernehmen, umbenennen, Raum, Tausch, Vorgaben? Wer den Verbrauch sieht, steht hier; geändert wird es nur unter „Personen & Rechte“.])
#pagebreak()
= Zählertausch und erste Einrichtung
#stack(spacing: 4pt, box(width: 88mm, height: 94mm, clip: true, stroke: 0.6pt + luma(190), radius: 3pt, place(top + left, dx: -81mm, dy: -41mm, image("bilder/wasserzaehler/tausch-desktop-hell.png", width: 250mm, height: 175.78mm))), cap[*Zählertausch.* Hier prüfen: Reichen diese vier Angaben? thermoctl trägt den letzten bekannten Stand schon ein.])

#v(4pt)
#row((56mm, 56mm),
  pic("zaehler-leer-handy-hell", [*Verbunden, aber noch kein Zähler.* Hier prüfen: Kommst du damit allein bis zum ersten Zähler?]),
  pic("zaehler-getrennt-handy-hell", [*Zähler-Empfänger nicht verbunden.* Hier prüfen: Ist klar, was zu tun ist?]))

- Es erscheinen nur Zähler, die am Board als eigene markiert sind.
- Ein Zähler gehört zur Wohnung und auf Wunsch zu einem Raum.
- Nach dem Tausch läuft der Verbrauch ohne Sprung weiter, die alten Werte bleiben.
- „Entfernen“ fragt nach: Werte behalten oder mitlöschen.

#pagebreak()
= 5. Leer, Laden, Fehler und die anderen Zeiträume
#row((44mm, 44mm, 44mm),
  pic("leer-handy-hell", [*Noch kein Zähler, aus Sicht der Bewohner.* Die Verwaltung bekommt hier den Knopf „Zähler zuordnen“.]),
  pic("fehler-handy-hell", [*Fehler.* Mit Knopf zum erneuten Versuch.]),
  pic("laden-handy-hell", [*Laden.* Gleicher Aufbau wie die fertige Seite, nichts springt.]))
#v(6pt)
#row((1fr, 2.6fr),
  pic("heute-handy-hell", [*Heute*, je Stunde.]),
  pic("jahr-desktop-dunkel", [*Jahr*, je Monat, dunkel. Hier prüfen: Willst du Liter auch bei großen Zahlen? Zählerstände stehen wie auf dem Zähler in m³.]))

Frühere Tage, Monate und Jahre erreichst du später über Pfeile neben dem Zeitraum, die fehlen im Entwurf noch. Verglichen werden nur volle Tage, die Karte nennt deshalb beide Zahlen: den Stand bis jetzt und den der vollen Tage. Wer das Recht „Verbrauch sehen“ nicht hat, sieht weder Seite noch Kachel.

#pagebreak()
= 6. Woher die Werte kommen
#let b(t, c: white) = box(stroke: 0.8pt + luma(120), fill: c, radius: 4pt, inset: 7pt, width: 100%, align(center, text(size: 9pt, t)))
#let ar = align(center + horizon, text(size: 13pt)[→])
#grid(columns: (1fr, 6mm, 1.15fr, 6mm, 1fr, 6mm, 1.1fr), align: horizon,
  b[Wasserzähler\ (Funk)], ar, b(c: luma(240))[*Zähler-Board*\ entschlüsselt,\ behält die Schlüssel], ar, b[MQTT-Server\ (vorhanden)], ar, b(c: luma(240))[*thermoctl*\ speichert, zeigt,\ meldet])
#v(4pt)
*Jetzt: die MQTT-Nachrichten lesen, die das Board ohnehin für Home Assistant sendet.*
#table(columns: (1.1fr, 2fr, 2fr), fill: (_, y) => if y == 0 { luma(235) },
  [*Weg*], [*Dafür*], [*Dagegen*],
  [*MQTT* (jetzt)], [Läuft schon, thermoctl ist am MQTT-Server, es kommen nur eigene Zähler an.], [Board und thermoctl brauchen denselben MQTT-Server.],
  [Direkte Abfrage (REST)], [Kein MQTT nötig.], [thermoctl bräuchte das Board-Passwort und bekäme auch fremde Zähler aus der Nachbarschaft zu sehen.],
  [*USB am Gateway* (später)], [Kein MQTT nötig, die Schlüssel bleiben auf dem Board.], [Firmware braucht eine Ausgabe über USB (noch nicht geprüft), thermoctl einen zweiten Empfangsteil.])
Der USB-Weg passt später dahinter: Speicherung und Seiten bleiben gleich, thermoctl sieht weiterhin nie einen Schlüssel.

== Datenschutz
Der Verbrauch verrät, ob jemand zu Hause ist. Deshalb:
- Eigenes Recht zum Ansehen, getrennt vom Recht zum Zuordnen. Zugänge für Agenten bekommen es nicht automatisch.
- Auf dem Wandtablett erscheint kein Verbrauch, dort kann jeder draufschauen.
- An Fleet geht kein Verbrauch und keine Zählernummer. *Ausnahme:* Verschlüsselte Sicherungen enthalten die ganze Datenbank, also auch die Zählerwerte.
- Fremde Zähler werden nie gespeichert, die Schlüssel bleiben auf dem Board.
- Home Assistant bekommt die Werte schon heute direkt vom Board. Das regelt thermoctl nicht.

#pagebreak()
= 7. Speichern, Lücken, Sprünge
#table(columns: (1.2fr, 3fr), fill: (_, y) => if y == 0 { luma(235) },
  [*Fall*], [*Was thermoctl tut*],
  [Normal], [Speichert je Zähler einen Stand pro Stunde und bildet daraus Tag, Monat und Jahr.],
  [Kein Empfang], [Der Zähler zählt weiter. Beim nächsten Wert stimmt die Summe, die Aufteilung auf die Tage wird als geschätzt gezeigt.],
  [Stand kleiner als vorher], [Kein Minusverbrauch. thermoctl fragt: „Wurde der Zähler getauscht?“],
  [Unmöglich großer Sprung], [Wird zurückgehalten und angezeigt, bis er sich bestätigt.],
  [Stichtag], [Einstellbar, Vorgabe 31. Dezember. Der Stand an diesem Tag bleibt dauerhaft.],
  [Neustart], [Ein alter, gespeicherter MQTT-Wert zählt nicht als frischer Empfang.])
Das sind bei zwei Zählern rund 1.440 Stundenwerte und 2.190 Tageswerte. Speicherplatz spielt keine Rolle.

= 8. Für Agenten und Skripte
Alles, was die Oberfläche kann, geht auch über REST und MCP, mit denselben Rechten: Zähler auflisten, übernehmen, umbenennen, einem Raum zuordnen, tauschen, entfernen, Verbrauch lesen, Dauerlauf bestätigen, Vorgaben ändern.

= 9. Jetzt oder mit Rust?
#table(columns: (1.1fr, 2fr, 2fr), fill: (_, y) => if y == 0 { luma(235) },
  [], [*Jetzt in Python* (Empfehlung)], [*Erst mit Rust-Stufe 3*],
  [Termin], [Start gleich. Bauzeit für einen Agenten grob 2 Stunden mit Tests, dazu Prüfung und deine Abnahme.], [Offen. Die Rust-Stufen 2 bis 4 sind inzwischen beauftragt und in Arbeit.],
  [Doppelte Arbeit], [Nur der Serverteil, grob 1 Stunde beim Umbau. Seiten, Tabellen und Testfälle bleiben.], [Keine.],
  [Nachteil], [Der Rust-Umbau bekommt etwas mehr Umfang.], [Bis dahin gibt es den Verbrauch nur in Home Assistant.])
Die Stunden sind geschätzt, nicht gemessen. Beim Warten geht der Zählerstand nicht verloren, wohl aber der Tagesverlauf in thermoctl.

= 10. Wünsche an das Board
Nicht nötig für den Start, aber besser für ehrliche Anzeigen. Sie gehen an den Chat „Wasserzähler“:
+ In jeder Nachricht mitschicken, wann der Zähler empfangen wurde. Sonst wirkt ein alter Wert nach einer neuen Verbindung frisch.
+ Das Datum zum Monatsendstand mitschicken.
+ Zählerart und Zustand als feste Kennung statt als deutscher Text.
