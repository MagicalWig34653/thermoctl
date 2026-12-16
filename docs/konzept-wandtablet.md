# Konzept: Wand-Panel mit eigenem Display über das WLAN des Dongle Max

Planungsstand 5.12.2026, Fassung 4b (Karte 5E4E7658). **Fassung 4b** setzt die Notiz des Projektinhabers zu Fassung 4 um (Review 4574EB2B, 5.12.2026): „Fassung 4, aber ich würde Zigbee auch über Ethernet statt USB laufen lassen. So kann der Dongle vielleicht weniger die Stromsparmodi des CM5 stören. Rückfall auf USB aber bitte einplanen. Und das Netz zwischen Dongle und Gateway (und Dongle und Panel) hätte ich gerne als Klasse B Netz. Frage ist noch offen ob von dem AP des Dongles zum Gateway geroutet wird. Und ich hätte über den Techniker WireGuard Trunnel auch gerne Zugriff auf das Netz zwischen Dongle und Gateway und wenn möglich auch auf das zwischen Dongle und Panel.“ Daraus folgen vier Änderungen, gleichlautend im [Dongle-Max-Konzept](konzept-dongle-max.md): Zigbee läuft über Ethernet, USB-C bleibt Strom und eingeplanter Rückfall; beide Netze kommen aus dem Klasse-B-Bereich (Strecke `172.16.0.0/16`, Panel-Netz Ziel `172.20.0.0/28`; seit 13.12.2026 `/28` statt `/16`, Lino 5.12.2026 abends); ob der Dongle-AP zum Gateway routet, bleibt offen und ist Messung M4; der Techniker erreicht über seinen WireGuard-Tunnel die Strecke und, nur bei echtem Routing, das Panel-Netz (Abschnitt „Technikerzugang“). Fassung 4 übernahm die Korrektur des Projektinhabers aus dem Review 26FC3E4D zum Dongle-Max-Konzept (Karte 71B7A377): Die Werksfirmware des **Sonoff Dongle Max** hat einen **dauerhaften Access Point** mit einstellbarem Passwort und Weiterleitung ins Netz („Internet Connection“). Die Panels kommen deshalb ins WLAN des Dongles, nicht mehr in ein WLAN des Gateways. Der Dongle hängt per Ethernet (Zigbee, Panel-Netz) und per USB-C (Strom, Zigbee-Rückfall) am Gateway; das eingebaute WLAN des CM5 bleibt für das optionale Mieter-WLAN und Matter over WLAN; Thread entfällt, der Zigbee-Chip macht nur Zigbee. Die Antwort „Nein“ der Fassung 3 auf die Frage, ob der Dongle Max das Funkproblem löst, ist damit überholt (Abschnitt „Der Dongle Max als Access Point für die Panels“). Die Bewertung von Routing, Adressen und Messungen steht ausführlich im [Dongle-Konzept mit Messplan](konzept-dongle-max.md); hier steht, was das für die Panels bedeutet. Panels, Firmware, Anbindung an thermoctl und Montage gelten wie in Fassung 2. Das Konzept löst keine Bestellung und keinen Einbau aus. Alle Preise sind Listenpreise oder Schätzungen vom Recherchetag und vor einer Beschaffung zu prüfen. Es ergänzt das [Gateway-Konzept im Repository thermoctl-fleet](https://github.com/MagicalWig34653/thermoctl-fleet/blob/main/docs/konzept-wohnungs-gateway.md) (Hardware, Firewall) und das [Fleet-Konzept](konzept-fleet.md) (Mieter-WLAN, Link-Management). Die Kiosk-Ansicht ist bereits gebaut ([Bedienung, Kiosk](bedienung.md#kiosk)), und die MQTT-Schnittstelle ist in [mqtt.md](mqtt.md) beschrieben; dieses Konzept sagt, was um beides herum fehlt.

## Empfehlung in Kürze

- **Zwei Familien von Wand-Panels.** *ESP32-Display-Schalter* (Sonoff NSPanel EU, rund 45 €; als Bankmuster ein ESP32-S3-Panel mit 480 × 480 Pixeln, rund 25 €) haben **keinen Browser**. Sie laufen mit offener Firmware (ESPHome) und sprechen **MQTT**, und diese Schnittstelle gibt es schon: Zustand je Raum, Befehle für Sollwert, Boost und „Übersteuerung aufheben“. *Android-Panels* (Sonoff NSPanel Pro, rund 106–143 €; Shelly Wall Display X2i, rund 157–200 €) öffnen die vorhandene **Kiosk-Ansicht im Browser**, ohne dass jemand eine Oberfläche baut. Ob sie sich ohne Hersteller-Cloud betreiben lassen und ob dort ein Kiosk-Browser installierbar ist, ist unbelegt und Labortest L3.
- **Empfehlung: Hauptweg ist der NSPanel EU mit ESPHome über MQTT.** Er passt in die Unterputzdose, kostet am wenigsten, braucht keine Hersteller-Cloud und gibt dem Panel nur die Rechte, die der Broker ihm erteilt. Der Preis dafür ist eine eigene, kleine Oberfläche (Raumliste mit Ist und Soll, Plus und Minus, Boost) und ein einmaliges Flashen am Werktisch. Als zweite Linie zum Vergleich ein **NSPanel Pro**, wenn der Wunsch des Projektinhabers „fertige Oberfläche ohne Eigenbau“ wiegt.
- **Netz (neu in Fassung 4): Die Panels funken ins WLAN des Dongle Max.** Der ESP32 im Dongle spannt mit der Werksfirmware ein Panel-WLAN auf (AP dauerhaft an, ein Passwort je Wohnung, „Internet Connection“ an) und reicht den Verkehr über ein Patchkabel an das Gateway weiter. Alle ESP32-Panels funken nur auf 2,4 GHz; das tut der Dongle auch, und er wählt seinen WLAN-Kanal am Ethernet selbst so, dass er Zigbee ausweicht. Der zweite USB-WLAN-Stick und der Access Point auf dem Gateway (`hostapd`) entfallen. Das eingebaute WLAN des CM5 ist nur noch Client im Mieter-WLAN.
- **Was dafür aufgegeben wird.** Ein Passwort für alle Panels einer Wohnung statt eines Schlüssels je Gerät, keine Bindung an MAC-Adressen, WPA-Stufe und Sendeleistung legt der Hersteller fest. Die Zuordnung je Panel liegt deshalb ganz auf Anwendungsebene: eigenes Broker-Konto je ESP32-Panel, eigenes Kiosk-Token je Android-Panel. Weil das Netz damit von mehreren Geräten geteilt wird, empfiehlt Fassung 4 **TLS** für den MQTT-Listener und den Kiosk-Port schon im Pilot.
- **Bedingung.** Vor dem ersten Panel in einer Wohnung müssen drei Labormessungen bestanden sein: wie der Dongle weiterleitet (Adressumsetzung oder Routing für TCP und die Firewall, auch ohne Internet; ICMP-Routing ist gesehen), was das Panel-Netz erreicht (Portscan, Web-Konsole des Dongles) und ob Zigbee über Ethernet neben dem AP stabil bleibt und sich nach einem Neustart des WLAN-Chips im Dongle ohne Handgriff wieder verbindet (Messungen M4, M5 und M6 im Messplan im [Dongle-Konzept](konzept-dongle-max.md)). Fällt M4 oder M5 durch, gilt der Rückfall aus Fassung 3: USB-WLAN-Stick am Gateway. Fällt M6 über Ethernet durch, läuft Zigbee über USB weiter, die Panels bleiben im Dongle-WLAN; fällt M6 auch am USB durch, gilt ebenfalls der Stick. Der Stick wird nicht vorab bestellt. M7 (Funk nebeneinander) und M8 (USB-Strom) laufen im Pilot mit und sind keine Vorbedingung.
- **Offen, ohne Antwort und hier nicht geraten:** Netzwerkkabel am Einbauort, Pilotgerät, offene Firmware, Neutralleiter in der Dose. Die frühere Frage nach einem zweiten WLAN-Stick ist mit Fassung 4 durch die Entscheidung des Projektinhabers beantwortet (Dongle-AP statt Stick). Empfehlungen stehen unter „Offene Entscheidungen“.

## Ausgangslage und Annahmen

- Das Gateway (CM5 im Metallkasten mit CM5-IO-WIRELESS-BASE, Dongle Max für Zigbee, LTE später) regelt lokal. Mobilfunk ist der reguläre Weg nach außen, das Mieter-WLAN ist optional und trägt Matter und Home Assistant.
- Das Wand-Panel soll die Wohnung auch dann bedienen, wenn kein Mieter-WLAN eingerichtet ist oder es ausfällt. Es braucht dafür weder Internet noch Fleet.
- Das Panel zeigt nur thermoctl: Räume, Ist, Soll, Boost. Einstellungen, Personen, Geräte und Verlauf bleiben ihm verschlossen.
- Der Einbauort liegt in Funkreichweite des **Dongle Max**, nicht mehr des Gateways. Der Dongle sitzt außerhalb des Metallkastens, am USB-C-Kabel und am Patchkabel; wie weit er vom Kasten weg kann, hängt an diesen Kabeln und an der Gateway-Karte 4366C90C.
- **Annahme zum Broker:** Auf dem Gateway läuft ein MQTT-Broker, an dem thermoctl hängt (`THERMOCTL_MQTT_*`, siehe [mqtt.md](mqtt.md)). Er bekommt für die Panels einen zweiten Listener. Ob das Gateway-Abbild einen eigenen Broker mitbringt, steht in den Gateway-Unterlagen noch nicht; ohne ihn bliebe für ESP32-Panels nur ein kleiner HTTP-Endpunkt (siehe „Anbindung an thermoctl“).

## Netz

![Netzplan: Wand-Panels im WLAN des Dongle Max, Zigbee und Panel-Netz über Ethernet, USB-C für Strom und Zigbee-Rückfall, CM5-WLAN im Mieter-WLAN](bilder/wandtablet/panel-netz.svg)

### Warum nicht mehr das WLAN des Gateways

| Frage | Befund | Folge |
| --- | --- | --- |
| Access Point und Mieter-WLAN auf einem Funkchip gleichzeitig | Der Broadcom-Chip der Compute Modules (CYW43455) unterstützt einen virtuellen AP neben dem Client, aber nur auf demselben Kanal, den der Mieter-Router bestimmt. Ein Bericht beschreibt Firmware-Abstürze im gleichzeitigen Betrieb unter Raspberry Pi OS Trixie. | Deshalb war in Fassung 3 ein zweiter USB-WLAN-Stick vorgesehen. Mit dem Dongle-AP ist das CM5-WLAN **nur Client**, die Frage entfällt. |
| **ESP32-Panels sind 2,4-GHz-Geräte** | Der ESP32 hat nur einen 2,4-GHz-Funkteil. Ein 5-GHz-Access-Point ist für sie unsichtbar. | Der Dongle-AP funkt auf 2,4 GHz, wie die Panels. |
| 2,4 GHz mit Zigbee | WLAN-AP und Zigbee teilen das Band. Hängt der Dongle am Ethernet, wählt er laut SONOFF seinen WLAN-Kanal selbst so, dass er dem Zigbee-Kanal ausweicht („Channel Energy Scan“). | Zigbee-Kanal 25 oder 26 bleibt; ob der Dongle dazu passend wählt und Zigbee unter AP-Last stabil bleibt, misst M7 im Pilot ([Messplan im Dongle-Max-Konzept](konzept-dongle-max.md)). |
| Metallkasten | Der Dongle sitzt außerhalb des Kastens. | Keine zusätzliche Antennenführung für das Panel-WLAN. |

### Der Access Point

| Eigenschaft | Festlegung | Anmerkung |
| --- | --- | --- |
| Gerät | ESP32 im Sonoff Dongle Max, Werksfirmware, Web-Konsole „AP Settings“ | Keine fremde Firmware, kein `hostapd` auf dem Gateway. |
| Band | 2,4 GHz, Kanal wählt der Dongle am Ethernet abseits von Zigbee | Zigbee-Kanal 25 oder 26. |
| Verschlüsselung | Was die Werksfirmware anbietet; nicht dokumentiert | Welche Stufe es ist, klärt erst M4. Falls es nur WPA2-PSK ist, ist das mit 24 zufälligen Zeichen hinnehmbar, weil die Rechte auf Anwendungsebene liegen. WPA3 wäre besser. |
| Schlüssel | **Ein Passwort je Wohnung** (24 Zeichen, zufällig), für alle Panels dieser Wohnung | Kein Schlüssel je Gerät, keine Bindung an MAC-Adressen, keine Allowlist. Gewechselt wird es, wenn ein Panel verloren geht; dann bei allen Panels der Wohnung neu eintragen. |
| SSID | Kennung, die nichts über die Wohnung verrät | Der Projektinhaber kann sie laut Review ändern; die Doku nennt nur das Ansehen. |
| Sendeleistung | laut Doku nicht einstellbar | Das Netz reicht in Nachbarwohnungen, geschützt nur durch das Passwort. |
| Teilnehmer | Herstellerangabe fehlt | M7 im Pilot belastet den AP mit drei Panels und einem Laptop; mehr Teilnehmer sind bis dahin ungeprüft. |
| Weiterleitung | „Internet Connection“ an: Der Dongle reicht den Verkehr seiner Teilnehmer an Ethernet weiter. Wahrscheinlich per Adressumsetzung (NAT), nicht belegt (M4). | Jede Verbindung geht vom Panel aus. Das Gateway kann Panels bei NAT nicht von sich aus ansprechen; ESPHome-Updates holt das Panel selbst oder bekommt sie am Werktisch. |
| Adressbereich Panel-Netz | Klasse B, Ziel `172.20.0.0/28` (Wunsch des Projektinhabers 5.12.2026; `/28`, weil eine Handvoll Panels kein `/16` braucht) | Ob sich der Bereich des AP einstellen lässt, ist nicht dokumentiert (M4). Geht es nicht, bleibt der feste Bereich des Dongles, und das M4-Ergebnis geht an den Projektinhaber. |
| Strecke zum Gateway | Patchkabel, Klasse B `172.16.0.0/16`: Gateway `172.16.0.1`, Dongle `172.16.0.2` (fest eingestellt). Trägt auch Zigbee (TCP, Port 6638). | Gateway beantwortet DNS auf der Strecke selbst, damit der Dongle auch ohne Internet weiterleitet (offen, M4). Dockers Adresspool auf dem Gateway liegt außerhalb von `172.16.0.0/12`. |
| Routing zum Gateway | **für ICMP gesehen, für TCP und die Firewall offen** (Frage des Projektinhabers, M4): Routet der AP, sieht das Gateway jedes Panel unter seiner Adresse und braucht die Route `172.20.0.0/28` über `172.16.0.2`; setzt er Adressen um (NAT), sieht es nur den Dongle. | Nach M4 gilt für Panels nur eine der beiden Spalten der Routing-Tabelle im [Dongle-Max-Konzept](konzept-dongle-max.md) (Abschnitt „Variante (e)“). |
| Erreichbar am Gateway | Firewall auf eth0: nur MQTT-Listener für Panels und Kiosk-Port | Kein SSH, kein MCP, keine REST-API, keine Verwaltungsoberfläche. |
| Internet für Panels | Weiterleitung vom Gateway nach LTE oder Mieter-WLAN je Wohnung einstellbar, **Vorgabe aus** | ESPHome-Panels brauchen kein Internet; ein NSPanel Pro vielleicht für Updates. Bei NAT gilt die Einstellung für alle Panels der Wohnung gemeinsam. |
| Zeitgesteuert | AP aus, solange die Wohnung kein Panel hat | Ohne Panel strahlt der Dongle kein Panel-WLAN aus. |

Das Gateway überwacht die Strecke zum Dongle wie jeden Dienst; Modus und Firmwarestand des Dongles meldet der Agent an Fleet. Fällt nur das Panel-WLAN aus, zeigen die Panels den Zustand „keine Verbindung“, und die Regelung läuft weiter. Anders, wenn der ESP32 des Dongles neu startet oder abstürzt oder das Patchkabel ausfällt: Dann ist mit dem Panel-WLAN auch Zigbee unterbrochen, weil Zigbee seit Fassung 4b über dieselbe Ethernet-Strecke läuft. Zigbee2MQTT verbindet sich neu; bis dahin gilt die Sensorausfall-Regel, und der Agent meldet die Unterbrechung an Fleet. Ob das in unter einer Minute und ohne Messwertverlust über einen Regelzyklus hinaus gelingt, prüft M6; fällt M6 durch, läuft Zigbee über USB und ist vom Panel-WLAN wieder getrennt ([Dongle-Max-Konzept](konzept-dongle-max.md), „Zigbee über Ethernet, USB als Rückfall“).

### Mieter-WLAN und Panel-Netz

| Betriebsart | Wann | Verhalten |
| --- | --- | --- |
| **1. Nur Panel-WLAN des Dongles** | Kein Mieter-WLAN eingerichtet (Normalfall mit LTE) | Panel ist im Dongle-WLAN, mehr gibt es nicht. Das CM5-WLAN ist aus oder ungenutzt. |
| **2. Panel-WLAN und Mieter-WLAN** | Mieter-WLAN eingerichtet ([Einmal-Link](konzept-fleet.md#öffentlicher-einmal-link-fürs-mieter-wlan)) | Zwei getrennte Funkteile: Dongle für Panels, CM5 als Client im Mieter-WLAN (Ersatzweg zu Fleet, Matter over WLAN). Die Link-Verwaltung für LTE und WLAN bleibt unverändert; das Panel-Netz taucht darin nicht auf. |
| **3. Panel wechselt selbst ins Mieter-WLAN** | Dongle-WLAN fällt aus, das Mieter-WLAN lebt | ESPHome kann mehrere Netze speichern. Es klappt nur, wenn das Mieter-WLAN Geräte untereinander zulässt und das Gateway dort unter festem Namen erreichbar ist; beim Kiosk-Cookie kommt hinzu, dass es je Adresse gilt. **Nicht empfohlen**, erst nach dem Pilot. |

### Kopplung

**ESP32-Panels: Einrichtung am Werktisch, ohne QR-Code.** Die Panels haben keine Kamera. Das Gateway erzeugt auf einer Seite „Wand-Panels“ je Gerät ein Konfigurationspaket (Netzkennung und Passwort des Dongle-WLANs, MQTT-Konto, Raumliste, Zertifikat der eigenen Zertifizierungsstelle für TLS), das beim Flashen eingetragen wird; Passwort und Konto erscheinen genau einmal. Alternativ kann ESPHome die Netzdaten per Bluetooth (Improv) vom Telefon entgegennehmen; ob das mit dem NSPanel sauber läuft, prüft Labortest L4. Diese Seite und das Paket gibt es nicht und gehören zum Bau.

**Android-Panels: zwei QR-Codes, wie im Tablett-Konzept.**

![Ablauf der Kopplung per QR-Code](bilder/wandtablet/kopplung-ablauf.svg)

| ① WLAN beitreten | ② Kiosk öffnen |
| --- | --- |
| ![Beispiel-QR für das WLAN](bilder/wandtablet/qr-beispiel-wlan.svg) | ![Beispiel-QR für die Kiosk-Adresse](bilder/wandtablet/qr-beispiel-kiosk.svg) |
| `WIFI:T:WPA;S:…;P:…;H:true;;` mit dem Passwort des Dongle-WLANs. Android 10 und neuer lesen es mit der Kamera. | `https://172.16.0.1:8443/kiosk/<token>`, die Adresse des Gateways auf der Strecke zum Dongle. |

Beide Codes sind Beispiele ohne Gültigkeit und nur als Muster gemeint. Das WLAN-Passwort gilt für die ganze Wohnung und wird darum nicht wie ein Geräteschlüssel neu erzeugt, sondern im Kopplungsfenster (10 Minuten) einmal angezeigt. Das Kiosk-Token erscheint wie heute **genau einmal** und ist das, was ein Panel von einem anderen unterscheidet. Ob der Kiosk-Browser des Android-Panels der eigenen Zertifizierungsstelle vertraut, prüft Labortest L5; Rückfall ist der Kiosk-Port ohne TLS wie in Fassung 3.

### Sicherheit

| Gefahr | Gegenmaßnahme |
| --- | --- |
| Raten des WLAN-Passworts | 24 zufällige Zeichen. Die WPA-Stufe legt der Hersteller fest (M4). |
| Ein Passwort für mehrere Panels | Wer das Passwort hat, ist im Panel-Netz, erreicht dort aber nur den MQTT-Listener mit Konto oder den Kiosk mit Token. Bei WPA2-PSK kann ein Teilnehmer mit dem Passwort den Funkverkehr der anderen mitlesen; deshalb **TLS** für MQTT-Listener und Kiosk-Port, damit Konten und Tokens nicht im Klartext durch das geteilte Netz gehen. |
| Ausgebautes oder weitergegebenes Panel | „Gerät entfernen“ löscht MQTT-Konto bzw. Kiosk-Token; das Panel kommt danach ins WLAN, aber nirgends mehr hin. Geht ein Panel verloren, wird zusätzlich das WLAN-Passwort gewechselt. Wer den Flash eines ESP32 ausliest, findet das WLAN-Passwort der Wohnung und das Konto dieses einen Panels; Flash-Verschlüsselung des ESP32 ist möglich und wird in Labortest L6 geprüft. |
| Web-Konsole des Dongles aus dem Panel-Netz erreichbar | Über die Konsole lassen sich Modus und Firmware des Zigbee-Chips ändern. Bei der Werkseinrichtung: eigenes, langes Konsolen-Passwort (nie das WLAN-Passwort), „IP Whitelist“ nur mit `172.16.0.1` (Zigbee-Port), eWeLink-Remote, MQTT, Webhooks und automatische Updates der Konsole aus. Ob sich die Konsole auf Ethernet beschränken lässt, ist nicht dokumentiert (M5). |
| Nachbar mit eigenem Gerät | Nur das Passwort schützt; die Sendeleistung lässt sich nicht begrenzen. |
| Angriff aus einem Panel heraus | Firewall auf eth0 und Broker-Rechte: Das Panel-Netz erreicht keine Verwaltungsroute, keine REST-API; am Broker darf ein Panel nur seine Räume lesen und nur drei Befehle schreiben. |
| Broker als Vertrauensgrenze | [mqtt.md](mqtt.md) beschreibt, warum ein zu weit berechtigter Broker-Zugang die ganze Anlage steuert. Der zweite Listener bekommt je Panel ein eigenes Konto mit Rechten nur auf `thermoctl/zones/<id>/…` der gewählten Räume; kein Schreibrecht auf `zigbee2mqtt/#`, `homeassistant/#` oder fremde Räume. |
| Befehle ohne Person | MQTT-Befehle werden keiner angemeldeten Person zugeordnet (mqtt.md); das Konto je Panel macht sie wenigstens dem Gerät zuordenbar. |
| Dauerhaft hinterlegte Zugangsdaten auf dem Android-Panel | Der Kiosk-Zugang trägt nur `zone.read`, `setpoint.write`, `override.create`, `override.cancel` je gewählter Zone ([`domain/kiosk.py`](../thermoctl/domain/kiosk.py)). |
| Passwort im Klartext in Backups | WLAN-Passwort, Konsolen-Passwort und Konten werden wie die anderen Gerätegeheimnisse lokal und nur verschlüsselt im Fleet-Backup gehalten, nie in Logs und nie im Repository. |
| Offener Einrichtungs-Hotspot des Dongles | Beim ersten Start ist der AP ohne Passwort offen. Die Werkseinrichtung setzt sofort das Passwort; M1 im Pilot prüft, dass er nach Stromausfall und Neustart nicht wieder offen ist. |

## Der Dongle Max als Access Point für die Panels (Fassung 4)

Frage des Projektinhabers im Review der Fassung 2 (2.12.2026): „Könnte das WLAN Problem durch den Dongle Max gelöst werden? Der hätte ja eine zweite Antenne.“ Fassung 3 antwortete mit Nein, weil sie den Hotspot der Werksfirmware nur als Einrichtungshilfe kannte. Der Projektinhaber hat das im Review 26FC3E4D (4.12.2026) korrigiert: „Doch dauer AP gibt es. Ich kann SSID, Passwort und Internet Access konfigurieren.“

**Antwort jetzt: Ja, mit drei Labormessungen als Bedingung.** Die zweite Antenne gehört weiter zu einem eigenen Chip (ESP32 für WLAN, EFR32MG24 für Zigbee); genau das macht den Dongle als Access Point brauchbar: Das Panel-WLAN läuft auf dem ESP32, Zigbee auf dem MG24, beide getrennt, und das CM5 muss nicht mehr Access Point und Client auf einem Funkteil sein. Nichts davon wurde bestellt oder aufgebaut; die Bewertung beruht auf der Dokumentation der Web-Konsole und den Angaben des Projektinhabers aus der Bedienung.

### Was der Dongle Max dafür mitbringt

| Frage | Befund | Stand |
| --- | --- | --- |
| Funkteile | Zwei Chips: ein **ESP32** (ESP32-D0WDR2-V3) für WLAN und ein **EFR32MG24** für Zigbee, je mit eigener Antennenbuchse. | belegt (Hersteller-Datenblatt, CNX Software); welche Buchse zu welchem Chip gehört, misst M2 |
| Dauer-AP | Web-Konsole, „Network Settings“, „AP Settings“: AP an oder aus, „Internet Connection“, Passwort ändern, SSID ansehen; der Projektinhaber ändert laut Review auch die SSID. | belegt (Hersteller, Stand 12.9.2025; Projektinhaber 4.12.2026) |
| Weiterleitung | „Internet Connection“: Hat der Dongle selbst Netz, kommen die Geräte in seinem WLAN darüber hinaus. SONOFF nennt das eine Erweiterung für IoT-Geräte; Telefone und Tablets mit viel Verkehr seien nicht empfohlen. Wand-Panels sind IoT-Geräte mit wenig Verkehr. | belegt; Technik (NAT oder Routing) **offen**, M4 |
| Anschluss | USB-C und Ethernet zugleich ist ein beschriebener Aufbau; Ethernet hat Vorrang vor WLAN als Uplink. | belegt (Hersteller) |
| Kanal | Am Ethernet wählt der Dongle den WLAN-Kanal selbst abseits von Zigbee. | belegt (Hersteller); Wirkung im Kasten **offen**, M7 |
| Nicht dokumentiert | WPA-Stufe, Teilnehmerzahl, Sendeleistung, Adressbereich des Dongle-WLANs, ob die Konsole aus dem AP erreichbar bleibt | Messungen M4, M5 |
| Zigbee-Modus | Der MG24 bleibt im offiziellen Zigbee-Koordinator-Modus. Zigbee2MQTT erreicht ihn über Ethernet per TCP (Port 6638, über den ESP32); seriell über USB nur als Rückfall. Thread und MultiPAN entfallen. | Entscheidung, [Dongle-Max-Konzept](konzept-dongle-max.md); Notiz des Projektinhabers zu Review 4574EB2B |

### Varianten für das Panel-Netz

| Variante | Aufbau | Stand |
| --- | --- | --- |
| **(e) Dongle-AP** | Dongle per Ethernet (Zigbee, Panel-Netz) und USB-C (Strom, Zigbee-Rückfall) am CM5; AP der Werksfirmware mit Passwort je Wohnung; CM5-WLAN nur Client im Mieter-WLAN | **Empfehlung**, Bedingung: M4, M5 und M6 bestanden |
| **(a) USB-WLAN-Stick am Gateway** | Wie Fassung 3: Stick mit `hostapd`, WPA3-SAE, Schlüssel je Gerät mit MAC-Bindung, eigenes Netz ohne Routing | **Rückfall**, falls M4 oder M5 durchfällt oder M6 auch mit Zigbee am USB; Stick nicht vorab bestellen |
| **(b) MultiPAN für Zigbee und Thread** | Dongle zusätzlich als Thread-Funkteil | **entfällt**; Thread wird nicht mehr gebraucht, und die Panels haben ohnehin keinen 802.15.4-Funkteil |
| **(c) Panel-AP mit ESPHome auf dem Dongle** | Fremde Firmware auf dem ESP32 | **entfällt**, durch den Dauer-AP der Werksfirmware überholt |
| **(d) Dongle abgesetzt per PoE** | Wie (e) Zigbee über das Netz, aber ohne USB-C-Kabel und damit ohne USB-Rückfall | für das Panel-Netz ohne Belang; im Dongle-Max-Konzept nur Option für Einbauorte, die USB-C nicht erreicht |

### Technikerzugang zu den Panel-Netzen (Fassung 4b)

Der Projektinhaber möchte über den WireGuard-Tunnel des Technikers das Netz zwischen Dongle und Gateway erreichen, wenn möglich auch das zwischen Dongle und Panel. Der Vorschlag steht vollständig im [Dongle-Max-Konzept](konzept-dongle-max.md) (Abschnitt „Technikerzugang über WireGuard“) und in der Fleet-Spezifikation, hier die Folgen für die Panels:

- **Strecke Gateway–Dongle: geht.** Während einer Freigabe leitet das Gateway Verbindungen des Technikers auf die Strecke weiter, etwa zur Web-Konsole des Dongles. Den Zigbee-Port leitet es nie weiter, weil der Dongle dort nur eine Verbindung annimmt.
- **Panel-Netz: nur bei echtem Routing (M4).** Routet der Dongle, erreicht der Techniker die Panels, etwa die ESPHome-Seite eines NSPanel EU; für das NSPanel Pro wird erst ein Port freigegeben, wenn feststeht, welchen seine Fernwartung braucht. Setzt der Dongle Adressen um, ist das Panel-Netz vom Gateway aus nicht erreichbar; dann helfen nur die Protokolle von Listener und Kiosk am Gateway und der Werktisch.
- **Grenzen:** nur während einer Freigabe mit Grund und Frist und erst nach der Labormessung M10. Weil jede Wohnung dieselben Bereiche nutzt, vergibt Fleet jedem Gateway ein eigenes `/24`-Technikerfenster `T`; abgebildet werden nur die wenigen belegten Adressen: `T.2` für den Dongle und `T.16/28` für das Panel-Netz, nicht die ganze Strecke (`/16`):
  - `T.2` → Dongle `172.16.0.2`, nur dessen Web-Konsole (Port 80), nie Port 6638;
  - `T.16/28` → Panel-Netz `172.20.0.0/28` (1:1), nur deren Diagnose-Ports (ESPHome-Webseite 80, ESPHome-API 6053; beim NSPanel Pro zunächst keiner), nur bei echtem Routing und nur, wenn der DHCP-Bereich des Dongles in diesem `/28` liegt (M4);
  - alle übrigen Adressen im Fenster erreichen nichts; das Gateway selbst bleibt über seine Tunneladresse erreichbar.

  Die genaue Abbildung steht im [Dongle-Konzept](konzept-dongle-max.md), Abschnitt „Technikerzugang über WireGuard“.

**Matter-Weg für Wand-Panels, ungeprüft.** Einige Panels sind Matter-Controller (das Shelly Wall Display X2i laut Shelly: Controller und Gerät). Matter läuft künftig über das Mieter-WLAN am CM5, nicht über das Panel-Netz (dort wahrscheinlich NAT, kein mDNS). Ein Panel als Matter-Controller gehört damit ins Mieter-WLAN und ist ein anderer Anbindungsweg als MQTT oder Kiosk; er ist **nicht untersucht** und hier nicht geraten.

## Die Wand-Panels

### Kriterien

Gewichtet nach dem, was im Betrieb weh tut: Läuft es **ohne Hersteller-Cloud**, passt es in die **Unterputzdose**, wie kommt der **Strom** hin, wie aufwendig ist die **Oberfläche**, gibt es **Updates ohne Internet**, was kostet es.

### Vergleich

| | **A. Sonoff NSPanel EU** | **B. Sonoff NSPanel Pro** | **C. Shelly Wall Display X2i** | **D. ESP32-S3-Panel 480 × 480 (Guition 4848S040)** |
| --- | --- | --- | --- | --- |
| Art | Display-Schalter mit ESP32 und Relais | Android-Panel mit Zigbee-Hub | Android-Panel mit Relais-Sockel | Entwicklerplatine mit Display, ESP32-S3 |
| Display | 3,5", 480 × 320, kapazitiver Touch (Nextion) | 4,7", 750 × 1334 (Typ 120); die 86er-Fassung führt Pimoroni mit 3,95", 480 × 480 | Querformat, 1440 × 720, 5-Punkt-Touch | 4", 480 × 480, IPS, Touch GT911 |
| Preis (Richtwert) | 40–50 € (Geizhals, billiger.de, Händler) | 106 € (aio.lv), 143 € (Alza) | 157–160 € (Hornbach, heise-Preisvergleich), Hersteller-Shop rund 200 € | 20–28 USD Straßenpreis (Atomic14) |
| Anbindung an das Gateway | **MQTT** (offene Firmware), Gateway-Listener 8883 mit TLS | **Kiosk-Browser** gegen Kiosk-Listener 8443; MQTT nur über Zusatz-App | **Kiosk-Browser**; Hersteller nennt MQTT als Funktion, eigene Apps nicht belegt | **MQTT** (ESPHome), Listener 8883 |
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

Ein richtiges Android-Panel mit Zigbee-Hub. Es zeigt die vorhandene Kiosk-Ansicht, wenn ein Kiosk-Browser darauf läuft; Community-Berichte beschreiben das Aufspielen von Apps per ADB, Sonoff verweist auf einen F-Droid-Shop im Gerät. Gegenstimmen: Die Android-Quellen sind nicht offen; eine Meldung berichtet, dass ab Version 1.11.0 der ADB-Zugang gesperrt ist, und das Panel aktualisiert sich nach dem ersten WLAN-Kontakt von selbst. Im Panel-Netz ohne Internet bleibt der Stand stehen, auf dem es ankommt. Preis das Dreifache des NSPanel EU, dafür ohne Oberflächenbau.

#### C. Shelly Wall Display X2i

Android 11, Querformat, Näherungssensor, 230 V oder USB-C. Technisch am nächsten an einem „Tablett in der Wand“. Offen ist, ob sich ein eigener Kiosk-Browser installieren lässt, wie das Gerät ohne Shelly-Cloud eingerichtet wird und ob es WPA3 spricht. Preis zwischen 157 und 200 €, damit das teuerste Panel der Liste.

#### D. ESP32-S3-Panel 480 × 480 (Guition ESP32-S3-4848S040)

Kein Schalter, sondern eine Platine mit 4-Zoll-Display, ESP32-S3 und Touch, die im ESPHome-Geräteverzeichnis gelistet ist; Flashen geht per USB-C über den Web-Installer. 480 × 480 ist exakt die Größe der vorhandenen [Panel-Ansicht](self-hosting.md) (2 × N Kacheln, Rückkehr nach 45 s). Für die Bank ideal: Oberfläche als YAML, kein Windows-Editor, 25 € Einsatz. Für die Wand fehlen Gehäuse, Blende und ein Netzteilmodul in der Dose; das ist Eigenbau und ein Fall für die Elektrofachkraft. Deshalb ist es ein **Bankmuster zur Entwicklung**, kein Einbaugerät.

#### Rückfall: Tablett-Linie

Aus der ersten Fassung bleiben als Rückfall, falls kein Panel überzeugt: ein **Linux-Panel mit Waveshare-Optik** (PI5-HMI-080C, 10,1", rund 300 € mit Pi 5), ein **Android-Tablett mit Wandhalter und Fully Kiosk** (Lizenz 8,90 €, Halter 190–240 €) und, wenn ein Netzwerkkabel liegt, ein **PoE-Panel** (ALLNET PrimeOne-100, rund 351 €). Details und Quellen standen in Fassung 1 dieses Konzepts. Alle drei sind größer, teurer und weniger „Schalter in der Wand“.

### Firmware: Original oder offen?

| Frage | NSPanel EU | NSPanel Pro | Shelly X2i | ESP32-S3-Panel |
| --- | --- | --- | --- | --- |
| Läuft die Original-Firmware ohne Cloud? | Nein für Thermostat und Widgets (Sonoff-Angabe); die Einrichtung geht über die App | Teilweise: Sonoff nennt LAN-Zugriff per IP und lokale Einrichtung von Untergeräten ab 4.5.0; ob die Erstinbetriebnahme ohne Konto geht, ist unbelegt | Unbelegt | Entfällt |
| Wer liefert Updates ohne Internet? | wir: ESPHome-Abbild bauen und per OTA aufspielen | Hersteller nur über Cloud; im Panel-Netz ohne Internet bleibt der Stand stehen | wie B | wir, wie A |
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

**Labor und Pilot (Stufe 1).** Alle Beträge sind Richtwerte, nichts davon ist bestellt.

| Position | Menge | Richtpreis | Quelle oder Annahme |
| --- | ---: | ---: | --- |
| Sonoff NSPanel EU | 1 | 45 € | [Sonoff](https://sonoff.tech/products/sonoff-nspanel-smart-scene-wall-switch86-eu-type-120-type), Geizhals 42,84–50,33 € |
| ESP32-S3-Panel 480 × 480 (Guition 4848S040), Bankmuster | 1 | 25 € | [ESPHome-Geräteverzeichnis](https://devices.esphome.io/devices/Guition-ESP32-S3-4848S040), 20–28 USD Straßenpreis, Versand und Zoll extra |
| USB-UART-Adapter 3,3 V zum Flashen des NSPanel, Prüfkabel | 1 | 8 € | Schätzung |
| Patchkabel Gateway–Dongle Max, kurz | 1 | 3 € | Schätzung; der Dongle Max ist schon bestellt (Karte 4366C90C) |
| **Summe Stufe 1** | | **ca. 80 €** | ohne Versand, Netzteil und Einbau; der USB-WLAN-Stick (Rückfall (a)) wird nur gekauft, wenn M4 oder M5 durchfällt oder M6 auch mit Zigbee am USB |

**Zum Vergleich dazu (Stufe 1b):** ein NSPanel Pro für 106–143 € (Summe dann ca. 190–225 €), optional ein Shelly Wall Display X2i für 157–200 € (Summe dann ca. 345–425 €). Die Android-Panels beantworten die Frage nach dem Kiosk-Browser und der Cloud-Einrichtung; sie sind kein Muss.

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

**Zugriff.** Der zweite Mosquitto-Listener hört nur auf der Adresse des Gateways auf der Strecke zum Dongle (`172.16.0.1`). Je Panel gibt es ein Konto mit Leserecht auf die gewählten Räume und Schreibrecht nur auf diese drei Befehle. Das ist die „Sperre für Einstellungen“ der Karte: Das Panel kann gar nichts anderes schreiben. Weil sich alle Panels einer Wohnung ein WLAN-Passwort teilen, läuft der Listener ab dem Pilot mit **TLS** und eigener Zertifizierungsstelle (ESPHome kennt sie, Port 8883); der Klartext-Port der Fassung 3 setzte einen Schlüssel je Gerät voraus, den der Dongle-AP nicht bietet.

**Raumnamen.** Die Zustandsthemen tragen keine Namen. Zwei Wege: die vorhandene Home-Assistant-Discovery auswerten (`homeassistant/climate/thermoctl_zone_<id>/config`; ob sie ohne die Home-Assistant-Integration erscheint, ist zu prüfen) oder, nach dem Muster von `<präfix>/matter/config`, eine kleine **retained Konfigurationsnachricht** `thermoctl/panel/<kennung>/config` mit Raumliste und Namen. Empfehlung: die zweite, weil sie nicht an Home Assistant hängt; sie ist die einzige kleine Neuentwicklung auf thermoctl-Seite, dafür mit Test.

### Weg 2: Kiosk-Browser für Android-Panels

Die Kiosk-Ansicht existiert: `GET /kiosk/<token>` setzt ein Cookie und leitet auf `/app/kiosk`, die Daten kommen über `/kiosk-api`. Der Zugang ist ein Token mit enger Rechteliste (Räume sehen, Sollwert anpassen, Boost, Übersteuerung aufheben), das ein Administrator je Gerät und Raumauswahl ausstellt und jederzeit widerruft. Das Cookie ist ohne `secure`-Flag gesetzt (Standard `secure_cookies = false`). Fassung 4 empfiehlt für den Kiosk-Listener im Panel-Netz trotzdem TLS mit eigener Zertifizierungsstelle, weil sich die Panels einer Wohnung das WLAN-Passwort teilen; ob der Kiosk-Browser der Zertifizierungsstelle vertraut, prüft Labortest L5.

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

1. **MQTT-Listener und Konten.** Der zweite Listener mit TLS auf der Adresse des Gateways zur Strecke zum Dongle, ein Konto samt Rechtedatei je Panel, erzeugt aus der Raumauswahl. Kein Eingriff in die Regelung.
2. **Panel-Netz am Gateway.** Feste Adresse auf eth0, lokaler DNS auf der Strecke, Firewall (nur MQTT-Listener und Kiosk-Port), Weiterleitung ins Internet je Wohnung (Vorgabe aus), eigene Zertifizierungsstelle für TLS. Den Access Point selbst richtet die Werkseinrichtung des Dongles ein (Fleet-Spezifikation); das Gateway verwaltet nur WLAN-Passwort und Konsolen-Passwort als Gerätegeheimnisse. Passwörter gehören nicht in Logs und nicht ins Repository.
3. **Seite „Wand-Panels“.** Kopplung, Liste, Entfernen; Konfigurationspaket für ESP32-Panels, QR-Codes für Android-Panels; Recht wie beim Ausstellen von Kiosk-Zugängen.
4. **Konfigurationsnachricht `panel/<kennung>/config`** (nur ESP32-Weg), mit Test.
5. **ESPHome-Vorlage für das Panel** (ohne Zugangsdaten; die kommen aus dem Konfigurationspaket) und die Nextion-Oberfläche für den NSPanel EU; für das ESP32-S3-Panel die LVGL-Fassung.
6. **Kiosk-Listener und Leerlauf-Signal** (nur Android-Weg): Pfadliste `/kiosk`, `/kiosk-api`, statische Dateien, `/healthz`, alles andere 404; mit Test gegen die echte Routentabelle.

Keiner dieser Schritte berührt die Regellogik. Die Rechtegrenzen des Kiosk-Tokens und des Brokers bleiben die einzige Sperre.

## Tests vor jeder Zusage: Labor und Pilot

Was am Dongle und am Gateway gemessen wird (M1 bis M10), steht mit Aufbau, Dauer, Erfolgskriterium und Ort nur im Messplan des [Dongle-Konzepts](konzept-dongle-max.md); die Ortsangaben hier sind dieselben wie in dessen Spalte „Wo“. Hier steht nur, welche dieser Messungen die Panels betreffen und was die Panels zusätzlich prüfen.

**Labor, Vorbedingung für das erste Panel in einer Wohnung:** M4 (ob der Dongle TCP zum Gateway routet oder umsetzt und die Firewall-Regel der Strecke greift, ob sich der Bereich `172.20.0.0/28` einstellen lässt; ICMP-Routing ist gesehen), M5 (was das Panel-Netz erreicht) und M6 (Zigbee über Ethernet bleibt neben dem AP unter Last stabil, Wechsel auf USB ohne Handgriff). Als Panel dient dabei ein NSPanel EU. Fällt M4 oder M5 durch, gilt Rückfall (a), siehe unten; fällt M6 über Ethernet durch, läuft Zigbee über USB. **Labor, Vorbedingung für den Technikerzugang:** M10.

**Labor, vor der Wahl des Pilotgeräts** (Werktisch; keine Vorbedingung im Sinne der Messbedingung, entscheidet aber, welches Gerät in den Pilot geht):

- **L1 ESPHome auf dem NSPanel EU:** WLAN, MQTT-Verbindung zum Listener, Anzeige von Ist und Soll aus den Zustandsthemen, Plus/Minus erzeugt `temporary_setpoint`, Boost und „Übersteuerung aufheben“ wirken wie in der Oberfläche; Ausfall des Brokers und Wiederverbindung.
- **L2 Rechte am Broker:** Das Panel-Konto kann in fremden Räumen weder lesen noch schreiben, nicht an `zigbee2mqtt/#` und nicht an `homeassistant/#`.
- **L3 NSPanel Pro:** Läuft die Erstinbetriebnahme ohne Sonoff-Konto? Lässt sich ein Kiosk-Browser per F-Droid oder ADB installieren, mit der Firmware, die das Gerät mitbringt? Bleibt es im Dongle-WLAN stabil, auch ohne Internet?
- **L4 Einrichtung per Bluetooth:** Nimmt ESPHome auf dem NSPanel die Netzdaten per Improv vom Telefon sauber entgegen?
- **L5 Zertifikat im Kiosk-Browser:** Vertraut der Kiosk-Browser des Android-Panels der eigenen Zertifizierungsstelle? Wenn nicht, Rückfall auf den Kiosk-Port ohne TLS wie in Fassung 3.
- **L6 Flash-Verschlüsselung des ESP32:** Funktioniert sie auf dem NSPanel, und laufen ESPHome-Updates danach weiter?
- **L7 „Gerät entfernen“:** Konto bzw. Kiosk-Token sind weg, das Panel kommt noch ins WLAN, zeigt aber keinen Zustand mehr. Wechsel des WLAN-Passworts: alle Panels der Wohnung sind danach wieder verbunden.
- **L8 Anzeige und Dauerbetrieb:** Anzeige aus und Aufwachen bei Berührung, Dauerbetrieb eine Woche am Werktisch.

**Pilot, keine Vorbedingung:** M1 (Werkseinrichtung des Dongles, kein offener Hotspot nach Stromausfall), M7 (Funk nebeneinander) und M8 (USB-Strom) aus dem [Messplan des Dongle-Max-Konzepts](konzept-dongle-max.md). Bei M7 zeigt sich auch, ob der AP drei Panels und einen Laptop gleichzeitig trägt; eine Herstellerangabe dazu fehlt. Dazu prüfen die Panels im Pilot:

- **P1 Einbau:** Passt das Gerät in die echte Dose der Wohnung (Schraubabstand, Tiefe), und liegt dort ein Neutralleiter?
- **P2 Kaltstart:** Gateway, Panel und Mieter-Router in allen Reihenfolgen.
- **P3 Reichweite:** Dongle-WLAN durch die Wände vom Einbauort aus, Dongle außen am Kasten.

**Rückfall (a) nur bei Bedarf:** Fällt M4 oder M5 durch (oder M6 auch mit Zigbee am USB), wird im Labor der USB-WLAN-Stick mit MT7921AU als AP auf 2,4 GHz mit WPA3-SAE und Schlüssel je Gerät geprüft, wie es Fassung 3 vorsah.

## Offene Entscheidungen

Die drei ersten Fragen hat der Projektinhaber im Review der Tablett-Fassung gestellt bekommen. Frage 2 ist mit seiner Entscheidung zum Dongle-AP (Review 26FC3E4D) beantwortet; die übrigen sind **noch nicht beantwortet**, hier nicht geraten und nur mit Empfehlung versehen.

| # | Frage | Stand | Empfehlung |
| --- | --- | --- | --- |
| 1 | Lässt sich ein Netzwerkkabel zum Einbauort legen? | **unbeantwortet** | Für die Panel-Linie unerheblich: Keines der vier Panels hat Ethernet. Nur der Rückfall (PoE-Tablett) würde davon abhängen. Nicht darauf warten. Das Patchkabel zwischen Gateway und Dongle Max ist ein **anderes** Kabel und liegt im Kasten bzw. direkt daneben. |
| 2 | Zweites Funkmodul (USB-WLAN-Stick) für den Access Point? | **beantwortet** durch den Projektinhaber im Review 26FC3E4D (4.12.2026): Dongle-AP statt Stick | Kein Stick. Panels ins WLAN des Dongle Max; der Stick bleibt Rückfall, falls M4 oder M5 durchfällt oder M6 auch am USB, und wird nicht vorab bestellt. Fassung 4 ist grundsätzlich gewählt (Review 4574EB2B, mit den Änderungen der Fassung 4b). |
| 3 | Welches Gerät für den Pilot? | **unbeantwortet** | NSPanel EU mit ESPHome über MQTT; dazu ein ESP32-S3-Panel als Bankmuster. NSPanel Pro zum Vergleich, wenn der Eigenbau der Oberfläche nicht gewünscht ist. |
| 4 | Ist offene Firmware auf den Panels in Ordnung (Flashen, Gewährleistung, eigene Updates)? | neu | Ja; sonst bleibt nur das Android-Panel mit ungeklärtem Kiosk-Weg. |
| 5 | Liegt in der Schalterdose ein Neutralleiter, und darf eine Elektrofachkraft sie anfassen? | neu | Vor jeder Bestellung klären; ohne ihn entfallen NSPanel EU und Pro. |

## Quellen

- Panels: [Sonoff NSPanel EU](https://sonoff.tech/products/sonoff-nspanel-smart-scene-wall-switch86-eu-type-120-type), [NSPanel-Dokumentation](https://sonoff.tech/product-document/central-control-panel-doc/nspanel-doc/), [Sonoff NSPanel Pro](https://sonoff.tech/products/sonoff-nspanel-pro-smart-home-control-panel-120-type), [NSPanel Pro 120, Dokumentation](https://sonoff.tech/product-document/central-control-panel-doc/nspanel-pro-120-doc/), [NSPanel Pro bei Pimoroni](https://shop.pimoroni.com/en-eu/products/nspanel-pro-smart-home-control-panel), [Shelly Wall Display X2i](https://www.shelly.com/de/products/shelly-wall-display-x2i), [Shelly-Datenblatt X2i](https://www.shelly.com/blogs/documentation/shelly-wall-display-x2i), [Guition ESP32-S3-4848S040 im ESPHome-Verzeichnis](https://devices.esphome.io/devices/Guition-ESP32-S3-4848S040), [Atomic14 zur Platine](https://www.atomic14.com/esp32/boards/guition-4848s040/)
- Preise: [Geizhals NSPanel EU](https://geizhals.at/sonoff-nspanel-a2702970.html), [billiger.de](https://www.billiger.de/pricelist/3996190132-sonoff-nspanel-smart-scene-wall-switch-schaltaktor-mit-display-und-touchpanel-wifi-wandschalter), [aio.lv NSPanel Pro](https://aio.lv/en/product--sonoff-nspanel120pb--11358940.md), [Alza NSPanel Pro](https://m.alza.at/sonoff-nspanel-pro-smart-home-control-panel-120-type-gray-d13208541.htm), [Hornbach Shelly X2i](https://www.hornbach.de/p/shelly-wall-display-x2i-schwarz/12798084/), [heise-Preisvergleich Shelly X2i](https://preisvergleich.heise.de/shelly-wall-display-x2i-silber-a3688368.html)
- Offene Firmware: [Blakadder: Hacking the NSPanel](https://blakadder.com/nspanel-hacking/), [Blakadder: Vorlage NSPanel](https://templates.blakadder.com/sonoff_NSPanel.html), [NSPanel-Easy](https://github.com/edwardtfn/NSPanel-Easy), [Blakadder: Apps auf den NSPanel Pro](https://blakadder.com/nspanel-pro-sideload/), [NSPanel Pro Tools](https://github.com/seaky/nspanel_pro_tools_apk), [Sonoff: Versionshinweise und FAQ zum NSPanel Pro](https://sonoff.tech/en-de/blogs/news/sonoff-nspanel-pro-version-update-information-and-faq), [Home-Assistant-Forum: Apps auf dem NSPanel Pro](https://community.home-assistant.io/t/nspanel-pro-custom-android-apps-working/459563/129)
- Dongle Max: [Web-Konsole (AP Settings, Internet Connection, Ethernet-Einstellungen, Kanal, IP Whitelist, Neustarts)](https://dongle.sonoff.tech/guide/dongle-m/web_console/), [Hardware-Datenblatt Dongle-M](https://dongle.sonoff.tech/guide/dongle-m/hardware-specification-dongle-m/), [Stromversorgung, Verbindung und Hotspot](https://dongle.sonoff.tech/guide/dongle-m/power_supply_and_connection/), [Erste Einrichtung der Web-Konsole](https://dongle.sonoff.tech/guide/dongle-m/web_console_first_time_setup/), [Erste Schritte und Firmware-Übersicht](https://dongle.sonoff.tech/guide/dongle-m/donglem-getting-started/), [ESPHome auf dem Dongle-M](https://dongle.sonoff.tech/guide/dongle-m/running-esphome-firmware-on-dongle-m/), [Anbindung an Zigbee2MQTT](https://dongle.sonoff.tech/guide/dongle-m/donglem_connecting_to_zigbee2mqtt/), [Sonoff Produktseite](https://sonoff.tech/en-it/products/sonoff-dongle-max-zigbee-thread-poe-dongle-dongle-m), [CNX Software, Vorstellung](https://www.cnx-software.com/2025/09/17/sonoff-dongle-max-dongle-m-poe-based-zigbee-thread-gateway-esp32-mg24/), [CNX Software, Test](https://www.cnx-software.com/2026/01/27/sonoff-dongle-max-dongle-m-review-a-zigbee-thread-poe-usb-and-wifi-adapter-tested-with-home-assistant/), [ESPHome: WLAN-Komponente (Dauer-AP, WISP)](https://esphome.io/components/wifi/), [Shelly: Matter-Update Wall Display](https://www.shelly.com/blogs/media-kit/matter-update-wall-display-ifa-2026)
- Weiterleitung auf dem ESP32: [ESP-IDF lwIP (NAPT)](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-guides/lwip.html); Bewertung, Adressen und Messplan M1 bis M10 im [Dongle-Max-Konzept](konzept-dongle-max.md)
- WLAN und Zigbee: [ESP-IDF: WPA3 und WLAN-Sicherheit](https://docs.espressif.com/projects/esp-idf/en/stable/api-guides/wifi-security.html), [Espressif: Funk-Koexistenz](https://docs.espressif.com/projects/esp-idf/en/v5.5.6/esp32/api-guides/coexist.html)
- Broadcom-Chip des Pi, WPA3-SAE im AP-Betrieb: [hostap-Liste: SAE auf dem Pi](https://lists.infradead.org/pipermail/hostap/2024-July/042783.html), [OpenWrt: Pi 4 und WPA3-hostapd](https://forum.openwrt.org/t/raspberry-pi-4-wpa3-hostapd/158805), [Firmware-Absturz bei gleichzeitigem Client und AP](https://github.com/raspberrypi/linux/issues/7092)
- Rückfall (a), MT7921AU als WPA3-Access-Point: [Framework-Forum](https://community.frame.work/t/mainboard-as-internet-router-wireless-ap-nas-project/18272/39), [USB-WiFi-Projekt](https://github.com/morrownr/USB-WiFi/issues/384), [OpenWrt: MT7921U-AP-Abstürze](https://forum.openwrt.org/t/mt7921u-ap-mode-crashes-on-23-05-0/175472)
- hostapd, Schlüssel je Gerät: [OpenWrt-Commit zu SAE je Station](https://git.openwrt.org/4cc1da1e44c28aa153956e179f28b8ee38dc3ac6), [hostap-Liste zum Platzhalter](https://lists.infradead.org/pipermail/hostap/2024-January/042297.html), [Zugriffskontrolle bei gemischtem WPA2/WPA3](https://lists.infradead.org/pipermail/hostap/2025-January/043243.html)
- WLAN-QR-Code mit WPA3: [Android Easy Connect](https://source.android.com/docs/core/connect/wifi-easy-connect), [Aufbau des Codes und Eigenheiten von Android](https://stevetech-me.pages.dev/posts/wifi-qr-codes-are-broken)
- Rückfall Tablett-Linie: [Waveshare PI5-HMI-080C](https://waveshare.com/product/displays/lcd-oled/pi5-hmi-080c.htm), [Displine](https://displine.de/collections/companion-wall-companion-wall-2-0), [ALLNET PrimeOne-100 bei Lieske](https://industry-electronics.com/allnet/primeone-100-touch-display-tablet-10-inch-poe-4gb-16gb-rk3568-android-13-lieske_2026999.htm), [Fully Kiosk Browser](https://www.fully-kiosk.com/)
