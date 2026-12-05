# Konzept: Günstiges ESP32-Wandpanel direkt an thermoctl

Planungsstand 5.12.2026, Karte C9797F38. **Nur Konzept:** kein Code, nichts bestellt, nichts eingebaut. Preise sind Listen- oder Straßenpreise vom Recherchetag, mit Quelle, und vor einer Beschaffung neu zu prüfen.

Dieses Konzept ist die **Vertiefung von Weg 1 („MQTT für ESP32-Panels“)** aus dem [Wand-Panel-Konzept, Fassung 4b](https://github.com/MagicalWig34653/thermoctl/blob/t3/wandtablet-steuerungskonzept/docs/konzept-wandtablet.md) (Karte 5E4E7658) und benutzt das Panel-Netz aus dem [Dongle-Max-Abschnitt des Gateway-Konzepts](https://github.com/MagicalWig34653/thermoctl/blob/docs/dongle-max-konzept/docs/konzept-hardware.md) (Karte 71B7A377). Beide liegen noch im Review und sind nicht auf `main`. Was dort entschieden oder vorgeschlagen ist, gilt hier unverändert und wird nur verwiesen: Panel-WLAN des Dongle Max als Variante (e), USB-WLAN-Stick als Rückfall (a), Klasse-B-Adressen, TLS am Panel-Listener, Messungen M1 bis M10 und Labortests L1 bis L8. Neu in diesem Konzept sind:

1. die Abwägung **(A) Panel über Home Assistant** gegen **(B) Panel direkt an thermoctl**,
2. die **MQTT-Panel-Schnittstelle** im Einzelnen (Topics, Nutzlast, Rechte, Grenzen, Offline-Verhalten, Abgleich mit dem Kiosk-Token),
3. die **Firmware** mit ESPHome und LVGL (eine Konfiguration für viele Panels, Kopplungscode, OTA) mit Mockups für 480 × 480 und 720 × 720,
4. die **Hardware-Empfehlung** Guition gegen ESP32-P4, Stromversorgung ohne ungeprüfte 230-V-Netzteile, WLAN-Einbindung in (a) bis (e),
5. **Pilot-Bestellliste** (nichts bestellen) und **Messplan** für ein bis zwei Geräte.

Das bestehende [Gateway-Konzept auf `main`](konzept-hardware.md) ist seit 4.12.2026 überholt (gültig ist das Wohnungs-Gateway im Repository thermoctl-fleet); das [Fleet-Konzept](konzept-fleet.md) bleibt für Mieter-WLAN und Fernzugriff maßgeblich. Beide werden hier nicht geändert.

## Empfehlung in Kürze

- **Ziel für Fleet und Mieter ist (B), direkt an thermoctl.** Ein Gateway ohne Home Assistant ist der Regelfall; (A) setzte für jede Wohnung eine zweite Anlage voraus, die wir betreiben müssten. (A) bleibt für Selbsthoster, die ohnehin Home Assistant haben, und kostet dort keine Zeile Arbeit, weil Discovery und Befehle schon existieren.
- **Schnittstelle:** Das Panel **liest** die vorhandenen Zustandsthemen `thermoctl/zones/<id>/state/…` und eine neue, behaltene Konfigurationsnachricht `thermoctl/panel/<kennung>/config` (aus Fassung 4b). Es **schreibt** nur unter `thermoctl/panel/<kennung>/zones/<id>/command/…` drei Befehle: `setpoint_step` (hoch/runter), `boost`, `cancel_override`. Die Kennung im Topic erzwingt der Broker, so weiß thermoctl, **welches Panel** befiehlt, und prüft die Rechte dieses Panels wie beim Kiosk-Token.
- **Rechte und Grenzen wie beim Kiosk:** Ein Panel ist ein Token der Art `panel` mit genau den Kiosk-Rechten je Zone (`zone.read`, `setpoint.write`, `override.create`, `override.cancel`). Der Sollwert geht in Schritten von 0,5 K über dieselbe Domänenfunktion wie am Kiosk (`set_setpoint`), Grenzen −20 bis 35 °C; das Panel schickt nie einen absoluten Wert.
- **Firmware:** Eine ESPHome-Konfiguration je Gerätetyp, **ohne Geheimnisse im Abbild**. WLAN einmal per Improv (Bluetooth) oder Einrichtungs-Hotspot, danach ein **8-stelliger Kopplungscode** aus der Seite „Wand-Panels“, den man am Panel eintippt. Updates holt das Panel selbst vom Gateway (ESPHome „Managed Updates via HTTP Request“).
- **Hardware für den Pilot: Waveshare ESP32-P4-86-Panel-ETH-2RO** (4", 720 × 720, 6–30 V Gleichspannung) **als Wandgerät**, versorgt aus einem Hutschienennetzteil mit Prüfzeichen über Kleinspannung; dazu ein **Guition ESP32-S3-4848S040 ohne Relais und ohne Netzteil** (480 × 480, USB-C) als billiges Bankmuster. Ein ESP32-P4-Wandpanel mit **echten Drucktasten** gibt es nach dieser Recherche nicht; die „Tasten“ sind feste Touch-Flächen (Tastenbelegung unten). Wer fühlbare Tasten will, nimmt die schon unterstützten Zigbee-Bediengeräte.
- **Pilot-Bestellliste rund 130–155 €** (zwei Panels, Netzteile, Kleinteile), nichts bestellt. Vorbedingung bleibt wie in Fassung 4b: M4, M5 und M6 bestanden.

## 1. Weg (A) über Home Assistant oder Weg (B) direkt an thermoctl

| | **(A) Panel über Home Assistant** | **(B) Panel direkt an thermoctl** |
| --- | --- | --- |
| Kette | Panel ⇄ ESPHome-API ⇄ Home Assistant ⇄ MQTT-Discovery ⇄ thermoctl | Panel ⇄ MQTT (TLS, Listener für Panels) ⇄ thermoctl |
| Was schon da ist | Discovery je Zone mit Thermostat, Boost, „Übersteuerung aufheben“ ([mqtt.md](mqtt.md), Abschnitt 3); fertige Panel-Projekte für Home Assistant | Zustandsthemen und Domänenfunktionen; Kiosk-Token-Modell |
| Was fehlt | eine Home-Assistant-Instanz **je Wohnung**, Pflege, Updates, Sicherung | Panel-Listener mit Konten, Befehlsteilbaum je Panel, Kopplung, Firmware (Abschnitte 2 und 3) |
| Rechte je Panel | Home Assistant kennt keine Rechte je Gerät; wer an Home Assistant hängt, darf alles, was Home Assistant darf, und Home Assistant schreibt `setpoint` dauerhaft | eigenes Token und eigenes Broker-Konto je Panel, nur gewählte Räume |
| Ohne Internet und ohne Mieter-WLAN | geht, wenn Home Assistant auf dem Gateway läuft (zusätzlicher Dienst) | geht, Panel-WLAN des Dongles reicht |
| Ausfallpunkte | Panel, Home Assistant, Broker, thermoctl | Panel, Broker, thermoctl |
| Für wen | Selbsthoster, die Home Assistant schon haben | **Fleet-Wohnungen und Mieter** (Regelfall) |
| Aufwand bei uns | keiner (Doku-Verweis) | Bau nach Abschnitt 2 und 3 |

**Empfehlung: (B) als Ziel für Fleet und Mieter.** Home Assistant ist laut technischem Rahmen eine optionale Integration und keine Voraussetzung ([CLAUDE.md](../CLAUDE.md), „Technischer Rahmen“); ein Panel, das nur mit Home Assistant geht, würde sie für jede Mietwohnung zur Voraussetzung machen. Dazu kommt die Rechtefrage: Ein Mieter-Panel darf nur seine Räume und nur drei Befehle, das kann Home Assistant nicht ausdrücken. (A) bleibt dokumentierter Weg für Selbsthoster; dafür ist nichts zu bauen.

## 2. Die MQTT-Panel-Schnittstelle (Weg B)

![Datenfluss zwischen Panel, Broker und thermoctl](bilder/esp32-panel/schnittstelle.svg)

### Topics

| Zweck | Topic | Richtung | retained | Stand |
| --- | --- | --- | --- | --- |
| Erreichbarkeit des Dienstes | `thermoctl/availability` | lesen | ja | vorhanden |
| Zustand je Zone: Ist, Soll, Betriebsart, Übersteuerung, Heizanforderung, Fühlerstörung, Fenster, nächste Schaltung | `thermoctl/zones/<id>/state/current_temperature`, `…/setpoint`, `…/operating_mode`, `…/override_active`, `…/would_heat`, `…/sensor_fault`, `…/window_open_by_temperature`, `…/next_switch` | lesen | ja | vorhanden ([mqtt.md](mqtt.md), Abschnitt 2) |
| Raumliste, Namen, Reihenfolge, Rechte, Schrittweite, Ende einer Übersteuerung, Notbetriebsstufe in Worten | `thermoctl/panel/<kennung>/config` | lesen | ja | **neu** (aus Fassung 4b) |
| Sollwert eine Stufe hoch/runter | `thermoctl/panel/<kennung>/zones/<id>/command/setpoint_step` | schreiben | **nein** | **neu** |
| Nächste Schaltung vorziehen | `thermoctl/panel/<kennung>/zones/<id>/command/boost` | schreiben | nein | **neu** (Domäne vorhanden) |
| Übersteuerung aufheben | `thermoctl/panel/<kennung>/zones/<id>/command/cancel_override` | schreiben | nein | **neu** (Domäne vorhanden) |
| Antwort auf einen Befehl (angenommen, abgelehnt mit Text) | `thermoctl/panel/<kennung>/result` | lesen | nein | **neu** |
| Lebenszeichen des Panels (Firmware, Signal, Laufzeit) | `thermoctl/panel/<kennung>/status` | schreiben | ja, mit Last Will `offline` | **neu** |

`<kennung>` ist der Benutzername des Panels am Broker (zum Beispiel `panel-7f3a`), nicht sein Raum und nicht sein Ort, damit Umbenennen und Umhängen nichts an den Topics ändert.

**Warum ein eigener Befehlsteilbaum je Panel statt der vorhandenen `zones/<id>/command/…`?** Fassung 4b sah die vorhandenen Befehlsthemen mit Broker-Rechten je Raum vor. Das reicht für die Sperre, aber thermoctl erfährt dabei nicht, **wer** den Befehl gab: MQTT überträgt den Absender nicht, und die vorhandenen Befehle werden ausdrücklich keiner Person zugeordnet ([mqtt.md](mqtt.md)). Mit `thermoctl/panel/%u/…` als Mustersatz am Broker (Mosquitto ersetzt `%u` durch den angemeldeten Benutzernamen, ein Panel kann also nur unter seiner eigenen Kennung schreiben) steht die Kennung fälschungssicher im Topic. thermoctl kann damit dieselbe Rechteprüfung wie beim Kiosk ausführen, ins Änderungsprotokoll „Panel Küche“ schreiben und ein widerrufenes Panel sofort ignorieren, auch bevor der Broker das Konto gelöscht hat. Die Domänenfunktionen bleiben dieselben; es entsteht kein zweiter Weg zur Regelung, nur ein zweiter Adapter-Eingang wie `/kiosk-api` neben `/ui-api`.

### Nutzlast

Befehle sind klein und tragen eine **Befehlsnummer**, damit das Panel die Antwort zuordnen kann:

```
thermoctl/panel/panel-7f3a/zones/4/command/setpoint_step
{"seq": 812, "direction": "up"}

thermoctl/panel/panel-7f3a/result
{"seq": 812, "zone": 4, "ok": false, "code": "rejected",
 "text": "Steht die Betriebsart auf Aus, lässt sich der Sollwert hier nicht ändern."}
```

`boost` und `cancel_override` tragen nur `{"seq": …}`. Die Konfigurationsnachricht ist JSON wie `thermoctl/matter/config`:

```
thermoctl/panel/panel-7f3a/config   (retained)
{"version": 1, "name": "Panel Flur",
 "zones": [{"id": 4, "name": "Küche", "control": true},
           {"id": 2, "name": "Wohnzimmer", "control": true},
           {"id": 7, "name": "Bad", "control": false}],
 "step": 0.5, "night": {"from": "22:00", "to": "06:30"},
 "firmware": {"channel": "stable"}}
```

Namen stehen nur hier, nie im Topic (wie in [mqtt.md](mqtt.md) begründet). Bei `"control": false` zeigt das Panel den Raum ohne Plus, Minus und Knöpfe.

### Rechte je Wohnung und je Panel: Abgleich mit dem Kiosk-Token

| | Kiosk-Token (vorhanden) | Panel (vorgeschlagen) |
| --- | --- | --- |
| Datensatz | `ApiToken` mit `is_kiosk`, ausgestellt über `issue_kiosk_token` ([`domain/kiosk.py`](../thermoctl/domain/kiosk.py)) | dasselbe `ApiToken`, Art `panel` statt Kiosk; **kein** eigenes Rechtemodell |
| Rechte | `zone.read` je Zone, optional `setpoint.write`, `override.create`, `override.cancel` je Zone | genau dieselbe Liste, dieselbe Funktion zum Ausstellen |
| Schnittmenge mit dem Aussteller | ja (`principal_for_token`): Verliert die ausstellende Person ein Recht, verliert es das Token | ja, gleich |
| Ablauf | optional `expires_at` | optional, Vorgabe ohne Ablauf (Wandgerät) |
| Wie das Gerät es bekommt | Link `/kiosk/<token>`, einmal angezeigt, setzt ein Cookie | 8-stelliger Kopplungscode, einmal angezeigt, 10 Minuten gültig, tauscht das Panel gegen Broker-Konto und Token (Abschnitt 3) |
| Wo geprüft wird | `/kiosk-api` je Aufruf | **zweimal:** Broker (Konto, Mustersatz, nur die Räume aus der Rechteliste) und thermoctl je Befehl (Token-Rechte je Zone, wie `/kiosk-api`) |
| Widerruf | Token löschen, Cookie wird wertlos | Token löschen ⇒ thermoctl verwirft sofort; Broker-Konto wird im selben Schritt gelöscht; Panel zeigt „Nicht mehr gekoppelt“ |
| Zuordnung im Protokoll | `source="kiosk"`, `token_id` | `source="panel"`, `token_id` |
| Wohnung | ein Gateway je Wohnung, ein Token gilt nur dort | gleich; ein Panel kennt nur den Broker seines Gateways |

**Broker-Rechte** erzeugt thermoctl aus denselben Token-Zeilen, nicht getrennt gepflegt. Vorgeschlagen ist das **Dynamic-Security-Plugin von Mosquitto**, das Konten, Rollen und Musterrechte zur Laufzeit über `$CONTROL/dynamic-security/v1` ändert ([Mosquitto](https://mosquitto.org/documentation/dynamic-security/)). Eine Rolle `panel` mit `publishClientSend thermoctl/panel/%u/zones/+/command/+` und `subscribePattern thermoctl/panel/%u/#`, dazu je Panel Leserechte auf `thermoctl/zones/<id>/state/#` der gewählten Räume und `thermoctl/availability`. Kein Recht auf `zigbee2mqtt/#`, `homeassistant/#`, `$CONTROL/#` oder fremde Räume. Ob das Gateway-Abbild Mosquitto mit diesem Plugin mitbringt, steht in den Gateway-Unterlagen noch nicht (Annahme wie in Fassung 4b); Rückfall wäre eine von thermoctl geschriebene ACL-Datei mit Neuladen.

### Grenzen und Plausibilität wie Kiosk und Oberfläche

- **Schritt statt Wert.** Das Panel schickt nur `up` oder `down`; thermoctl rechnet vom gerade geltenden Sollwert aus 0,5 K weiter (`THERMOSTAT_STEP`, wie `/kiosk-api/rooms/<id>/setpoint-step`). Ein Panel mit veraltetem Bild kann so keinen Sprung auf einen alten Wert auslösen.
- **Dieselbe Domänenfunktion, dieselben Grenzen.** `set_setpoint` mit `MINIMUM_TEMPERATURE_C` −20 °C und `MAXIMUM_TEMPERATURE_C` 35 °C ([`domain/modes.py`](../thermoctl/domain/modes.py)), Betriebsart Aus, Frostschutz und Notbetrieb wirken wie am Kiosk. Ein `DomainError` geht mit seinem Text als `result` zurück; danach meldet thermoctl den unveränderten Zustand neu, wie bei jedem MQTT-Befehl.
- **Nur die führende Instanz** antwortet und führt aus ([self-hosting.md](self-hosting.md), Abschnitt 6d).
- **Mengenbegrenzung je Panel:** höchstens 4 Befehle je Sekunde und 120 je Minute; darüber verwirft thermoctl mit `code: "rate_limited"`. Gedacht gegen ein klemmendes Touch, nicht als Sicherheitsgrenze.
- **Unbekannte Zone, Zone ohne Recht, kaputtes JSON:** verworfen, `result` mit `code`, Eintrag im Log mit Panel-Kennung, nie mit Zugangsdaten.
- **Keine behaltenen Befehle.** Das Panel sendet Befehle ohne retain-Flag; der Broker-Mustersatz lehnt retained Befehle nicht ab, deshalb verwirft thermoctl einen Befehl mit gesetztem retain-Flag (sonst würde er bei jeder Neuverbindung erneut ausgeführt, [mqtt.md](mqtt.md)).

**Offene Entscheidung (Frage 1 unten):** Fassung 4b empfahl für Panels `temporary_setpoint` (befristete Übersteuerung, wie Matter). Dieses Konzept empfiehlt **wie am Kiosk** den Schritt auf den geltenden Modus (`set_setpoint`), weil Kiosk und Panel an derselben Wand dasselbe tun sollten. Beides ist mit derselben Schnittstelle möglich; die Entscheidung legt nur fest, welche Domänenfunktion `setpoint_step` aufruft.

### Offline-Verhalten

| Lage | Erkennt das Panel an | Anzeige | Bedienung |
| --- | --- | --- | --- |
| Alles da | Broker verbunden, `availability` `online`, Zustand jünger als 10 Minuten | normal | normal |
| Broker nicht erreichbar (Gateway neu gestartet, Panel-WLAN weg, Dongle startet neu) | MQTT getrennt | letzte Werte grau mit „Stand 14:02“, Hinweis „Keine Verbindung zu thermoctl. Die Heizung regelt weiter.“ ([Mockup](#mockups)) | Plus, Minus und Knöpfe aus; **nichts wird gepuffert** und später nachgeschickt |
| Broker da, thermoctl nicht | `availability` nicht `online` oder seit 10 Minuten kein neuer Zustand | wie oben, Text „thermoctl antwortet nicht“ | aus |
| Befehl ohne Antwort | kein `result` mit seiner `seq` binnen 5 s | kurz „Nicht angekommen, bitte erneut“ | nächster Druck neu, nie automatisch wiederholt |
| Panel entkoppelt | `result` mit `code: "revoked"` oder Anmeldung abgelehnt | „Nicht mehr gekoppelt. Bitte neu koppeln.“ und Kopplungsbildschirm | aus |

Wichtig für den Betrieb: Die Regelung hängt **nie** am Panel. Ein Panel ohne Verbindung ändert nichts an der Heizung, und ein Befehl, der nicht ankam, wird nicht später ausgeführt, weil ein später ankommendes „wärmer“ zur falschen Zeit wirken würde.

**Bekannte Lücke:** thermoctl setzt laut [mqtt.md](mqtt.md) bisher keinen Last Will; `availability` bleibt bei einem Absturz `online`. Deshalb prüft das Panel zusätzlich das Alter der Zustände (10 Minuten). Ein Last Will in thermoctl würde die Erkennung schneller machen und ist als eigener Bauschritt aufgeführt.

## 3. Firmware: ESPHome mit LVGL

### Eine Konfiguration für viele Panels

- **Je Gerätetyp ein Abbild**, nicht je Panel: `thermoctl-panel-s3-480` (Guition 4848S040) und `thermoctl-panel-p4-720` (Waveshare ESP32-P4-86). Die Oberfläche ist dieselbe LVGL-Beschreibung mit zwei Rastern (2 × 2 und 3 × 2 Kacheln), gemeinsame Teile als ESPHome-Pakete.
- **Keine Geheimnisse im Abbild:** kein WLAN-Passwort, kein Konto, kein Token. Im Abbild steckt nur das **öffentliche** Zertifikat der Panel-Zertifizierungsstelle (siehe unten), damit jedes Panel jedem Gateway über TLS vertrauen kann, ohne je Gateway neu gebaut zu werden.
- Laufzeitwerte (WLAN, Broker-Konto, Kennung) liegen im Flash-Speicher des Panels (NVS) und überstehen Updates; L6 aus Fassung 4b prüft Flash-Verschlüsselung.
- **Zu prüfen im Labor (E5):** ob ESPHome Benutzername und Passwort des MQTT-Clients zur Laufzeit aus dem Speicher setzen kann. Geht das nicht ohne Weiteres, braucht es eine kleine eigene ESPHome-Komponente, die sie vor dem Verbindungsaufbau setzt; das ist Firmware-Bau, keine Änderung an thermoctl.

### Kopplung mit Code, wie beim Kiosk

![Ablauf der Kopplung eines ESP32-Panels](bilder/esp32-panel/kopplung.svg)

1. **WLAN:** Beim ersten Start kennt das Panel kein Netz. Die Monteurin gibt das Passwort des Panel-WLANs per Improv über Bluetooth vom Telefon ein (L4 aus Fassung 4b) oder über den Einrichtungs-Hotspot des Panels. Das Passwort zeigt die Seite „Wand-Panels“ im Kopplungsfenster einmal an (wie in Fassung 4b).
2. **Code:** Auf der Seite „Wand-Panels“ wählt eine berechtigte Person Name, Räume und „darf bedienen“ und bekommt einen **8-stelligen Kopplungscode**, 10 Minuten gültig, einmal verwendbar, nur einmal angezeigt (wie das Kiosk-Token heute).
3. **Eintippen:** Das Panel zeigt das Ziffernfeld ([Mockup](#mockups)); die Person tippt den Code ein.
4. **Tausch:** Das Panel schickt den Code über TLS an `https://172.16.0.1:8443/panel-api/pair` (der Kiosk-Port ist der einzige HTTP-Port, den das Panel-Netz erreicht). thermoctl stellt das Token aus, legt das Broker-Konto an und antwortet einmalig mit Kennung, Benutzername und Passwort. Der Code ist danach verbraucht.
5. **Bestätigen:** Die Seite „Wand-Panels“ zeigt das neue Panel mit Kennung und Signalstärke; erst ab hier gilt es als gekoppelt. Falsche Codes: höchstens 5 Versuche je 10 Minuten je Gateway, danach Sperre für 10 Minuten (8 Stellen bei 5 Versuchen: Trefferwahrscheinlichkeit 1 zu 20 Millionen).

Warum kein QR-Code: Die Panels haben keine Kamera; das Ziffernfeld ist ohnehin für Plus und Minus da. Warum nicht das Konfigurationspaket am Werktisch aus Fassung 4b: Es setzt ein Abbild je Panel oder einen Laptop am Einbauort voraus; der Code geht an der Wand, mit dem Abbild aus dem Lager. Das Paket bleibt als Rückfall, wenn E5 scheitert.

**TLS ohne Abbild je Gateway:** Fleet betreibt eine **Panel-Zertifizierungsstelle** und unterschreibt bei der Werkseinrichtung jedem Gateway ein Server-Zertifikat für `172.16.0.1`; deren öffentliches Zertifikat steht im Abbild. Ein Panel vertraut damit jedem Fleet-Gateway, aber nur mit dem Konto aus der Kopplung kommt es an Daten. Für Selbsthoster ohne Fleet erzeugt thermoctl eine eigene Stelle; dann gibt es ein Abbild mit deren Zertifikat oder den Rückfall Konfigurationspaket. Diese Arbeitsteilung muss in der Fleet-Spezifikation ergänzt werden (offene Frage 4).

### OTA-Updates

- Das Panel prüft einmal täglich und nach jedem Neustart `https://172.16.0.1:8443/panel-firmware/<typ>/manifest.json` mit ESPHomes **„Managed Updates via HTTP Request“** ([ESPHome](https://esphome.io/components/update/http_request/)); geladen wird `firmware.ota.bin` ([ESPHome OTA über HTTP](https://esphome.io/components/ota/http_request/)).
- **Installiert wird nur nachts** (Fenster aus der Konfigurationsnachricht) und nur, wenn keine Übersteuerung vom Panel aus läuft; Bildschirm „Wird aktualisiert, bitte nicht ausschalten“.
- Woher das Gateway die Datei hat: über den Update-Weg des Gateways aus Fleet ([Konzept Gateway-Updates](konzept-gateway-updates.md)), mit Prüfsumme im Manifest; Panels selbst brauchen kein Internet.
- Kein ESPHome-Push von außen, keine offene ESPHome-API im Normalbetrieb; die Diagnose-Ports gibt es nur im Technikerfenster aus Fassung 4b (`T.128`–`T.254`, nur bei echtem Routing).
- Ein fehlgeschlagenes Update startet die alte Fassung (ESP-IDF-Rückfall auf die vorige App-Partition); das prüft E6.

### Bildschirme und Tastenbelegung {#mockups}

Raum-Bildschirm mit Tastenbelegung; die Ziffern im Bild gehören zur Tabelle darunter.

![Raum-Bildschirm 480 × 480, dunkel, mit nummerierter Tastenbelegung](bilder/esp32-panel/480-raum-dunkel.svg)

| Nr. | Taste (Touch-Fläche) | Wirkung | Befehl | sichtbar, wenn |
| --- | --- | --- | --- | --- |
| 1 | „‹ Raumname“ | zurück zur Übersicht; ohne Berührung nach 45 s von selbst | – | immer |
| 2 | „−“ | Sollwert 0,5 K tiefer | `setpoint_step` `down` | Recht `setpoint.write` |
| 3 | „+“ | Sollwert 0,5 K höher | `setpoint_step` `up` | Recht `setpoint.write` |
| 4 | „Nächste Schaltung vorziehen“ | nächste Zeitplanstufe gilt sofort | `boost` | Recht `override.create` |
| 5 | „Übersteuerung aufheben“ | zurück zum Zeitplan | `cancel_override` | Recht `override.cancel`; grau, wenn keine läuft |
| – | Kachel in der Übersicht | öffnet den Raum | – | immer |
| – | Berührung im dunklen Bildschirm | weckt nur, löst nichts aus | – | nachts und nach 60 s ohne Berührung |

Die Wörter sind die des Kiosks („Heizanforderung“, „Im Ziel“, „Keine Heizanforderung“, Notbetrieb in Worten, Entscheidung 2026-12-05 in [entscheidungen.md](entscheidungen.md)); der Punkt rechts oben in der Kachel ist wie dort die Heizanforderung (gefüllt = heizt).

| 480 × 480 (Guition 4848S040) | 720 × 720 (Waveshare ESP32-P4-86) |
| --- | --- |
| ![Übersicht 480, dunkel](bilder/esp32-panel/480-uebersicht-dunkel.svg) | ![Übersicht 720, dunkel](bilder/esp32-panel/720-uebersicht-dunkel.svg) |
| ![Übersicht 480, hell](bilder/esp32-panel/480-uebersicht-hell.svg) | ![Übersicht 720, hell](bilder/esp32-panel/720-uebersicht-hell.svg) |
| ![Raum 480, hell](bilder/esp32-panel/480-raum-hell.svg) | ![Raum 720, dunkel](bilder/esp32-panel/720-raum-dunkel.svg) |
| ![Kopplung 480](bilder/esp32-panel/480-kopplung-dunkel.svg) | ![Kopplung 720, hell](bilder/esp32-panel/720-kopplung-hell.svg) |
| ![Keine Verbindung 480](bilder/esp32-panel/480-offline-dunkel.svg) | ![Keine Verbindung 720, hell](bilder/esp32-panel/720-offline-hell.svg) |

Die Übersicht zeigt bei 480 × 480 vier, bei 720 × 720 sechs Räume je Seite (Wischen für mehr). Das 720er-Raumbild hat Platz für die nächste Schaltung. Dunkel ist die Vorgabe (ruhig in der Nacht), hell ist wählbar. Alle Werte sind Beispiele.

**Weitere Zustände und eine Layout-Alternative:**

| Zustand „leer“ | Layout-Variante „Liste“ statt Kacheln |
| --- | --- |
| ![Gekoppelt, aber noch kein Raum zugeordnet](bilder/esp32-panel/480-leer-dunkel.svg) | ![Variante Liste mit sechs Räumen auf 480 × 480](bilder/esp32-panel/480-liste-dunkel.svg) |

| Zustand „ohne Bedienrecht“ | Zustand „Code falsch“ |
| --- | --- |
| ![Raum ohne Bedienrecht: nur ansehen](bilder/esp32-panel/480-raum-nur-ansehen-hell.svg) | ![Kopplungscode falsch, Versuche gezählt](bilder/esp32-panel/480-kopplung-fehler-hell.svg) |

- **Leer:** gekoppelt, aber kein Raum gewählt; das Panel sagt, wo man Räume festlegt, und zeigt sie dann von selbst.
- **Ohne Rechte:** Raum mit `"control": false` zeigt Ist, Soll und Status, aber kein Plus, Minus und keine Knöpfe; die Zeile sagt warum.
- **Fehler bei der Kopplung:** falscher Code mit Zahl der Restversuche; „Koppeln“ ist erst bei acht Ziffern aktiv.
- **Laden:** Nach dem Start zeigt das Panel „Verbinde mit thermoctl …“ höchstens 30 s, danach den Zustand „Keine Verbindung“.
- **Layout:** Kacheln (Empfehlung) zeigen die Heizanforderung als Punkt und sind große Touch-Ziele; die Liste passt sechs Räume auf 480 × 480, hat aber kleinere Ziele (66 px Zeilenhöhe). **Empfehlung Kacheln**, Liste nur, wenn eine Wohnung mehr als vier Räume auf dem 480er-Panel zeigen soll.

## 4. Hardware-Empfehlung

### Guition gegen ESP32-P4

| | **Guition ESP32-S3-4848S040** | **Waveshare ESP32-P4-86-Panel-ETH-2RO** | **Waveshare ESP32-P4-WIFI6-Touch-LCD-4B** |
| --- | --- | --- | --- |
| Chip | ESP32-S3, 16 MB Flash, 8 MB PSRAM | ESP32-P4 (32 MB Flash), WLAN über ESP32-C6 | wie ETH-2RO, ohne Ethernet und Relais |
| Display | 4", 480 × 480 IPS, Touch GT911 | 4", 720 × 720, 5-Punkt-Touch | 4", 720 × 720 |
| WLAN | 2,4 GHz, Wi-Fi 4 | 2,4 GHz, Wi-Fi 6 über ESP32-C6 | wie ETH-2RO |
| Strom | 5 V über USB-C (Platine); Fassungen mit eingebautem 230-V-Netzteil und Relais | **6–30 V Gleichspannung** an Schraubklemme, zusätzlich USB-C | 5 V über USB-C laut CNX; Waveshare-Wiki nennt 6–30 V (**widersprüchlich**, E1) |
| Einbau | 86er-Form; die Relaisfassung passt **nicht** in eine runde 60-mm-Dose | 86,5 × 86,5 × 30,5 mm, 86er-Dose mit mindestens 33 mm Tiefe | 86,5 × 86,5 × 14 mm |
| Zusätzlich | 3 Relais (nur Relaisfassung) | 2 Relais, RS485, Ethernet (PoE nicht belegt) | Kamera-Anschluss |
| ESPHome | im ESPHome-Geräteverzeichnis | Community-Konfigurationen (`mipi_dsi`, `esp32_hosted`), nicht im offiziellen Verzeichnis | Community-Konfigurationen |
| Preis | 20–28 USD Straßenpreis | 49,99 USD Waveshare-Shop, 63,99 USD AliExpress (CNX); ~45 £ (EspControl) | 39,99 USD Waveshare-Shop, 49,99 USD AliExpress (CNX) |
| Quelle | [ESPHome](https://devices.esphome.io/devices/Guition-ESP32-S3-4848S040), [Atomic14](https://www.atomic14.com/esp32/boards/guition-4848s040/) | [Waveshare](https://www.waveshare.com/esp32-p4-wifi6-touch-lcd-4b.htm?sku=31570), [Datenblatt bei TME](https://www.tme.eu/Document/74ad13218c8ea10c66e1fb8c7c77e1d7/WSH-31570.pdf), [CNX Software](https://www.cnx-software.com/2025/06/02/esp32-p4-smart-86-box-features-4-inch-square-touch-display-for-smart-home-and-iiot-applications/), [EspControl](https://espcontrol.app/screens/p4-86) | [Waveshare](https://www.waveshare.com/esp32-p4-wifi6-touch-lcd-4b.htm?sku=31416), [Waveshare-Doku](https://docs.waveshare.com/ESP32-P4-WIFI6-Touch-LCD-4B), [CNX Software](https://www.cnx-software.com/2025/06/02/esp32-p4-smart-86-box-features-4-inch-square-touch-display-for-smart-home-and-iiot-applications/) |

**Tasten.** Keine der drei Platinen hat Drucktasten für die Bedienung, nur BOOT und RESET; ein ESP32-P4-Wandpanel mit echten Tasten hat diese Recherche nicht gefunden. Die Tastenbelegung ist deshalb eine feste Touch-Leiste (Abschnitt 3). Wo fühlbare Tasten gewünscht sind (Kinderzimmer, Sehbehinderung), ist der vorhandene Weg ein **Zigbee-Bediengerät** neben dem Panel; thermoctl wertet dessen Tastendrücke schon aus ([mqtt.md](mqtt.md), „Bediengeräte: Tastendrücke“). Kein zweiter Tasten-Weg über das Panel.

**Empfehlung.**

- **Wandgerät im Pilot: Waveshare ESP32-P4-86-Panel-ETH-2RO.** 720 × 720 ist gut lesbar, Wi-Fi 6 über den C6 ist der neuere Funkteil, und vor allem die **6–30-V-Klemme** erlaubt eine Versorgung mit Kleinspannung ohne Netzteil in der Dose (nächster Abschnitt). Die Relais bleiben unbeschaltet. Risiko: ESPHome-Unterstützung nur über Community-Konfigurationen (E5).
- **Bankmuster: Guition 4848S040 in der Fassung ohne Relais und ohne Netzteil.** Billig, im ESPHome-Verzeichnis, 480 × 480 ist die Größe der vorhandenen Kiosk-Panelansicht. An die Wand nur mit USB-C-Steckernetzteil aufputz.
- Der **NSPanel EU** aus Fassung 4b (230 V, Neutralleiter, Nextion-Oberfläche) ist damit nicht verworfen, aber für dieses Konzept nicht Pilotgerät: Er braucht eine zweite Oberfläche (Nextion statt LVGL) und einen 230-V-Anschluss in der Dose. Die Wahl des Pilotgeräts ist offene Frage 3 von Fassung 4b und hier Frage 2.

### Strom ohne ungeprüfte 230-V-Netzteile

Ausgeschlossen sind Platinen-Netzteile ohne nachgewiesene Prüfung in der Dose, also auch die **Guition-Fassung mit eingebautem 230-V-Netzteil und Relais** (Atomic14: „treat as a mains device“, ein Prüfzeichen ist nicht belegt).

| Weg | Aufbau | Für | Wer |
| --- | --- | --- | --- |
| **S1 Kleinspannung 24 V aus dem Verteiler** (Empfehlung Wand) | Hutschienennetzteil mit Prüfzeichen (Mean Well HDR-15-24, 24 V, 0,63 A, 15 W) im Verteiler, zweiadrige Leitung zur Dose, Schraubklemme 6–30 V am ETH-2RO | ESP32-P4-86 | Elektrofachkraft für Netzteil und Leitung; in der Mietwohnung nur mit Zustimmung des Vermieters |
| **S2 USB-C-Steckernetzteil** (Pilot, Bank) | Raspberry Pi 15 W USB-C (5,1 V, 3 A, CE), flaches Kabel zum Aufputzrahmen | Guition, LCD-4B, ETH-2RO über USB-C | jede Person, kein Eingriff in die Elektrik |
| S3 PoE | nicht möglich: PoE ist bei keinem der Panels belegt | – | – |

Ein 15-W-Netzteil reicht laut Pilotmessung E1 für mehrere Panels; bis dahin gilt ein Netzteil je Panel. Die Strombilanz des Gateways ist davon nicht betroffen, die Panels hängen nicht am Gateway.

### WLAN-Einbindung in die Netzvarianten (a) bis (e)

| Variante (Fassung 4b / Gateway-Konzept) | Folge für ESP32-Panels |
| --- | --- |
| **(e) Dongle-AP**, Empfehlung | Panels ins 2,4-GHz-WLAN des Dongle Max, ein Passwort je Wohnung; S3 und P4 (C6) funken auf 2,4 GHz und passen. Erreichbar am Gateway nur `172.16.0.1`: MQTT-Listener (8883, TLS) und Kiosk-Port (8443) mit `/panel-api/pair` und `/panel-firmware/…`. Bei NAT im Dongle (M4) gehen alle Verbindungen vom Panel aus; genau so ist diese Schnittstelle gebaut (Panel abonniert, holt Updates selbst). |
| **(a) USB-WLAN-Stick am Gateway**, Rückfall | Panels in dessen WPA3-Netz mit Schlüssel je Gerät; ESP-IDF kann WPA3-SAE als Client. Schnittstelle unverändert, Adresse des Gateways im Stick-Netz statt `172.16.0.1`, deshalb steht die Adresse in den Laufzeitwerten, nicht im Abbild. |
| (b) MultiPAN | entfällt (Fassung 4b); Panels haben keinen 802.15.4-Funkteil. |
| (c) ESPHome auf dem Dongle | entfällt (Fassung 4b). |
| (d) Dongle per PoE abgesetzt | für die Panels ohne Belang. |

Das Ethernet des ETH-2RO wird **nicht** genutzt: Es gibt im Konzept kein Kabelnetz zur Dose (Frage 1 aus Fassung 4b ist unbeantwortet), und ein zweiter Netzweg am Panel wäre eine neue Variante neben (a) bis (e). Das Mieter-WLAN bleibt für Panels gesperrt (Betriebsart 3 aus Fassung 4b, nicht empfohlen).

## 5. Pilot-Bestellliste und Messplan

### Bestellliste für den Pilot (nichts bestellen)

| Position | Menge | Richtpreis | Quelle |
| --- | ---: | ---: | --- |
| Waveshare ESP32-P4-86-Panel-ETH-2RO (Wandgerät) | 1 | 49,99–63,99 USD (≈ 43–55 €) | [CNX Software](https://www.cnx-software.com/2025/06/02/esp32-p4-smart-86-box-features-4-inch-square-touch-display-for-smart-home-and-iiot-applications/), [Waveshare](https://www.waveshare.com/esp32-p4-wifi6-touch-lcd-4b.htm?sku=31570) |
| Guition ESP32-S3-4848S040 ohne Relais (Bankmuster) | 1 | 20–28 USD (≈ 17–24 €) zzgl. Versand und Zoll | [Atomic14](https://www.atomic14.com/esp32/boards/guition-4848s040/) |
| Mean Well HDR-15-24, 24 V, 15 W, Hutschiene | 1 | 25,69 € netto (Bürklin) | [Bürklin](https://www.buerklin.com/en/Power-supply-24-VDC-630-mA-15-W-HDR-15-24/p/62C1514) |
| Raspberry Pi 15 W USB-C-Netzteil, EU | 2 | 8,95 € je Stück (iFixit) | [iFixit](https://www.ifixit.com/en-eu/products/raspberry-pi-15w-usb-c-power-supply) |
| USB-C-Messadapter (Spannung, Strom, Energie) | 1 | ca. 15 € | Schätzung |
| 86er-Aufputzdose ≥ 33 mm Tiefe, Leitung 2 × 0,75 mm², Kleinteile | 1 Satz | ca. 10–15 € | Schätzung; Waveshare nennt ≥ 33 mm Dosentiefe ([CNX](https://www.cnx-software.com/2025/06/02/esp32-p4-smart-86-box-features-4-inch-square-touch-display-for-smart-home-and-iiot-applications/)) |
| **Summe** | | **ca. 130–155 €** | ohne Versand, Zoll und Elektrofachkraft |

Wechselkurs für die Umrechnung grob 1 USD ≈ 0,86 €; vor einer Bestellung neu rechnen. Der Dongle Max ist schon über die Gateway-Karte 4366C90C beschafft; für das Panel kommt nichts am Gateway dazu.

### Messplan für ein bis zwei Geräte

Vorbedingung wie in Fassung 4b: **M4, M5 und M6 bestanden** (Gateway-Messplan). L1, L2 und L6 aus Fassung 4b laufen hier mit dem P4-Panel statt dem NSPanel; sie werden nicht wiederholt beschrieben. Neu für dieses Konzept:

| Nr. | Was | Aufbau | Erfolgskriterium | Gerät | Wo |
| --- | --- | --- | --- | --- | --- |
| E1 | Stromaufnahme und Versorgung | USB-C-Messadapter; ETH-2RO zusätzlich an 24 V aus HDR-15-24 | Leistung bei hell, gedimmt, dunkel gemessen; Klärung, ob die LCD-4B wirklich nur 5 V USB-C hat | beide | Labor |
| E2 | Eigenerwärmung | Gerät 24 h an, Temperaturfühler 5 cm daneben und Gehäuse | Erwärmung ≤ 1 K am Fühler, sonst Abstandsregel für Raumfühler | P4 | Labor |
| E3 | WLAN am Dongle-AP | Panel in 3, 8 und 12 m, eine und zwei Wände | Signalstärke ≥ −70 dBm am Einbauort; Wiederverbindung nach AP-Neustart < 60 s | beide | Labor, dann Pilot (P3) |
| E4 | Schnittstelle | Panel gegen Listener mit TLS; Befehle, Ablehnung (Betriebsart Aus), fremde Zone, fremde Kennung, retained Befehl | angenommen/abgelehnt mit `result` binnen 1 s; fremde Zone und Kennung am Broker abgewiesen; retained Befehl verworfen | P4 | Labor |
| E5 | Firmware ohne Geheimnisse | ein Abbild, zwei Panels, Kopplung per Code | beide gekoppelt ohne Neubau; Konto zur Laufzeit gesetzt (sonst eigene Komponente oder Rückfall Paket); falscher Code 5× ⇒ Sperre | beide | Labor |
| E6 | OTA | Manifest am Gateway, Update nachts; Abbruch durch Strom aus mitten im Update | neue Fassung läuft; nach Abbruch startet die alte | P4 | Labor |
| E7 | Offline | Broker stoppen, thermoctl stoppen, Dongle neu starten, Panel entkoppeln | Anzeigen wie Tabelle Offline-Verhalten; kein Befehl wird nachgeschickt | P4 | Labor |
| E8 | Dauerlauf | 7 Tage, Panel bedient täglich, nachts dunkel | kein Neustart, freier Speicher stabil, kein Verbindungsverlust > 5 min | beide | Labor |
| E9 | Ablesbarkeit und Bedienung | zwei Personen ohne Einweisung, Tageslicht und Nacht | Raum finden, Sollwert ändern, Übersteuerung aufheben ohne Hilfe | P4 | Pilot |

Ergebnisse gehen als Messbericht an die Karte; erst danach wird über die Serie entschieden.

## Was gebaut werden müsste (nach Freigabe, nicht Teil dieser Karte)

1. Token-Art `panel` neben dem Kiosk, Ausstellen über die vorhandene Funktion, Kopplungscode mit Frist und Versuchssperre, `POST /panel-api/pair` auf dem Kiosk-Port.
2. MQTT-Adapter für `thermoctl/panel/+/zones/+/command/+` mit Rechteprüfung je Token, `result`, Mengenbegrenzung; Konfigurationsnachricht je Panel. Domänenfunktionen unverändert.
3. Broker-Konten und Rollen aus den Token-Zeilen (Dynamic Security), Löschen beim Widerruf.
4. Last Will für `thermoctl/availability`.
5. Seite „Wand-Panels“ (Teil 3 aus Fassung 4b), um Code, Liste und Signalstärke ergänzt.
6. Firmware-Abbilder für S3-480 und P4-720 samt Manifest; Verteilung über den Gateway-Update-Weg; Panel-Zertifizierungsstelle in Fleet.

Keiner dieser Schritte berührt die Regellogik; Rechteprüfung und Adapter fallen nach CLAUDE.md unter Gegenlesen in der Hauptsession (Grundsatz 7).

## Offene Entscheidungen

| # | Frage | Empfehlung |
| --- | --- | --- |
| 1 | Plus/Minus am Panel: dauerhaft auf den geltenden Modus (wie Kiosk) oder befristet (`temporary_setpoint`, wie Fassung 4b und Matter)? | **Wie Kiosk**, damit Kiosk und Panel gleich wirken. |
| 2 | Pilotgerät: P4-86 (720, 24 V) oder NSPanel EU (Fassung 4b, 230 V)? | **P4-86 mit Guition als Bankmuster**; NSPanel nur, wenn 230 V in der Dose gewünscht ist. |
| 3 | Darf eine Elektrofachkraft im Pilot 24 V aus dem Verteiler zur Dose legen? | Ja für den Pilot; sonst S2 aufputz mit Steckernetzteil. |
| 4 | Panel-Zertifizierungsstelle in Fleet (ein Abbild für alle Gateways)? | Ja; ohne sie braucht jedes Gateway ein eigenes Abbild oder das Konfigurationspaket. |
| 5 | Eigener Befehlsteilbaum je Panel statt der vorhandenen Zonenbefehle (Abweichung von Fassung 4b)? | Ja, wegen Zuordnung und Rechteprüfung je Panel. |

## Quellen

Abgerufen am 5.12.2026.

- Guition ESP32-S3-4848S040: [ESPHome-Geräteverzeichnis](https://devices.esphome.io/devices/Guition-ESP32-S3-4848S040) (Relaisfassung passt nicht in die runde 60-mm-Dose, 16 MB Flash, 8 MB PSRAM), [Atomic14](https://www.atomic14.com/esp32/boards/guition-4848s040/) (20–28 USD, Fassungen mit 230-V-Netzteil und 1–3 Relais)
- Waveshare ESP32-P4: [ESP32-P4-86-Panel-ETH-2RO, Shop](https://www.waveshare.com/esp32-p4-wifi6-touch-lcd-4b.htm?sku=31570), [Datenblatt WSH-31570 bei TME](https://www.tme.eu/Document/74ad13218c8ea10c66e1fb8c7c77e1d7/WSH-31570.pdf) (6–30 V), [ESP32-P4-WIFI6-Touch-LCD-4B, Shop](https://www.waveshare.com/esp32-p4-wifi6-touch-lcd-4b.htm?sku=31416), [Waveshare-Doku 4B](https://docs.waveshare.com/ESP32-P4-WIFI6-Touch-LCD-4B), [Waveshare-Wiki 4B](https://www.waveshare.com/wiki/ESP32-P4-WIFI6-Touch-LCD-4B), [CNX Software](https://www.cnx-software.com/2025/06/02/esp32-p4-smart-86-box-features-4-inch-square-touch-display-for-smart-home-and-iiot-applications/) (Preise, Maße, 5 V USB-C bei 4B, Dosentiefe ≥ 33 mm), [Electronics-Lab](https://www.electronics-lab.com/waveshare-esp32-p4-smart-86-box-features-wifi-6-ethernet-and-touchscreen-fits-into-86x86-mm-junction-box/), [EspControl P4-86](https://espcontrol.app/screens/p4-86) (~45 £, 2 Relais, C6)
- ESPHome auf ESP32-P4: [Community-Konfiguration ETH-2RO](https://github.com/chrisdunnname/esphome-p4-86-panel-eth-2ro-lvgl), [Konfiguration 4B (jtenniswood)](https://raw.githubusercontent.com/jtenniswood/esphome-lvgl/main/waveshare-esp32-p4-wifi6-touch-lcd-4b/README.md), [Home-Assistant-Forum zum P4-Wandpanel](https://community.home-assistant.io/t/esp32-p4-4-wi-fi-6-touch-panel-with-built-in-voice-the-next-gen-wall-panel/895470)
- ESPHome Updates: [Managed Updates via HTTP Request](https://esphome.io/components/update/http_request/), [OTA über HTTP Request](https://esphome.io/components/ota/http_request/), [OTA-Übersicht](https://esphome.io/components/ota/index.html)
- Mosquitto: [Dynamic Security](https://mosquitto.org/documentation/dynamic-security/) (Musterrechte mit `%u`/`%c`), [ACL-Datei](https://mosquitto.org/documentation/plugins/acl-file/)
- Strom: [Mean Well HDR-15-24 bei Bürklin](https://www.buerklin.com/en/Power-supply-24-VDC-630-mA-15-W-HDR-15-24/p/62C1514) (25,69 € netto), [Raspberry Pi 15 W USB-C bei iFixit](https://www.ifixit.com/en-eu/products/raspberry-pi-15w-usb-c-power-supply) (8,95 €), [The Pi Hut](https://thepihut.com/collections/raspberry-pi/products/raspberry-pi-psu-eu)
- Im Repository: [mqtt.md](mqtt.md), [`domain/kiosk.py`](../thermoctl/domain/kiosk.py), [`domain/modes.py`](../thermoctl/domain/modes.py), `thermoctl/web/kiosk_api.py` (`setpoint-step`), [entscheidungen.md](entscheidungen.md); Wand-Panel-Konzept Fassung 4b (Branch `t3/wandtablet-steuerungskonzept`), Dongle-Max-Abschnitt (Branch `docs/dongle-max-konzept`)
