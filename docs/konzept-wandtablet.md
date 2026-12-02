# Konzept: Wand-Panel mit eigenem Display über das eigene WLAN des Gateways

Planungsstand 2.12.2026, Fassung 3 (Karte 5E4E7658). Fassung 3 beantwortet die Frage des Projektinhabers, ob der **Sonoff Dongle Max** mit seiner zweiten Antenne das WLAN-Problem löst (Abschnitt „Kann der Dongle Max das Funkproblem lösen?“); alles andere gilt wie in Fassung 2. Fassung 2 ersetzte die Tablett-Fassung vom selben Tag: Auf Wunsch des Projektinhabers stehen jetzt **Sonoff NSPanel und vergleichbare Wand-Panels mit eigenem Display** im Mittelpunkt; die Tablett-Linie (Waveshare, Raspberry Pi, Android-Tablett) bleibt als kurzer Rückfall am Ende des Panel-Teils. Das Konzept löst keine Bestellung und keinen Einbau aus. Alle Preise sind Listenpreise oder Schätzungen vom Recherchetag und vor einer Beschaffung zu prüfen. Es ergänzt das [Gateway-Konzept](konzept-hardware.md) und das [Fleet-Konzept](konzept-fleet.md) (Mieter-WLAN, Link-Management). Die Kiosk-Ansicht ist bereits gebaut ([Bedienung, Kiosk](bedienung.md#kiosk)), und die MQTT-Schnittstelle ist in [mqtt.md](mqtt.md) beschrieben; dieses Konzept sagt, was um beides herum fehlt.

## Empfehlung in Kürze

- **Zwei Familien von Wand-Panels.** *ESP32-Display-Schalter* (Sonoff NSPanel EU, rund 45 €; als Bankmuster ein ESP32-S3-Panel mit 480 × 480 Pixeln, rund 25 €) haben **keinen Browser**. Sie laufen mit offener Firmware (ESPHome) und sprechen **MQTT**, und diese Schnittstelle gibt es schon: Zustand je Raum, Befehle für Sollwert, Boost und „Übersteuerung aufheben“. *Android-Panels* (Sonoff NSPanel Pro, rund 106–143 €; Shelly Wall Display X2i, rund 157–200 €) öffnen die vorhandene **Kiosk-Ansicht im Browser**, ohne dass jemand eine Oberfläche baut. Ob sie sich ohne Hersteller-Cloud betreiben lassen und ob dort ein Kiosk-Browser installierbar ist, ist unbelegt und ein Labortest.
- **Empfehlung: Hauptweg ist der NSPanel EU mit ESPHome über MQTT.** Er passt in die Unterputzdose, kostet am wenigsten, braucht keine Hersteller-Cloud und gibt dem Panel nur die Rechte, die der Broker ihm erteilt. Der Preis dafür ist eine eigene, kleine Oberfläche (Raumliste mit Ist und Soll, Plus und Minus, Boost) und ein einmaliges Flashen am Werktisch. Als zweite Linie zum Vergleich ein **NSPanel Pro**, wenn Linos Wunsch „fertige Oberfläche ohne Eigenbau“ wiegt.
- **Netz.** Alle ESP32-Panels funken **nur auf 2,4 GHz**. Der Access Point des Gateways wandert damit von 5 GHz auf 2,4 GHz und teilt das Band mit Zigbee; das verlangt eine feste Kanalplanung (Zigbee-Kanal 25 oder 26, Access Point auf Kanal 1) und gehört in den Labortest. Der Access Point läuft weiter auf einem **zweiten USB-WLAN-Stick** außerhalb des Metallkastens; das eingebaute WLAN bleibt Client im Mieter-WLAN.
- **Gateway.** Der Projektinhaber neigt zur Gehäusevariante mit selbst gebohrten Antennenlöchern (Karte 4366C90C, Review 2EC3CC37). Für dieses Konzept ist die Wahl fast gleichgültig: Der Stick sitzt in beiden Fällen außen am USB-Verlängerungskabel, wie der Zigbee-Dongle. Bei der Bohrvariante wäre ein dritter Antennenanschluss möglich, ist aber nicht nötig.
- **Dongle Max (Fassung 3): löst das WLAN-Problem nicht.** Die zweite Antenne gehört zu einem **zweiten, getrennten Funkteil**: Der Dongle hat zwei Chips (ESP32 für WLAN, EFR32MG24 für Zigbee und Thread), je mit eigener Antennenbuchse; ein Diversity-Betrieb ist nirgends beschrieben. Sein WLAN ist ein Client nur auf 2,4 GHz, der Werks-Hotspot dient der Einrichtung und schaltet nach 10 Minuten ab. Ein Access Point für die Panels auf dem Dongle ginge nur mit fremder ESPHome-Firmware und ist für dieses Gerät nicht erprobt. **Der zweite USB-WLAN-Stick bleibt die Empfehlung.** Der Dongle Max hilft an anderer Stelle: als Zigbee-Koordinator per Ethernet oder PoE außerhalb des Metallkastens, weit vom Access Point. Thread nützt den Wand-Panels nichts (NSPanel EU und ESP32-S3-Panel haben keinen 802.15.4-Funkteil).
- **Offen, ohne Antwort und hier nicht geraten:** Netzwerkkabel am Einbauort, zweiter WLAN-Stick, Pilotgerät. Empfehlungen stehen unter „Offene Entscheidungen“; dazu kommen zwei weitere Fragen (offene Firmware, Neutralleiter in der Dose). Der Dongle Max ändert an diesen fünf Fragen nichts, nur an der Begründung zu Frage 2.

## Ausgangslage und Annahmen

- Das Gateway (Compute Module im Metallkasten, LTE, Zigbee-Stick) regelt lokal. Mobilfunk ist der reguläre Weg nach außen, das Mieter-WLAN ist optional und trägt Matter und Home Assistant.
- Das Wand-Panel soll die Wohnung auch dann bedienen, wenn kein Mieter-WLAN eingerichtet ist oder es ausfällt. Es braucht dafür weder Internet noch Fleet.
- Das Panel zeigt nur thermoctl: Räume, Ist, Soll, Boost. Einstellungen, Personen, Geräte und Verlauf bleiben ihm verschlossen.
- Der Einbauort liegt in Funkreichweite des Gateways. Die Antennenführung aus dem Metallkasten steht in der Karte „Wohnungs-Gateway“ (4366C90C) und wird hier vorausgesetzt. Die Karte hat nach der Bohr-Tendenz noch eine Alternative ohne Bohren bewertet (CM5-HMI-BOX-A mit fertigen Antennendurchführungen); die Entscheidung dort ist offen.
- **Annahme zum Broker:** Auf dem Gateway läuft ein MQTT-Broker, an dem thermoctl hängt (`THERMOCTL_MQTT_*`, siehe [mqtt.md](mqtt.md)). Er bekommt für die Panels einen zweiten Listener. Ob das Gateway-Abbild einen eigenen Broker mitbringt, steht in den Gateway-Unterlagen noch nicht; ohne ihn bliebe für ESP32-Panels nur ein kleiner HTTP-Endpunkt (siehe „Anbindung an thermoctl“).
- Die Funkchip-Befunde des früheren Konzepts galten dem CM4. Das CM5 (die Gateway-Karte nennt CM5-Gehäuse) hat voraussichtlich denselben Funkchip-Typ; das ist nicht geprüft.

## Netz

![Netzplan: Wand-Panels, Gateway mit zwei Funkmodulen, Mieter-Router, Mobilfunk](bilder/wandtablet/netzplan.svg)

### Reicht das WLAN des Boards?

| Frage | Befund | Folge |
| --- | --- | --- |
| Access Point und Mieter-WLAN auf einem Funkchip gleichzeitig | Der Broadcom-Chip der Compute Modules (CYW43455) unterstützt einen virtuellen AP neben dem Client, aber nur auf demselben Kanal. Wechselt der Mieter-Router den Kanal, wechselt der AP mit, und das Panel verbindet sich neu. | Kanalwahl läge beim Mieter, nicht bei uns. |
| WPA3 im AP-Betrieb | Berichte zu SAE im AP-Betrieb auf dem Pi sind gemischt: Einige Anwender haben ein funktionierendes WPA3-WLAN, andere melden Passwortfehler. | Muss im Labor mit der echten Firmware gezeigt werden, sonst Rückfall auf WPA2. |
| Stabilität bei gleichzeitigem Client und AP | Ein Bericht beschreibt Abstürze der Firmware im gleichzeitigen Betrieb unter Raspberry Pi OS Trixie (Pi 5, derselbe Chip), stabil unter Bookworm. | Betriebssystemstand festnageln, Dauertest. |
| **ESP32-Panels sind 2,4-GHz-Geräte** | Der ESP32 hat nur einen 2,4-GHz-Funkteil (ESP-IDF: WPA3-SAE im Betrieb als Client unterstützt). Ein 5-GHz-Access-Point, wie im früheren Konzept, ist für sie unsichtbar. | Der Access Point läuft auf 2,4 GHz und teilt das Band mit Zigbee. |
| 2,4 GHz mit Zigbee | Beide Funkteile sitzen im selben Kasten. Zigbee-Kanäle 25 und 26 liegen oberhalb der WLAN-Kanäle 1, 6 und 11; ein wechselnder Mieter-Router auf Kanal 11 bleibt trotzdem nahe. Der Zigbee-Kanal lässt sich nach dem Anlernen nur mit neuem Anlernen aller Geräte ändern. | Zigbee-Kanal 25 oder 26 und Access Point auf Kanal 1 festlegen; Stick und Dongle räumlich getrennt an eigenen Verlängerungen; Dauertest im Labor. Hintergrund im [Rust-Konzept](konzept-rust.md). |
| Metallkasten | Das Gehäuse liefert je nach Variante keine oder nur wenige Antennenöffnungen. | Stick und Zigbee-Dongle außen an USB-Verlängerungen, siehe Gateway-Karte. |

**Empfehlung.** Ein USB-WLAN-Stick mit MediaTek MT7921AU, zum Beispiel Alfa AWUS036AXML, als Access Point auf 2,4 GHz, Kanal 1. Für WPA3-APs auf diesem Chipsatz gibt es Praxisberichte (überwiegend auf 5 GHz; 2,4 GHz ist Teil des Labortests), der Kernel muss mindestens 5.19 sein. Für Pi 4 und CM4 gibt es Meldungen über Probleme am USB-Bus und über den Bluetooth-Treiber (`btusb`); der Stick gehört darum in den Labortest. Er sitzt außerhalb des Metallkastens an einem kurzen USB-2-Kabel. Als Rückfall gelten ältere WLAN-5-Sticks (MT7612U), die im AP-Betrieb bewährt sind; ihre WPA3-Tauglichkeit ist nicht geprüft.

### Der Access Point

| Eigenschaft | Festlegung | Anmerkung |
| --- | --- | --- |
| Band | 2,4 GHz, Kanal 1, 20 MHz | Wegen der ESP32-Panels; Zigbee-Kanal 25 oder 26. |
| Verschlüsselung | WPA3-SAE mit erzwungenem Schutz der Management-Frames (802.11w) | Kein Mischmodus mit WPA2, solange das Panel WPA3 kann. Ob die ESPHome-Fassung im NSPanel es schaltet, ist ein Labortest; Rückfall WPA2-PSK je Gerät. |
| Schlüssel | Pro Gerät ein eigenes Passwort (24 Zeichen, zufällig), per `sae_password` an die MAC-Adresse gebunden | Gibt jemand ein Panel weiter, kann ein anderes Gerät den Schlüssel nicht nutzen. |
| Allowlist | `accept_mac_file` mit den gekoppelten Geräten | Nur Zusatz: MAC-Adressen lassen sich fälschen. Der Schutz ist der Schlüssel. |
| Versteckte SSID | `ignore_broadcast_ssid` | Kein Schutz, nur weniger Rauschen. Mit Kennung, die nichts über die Wohnung verrät. |
| MAC-Randomisierung | Der ESP32 benutzt eine feste Adresse. Android-Panels: im Gerät für dieses Netz ausschalten („Geräte-MAC verwenden“) | Sonst ändert sich die Adresse und die Bindung greift ins Leere. |
| Sendeleistung | Auf das Nötige begrenzen (`iw dev <if> set txpower`), 10–15 dBm | Weniger Reichweite in Nachbarwohnungen. |
| Clients | Höchstens 4 Geräte, Client-Isolation | Mehr Panels nur bei Bedarf. |
| Adressen | Eigenes Netz 10.42.0.0/29, DHCP nur für dieses Netz | Kein Routing und kein NAT in die anderen Netze. |
| Erreichbar | TCP 1883 (MQTT, nur ESP32-Panels) und TCP 8080 (Kiosk-Listener, nur Android-Panels), beide nur auf der AP-Adresse | Kein SSH, kein MCP, keine REST-API, keine Verwaltungsoberfläche. |
| Zeitgesteuert | AP läuft nur, solange mindestens ein gekoppeltes Gerät eingetragen ist | Ohne Panel strahlt das Gateway nichts aus. |

Das Gateway überwacht den Access Point wie jeden Dienst und startet ihn neu. Fällt er aus, zeigen die Panels den Zustand „keine Verbindung“; die Regelung ist davon nicht betroffen.

### Mieter-WLAN als Rückfall

| Betriebsart | Wann | Verhalten |
| --- | --- | --- |
| **A. Nur Access Point** | Kein Mieter-WLAN eingerichtet (Normalfall mit LTE) | Panel ist im Gateway-WLAN, mehr gibt es nicht. |
| **B. Access Point und Mieter-WLAN** | Mieter-WLAN eingerichtet ([Einmal-Link](konzept-fleet.md#öffentlicher-einmal-link-fürs-mieter-wlan)) | Beide Funkmodule arbeiten unabhängig. Die Link-Verwaltung für LTE und WLAN bleibt unverändert; das Panel-Netz taucht darin nicht auf. |
| **C. Panel wechselt selbst** | Gateway-WLAN fällt aus, das Mieter-WLAN lebt | ESPHome kann mehrere Netze speichern. Es klappt nur, wenn das Mieter-WLAN Geräte untereinander zulässt und das Gateway dort unter festem Namen erreichbar ist; beim Kiosk-Cookie kommt hinzu, dass es je Adresse gilt. **Nicht empfohlen**, erst nach dem Pilot. |

### Kopplung

**ESP32-Panels: Einrichtung am Werktisch, ohne QR-Code.** Die Panels haben keine Kamera. Das Gateway erzeugt auf einer Seite „Wand-Panels“ je Gerät ein Konfigurationspaket (Netzkennung, Schlüssel, MQTT-Konto, Raumliste), das beim Flashen eingetragen wird; der Schlüssel erscheint genau einmal. Das Panel wird erst nach dem Einbau mit seiner MAC-Adresse an den Eintrag gebunden. Alternativ kann ESPHome die Netzdaten per Bluetooth (Improv) vom Telefon entgegennehmen; ob das mit dem NSPanel im Gateway-Netz sauber läuft, prüft der Labortest. Diese Seite und das Paket gibt es nicht und gehören zum Bau.

**Android-Panels: zwei QR-Codes, wie im Tablett-Konzept.**

![Ablauf der Kopplung per QR-Code](bilder/wandtablet/kopplung-ablauf.svg)

| ① WLAN beitreten | ② Kiosk öffnen |
| --- | --- |
| ![Beispiel-QR für das WLAN](bilder/wandtablet/qr-beispiel-wlan.svg) | ![Beispiel-QR für die Kiosk-Adresse](bilder/wandtablet/qr-beispiel-kiosk.svg) |
| `WIFI:T:SAE;S:…;P:…;H:true;;` Android 10 und neuer lesen es mit der Kamera. | `http://10.42.0.1:8080/kiosk/<token>`, wie die heutige Einlösung. |

Beide Codes sind Beispiele ohne Gültigkeit. Der Schlüssel erscheint wie das Kiosk-Token heute **genau einmal** und ist nur im Kopplungsfenster (10 Minuten) abrufbar. Ein Gerät wird erst nach dem Beitritt mit seiner MAC-Adresse verknüpft. Ob der Platzhalter-Eintrag für die noch unbekannte Adresse bei WPA3 zuverlässig funktioniert, ist unsicher (das Verhalten in hostapd weicht von WPA2-PSK ab); Rückfall ist WPA2-PSK je Gerät über `wpa_psk_file`.

### Sicherheit

| Gefahr | Gegenmaßnahme |
| --- | --- |
| Raten des WLAN-Passworts | SAE ist gegen Offline-Raten gebaut; 24 zufällige Zeichen, ein Schlüssel je Gerät. |
| Ausgebautes oder weitergegebenes Panel | „Gerät entfernen“ löscht Schlüssel, Allowlist-Eintrag und MQTT-Konto bzw. Kiosk-Token. Wer den Flash eines ESP32 ausliest, findet nur das Konto dieses einen Panels; Flash-Verschlüsselung des ESP32 ist möglich und gehört in den Labortest. |
| Nachbar mit eigenem Gerät | Schlüssel plus MAC-Bindung, eingeschränkte Sendeleistung. |
| Angriff aus einem Panel heraus | Isolation, Firewall und Broker-Rechte: Das AP-Netz erreicht keine Verwaltungsroute, keine REST-API; am Broker darf ein Panel nur seine Räume lesen und nur drei Befehle schreiben. |
| Broker als Vertrauensgrenze | [mqtt.md](mqtt.md) beschreibt, warum ein zu weit berechtigter Broker-Zugang die ganze Anlage steuert. Der zweite Listener bekommt je Panel ein eigenes Konto mit Rechten nur auf `thermoctl/zones/<id>/…` der gewählten Räume; kein Schreibrecht auf `zigbee2mqtt/#`, `homeassistant/#` oder fremde Räume. |
| Befehle ohne Person | MQTT-Befehle werden keiner angemeldeten Person zugeordnet (mqtt.md); das Konto je Panel macht sie wenigstens dem Gerät zuordenbar. |
| Dauerhaft hinterlegte Zugangsdaten auf dem Android-Panel | Der Kiosk-Zugang trägt nur `zone.read`, `setpoint.write`, `override.create`, `override.cancel` je gewählter Zone ([`domain/kiosk.py`](../thermoctl/domain/kiosk.py)). |
| Passwort im Klartext in Backups | Schlüssel und Konten werden wie die anderen Gerätegeheimnisse lokal und nur verschlüsselt im Fleet-Backup gehalten, nie in Logs und nie im Repository. |

## Kann der Dongle Max das Funkproblem lösen?

Frage des Projektinhabers im Review der Fassung 2 (Karte 5E4E7658, 2.12.2026): „Könnte das WLAN Problem durch den Dongle Max gelöst werden? Der hätte ja eine zweite Antenne.“

**Antwort: Nein, nicht als Ersatz für den zweiten USB-WLAN-Stick.** Die zweite Antenne ist kein zweiter Weg für dasselbe Funkteil, sondern gehört zu einem anderen Chip. Der Dongle Max entlastet das 2,4-GHz-Band nicht und bringt kein Netz für Panels mit. Er hilft an einer anderen Stelle (Zigbee-Platzierung, siehe Variante B), und ein Panel-Access-Point auf seinem ESP32 ist nur mit fremder Firmware denkbar und unbelegt. Nichts davon wurde bestellt oder aufgebaut; alles Folgende ist Lektüre von Herstellerangaben und Berichten.

![Sonoff Dongle Max: zwei Funkwege und der Kanalplan im 2,4-GHz-Band](bilder/wandtablet/dongle-max-funkwege.svg)

### Was der Dongle Max tatsächlich kann

| Frage | Befund | Stand |
| --- | --- | --- |
| Funkteile | Zwei Chips: ein **ESP32** (ESP32-D0WDR2-V3) für WLAN und ein **EFR32MG24** für Zigbee und Thread. Das Datenblatt führt die Sendeleistung für WLAN (max. 16) und Zigbee (max. 20) getrennt auf, je mit 5 dBi Antennengewinn (die Einheit der Sendeleistung steht dort als dBi, gemeint ist vermutlich dBm). | belegt (Hersteller-Datenblatt) |
| Zweite Antenne | Zwei SMA-Buchsen, laut CNX Software „für WLAN und Zigbee“, links und rechts am Gehäuse. Das passt zu **getrennten Funkwegen je Chip**. Von Diversity (zwei Antennen für denselben Funkteil) ist in keiner Quelle die Rede. | belegt für zwei Buchsen; **offen:** welche Buchse zu welchem Chip gehört, und ob ein Diversity-Betrieb technisch möglich wäre |
| Funkband des WLAN | Nur **2,4 GHz**: Das Datenblatt nennt 2,4 GHz, und die Web-Konsole nimmt nur ein 2,4-GHz-Netz entgegen. Der Titel eines frühen CNX-Artikels sprach von „Dual-Band“; das widerspricht dem Datenblatt, das hier maßgeblich ist. | belegt (Hersteller) |
| WLAN als Betrieb | Der ESP32 verbindet den Dongle als **Client** mit einem Router. Bei Ethernet und WLAN zugleich hat Ethernet Vorrang. Am USB-Port braucht die Web-Konsole zusätzlich eine Ethernet- oder WLAN-Verbindung. | belegt (Hersteller) |
| Access Point in der Werksfirmware | Der Hotspot (`SONOFF_Dongle-M_XXXX`) ist **beim Einschalten an, die erste Verbindung braucht kein Passwort**, und nach 10 Minuten ohne Verbindung schaltet er sich ab; eine Taste schaltet ihn wieder ein. Er dient dem ersten Aufruf der Web-Konsole, nicht dem Betrieb von Geräten. Ein Dauerbetrieb als Panel-AP ist in der Werksfirmware **nicht beschrieben**. | belegt (Hersteller) |
| Firmware für Zigbee und Thread | Auslieferung als Zigbee-Koordinator (EZSP); alternativ Zigbee-Router, **Thread-RCP** und MultiPAN (experimentell). Der Zigbee-Koordinator lässt sich über das Netzwerk an Zigbee2MQTT anbinden (Ethernet, PoE oder WLAN). | belegt (Hersteller, CNX); MultiPAN-Stabilität **offen** |
| Reichweite | Der Hersteller nennt 200 m bei freier Sicht; Testberichte nennen deutlich weniger (etwa 50 bis 90 m, Bedingungen uneinheitlich). Das sind Zigbee-Werte und sagen nichts über WLAN-Panels. | Herstellerwerte, Berichte; **eigene Messung offen** |

### Ein Access Point auf dem Dongle: nur mit fremder Firmware

Sonoff dokumentiert, wie sich **ESPHome** auf dem ESP32 des Dongle Max betreiben lässt; in der Beispielkonfiguration reicht eine serielle Brücke (UART über das Netzwerk) den Zigbee-Chip weiter. ESPHome kennt auf dem ESP32 einen **dauerhaften Access Point** (`ap_mode: always_on`) und einen WISP-Modus, in dem der AP seine Clients über Ethernet ins Netz weiterreicht. Das ist eine theoretische Möglichkeit, und aus der ESPHome-Dokumentation folgen schon Gründe, sie nicht zu wählen:

- **Ein Funkteil, ein Kanal.** Läuft der ESP32 zugleich als WLAN-Client, nutzt der AP den Kanal des Routers; bei Ethernet als Zuleitung gilt nach der Dokumentation der eingestellte Kanal (nicht erprobt). Der Kanalplan des Gateways (Access Point auf Kanal 1) ließe sich nur mit Ethernet halten.
- **`always_on` erreicht nur den Dongle selbst**, nicht das Gateway; für den Weg zum Broker bräuchte es WISP mit NAT. Das widerspricht dem Zuschnitt des Access Points im Abschnitt „Der Access Point“ (kein Routing, kein NAT) und verlegt den MQTT-Broker-Weg durch den Dongle.
- **Ein Passwort für alle Panels.** ESPHome kennt am AP nur ein Passwort, nicht den Schlüssel je Gerät mit Bindung an die MAC-Adresse, den das Konzept verlangt. Ob dort WPA3 geht, ist nicht belegt.
- **Fremde Firmware auf dem Zigbee-Koordinator-Dongle**, dessen Funkteil die Regelung speist (Grundsatz 7): zusätzliche Fehlerquelle in der kritischen Kette.
- **Offen und unbelegt:** Wie viele Panels der ESP32 als AP gleichzeitig trägt (Herstellerangabe fehlt), und was ein AP unter Last im selben 169-mm-Gehäuse für den Zigbee-Chip bedeutet. Zu Koexistenz zwischen den beiden Funkteilen des Dongles gibt es in den gelesenen Quellen keine Messung.

Folge: Als Weg wird er **nicht** empfohlen. Wer ihn dennoch ansehen will, hat dafür einen Labortest (Nr. 12), nicht eine Zusage.

### Beziehung zum Gateway-Konzept

| Variante | Aufbau | Wirkung auf das Funkproblem | Stand |
| --- | --- | --- | --- |
| **A. Wie geplant** | Dongle Max als Zigbee-Koordinator am USB-Port (Verlängerung außen am Kasten), **zweiter USB-WLAN-Stick** (MT7921AU) als Access Point auf Kanal 1, Zigbee-Kanal 25 oder 26 | Der Access Point läuft auf eigener Hardware mit Schlüssel je Gerät und ohne Routing; Zigbee und AP sind räumlich über zwei Verlängerungskabel getrennt | **Empfehlung** |
| **B. Dongle Max per Ethernet oder PoE außerhalb des Kastens** | Der Dongle sitzt an einem Netzwerkkabel (PoE-Injektor oder Switch), weit weg vom WLAN-Stick; Zigbee2MQTT spricht ihn über das Netzwerk an. Nach Sonoffs Zigbee2MQTT-Anleitung möglich. | Löst das AP-Problem nicht, aber setzt den Zigbee-Funkteil dorthin, wo er im Raum am besten ankommt, **und** schafft Abstand zum 2,4-GHz-Access-Point. Bräuchte ein Kabel zwischen Gateway und Dongle (nicht das Kabel zum Panel aus Frage 1); ob das Gateway einen freien Ethernet-Anschluss hat, steht im Gateway-Konzept nicht fest. Kosten: PoE-Injektor oder Netzteil, Kabel. | optional, **keine Zusage**; Entscheidung bei der Gateway-Karte 4366C90C |
| **C. Panel-AP auf dem ESP32 des Dongles** (ESPHome) | wie im vorigen Abschnitt | siehe dort; kein Schlüssel je Gerät, ein Funkteil, fremde Firmware auf dem Koordinator | **nicht empfohlen**, höchstens Labortest 12 |
| **D. Dongle Max als Thread-RCP** | Thread-Border-Router auf dem Gateway ([Rust-Konzept](konzept-rust.md#matter-over-thread-mit-dem-dongle-max)) | Für die vier Panels **ohne Nutzen**: NSPanel EU und ESP32-S3-Panel haben keinen 802.15.4-Funkteil, und für NSPanel Pro und Shelly X2i nennen die gelesenen Unterlagen kein Thread. Thread beantwortet das Funkproblem der Panels nicht; es betrifft Raumgeräte. | nicht relevant für diese Frage |

**Thread-Weg für Wand-Panels, ungeprüft.** Einige Panels sind Matter-Controller (das Shelly Wall Display X2i laut Shelly: Controller und Gerät; Thread-Geräte brauchen dort einen eigenen Border Router). Ob sich ein solches Panel an die Matter-Bridge von thermoctl hängen ließe und ob das im Netz des Gateways (ohne Routing, ohne Multicast-Weitergabe) funktioniert, ist **nicht untersucht** und hier nicht geraten. Es wäre ein anderer Anbindungsweg als MQTT oder Kiosk und gehört nur in die Entscheidung, falls der Projektinhaber ihn sehen will.

### Nebenbefund für das Gateway

Der Werks-Hotspot des Dongle Max ist beim Einschalten an und verlangt bei der ersten Verbindung kein Passwort. Ob er auch im USB-Betrieb mit Zigbee-Koordinator-Firmware erscheint, steht in der Anleitung nicht; die Anleitung nennt ihn für den Einrichtungsweg über die Web-Konsole. **Offen, Labortest 13:** Nach dem Einschalten im geplanten Aufbau mit einem Telefon nach `SONOFF_Dongle-M_*` suchen. Erscheint er, gehört er abgeschaltet oder durch das Einrichtungsverfahren (Passwort setzen, WLAN-Netz eintragen, Hotspot nicht mehr nötig) geschlossen, bevor das Gateway in eine Wohnung geht. Das ist eine Frage der Werkseinrichtung, nicht des Panel-Netzes.

## Die Wand-Panels

### Kriterien

Gewichtet nach dem, was im Betrieb weh tut: Läuft es **ohne Hersteller-Cloud**, passt es in die **Unterputzdose**, wie kommt der **Strom** hin, wie aufwendig ist die **Oberfläche**, gibt es **Updates ohne Internet**, was kostet es.

### Vergleich

| | **A. Sonoff NSPanel EU** | **B. Sonoff NSPanel Pro** | **C. Shelly Wall Display X2i** | **D. ESP32-S3-Panel 480 × 480 (Guition 4848S040)** |
| --- | --- | --- | --- | --- |
| Art | Display-Schalter mit ESP32 und Relais | Android-Panel mit Zigbee-Hub | Android-Panel mit Relais-Sockel | Entwicklerplatine mit Display, ESP32-S3 |
| Display | 3,5", 480 × 320, kapazitiver Touch (Nextion) | 4,7", 750 × 1334 (Typ 120); die 86er-Fassung führt Pimoroni mit 3,95", 480 × 480 | Querformat, 1440 × 720, 5-Punkt-Touch | 4", 480 × 480, IPS, Touch GT911 |
| Preis (Richtwert) | 40–50 € (Geizhals, billiger.de, Händler) | 106 € (aio.lv), 143 € (Alza) | 157–160 € (Hornbach, heise-Preisvergleich), Hersteller-Shop rund 200 € | 20–28 USD Straßenpreis (Atomic14) |
| Anbindung an das Gateway | **MQTT** (offene Firmware), Gateway-Listener 1883 | **Kiosk-Browser** gegen Listener 8080; MQTT nur über Zusatz-App | **Kiosk-Browser**; Hersteller nennt MQTT als Funktion, eigene Apps nicht belegt | **MQTT** (ESPHome), Listener 1883 |
| WLAN | nur 2,4 GHz, BLE 4.2 | 2,4 GHz (Händlerangabe) | dual-band, Wi-Fi 6 (Händlerangabe); WPA3 nicht belegt | nur 2,4 GHz |
| Original-Firmware | eWeLink-Cloud; Thermostat und Widgets nach Sonoff-Angabe cloudabhängig, einfache Schaltfunktionen über LAN | Android 8.1 mit eWeLink; Sonoff nennt F-Droid-Shop und Zugriff per IP im LAN | Android 11 mit Shelly-Oberfläche; Skripte nicht unterstützt, MQTT ja | keine; läuft nur mit eigener Firmware |
| Offene oder eigene Firmware | Tasmota oder **ESPHome** per serieller Verbindung, eigenes Nextion-TFT; fertige Projekte gibt es (NSPanel-Easy), sie setzen aber Home Assistant voraus | Android-Quellen unter NDA, **nicht offen**; Sideload per ADB laut Community nur mit alter Firmware (ab 1.11.0 gesperrt, eine Meldung); Kiosk-Apps aus F-Droid | nicht belegt; Android-Sideload ungeklärt | **ESPHome**, Gerät im ESPHome-Geräteverzeichnis, Flashen per USB-C |
| Strom und Einbau | 100–240 V, **Neutralleiter nötig**, 86 × 86 × 41,7 mm | 100–240 V (Händlerangabe); Neutralleiter wie A prüfen | 100–240 V, unter 5 W; alternativ USB-C 5 V | 5 V per USB-C; für die Dose braucht es ein eigenes Netzteilmodul und eine Blende (Eigenbau) |
| Anzeige aus | Nextion-Dimmen, Touch weckt; kein Präsenzsensor belegt | Näherungssensor nur über ein Community-Werkzeug | eingebauter Näherungssensor (Händlerangabe) | Touch weckt; optional Radarsensor |
| Oberfläche | **eigene Nextion-Oberfläche bauen** (Editor nur unter Windows) | fertig: vorhandene Kiosk-Ansicht | fertig: vorhandene Kiosk-Ansicht | **eigene LVGL-Oberfläche als YAML**, passt zur Panel-Ansicht (480 × 480) |
| Hauptrisiko | Oberfläche und Flashen; Neutralleiter in der Dose | Sideload gesperrt oder Cloud-Zwang bei der Einrichtung | Preis; Kiosk und WPA3 unklar | Netzteil in der Dose (Elektrofachkraft), Verarbeitung |
| Quelle | [Sonoff](https://sonoff.tech/products/sonoff-nspanel-smart-scene-wall-switch86-eu-type-120-type) | [Sonoff](https://sonoff.tech/products/sonoff-nspanel-pro-smart-home-control-panel-120-type) | [Shelly](https://www.shelly.com/de/products/shelly-wall-display-x2i) | [ESPHome](https://devices.esphome.io/devices/Guition-ESP32-S3-4848S040) |

### Die Kandidaten

#### A. Sonoff NSPanel EU

Der bekannteste Display-Schalter: 3,5-Zoll-Touch hinter Glas, zwei Tasten, ESP32 im Inneren, 86 × 86 mm. Gebaut ist er für Licht und Szenen; die Relais brauchen wir nicht und bleiben unbeschaltet. Mit der Original-Firmware läuft er an der eWeLink-Cloud, was zu dieser Anlage nicht passt. Mit ESPHome oder Tasmota wird er zu einem lokalen Gerät, und es gibt eine große Community mit Schaltplänen und Vorlagen (Blakadder, NSPanel-Easy). Der Haken: Die fertigen Oberflächen hängen an Home Assistant; für thermoctl wäre die Nextion-Oberfläche neu zu entwerfen, mit einem Editor, der nur unter Windows läuft. Eine Raumliste mit Soll und Ist, Plus und Minus, Boost und „Übersteuerung aufheben“ passt auf 480 × 320 Pixel (zwei mal zwei Kacheln); mehr als vier Räume brauchen eine zweite Seite.

#### B. Sonoff NSPanel Pro

Ein richtiges Android-Panel mit Zigbee-Hub. Es zeigt die vorhandene Kiosk-Ansicht, wenn ein Kiosk-Browser darauf läuft; Community-Berichte beschreiben das Aufspielen von Apps per ADB, Sonoff verweist auf einen F-Droid-Shop im Gerät. Gegenstimmen: Die Android-Quellen sind nicht offen; eine Meldung berichtet, dass ab Version 1.11.0 der ADB-Zugang gesperrt ist, und das Panel aktualisiert sich nach dem ersten WLAN-Kontakt von selbst. Im geschlossenen Gateway-WLAN bleibt der Stand stehen, auf dem es ankommt. Preis das Dreifache des NSPanel EU, dafür ohne Oberflächenbau.

#### C. Shelly Wall Display X2i

Android 11, Querformat, Näherungssensor, 230 V oder USB-C. Technisch am nächsten an einem „Tablett in der Wand“. Offen ist, ob sich ein eigener Kiosk-Browser installieren lässt, wie das Gerät ohne Shelly-Cloud eingerichtet wird und ob es WPA3 spricht. Preis zwischen 157 und 200 €, damit das teuerste Panel der Liste.

#### D. ESP32-S3-Panel 480 × 480 (Guition ESP32-S3-4848S040)

Kein Schalter, sondern eine Platine mit 4-Zoll-Display, ESP32-S3 und Touch, die im ESPHome-Geräteverzeichnis gelistet ist; Flashen geht per USB-C über den Web-Installer. 480 × 480 ist exakt die Größe der vorhandenen [Panel-Ansicht](self-hosting.md) (2 × N Kacheln, Rückkehr nach 45 s). Für die Bank ideal: Oberfläche als YAML, kein Windows-Editor, 25 € Einsatz. Für die Wand fehlen Gehäuse, Blende und ein Netzteilmodul in der Dose; das ist Eigenbau und ein Fall für die Elektrofachkraft. Deshalb ist es ein **Bankmuster zur Entwicklung**, kein Einbaugerät.

#### Rückfall: Tablett-Linie

Aus der ersten Fassung bleiben als Rückfall, falls kein Panel überzeugt: ein **Linux-Panel mit Waveshare-Optik** (PI5-HMI-080C, 10,1", rund 300 € mit Pi 5), ein **Android-Tablett mit Wandhalter und Fully Kiosk** (Lizenz 8,90 €, Halter 190–240 €) und, wenn ein Netzwerkkabel liegt, ein **PoE-Panel** (ALLNET PrimeOne-100, rund 351 €). Details und Quellen standen in der Fassung 1 dieser Datei (Git-Verlauf). Alle drei sind größer, teurer und weniger „Schalter in der Wand“.

### Firmware: Original oder offen?

| Frage | NSPanel EU | NSPanel Pro | Shelly X2i | ESP32-S3-Panel |
| --- | --- | --- | --- | --- |
| Läuft die Original-Firmware ohne Cloud? | Nein für Thermostat und Widgets (Sonoff-Angabe); die Einrichtung geht über die App | Teilweise: Sonoff nennt LAN-Zugriff per IP und lokale Einrichtung von Untergeräten ab 4.5.0; ob die Erstinbetriebnahme ohne Konto geht, ist unbelegt | Unbelegt | Entfällt |
| Wer liefert Updates ohne Internet? | wir: ESPHome-Abbild bauen und per OTA aufspielen | Hersteller nur über Cloud; im Gateway-Netz bleibt der Stand stehen | wie B | wir, wie A |
| Folgen für die Gewährleistung | Flashen öffnet das Gerät und beendet in der Regel die Herstellergewährleistung | Sideload ohne Eingriff in die Hardware | unbelegt | keine Herstellerfirmware |
| Wie ist es abgesichert? | ESPHome-OTA mit Passwort, nur im Wartungsfenster erreichbar | Vorgabe des Herstellers | Vorgabe des Herstellers | wie A |

**Bewertung.** Für eine Anlage, die ohne Internet und ohne Hersteller-Cloud laufen muss, ist die **offene Firmware** der gerade Weg; die Original-Firmware der drei Geräte mit Herstellerfirmware setzt an irgendeiner Stelle ein Konto oder eine Cloud voraus (so weit belegt; beim Shelly ungeklärt). Für die Android-Panels ist nicht die Firmware das Problem, sondern ein Kiosk-Browser auf einem Gerät, dessen Hersteller den Zugang schließen kann.

### Strom und Montage

- **Neutralleiter.** Der NSPanel EU und, laut Händlerangaben, auch die anderen Netzgeräte brauchen in der Dose **Außenleiter und Neutralleiter**. In älteren Wohnungen liegt in der Schalterdose oft nur der geschaltete Leiter. Vor jeder Bestellung in der echten Dose nachsehen; das ist **Aufgabe einer Elektrofachkraft** und in einer Mietwohnung nur mit Zustimmung des Vermieters.
- **Dose und Tiefe.** Das Panel ist 86 mm breit; in Deutschland sind Unterputzdosen meist rund mit 60 mm Durchmesser. Ob Schraubabstand und Einbautiefe (41,7 mm beim NSPanel EU) in die Dose der Wohnung passen, zeigt nur ein Muster. Vor Kauf der Serie prüfen.
- **Wo nichts davon geht:** Aufputz-Rahmen mit Steckernetzteil und flachem Kabel, oder ein Gerät mit USB-C-Versorgung (Shelly X2i, ESP32-S3-Panel).
- **PoE.** Keines der vier Panels hat Ethernet oder PoE. Ein Netzwerkkabel am Einbauort hilft nur dem Rückfall (PoE-Tablett).
- **Akku.** Keines der vier Geräte hat einen Akku, ein Vorteil gegenüber dem Android-Tablett.

### Anzeige aus

- **NSPanel EU und ESP32-S3-Panel:** Die Hintergrundbeleuchtung wird per Zeitschaltung gedimmt, Berührung weckt sie. Ein Präsenzsensor ist nicht an Bord; ein mmWave-Radar (einige Euro) oder ein Zigbee-Präsenzmelder in der Wohnung, dessen Zustand das Gateway als MQTT-Nachricht gibt, ließe sich ergänzen.
- **NSPanel Pro:** Das Community-Werkzeug „NSPanel Pro Tools“ macht Näherungs- und Lichtsensor zugänglich; eine amtliche Schnittstelle dafür nennt Sonoff nicht.
- **Shelly X2i:** Näherungssensor eingebaut (Händlerangabe); ob die Anzeige ohne Shelly-Dienste folgt, ist offen.
- **Gemeinsam:** Nachts und im Leerlauf eine ruhige, dunkle Anzeige.

### Stückliste

**Labor-Pilot (Stufe 1).** Alle Beträge sind Richtwerte, nichts davon ist bestellt.

| Position | Menge | Richtpreis | Quelle oder Annahme |
| --- | ---: | ---: | --- |
| Sonoff NSPanel EU | 1 | 45 € | [Sonoff](https://sonoff.tech/products/sonoff-nspanel-smart-scene-wall-switch86-eu-type-120-type), Geizhals 42,84–50,33 € |
| ESP32-S3-Panel 480 × 480 (Guition 4848S040), Bankmuster | 1 | 25 € | [ESPHome-Geräteverzeichnis](https://devices.esphome.io/devices/Guition-ESP32-S3-4848S040), 20–28 USD Straßenpreis, Versand und Zoll extra |
| USB-UART-Adapter 3,3 V zum Flashen des NSPanel, Prüfkabel | 1 | 8 € | Schätzung |
| USB-WLAN-Stick MT7921AU (z. B. Alfa AWUS036AXML) | 1 | 40–60 € | Schätzung, Preis vor Kauf prüfen |
| USB-2-Verlängerung für den Stick | 1 | 5 € | Schätzung |
| **Summe Stufe 1** | | **ca. 125–145 €** | ohne Versand, Netzteil und Einbau |

**Zum Vergleich dazu (Stufe 1b):** ein NSPanel Pro für 106–143 € (Summe dann ca. 230–290 €), optional ein Shelly Wall Display X2i für 157–200 € (Summe dann ca. 390–490 €). Die Android-Panels beantworten die Frage nach dem Kiosk-Browser und der Cloud-Einrichtung; sie sind kein Muss.

**Stufe 2 (Wohnung).** Ein Panel je Raumgruppe, die Elektrofachkraft für den Einbau (Angebot einholen), Blende und Dose nach Mustertest.

## Anbindung an thermoctl

### Weg 1: MQTT für ESP32-Panels

Die Schnittstelle gibt es bereits: Zustand und Befehle je Raum, wie sie Home Assistant und die Matter-Bridge benutzen ([mqtt.md](mqtt.md)). Ein Panel braucht davon:

| Zweck | Thema | Richtung |
| --- | --- | --- |
| Ist-Temperatur, Soll, Modus, Übersteuerung, Störung | `thermoctl/zones/<id>/state/current_temperature`, `…/setpoint`, `…/operating_mode`, `…/override_active`, `…/sensor_fault` | lesen |
| Verfügbarkeit des Dienstes | `thermoctl/availability` | lesen |
| Sollwert verstellen (befristet, wie ein Sollwertrad) | `thermoctl/zones/<id>/command/temporary_setpoint` | schreiben |
| Nächste Schaltung vorziehen | `thermoctl/zones/<id>/command/boost` | schreiben |
| Übersteuerung aufheben | `thermoctl/zones/<id>/command/cancel_override` | schreiben |

Für das Panel ist `temporary_setpoint` richtig: Die Übersteuerung endet von selbst, danach gilt wieder der Zeitplan; drei Radumdrehungen hinterlassen genau eine. Die Befehle gehen durch dieselbe Domänenfunktion wie in der Oberfläche, mit denselben Grenzen.

**Zugriff.** Der zweite Mosquitto-Listener hört nur auf der AP-Adresse. Je Panel gibt es ein Konto mit Leserecht auf die gewählten Räume und Schreibrecht nur auf diese drei Befehle. Das ist die „Sperre für Einstellungen“ der Karte: Das Panel kann gar nichts anderes schreiben. Der Klartext-Port innerhalb des verschlüsselten, isolierten Funknetzes genügt für den Pilot; TLS mit eigener Zertifizierungsstelle (ESPHome kennt sie) ist ein späterer Schritt.

**Raumnamen.** Die Zustandsthemen tragen keine Namen. Zwei Wege: die vorhandene Home-Assistant-Discovery auswerten (`homeassistant/climate/thermoctl_zone_<id>/config`; ob sie ohne die Home-Assistant-Integration erscheint, ist zu prüfen) oder, nach dem Muster von `<präfix>/matter/config`, eine kleine **retained Konfigurationsnachricht** `thermoctl/panel/<kennung>/config` mit Raumliste und Namen. Empfehlung: die zweite, weil sie nicht an Home Assistant hängt; sie ist die einzige kleine Neuentwicklung auf thermoctl-Seite, dafür mit Test.

### Weg 2: Kiosk-Browser für Android-Panels

Die Kiosk-Ansicht existiert: `GET /kiosk/<token>` setzt ein Cookie und leitet auf `/app/kiosk`, die Daten kommen über `/kiosk-api`. Der Zugang ist ein Token mit enger Rechteliste (Räume sehen, Sollwert anpassen, Boost, Übersteuerung aufheben), das ein Administrator je Gerät und Raumauswahl ausstellt und jederzeit widerruft. Das Cookie ist ohne `secure`-Flag gesetzt (Standard `secure_cookies = false`), das Kiosk läuft deshalb auch über das unverschlüsselte Gateway-WLAN.

![Kiosk-Ansicht mit Raumkarten, Sollwert und Notbetriebs-Hinweis](bilder/kiosk-dashboard.png)

![Kiosk-Panel auf 480 × 480 Pixeln](bilder/kiosk-panel-uebersicht.png)

| Wunsch aus der Karte | Stand |
| --- | --- |
| Räume, Soll und Ist, Boost | **vorhanden** (Ansichten Tafel und Panel, Notbetriebs-Hinweis, „Nächste Schaltung vorziehen“, „Übersteuerung aufheben“) |
| Sperre für Einstellungen | **strukturell vorhanden** (Token ohne Rechte für Einstellungen; Kiosk-API ohne solche Routen). Neu: ein Listener, der Verwaltungsrouten gar nicht ausliefert. |
| Bildschirm aus bei Abwesenheit | **fehlt:** Leerlauf-Signal der Kiosk-Ansicht |
| Kopplung per QR | **fehlt:** Seite „Wand-Panels“ mit zwei QR-Codes, Liste, „Gerät entfernen“ |
| PWA | **nicht vorhanden** und für ein Wand-Panel nicht nötig; ein Kiosk-Browser öffnet die Adresse |

### Was gebaut werden müsste

1. **MQTT-Listener und Konten.** Der zweite Listener auf der AP-Adresse, ein Konto samt Rechtedatei je Panel, erzeugt aus der Raumauswahl. Kein Eingriff in die Regelung.
2. **Verwaltung des Access Points.** Dienst im Gateway, der die Konfiguration schreibt, das Kopplungsfenster steuert und `hostapd` neu lädt. Schlüssel gehören nicht in Logs und nicht ins Repository.
3. **Seite „Wand-Panels“.** Kopplung, Liste, Entfernen; Konfigurationspaket für ESP32-Panels, QR-Codes für Android-Panels; Recht wie beim Ausstellen von Kiosk-Zugängen.
4. **Konfigurationsnachricht `panel/<kennung>/config`** (nur ESP32-Weg), mit Test.
5. **ESPHome-Vorlage für das Panel** (ohne Zugangsdaten; die kommen aus dem Konfigurationspaket) und die Nextion-Oberfläche für den NSPanel EU; für das ESP32-S3-Panel die LVGL-Fassung.
6. **Kiosk-Listener und Leerlauf-Signal** (nur Android-Weg): Pfadliste `/kiosk`, `/kiosk-api`, statische Dateien, `/healthz`, alles andere 404; mit Test gegen die echte Routentabelle.

Keiner dieser Schritte berührt die Regellogik. Die Rechtegrenzen des Kiosk-Tokens und des Brokers bleiben die einzige Sperre.

## Labortests vor jeder Zusage

1. USB-Stick mit MT7921AU als AP auf **2,4 GHz** mit WPA3-SAE und `sae_password` an die MAC-Adresse gebunden; NSPanel verbindet sich, ein zweites Gerät mit demselben Passwort nicht. Rückfall WPA2-PSK je Gerät.
2. **ESPHome auf dem NSPanel EU:** WLAN, MQTT-Verbindung zum Listener, Anzeige von Ist und Soll aus den Zustandsthemen, Plus/Minus erzeugt `temporary_setpoint`, Boost und „Übersteuerung aufheben“ wirken wie in der Oberfläche; Ausfall des Brokers und Wiederverbindung.
3. **Rechte am Broker:** Das Panel-Konto kann in fremden Räumen weder lesen noch schreiben, nicht an `zigbee2mqtt/#` und nicht an `homeassistant/#`.
4. **Zigbee neben dem 2,4-GHz-Access-Point:** 48 Stunden mit Zigbee-Tastern, Paketverlust und Latenz, Zigbee-Kanal 25 oder 26, Stick und Dongle räumlich getrennt.
5. **NSPanel Pro:** Läuft die Erstinbetriebnahme ohne Sonoff-Konto? Lässt sich ein Kiosk-Browser per F-Droid oder ADB installieren, mit der Firmware, die das Gerät mitbringt? Bleibt es im Gateway-Netz stabil, auch ohne Internet?
6. **Passt das Gerät in die echte Dose** der Wohnung (Schraubabstand, Tiefe) und liegt dort ein Neutralleiter?
7. Kaltstart von Gateway, Panel und Mieter-Router in allen Reihenfolgen.
8. Reichweite durch Wände vom Einbauort aus, Stick außen.
9. Das Panel erreicht nichts außer den zwei Ports (Portscan vom Panel aus).
10. „Gerät entfernen“: Schlüssel, Allowlist-Eintrag und Konto sind weg, das Panel zeigt keinen Zustand mehr.
11. Anzeige aus und Aufwachen bei Berührung, Dauerbetrieb eine Woche.
12. **Dongle Max, nur falls der Projektinhaber den Weg sehen will:** ESPHome mit Dauer-AP auf dem ESP32, wie viele Panel-Clients gleichzeitig, Kanal bei Ethernet als Zuleitung, Zigbee-Paketverlust und Latenz daneben. Ohne Zusage und ohne Bestellung; gegenüber dem USB-Stick (Test 1 und 4) zu vergleichen.
13. **Dongle Max, Werks-Hotspot:** Erscheint `SONOFF_Dongle-M_*` nach dem Einschalten im geplanten USB-Aufbau (Zigbee-Koordinator-Firmware, kein WLAN eingetragen)? Wenn ja: wie wird er dauerhaft geschlossen, und bleibt er nach Stromausfall und Neustart zu?
14. **Dongle Max, Platzierung per Ethernet oder PoE (Variante B):** Zigbee2MQTT über das Netzwerk, Verhalten beim Ziehen des Kabels und beim Neustart, Reichweite zu den Raumgeräten gegenüber dem USB-Aufbau.

## Offene Entscheidungen

Die drei ersten Fragen hat der Projektinhaber im Review der Tablett-Fassung gestellt bekommen und **noch nicht beantwortet**; sie sind hier nicht geraten, nur mit Empfehlung versehen.

| # | Frage | Stand | Empfehlung |
| --- | --- | --- | --- |
| 1 | Lässt sich ein Netzwerkkabel zum Einbauort legen? | **unbeantwortet** | Für die Panel-Linie unerheblich: Keines der vier Panels hat Ethernet. Nur der Rückfall (PoE-Tablett) würde davon abhängen. Nicht darauf warten. Der Dongle Max (Variante B) bräuchte ein **anderes** Kabel, zwischen Gateway und Dongle; auch das ist keine Voraussetzung. |
| 2 | Zweites Funkmodul (USB-WLAN-Stick) für den Access Point? | **unbeantwortet** | Ja, 40–60 €. Mit dem Wechsel auf 2,4 GHz wiegt das Argument schwerer: Das eingebaute WLAN wäre Client im Mieter-WLAN **und** Access Point im selben, von Zigbee geteilten Band. **Der Dongle Max ersetzt den Stick nicht** (siehe „Kann der Dongle Max das Funkproblem lösen?“): zwei Antennen, aber zwei getrennte Funkteile, und sein WLAN ist ein Client. |
| 3 | Welches Gerät für den Pilot? | **unbeantwortet** | NSPanel EU mit ESPHome über MQTT; dazu ein ESP32-S3-Panel als Bankmuster. NSPanel Pro zum Vergleich, wenn der Eigenbau der Oberfläche nicht gewünscht ist. |
| 4 | Ist offene Firmware auf den Panels in Ordnung (Flashen, Gewährleistung, eigene Updates)? | neu | Ja; sonst bleibt nur das Android-Panel mit ungeklärtem Kiosk-Weg. |
| 5 | Liegt in der Schalterdose ein Neutralleiter, und darf eine Elektrofachkraft sie anfassen? | neu | Vor jeder Bestellung klären; ohne ihn entfallen NSPanel EU und Pro. |

## Quellen

- Panels: [Sonoff NSPanel EU](https://sonoff.tech/products/sonoff-nspanel-smart-scene-wall-switch86-eu-type-120-type), [NSPanel-Dokumentation](https://sonoff.tech/product-document/central-control-panel-doc/nspanel-doc/), [Sonoff NSPanel Pro](https://sonoff.tech/products/sonoff-nspanel-pro-smart-home-control-panel-120-type), [NSPanel Pro 120, Dokumentation](https://sonoff.tech/product-document/central-control-panel-doc/nspanel-pro-120-doc/), [NSPanel Pro bei Pimoroni](https://shop.pimoroni.com/en-eu/products/nspanel-pro-smart-home-control-panel), [Shelly Wall Display X2i](https://www.shelly.com/de/products/shelly-wall-display-x2i), [Shelly-Datenblatt X2i](https://www.shelly.com/blogs/documentation/shelly-wall-display-x2i), [Guition ESP32-S3-4848S040 im ESPHome-Verzeichnis](https://devices.esphome.io/devices/Guition-ESP32-S3-4848S040), [Atomic14 zur Platine](https://www.atomic14.com/esp32/boards/guition-4848s040/)
- Preise: [Geizhals NSPanel EU](https://geizhals.at/sonoff-nspanel-a2702970.html), [billiger.de](https://www.billiger.de/pricelist/3996190132-sonoff-nspanel-smart-scene-wall-switch-schaltaktor-mit-display-und-touchpanel-wifi-wandschalter), [aio.lv NSPanel Pro](https://aio.lv/en/product--sonoff-nspanel120pb--11358940.md), [Alza NSPanel Pro](https://m.alza.at/sonoff-nspanel-pro-smart-home-control-panel-120-type-gray-d13208541.htm), [Hornbach Shelly X2i](https://www.hornbach.de/p/shelly-wall-display-x2i-schwarz/12798084/), [heise-Preisvergleich Shelly X2i](https://preisvergleich.heise.de/shelly-wall-display-x2i-silber-a3688368.html)
- Offene Firmware: [Blakadder: Hacking the NSPanel](https://blakadder.com/nspanel-hacking/), [Blakadder: Vorlage NSPanel](https://templates.blakadder.com/sonoff_NSPanel.html), [NSPanel-Easy](https://github.com/edwardtfn/NSPanel-Easy), [Blakadder: Apps auf den NSPanel Pro](https://blakadder.com/nspanel-pro-sideload/), [NSPanel Pro Tools](https://github.com/seaky/nspanel_pro_tools_apk), [Sonoff: Versionshinweise und FAQ zum NSPanel Pro](https://sonoff.tech/en-de/blogs/news/sonoff-nspanel-pro-version-update-information-and-faq), [Home-Assistant-Forum: Apps auf dem NSPanel Pro](https://community.home-assistant.io/t/nspanel-pro-custom-android-apps-working/459563/129)
- Dongle Max: [Hardware-Datenblatt Dongle-M](https://dongle.sonoff.tech/guide/dongle-m/hardware-specification-dongle-m/), [Stromversorgung, Verbindung und Hotspot](https://dongle.sonoff.tech/guide/dongle-m/power_supply_and_connection/), [Erste Einrichtung der Web-Konsole](https://dongle.sonoff.tech/guide/dongle-m/web_console_first_time_setup/), [Erste Schritte und Firmware-Übersicht](https://dongle.sonoff.tech/guide/dongle-m/donglem-getting-started/), [ESPHome auf dem Dongle-M](https://dongle.sonoff.tech/guide/dongle-m/running-esphome-firmware-on-dongle-m/), [Anbindung an Zigbee2MQTT](https://dongle.sonoff.tech/guide/dongle-m/donglem_connecting_to_zigbee2mqtt/), [Sonoff Produktseite](https://sonoff.tech/en-it/products/sonoff-dongle-max-zigbee-thread-poe-dongle-dongle-m), [CNX Software, Vorstellung](https://www.cnx-software.com/2025/09/17/sonoff-dongle-max-dongle-m-poe-based-zigbee-thread-gateway-esp32-mg24/), [CNX Software, Test](https://www.cnx-software.com/2026/01/27/sonoff-dongle-max-dongle-m-review-a-zigbee-thread-poe-usb-and-wifi-adapter-tested-with-home-assistant/), [ESPHome: WLAN-Komponente (Dauer-AP, WISP)](https://esphome.io/components/wifi/), [Shelly: Matter-Update Wall Display](https://www.shelly.com/blogs/media-kit/matter-update-wall-display-ifa-2026)
- WLAN und Zigbee: [ESP-IDF: WPA3 und WLAN-Sicherheit](https://docs.espressif.com/projects/esp-idf/en/stable/api-guides/wifi-security.html), [Espressif: Funk-Koexistenz](https://docs.espressif.com/projects/esp-idf/en/v5.5.6/esp32/api-guides/coexist.html)
- Broadcom-Chip des Pi, WPA3-SAE im AP-Betrieb: [hostap-Liste: SAE auf dem Pi](https://lists.infradead.org/pipermail/hostap/2024-July/042783.html), [OpenWrt: Pi 4 und WPA3-hostapd](https://forum.openwrt.org/t/raspberry-pi-4-wpa3-hostapd/158805), [Firmware-Absturz bei gleichzeitigem Client und AP](https://github.com/raspberrypi/linux/issues/7092)
- MT7921AU als WPA3-Access-Point: [Framework-Forum](https://community.frame.work/t/mainboard-as-internet-router-wireless-ap-nas-project/18272/39), [USB-WiFi-Projekt](https://github.com/morrownr/USB-WiFi/issues/384), [OpenWrt: MT7921U-AP-Abstürze](https://forum.openwrt.org/t/mt7921u-ap-mode-crashes-on-23-05-0/175472)
- hostapd, Schlüssel je Gerät: [OpenWrt-Commit zu SAE je Station](https://git.openwrt.org/4cc1da1e44c28aa153956e179f28b8ee38dc3ac6), [hostap-Liste zum Platzhalter](https://lists.infradead.org/pipermail/hostap/2024-January/042297.html), [Zugriffskontrolle bei gemischtem WPA2/WPA3](https://lists.infradead.org/pipermail/hostap/2025-January/043243.html)
- WLAN-QR-Code mit WPA3: [Android Easy Connect](https://source.android.com/docs/core/connect/wifi-easy-connect), [Aufbau des Codes und Eigenheiten von Android](https://stevetech-me.pages.dev/posts/wifi-qr-codes-are-broken)
- Rückfall Tablett-Linie: [Waveshare PI5-HMI-080C](https://waveshare.com/product/displays/lcd-oled/pi5-hmi-080c.htm), [Displine](https://displine.de/collections/companion-wall-companion-wall-2-0), [ALLNET PrimeOne-100 bei Lieske](https://industry-electronics.com/allnet/primeone-100-touch-display-tablet-10-inch-poe-4gb-16gb-rk3568-android-13-lieske_2026999.htm), [Fully Kiosk Browser](https://www.fully-kiosk.com/)
