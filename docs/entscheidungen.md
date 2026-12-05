# Entscheidungen

Kurze Festlegungen mit Datum und Grund. Neueste oben. Was durch Neueres ersetzt ist, wird hier
herausgenommen, nicht danebengestellt. Die technische Grundlinie (Python, FastAPI, Svelte, Docker,
Home Assistant optional) steht in `CLAUDE.md` und wird hier nicht wiederholt.

## 2026-12-05: Wand-Panels im WLAN des Dongle Max, Thread entfällt (Karte 71B7A377)

- **Entscheidung:** Im Gateway-Pilot spannt der SONOFF Dongle Max mit seiner Werksfirmware das WLAN
  für die Wand-Panels auf („AP Settings“: Passwort je Wohnung, „Internet Connection“ an). Er hängt per
  Ethernet (Zigbee über TCP und Panel-Netz) und per USB-C (Strom, Zigbee-Rückfall) am CM5. Sein Funkchip
  macht nur Zigbee. Thread, MultiPAN und ein zweiter Funkstick für Thread entfallen. Das eingebaute WLAN
  des CM5 ist nur Client im Mieter-WLAN für Matter over WLAN und den Ersatzweg zu Fleet. Beide Netze sind
  Klasse-B-Netze: Strecke Gateway–Dongle `172.16.0.0/16` (CM5 `.1`, Dongle `.2`), Panel-Netz Ziel
  `172.20.0.0/16`, Dockers Adresspool außerhalb von `172.16.0.0/12`. Der Techniker erreicht über seinen
  WireGuard-Tunnel während einer Freigabe die Strecke Gateway–Dongle (nie den Zigbee-Port), das Panel-Netz
  nur bei echtem Routing, beides über ein `/24`-Technikerfenster `T` je Gateway: `T.2` ist die Konsole des
  Dongles, `T.128` bis `T.254` sind die Panels `172.20.0.128` bis `.254`, alles andere ist zu. Der USB-WLAN-Stick ist nur noch Rückfall. Vor dem ersten Panel in einer Wohnung
  müssen M4, M5 und M6 bestanden sein; fällt M4 oder M5 durch, gilt der Stick (nicht vorab bestellt);
  fällt M6 über Ethernet durch, läuft Zigbee über USB. M7 und M8 laufen im Pilot und sind keine
  Vorbedingung, M10 ist Vorbedingung für den Technikerzugang.
- **Grund:** Vorschlag des Projektinhabers im Review 26FC3E4D (Dongle als AP) und seine Notiz zu Review
  4574EB2B am 5.12.2026 (Zigbee über Ethernet, damit der Dongle die Stromsparmodi des CM5 weniger stört,
  USB als Rückfall, Klasse-B-Netze, WireGuard-Zugriff). Die Firmware kann den Dauer-AP laut Herstellerdoku;
  das spart den Stick und nimmt dem CM5 den gleichzeitigen AP- und Client-Betrieb auf einem Funkteil ab.
- **Wo:** [Hardware-Konzept](konzept-hardware.md#dongle-max-zigbee-thread-und-wlan-access-point-stand-5122026),
  Wand-Panel-Konzept (Karte 5E4E7658), Fleet-Spezifikation (Abschnitt 19.3).
- **Offen:** Routet der Dongle-AP zum Gateway oder setzt er Adressen um (M4), lässt sich der AP-Bereich
  einstellen (M4), Konsole im Panel-Netz (M5), läuft Zigbee über Ethernet mit der Werksfirmware neben dem
  AP stabil (M6), Technikerzugang im Labor (M10).
