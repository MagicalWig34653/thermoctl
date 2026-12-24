# Konzept: „Heizt gerade“ am Sonoff-Display (SNZB-02UL)

Karte F0EFFFC4, Stand 23.12.2026. Nur recherchiert, nichts gebaut, nichts an der Anlage geändert.

## Kurz

**Ja, es geht vermutlich, mit Zigbee2MQTT.** Das Display hat keinen Smiley, aber ein **Flammen-Zeichen** oben links.
Es erscheint, wenn es wärmer ist als die eingestellte Obergrenze des Wohlfühlbereichs. thermoctl stellt diese
Grenze um:

| Raum | Obergrenze | Display |
|---|---|---|
| heizt | 1 °C (der Raum ist immer wärmer) | Flamme |
| heizt nicht | 50 °C (nie erreicht) | keine Flamme |

Die Untergrenze steht fest auf 0 °C, damit keine Schneeflocke erscheint. Die Grenze muss **nicht** der
Raumtemperatur nachlaufen (so stand es auf der Karte): Geschrieben wird nur, wenn das Heizen beginnt oder endet.

## Deine Entscheidung: Soll das Display das Heizen anzeigen?

| Wahl | Was passiert | Preis |
|---|---|---|
| **A: Erst ausprobieren (Empfehlung)** | Du machst den Versuch unten. Klappt er, wird ein Schalter „Heizstatus am Display anzeigen“ gebaut, standardmäßig aus. | etwa 10 Minuten plus Warten |
| **B: Nur den Sollwert zeigen** | Geht heute schon ohne Umbau („Anzeige: Temperatur“). Zeigt, was gewollt ist, nicht ob geheizt wird. | Das Datum auf dem Display verschwindet. |
| **C: Lassen** | Alles bleibt, wie es ist. | Am Display sieht man das Heizen nicht. |

**Flamme an oder aus beim Heizen?** An. Flamme steht für Wärme. Andersherum hinge sie den ganzen Sommer am Display,
und „keine Flamme“ als Zeichen für Heizen müsste man erst erklären.

## Was man dafür aufgibt

- Die Flamme heißt dann „es wird geheizt“, nicht mehr „zu warm“. Die Schneeflocke („zu kalt“) entfällt.
- Wer den Sensor in Zigbee2MQTT oder Home Assistant ansieht, sieht die verstellten Grenzen (1 oder 50 °C).
- Beim Ausschalten der Option muss thermoctl die vorherigen Grenzen zurückschreiben.

## Verzögerung: der offene Punkt

Der Sensor läuft auf Batterie und schläft. Zigbee2MQTT schreibt bei diesen Einstellungen: vorher die Taste auf der
Rückseite drücken. thermoctl kennt das schon von den Anzeigewerten und sendet erneut, sobald sich der Sensor meldet.
Er meldet sich bei Änderungen, spätestens nach 30 Minuten. **Die Flamme kann also bis zu 30 Minuten nachhinken,
und ob das Schreiben ohne Tastendruck zuverlässig ankommt, hat noch niemand am Gerät gemessen.**
Möglicherweise hilft Zigbee2MQTT selbst: Für solche Sensoren kann es einen nicht zugestellten Befehl zurückhalten
und beim nächsten Melden erneut senden. Ob das bei diesem Gerät greift, ist eine Vermutung; der Versuch zeigt es.

## Batterie

Zwei AAA-Zellen, laut Sonoff mindestens 8 Monate am Gateway (Laborwert). Zusätzlich fällt je Beginn und Ende des
Heizens ein Schreibvorgang an. Geschätzt (nicht gemessen) wenige bis einige Dutzend am Tag, deutlich weniger als
die Messwerte, die der Sensor selbst funkt. Entprellung: frühestens nach einigen Minuten erneut umschalten.

## Zigbee2MQTT und ZHA

- **Zigbee2MQTT:** Alle vier Grenzen (Temperatur und Luftfeuchte, je unten und oben) sind schreibbar und auslesbar,
  Temperatur 0 bis 50 °C. thermoctl kann damit auch prüfen, ob der Wert angekommen ist.
- **ZHA:** Für das SNZB-02UL gibt es im Stand vom 23.12.2026 keine Gerätebeschreibung (nur für 02D, 02LD, 02WD).
  ZHA bietet die Grenzen also nicht an. Außerdem spricht thermoctl nur mit Zigbee2MQTT (MQTT). **Mit ZHA: nein.**

## Andere Wege

- **Luftfeuchte-Zeichen (Tropfen)** als zweiter Kanal: technisch gleich möglich, aber ein Tropfen sagt niemandem
  „heizt“. Nicht empfohlen.
- **Wettersymbol:** lässt sich setzen, aber nicht wieder ausblenden. Ungeeignet.
- **Sollwert in der zweiten Zahlenzeile** (Wahl B oben): Die Zeile ersetzt das Datum.

## Versuch vor dem Bau (etwa 10 Minuten plus Warten, durch Lino)

0. **Zuerst die beiden jetzigen Werte aufschreiben** (`comfort_temperature_min` und `comfort_temperature_max`).
   Schritt 1 überschreibt sie.
1. In Zigbee2MQTT beim Sensor `comfort_temperature_min` auf 0 und `comfort_temperature_max` auf 1 setzen,
   Taste hinten drücken. Erscheint die Flamme?
2. `comfort_temperature_max` auf 50 setzen, **ohne** Taste. Uhrzeit notieren. Wann verschwindet die Flamme?
3. Die in Schritt 0 aufgeschriebenen Werte wieder eintragen.

Flamme da und Verschwinden innerhalb von etwa 30 Minuten ohne Taste: bauen. Nur mit Taste: nicht bauen.

## Umriss für den Bau (falls ja)

Neue Kanalart `heating_indicator` an der vorhandenen Anzeigelinie (Raum → Display), schreibt nur die zwei
Temperaturgrenzen, zählt nie als Aktor, nutzt das vorhandene Nachsenden beim Aufwachen. Heute sind diese Felder
in thermoctl als Geräteeinstellung gesperrt; die Sperre bleibt für Handzuordnungen.

## Quellen

- [Zigbee2MQTT: SNZB-02UL](https://www.zigbee2mqtt.io/devices/SNZB-02UL.html): Felder, Grenzen, Flamme und
  Schneeflocke, Tastenhinweis
- [Konverter-Quelltext](https://github.com/Koenkk/zigbee-herdsman-converters/blob/master/src/devices/sonoff.ts),
  Eintrag `SNZB-02UL`: Meldeabstand höchstens 1800 s
- [Sonoff-Anleitung SNZB-02UL](https://help.sonoff.tech/docs/SNZB-02UL): Zeichen auf dem Display (heiß, kalt,
  feucht, trocken), Batterielaufzeit
- [ZHA-Gerätebeschreibungen für Sonoff](https://github.com/zigpy/zha-device-handlers/tree/dev/zhaquirks/sonoff):
  kein SNZB-02UL
- [zigbee-herdsman](https://github.com/Koenkk/zigbee-herdsman): Befehle an schlafende Geräte werden zurückgehalten
- Im Repo: `send_display_values_on_report` in `thermoctl/services/publishing.py`

Nicht am Gerät geprüft: ob die Firmware die Werte 0/1/50 annimmt, wann das Display neu zeichnet, die Verzögerung
und der Batterieverbrauch.
