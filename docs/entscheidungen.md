# Entscheidungen

Kurze Festlegungen mit Datum und Grund. Neueste oben. Was durch Neueres ersetzt ist, wird hier
herausgenommen, nicht danebengestellt. Die technische Grundlinie (Python, FastAPI, Svelte, Docker,
Home Assistant optional) steht in `CLAUDE.md` und wird hier nicht wiederholt.

## 2026-12-05: Wand-Panels im WLAN des Dongle Max, Thread entfällt (Karte 71B7A377)

- **Entscheidung:** Im Gateway-Pilot spannt der SONOFF Dongle Max mit seiner Werksfirmware das WLAN
  für die Wand-Panels auf („AP Settings“: Passwort je Wohnung, „Internet Connection“ an). Er hängt per
  USB-C (Zigbee-Koordinator, Strom) und per Ethernet (nur Panel-Netz) am CM5. Sein Funkchip macht nur
  Zigbee. Thread, MultiPAN und ein zweiter Funkstick für Thread entfallen. Das eingebaute WLAN des CM5 ist
  nur Client im Mieter-WLAN für Matter over WLAN und den Ersatzweg zu Fleet. Der USB-WLAN-Stick ist nur
  noch Rückfall. Vor dem ersten Panel in einer Wohnung müssen M4, M5 und M6 bestanden sein; fällt eine der
  drei durch, auch M5 allein, gilt der Rückfall (der Stick wird nicht vorab bestellt). M7 und M8 laufen im Pilot
  und sind keine Vorbedingung.
- **Grund:** Vorschlag des Projektinhabers im Review 26FC3E4D. Die Firmware kann den Dauer-AP laut
  Herstellerdoku; das spart den Stick, nimmt dem CM5 den gleichzeitigen AP- und Client-Betrieb auf einem
  Funkteil ab und lässt den Zigbee-Chip im einfachsten, offiziell unterstützten Modus.
- **Wo:** [Hardware-Konzept](konzept-hardware.md#dongle-max-zigbee-thread-und-wlan-access-point-stand-5122026),
  Wand-Panel-Konzept (Karte 5E4E7658), Fleet-Spezifikation (Werkseinrichtung).
- **Offen:** NAT oder Routing im Dongle, Konsole im Panel-Netz, Einfluss eines ESP32-Neustarts auf Zigbee
  (Messplan M4, M5 und M6).
