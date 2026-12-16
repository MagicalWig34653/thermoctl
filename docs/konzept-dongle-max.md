# Konzept: Dongle Max als Access Point für die Wand-Panels und Zigbee über Ethernet

Planungsstand 13.12.2026 (Karte 71B7A377, nachgezogen mit Karte 5EEFBAB1). **Nur Konzept, nichts
bestellt, kein Eingriff an Live-Geräten.** Dieses Dokument ersetzt den Abschnitt „Dongle Max“ des
alten [Gateway-Konzepts](konzept-hardware.md) (überholt seit 4.12.2026; gültig ist das
Wohnungs-Gateway in thermoctl-fleet). Es war nur auf dem Branch `docs/dongle-max-konzept` und ist jetzt auf
`main`, weil [konzept-wandtablet.md](konzept-wandtablet.md) und die Fleet-Spezifikation 19.3 den
Messplan hier voraussetzen. Gegenüber dem Branch-Stand gilt neu (**die PDF „NEUESTE-FASSUNG-…-r7“ vom 5.12.2026 an Karte 71B7A377 ist damit überholt:** sie nennt `/16` und die Technikerfenster `T.128` bis `T.254`):

- **Panel-Netz `/28` statt `/16`** (Lino, 5.12.2026 abends, Kommentar 4179FB36 an Karte 5E4E7658): `172.20.0.0/28` für eine
  Handvoll Panels; die Strecke Gateway–Dongle bleibt `172.16.0.0/16`. Das Technikerfenster bildet das
  `/28` als `T.16/28` ab.
- **Routing per ICMP gesehen** (Lino, 5.12.2026): M4 misst nur noch TCP (MQTT, HTTP) und die Firewall.
- **Firewall der Netzwerkbuchse steht im Image** (13.12.2026, Sicherheitsprüfung im Gateway-Konzept,
  thermoctl-fleet `docs/konzept-wohnungs-gateway.md` Abschnitt 14).
- **WireGuard direkt vom Dongle an Fleet** (Option, Lino, 5.12.2026) ist am 16.12.2026 gegen das
  Technikerfenster abgewogen (Karte 888FABCF, [unten](#wireguard-direkt-am-dongle-oder-technikerfenster-stand-16122026)):
  Empfehlung Technikerfenster, der WireGuard-Client des Dongles bleibt leer. Die Panel-Wahl (NSPanel EU oder
  Waveshare) steht im Wand-Panel-Konzept.


Anlass sind zwei Hinweise von Lino. Am 3.12.2026: Der Dongle Max mit zwei Antennen könne Zigbee und Thread gleichzeitig sowie WLAN-Client und Access Point gleichzeitig. Am 4.12.2026 im Review 26FC3E4D: „Doch dauer AP gibt es. Ich kann SSID, Passwort und Internet Access konfigurieren. Ich hatte als Idee dann an das WLAN vom Dongle-M das Panel kommt und darüber ggf. Internet bekommt und zum Gateway kommt (müsste untersucht werden ob die Adressbereiche geroutet werden). Der Dongle hängt dann per Ethernet und USB C am Gateway. Das Onboard WLAN des CM5 kann dann für das optionale Mieter WLAN und Matter over WLAN genutzt werden. Thread wird ja dann nicht mehr gebraucht und somit kann der Chip sich komplett auf Zigbee konzentrieren.“

Am 5.12.2026 zur Fassung 4 des Wand-Panel-Konzepts (Review 4574EB2B, Änderungen gewünscht): „Fassung 4, aber ich würde Zigbee auch über Ethernet statt USB laufen lassen. So kann der Dongle vielleicht weniger die Stromsparmodi des CM5 stören. Rückfall auf USB aber bitte einplanen. Und das Netz zwischen Dongle und Gateway (und Dongle und Panel) hätte ich gerne als Klasse B Netz. Frage ist noch offen ob von dem AP des Dongles zum Gateway geroutet wird. Und ich hätte über den Techniker WireGuard Trunnel auch gerne Zugriff auf das Netz zwischen Dongle und Gateway und wenn möglich auch auf das zwischen Dongle und Panel.“ Dieser Abschnitt setzt das um: Zigbee über Ethernet mit USB als Rückfall, beide Netze aus dem privaten Klasse-B-Bereich, Routing weiter offen (M4), Technikerzugang unten.

**Korrektur zur Fassung vom 3.12.2026:** Dort stand, die Werksfirmware nutze den Access Point nur zur Einrichtung, ein Dauer-AP gehe nur mit fremder Firmware. Das war falsch. Die Web-Konsole hat unter „Network Settings“ die „AP Settings“ mit AP an/aus, „Internet Connection“ und Passwort. Dieser Abschnitt bewertet deshalb Linos Vorschlag als Variante (e) „Dongle-AP fürs Panel“ und ersetzt die Empfehlung vom 3.12. Er ändert keine Bestellung. Bestellt ist seit dem 2.12. ein CM5 (CM5102064) mit CM5-IO-WIRELESS-BASE, ein Dongle Max und vorerst kein LTE-Modul (Karte 4366C90C). Der zweite USB-WLAN-Stick war zurückgestellt und wird mit dieser Fassung nicht mehr gebraucht. Die Stückliste steht im Wohnungs-Gateway-Konzept in thermoctl-fleet; die im überholten [konzept-hardware.md](konzept-hardware.md) zeigt noch den Planungsstand vom 30.11.

![Pilotaufbau, Fassung 5.12.2026: Panels im WLAN des Dongles, Zigbee und Panel-Netz über Ethernet, USB-C für Strom und Zigbee-Rückfall, CM5-WLAN im Mieter-WLAN](bilder/dongle-max/panel-netz.svg)

![Dongle Max: zwei Chips, zwei Antennen, drei Anschlüsse](bilder/dongle-max/aufbau.svg)

## Was der Dongle Max kann

| Merkmal | Befund | Beleg |
| --- | --- | --- |
| Chips | **EFR32MG24** (Zigbee/Thread, ein 802.15.4-Funkteil), **ESP32-D0WDR2-V3** (WLAN 2,4 GHz und Bluetooth), USB-Seriell-Wandler CP2102N | SONOFF Hardware-Spezifikation |
| Zwei Antennen | Je eine pro Chip: eine für WLAN, eine für Zigbee/Thread. Das sind **zwei getrennte Funkteile**. Einen zweiten 802.15.4-Funkteil hat der Dongle nicht. | SONOFF, CNX Software |
| Anschlüsse | USB-C (5 V, 1 A), RJ45 mit PoE (48 V), WLAN-Client. Ethernet hat Vorrang vor WLAN. USB-C und Ethernet zugleich ist ein beschriebener Aufbau: Die Web-Konsole braucht auch im USB-Betrieb Ethernet oder WLAN. | SONOFF Stromversorgung und Web-Konsole |
| **Access Point der Werksfirmware** | Beim ersten Start offen für die Einrichtung (`SONOFF_Dongle-M_XXXX`, erste Verbindung ohne Passwort, ohne Verbindung nach 10 Minuten aus). Danach in der Web-Konsole unter „AP Settings“ **dauerhaft an oder aus**. **„Internet Connection“**: Hat der Dongle selbst Internet, kommen die Geräte im Dongle-WLAN darüber ins Netz. SONOFF schreibt dazu, der Dongle erweitere damit die Abdeckung für IoT-Geräte, Telefone und Tablets mit viel Verkehr seien nicht empfohlen. **„AP Information“**: SSID ansehen, Passwort ändern. Lino kann laut Review auch die SSID ändern; die Doku (Stand 12.9.2025) nennt nur das Ansehen. | SONOFF Web-Konsole, Stromversorgung; Lino 4.12.2026 |
| WLAN-Kanal | Hängt der Dongle am Ethernet, wählt er den WLAN-Kanal selbst so, dass er Zigbee ausweicht. Hängt er als Client an einem Router, bestimmt der Router den Kanal. | SONOFF Web-Konsole, „Channel Energy Scan“ |
| Nicht dokumentiert | Verschlüsselungsart des AP (WPA2 oder WPA3), Zahl der Teilnehmer, Sendeleistung, Adressbereich des Dongle-WLANs, ob die Weiterleitung Adressen umsetzt (NAT) oder routet (ICMP ist gesehen, TCP nicht) | eigene Messung M4 |
| Netzwerk-Einstellungen | Ethernet und WLAN je mit DHCP, fester Adresse („Manual Input“) oder „Smart IP“. „IP Whitelist“ lässt Verbindungen zum Zigbee-Port nur von eingetragenen Z2M/ZHA-Adressen zu. | SONOFF Web-Konsole |
| Zigbee über das Netz | Zigbee2MQTT verbindet sich per TCP mit dem Zigbee-Port 6638 (`tcp://<Adresse>:6638`, Adapter `ember`), über Ethernet oder WLAN. Nach Nutzerberichten nimmt der Port nur eine Verbindung zugleich an; ein Nutzer berichtet einen Abbruch nach etwa 10 Stunden, der einen Neustart brauchte. Ob Zigbee über Ethernet und der Dauer-AP mit „Internet Connection“ zugleich stabil laufen, ist nicht dokumentiert. | SONOFF Produktseite, CNX-Test 1/2026, Home-Assistant-Forum; eigene Messung M6 |
| Firmware-Modi des MG24 | Zigbee-Koordinator, Zigbee-Router, Thread-RCP, laut SONOFF-Antworten auch MultiPAN. Es läuft immer nur ein Modus. | SONOFF Web-Konsole, SONOFF-Blog |
| Updates | „Check for Updates“ (stabil/beta) und **„Automatic Updates“ um Mitternacht** | SONOFF Web-Konsole, Flash-Anleitung |

## Variante (e): Dongle-AP fürs Panel

**Aufbau, wie Lino ihn vorschlägt:**

- Der Dongle hängt mit zwei Kabeln am CM5. **Ethernet** ist eine Punkt-zu-Punkt-Strecke, nie das Mieter-LAN, und trägt **Zigbee** (Zigbee2MQTT per TCP auf Port 6638) und das **Panel-Netz**. **USB-C** liefert Strom (das CM5-IO-WIRELESS-BASE hat kein PoE) und ist der **Rückfall für Zigbee**: seriell über USB wie in Variante (a). PoE und Injektor entfallen. Stand 5.12.2026 nach Linos Notiz zu Review 4574EB2B; vorher lief Zigbee über USB.
- Der ESP32 des Dongles spannt das **Panel-WLAN** auf: AP dauerhaft an, eigenes Passwort je Wohnung, „Internet Connection“ an.
- Der MG24 bleibt **nur Zigbee-Koordinator**, der offizielle und von Zigbee2MQTT empfohlene Modus. Thread entfällt (unten).
- Das **eingebaute WLAN des CM5** ist nur noch Client im optionalen Mieter-WLAN. Darüber laufen der Ersatzweg zu Fleet, Matter over WLAN und Apple/Google Home. Das CM5 spannt keinen eigenen AP mehr auf, und der zweite USB-WLAN-Stick (ALFA AWUS036ACM, 50,19 €) entfällt.

**Zigbee über Ethernet, USB als Rückfall.** Linos Grund: Ohne Zigbee am USB stört der Dongle die Stromsparmodi des CM5 weniger (USB-Energiesparen kann serielle Adapter trennen). Das ist plausibel, aber ungemessen. Der Preis: Der ESP32 des Dongles steht jetzt in der Regelkette, er übersetzt zwischen TCP und dem Funkchip. Genau deshalb lief Zigbee in den Fassungen davor bewusst über USB. M6 prüft Zigbee über Ethernet neben dem Dauer-AP unter Last, mit Neustart des ESP32 und gezogenem Kabel.

- Zigbee2MQTT bekommt als Port `tcp://172.16.0.2:6638`. Die „IP Whitelist“ des Dongles lässt nur `172.16.0.1` (das CM5) an den Zigbee-Port. Weil der Port nur eine Verbindung annimmt, darf nichts anderes ihn belegen, auch kein Technikerzugang (unten).
- **Rückfall auf USB:** Das USB-C-Kabel steckt ohnehin. Der Wechsel heißt: Zigbee2MQTT auf den seriellen USB-Pfad (`/dev/serial/by-id/…`) stellen und neu starten, per Fleet-Befehl, ohne Handgriff vor Ort. Ob der Dongle dafür in der Konsole umgestellt werden muss, dokumentiert M6. Der Koordinator, das Zigbee-Netz und seine Geräte bleiben dieselben.
- Fällt die Strecke aus, greift dieselbe Sensorausfall-Regel wie bei einem gezogenen Stick, und der Agent meldet die Unterbrechung an Fleet.

**Werden die Adressbereiche geroutet?** Das ist weiter Linos offene Frage, und sie lässt sich aus den Unterlagen nicht abschließend beantworten.

- **Belegt:** Mit „Internet Connection“ reicht der Dongle den Verkehr seiner WLAN-Teilnehmer an seinen Uplink weiter. Ethernet hat Vorrang, der Uplink ist also die Strecke zum CM5.
- **Routing vom AP ins Netz ist für ICMP gesehen (Lino, 5.12.2026), TCP und Firewall nicht.** Lino hat beobachtet, dass der AP des Dongles ICMP aus dem Panel-WLAN in ein anderes Netz weiterreicht; ob er dabei routet oder Adressen umsetzt, zeigt erst ein Mitschnitt. Der Netzwerkstapel des ESP32 (ESP-IDF, lwIP) bringt Adress- und Portumsetzung (NAPT) mit, und ESPHomes vergleichbarer Modus `ap_mode: wisp` leitet per NAT. SONOFF nennt die Technik nicht. Messung M4 beschränkt sich deshalb auf das, was noch offen ist: TCP (MQTT, HTTP) und die Firewall-Regeln des Gateways (Abschnitt 14 des Gateway-Konzepts in thermoctl-fleet, nur die Schnittstelle `eth0`, nur TCP 8883 und 8443, nur von Dongle und Panel-Netz). Kommt der Verkehr mit der Adresse des Dongles an, ist es NAT.
- **Ebenfalls offen:** ob der Dongle nur weiterleitet, solange er selbst Internet sieht. SONOFF schreibt „nachdem das Gerät mit dem Internet verbunden ist“. ESPHomes WISP startet erst, wenn der Uplink eine Adresse und DNS-Server hat. Deshalb beantwortet das CM5 auf der Strecke DNS-Anfragen selbst (lokaler DNS-Dienst), und M4 prüft die Weiterleitung mit getrenntem LTE und Mieter-WLAN.

**Der Entwurf trägt in beiden Fällen**, weil jede Verbindung vom Panel ausgeht:

| Weg | Bei NAT | Bei echtem Routing |
| --- | --- | --- |
| Panel → Gateway (MQTT-Listener für ESP32-Panels, Kiosk für Android-Panels) | geht. Das CM5 sieht alle Panels unter der Adresse des Dongles. | geht. Das CM5 braucht eine feste Route `172.20.0.0/28` über `172.16.0.2`. |
| Techniker über WireGuard → Panel | geht nicht | geht (unten) |
| Gateway → Panel (ESPHome-API, OTA-Push, Diagnose) | geht nicht. Panels holen Updates selbst (ESPHome-OTA per `http_request`) oder bekommen sie am Werktisch. | geht |
| Matter, mDNS, IPv6-Link-Local über das Panel-Netz | geht nicht | nicht vorgesehen |
| Panel → Internet | Der Dongle leitet weiter, das CM5 entscheidet. Weiterleitung von eth0 nach LTE oder Mieter-WLAN ist je Wohnung eine Einstellung, Vorgabe aus. Bei NAT gilt sie für alle Panels einer Wohnung gemeinsam. ESPHome-Panels brauchen kein Internet, ein NSPanel Pro vielleicht für Updates. | dasselbe, aber je Panel filterbar |

**Adressen: beide Netze Klasse B (Linos Wunsch 5.12.2026), das Panel-Netz als `/28` (Lino 5.12.2026 abends: „eine Handvoll Panels braucht kein `/16`“).** Beide Netze kommen aus dem privaten Klasse-B-Bereich `172.16.0.0/12`; die Strecke ist ein `/16`, das Panel-Netz ein `/28` mit 14 Adressen:

| Netz | Bereich | Adressen |
| --- | --- | --- |
| Strecke Gateway–Dongle (Ethernet) | `172.16.0.0/16` | CM5 `172.16.0.1`, Dongle `172.16.0.2` per „Manual Input“, Gateway und DNS des Dongles ist das CM5. Kein DHCP-Server auf eth0. |
| Panel-Netz (Dongle-WLAN) | Ziel `172.20.0.0/28` | Ob sich der Adressbereich des AP einstellen lässt, ist nicht dokumentiert; M4 dokumentiert es. Geht es nicht, bleibt der feste Bereich des Dongles. Das ist dann eine Abweichung von Linos Wunsch und kommt mit dem M4-Ergebnis zu ihm. |

Die beiden Netze dürfen sich nicht überschneiden, auch nicht mit Dockers Netzen auf dem Gateway: Docker vergibt sonst Bereiche aus `172.17.0.0`–`172.31.0.0`. Das Gateway-Abbild legt deshalb Dockers Adresspool außerhalb von `172.16.0.0/12` (`default-address-pools`, Fleet-Spezifikation 19.3). Heimrouter nutzen den Klasse-B-Bereich selten. Überschneidet das Mieter-WLAN trotzdem eines der Netze, meldet der Agent das bei der Einrichtung. Bei NAT stört es nicht, weil die Panels nur `172.16.0.1` ansprechen. Bei echtem Routing muss das Panel-Netz vom Mieter-WLAN getrennt sein (M4).

**Firewall auf eth0.** Vom Dongle her nimmt das CM5 nur den MQTT-Listener für Panels und den Kiosk-Port an. Kein SSH, keine REST-API, kein MCP, keine Verwaltungsoberfläche. Zum Dongle hin baut das CM5 die Zigbee-Verbindung (Port 6638) selbst auf. Die Zuordnung je Panel liegt auf Anwendungsebene: eigenes Broker-Konto je ESP32-Panel, eigenes Kiosk-Token je Android-Panel ([Wand-Panel-Konzept](konzept-wandtablet.md), Karte 5E4E7658).

**Anschluss am CM5.** Das CM5-IO-WIRELESS-BASE hat einen RJ45 (Gigabit), einen USB-3.2-A, zwei USB-2.0-A, einen USB-Steckverbinder auf der Platine und einen M.2-B-Steckplatz für LTE (Waveshare). Der Dongle belegt einen USB-2.0-A (Strom und Zigbee-Rückfall, seriell) und den RJ45. Damit ist der bisher geplante Ethernet-Servicezugang belegt. Servicezugang vor Ort bleibt USB-C mit serieller Konsole ([Gateway-Updates](konzept-gateway-updates.md)). Wer vor Ort Ethernet braucht, steckt einen USB-Ethernet-Adapter an. Der gehört zum Werkzeug des Technikers, nicht zur Wohnung. Der Dongle sitzt wie bisher außerhalb des Metallkastens; nach außen führen jetzt ein USB-C-Kabel und ein Patchkabel. Mit Dauer-AP zieht der ESP32 mehr Strom als im Ruhebetrieb, SONOFF nennt 5 V/1 A als Versorgung. Ob der USB-2.0-Port das neben einem späteren LTE-Modul trägt, misst M8.

**CM5-WLAN für Mieter-WLAN und Matter over WLAN.** Der Funkchip des CM5 hat einen Funkteil. In der alten Planung hätte er Access Point und Client zugleich sein müssen, auf einem gemeinsamen Kanal, den der Router des Mieters bestimmt; deshalb war der zweite Stick vorgesehen. Jetzt ist er nur Client. Matter over WLAN braucht IPv6 und mDNS im selben Netz wie die Geräte, also im Mieter-WLAN. Das Dongle-WLAN taugt dafür nicht (NAT, kein mDNS über die Strecke). Fällt das Mieter-WLAN aus, sind Matter-WLAN-Geräte und Apple/Google Home weg. Zigbee-Regelung und Panels laufen weiter, denn die Panels hängen nur am Dongle. Das entspricht dem bisherigen Konzept: Matter-over-IP-Bridge im Mieter-WLAN.

**Zigbee-only, Thread entfällt.** Mit Matter über WLAN braucht das Gateway keinen Thread Border Router. Der MG24 bleibt Zigbee-Koordinator. Damit entfallen MultiPAN (b), der zweite Stick für Thread, die Host-Dienste `cpcd`, `zigbeed` und `otbr-agent` und deren Messung. Matter-over-Thread-Raumgeräte sind im Pilot nicht vorgesehen ([Rust-Konzept](konzept-rust.md#matter-over-thread-mit-dem-dongle-max), dort als zurückgestellt markiert). Kommt Thread später zurück, dann mit einem getrennten Funkteil, zum Beispiel dem von SONOFF für etwa März 2027 angekündigten Dongle mit getrennten Zigbee- und Thread-Chips, nicht mit MultiPAN.

**Sicherheit, Grundsatz 7.**

- **Der ESP32 steht in der Regelkette.** Mit Zigbee über Ethernet hängt die Regelung am ESP32 des Dongles: Ein Neustart oder Absturz unterbricht Zigbee, bis Zigbee2MQTT neu verbunden ist. Nutzer berichten von einem Abbruch nach etwa 10 Stunden. Deshalb ist M6 Vorbedingung, und der USB-Rückfall ist eingeplant. Fällt M6 über Ethernet durch, läuft Zigbee über USB; dann prüft M6 dasselbe am USB (ob ein ESP32-Neustart die USB-Strecke zum MG24 berührt). Fällt auch das durch, bleibt der AP aus und es gilt der Rückfall (a).
- **Ein Passwort für alle Panels einer Wohnung.** Keine Bindung an MAC-Adressen, keine Allowlist im WLAN. Wer das Passwort hat, ist im Panel-Netz, kann dort aber nur den MQTT-Listener mit Konto oder den Kiosk mit Token erreichen. Das Passwort hat 24 zufällige Zeichen. Wird ein Panel ausgebaut, verliert es Konto bzw. Token. Das WLAN-Passwort wird nur gewechselt, wenn ein Panel verloren geht; dann wird es bei allen Panels der Wohnung neu eingetragen.
- **Die Web-Konsole des Dongles ist aus dem Panel-Netz erreichbar.** Der AP ist ursprünglich der Zugang zur Konsole, und über die Konsole lassen sich Modus und Firmware des Zigbee-Chips ändern. Deshalb bei der Werkseinrichtung: eigenes, langes Konsolen-Passwort (nie das WLAN-Passwort), „IP Whitelist“ mit der Adresse des CM5, eWeLink-Remote, MQTT und Webhooks der Konsole aus, „Automatic Updates“ aus. Ob sich die Konsole auf Ethernet beschränken lässt, ist nicht dokumentiert (M5). Modus und Firmwarestand meldet der Agent wie bisher an Fleet.
- **Verschlüsselung und Sendeleistung.** WPA-Stufe und Sendeleistung nennt SONOFF nicht. Welche Stufe es ist, dokumentiert erst M4. Falls es nur WPA2-PSK ist, ist das mit einem 24-stelligen Zufallspasswort hinnehmbar, weil die Rechte auf Anwendungsebene liegen. Die Sendeleistung lässt sich laut Doku nicht begrenzen; das Netz reicht also in Nachbarwohnungen, geschützt nur durch das Passwort.
- **Offener Einrichtungs-Hotspot.** Beim ersten Start ist der AP ohne Passwort offen. Die Werkseinrichtung setzt sofort das Passwort, M1 prüft, dass er nach Stromausfall und Werks-Neustart nicht wieder offen ist.

**Kosten je Wohnung** gegenüber Variante (a) mit Panel-Stick: −50,19 € für den Stick, rund +3 € für ein kurzes Patchkabel (Schätzung). Ein USB-Ethernet-Adapter (rund 15 €, Schätzung) einmal je Techniker.

## Technikerzugang über WireGuard (Stand 5.12.2026)

Lino möchte über den WireGuard-Tunnel des Technikers auch das Netz zwischen Dongle und Gateway erreichen, wenn möglich auch das Panel-Netz. Heute öffnet die Techniker-Konfiguration nur den Weg zum Gateway ([Fleet-Konzept](konzept-fleet.md), Schritt 5). Vorschlag:

- **Strecke Gateway–Dongle: geht.** Während einer Freigabe leitet das Gateway Verbindungen von der Tunneladresse des Technikers in `172.16.0.0/16` weiter und setzt sie auf `172.16.0.1` um. So erreicht der Techniker die Web-Konsole des Dongles. Den Zigbee-Port 6638 leitet das Gateway nie weiter: Der Dongle nimmt dort nur eine Verbindung an, und die gehört Zigbee2MQTT. Da die „IP Whitelist“ nur die Adresse des CM5 kennt, würde eine umgesetzte Technikerverbindung sie sonst passieren.
- **Panel-Netz: nur bei echtem Routing (M4).** Routet der Dongle, erreicht der Techniker die Panels über die Route `172.20.0.0/28` via `172.16.0.2`. Setzt der Dongle Adressen um (NAT), ist das Panel-Netz vom Gateway aus nicht erreichbar, auch nicht für den Techniker. Die Panel-Diagnose läuft dann über die Protokolle von Listener und Kiosk am Gateway.
- **Gleiche Bereiche in jeder Wohnung, deshalb ein Technikerfenster je Gateway.** Jede Wohnung nutzt dieselben Bereiche; der Hub kann `172.16.0.0/16` also keinem Gateway zuordnen. Fleet vergibt deshalb jedem Gateway ein eigenes `/24`, das **Technikerfenster** `T`, aus einem Fleet-weiten Bereich außerhalb von `172.16.0.0/12` und außerhalb der Tunneladressen (Beispiel: `10.98.0.0/16`, also bis zu 256 Gateways je Bereich). Die Strecke bleibt ein `/16`, das Panel-Netz ist ein `/28`; belegt sind nur wenige Adressen, und nur diese bekommen ein Gegenstück im Fenster. Ein ganzes `/16` passt nicht in ein `/24` und wird auch nicht abgebildet; das `/28` des Panel-Netzes passt, die Strecke braucht nur `T.2`.

| Adresse im Fenster `T` | Ziel im Netz der Wohnung | Was der Techniker erreicht | Wann |
| --- | --- | --- | --- |
| `T.2` | Dongle `172.16.0.2` | nur die Web-Konsole des Dongles (HTTP, Port 80); Port 6638 nie | während einer Freigabe |
| `T.16` bis `T.31` (`T.16/28`) | Panel-Netz `172.20.0.0/28`, 1:1 (NETMAP des `/28`) | nur die Diagnose-Ports der Panels: ESPHome-Webseite (80) und ESPHome-API (6053); beim NSPanel Pro zunächst kein Port, bis feststeht, welchen seine Fernwartung braucht | während einer Freigabe, nur bei echtem Routing (M4) |
| alle übrigen | nichts | nichts | nie |

Das CM5 selbst (`172.16.0.1`) braucht kein Gegenstück; der Techniker erreicht es wie heute über die Tunneladresse des Gateways. Für die Panels muss ihr DHCP-Bereich im abgebildeten `/28` liegen. Lässt sich der Bereich des AP nicht auf `172.20.0.0/28` stellen (M4), bildet das Fenster das `/28` ab, in dem der feste DHCP-Bereich des Dongles liegt; liegt er nicht in einem `/28`, bleibt das Panel-Netz für den Techniker zu. Welche Fensteradresse zu welchem Panel gehört, zeigt der Wartungszugang aus dem Protokoll des Listeners (Panel-Konto und Quelladresse; bei Routing ist das die Adresse des Panels). Das Gateway setzt jede Verbindung aus dem Fenster auf `172.16.0.1` um, damit Dongle und Panels nur das Gateway als Absender sehen. Der Hub nimmt `T` nur während einer Freigabe in die erlaubten Adressen des Gateway-Peers auf, und der Techniker-Peer darf nur zu `T` des freigegebenen Gateways. Außerhalb einer Freigabe leitet das Gateway nichts vom Tunnel in diese Netze.

- **Was bleibt:** Freigabe je Einsatz mit Grund und Frist, Protokoll auf Hub und Gateway, Widerruf (Fleet-Konzept). Die eingeschränkte Shell aus der Ferne ([Gateway-Updates](konzept-gateway-updates.md), Entscheidung 9) ändert sich nicht. Der Vorschlag öffnet nur Netzwege. Die Umsetzung gehört in die Fleet-Spezifikation; M10 prüft sie.

## WireGuard direkt am Dongle oder Technikerfenster (Stand 16.12.2026)

Die Werksfirmware hat einen eigenen WireGuard-Client. Die Alternative zum Technikerfenster wäre: Jeder Dongle baut selbst einen Tunnel zum Fleet-Hub auf, und der Techniker erreicht die Web-Konsole unter der Tunneladresse des Dongles.

**Was SONOFF dazu schreibt** (Anleitung Stand 12.9.2025, abgerufen am 16.12.2026): Man fügt den Inhalt einer `client.conf` in das WireGuard-Feld des Dongles ein, der Dongle verbindet sich als Gegenstelle mit der öffentlichen Adresse des Servers. Die Anleitung zeigt nur den Weg mit Home Assistant und nennt als Zweck, Zigbee aus der Ferne einzubinden. **Nicht beschrieben** sind: Schlüsselerzeugung am Gerät, die einzelnen Felder (`AllowedIPs`, Keepalive), welche Ports durch den Tunnel erreichbar sind, ob die IP Whitelist dort gilt, gleichzeitiger Betrieb mit Dauer-AP und Zigbee über Ethernet, und ein Weg, den Tunnel aus der Ferne ein- oder auszuschalten.

| Kriterium | Technikerfenster (über das Gateway) | WireGuard am Dongle |
| --- | --- | --- |
| Weg ins Internet | Tunnel des Gateways, den es ohnehin gibt | Ebenfalls über das Gateway: Der Dongle hängt nur an dessen Netzwerkbuchse. Das CM5 muss Verkehr von `eth0` nach LTE oder Mieter-WLAN weiterleiten. |
| Gateway aus oder ohne Uplink | Konsole nicht erreichbar | ebenso nicht erreichbar |
| Agent oder Tunnel des Gateways gestört, Gateway läuft | Konsole nicht erreichbar | erreichbar, solange die Weiterleitung im CM5 noch arbeitet |
| Freigabe mit Frist | Das Gateway prüft die signierte Freigabe selbst und baut die Weiterleitung danach ab | Tunnel steht dauerhaft; die Frist setzt der Hub durch (die Fleet-Spezifikation 19.3 verlangt mehr als das), oder das Gateway öffnet die Weiterleitung zum Hub nur während der Freigabe. Dann entfällt der Vorteil bei gestörtem Agenten. |
| Schlüssel | Kein neuer Schlüssel | Zweiter Peer je Wohnung; die `client.conf` enthält den privaten Schlüssel und entsteht nach heutiger Doku außerhalb des Dongles (Fleet-Spezifikation 14: Der Schlüssel entsteht am Gerät) |
| Zigbee-Port 6638 | Wird nie weitergeleitet | Durch den Tunnel erreichbar, das ist der beschriebene Zweck. Ob die IP Whitelist dort sperrt, ist offen; sicher sperren kann ihn nur der Hub |
| Panel-Netz | über `T.16/28`, nur bei Routing (M4) | nicht belegt; das Fenster wäre trotzdem nötig |
| Aufwand in Fleet | Fenster je Gateway, NETMAP, Firewall, M10 | Kein Fenster für die Konsole (jeder Dongle hat eine eigene Tunneladresse), dafür Peer, Schlüssel und Gerätetausch je Dongle und eine Messung des Tunnels neben M6 |
| Regelkette | ESP32 unverändert | Der ESP32, der Zigbee übersetzt, verschlüsselt zusätzlich einen Tunnel |

**Empfehlung: Technikerfenster, kein WireGuard am Dongle.** Der Haupterwartung an einen eigenen Tunnel, den Dongle auch dann zu erreichen, wenn das Gateway nicht geht, hält der Aufbau nicht stand: Ohne Gateway hat der Dongle keinen Weg ins Internet. Ein eigener Weg am Gateway vorbei hieße Mieter-WLAN oder Mieter-LAN am Dongle, und beides ist ausgeschlossen. Übrig bleibt der schmale Fall „Agent gestört, Weiterleitung läuft“, erkauft mit einem dauerhaft offenen Zugang auf die Konsole eines Geräts in der Regelkette. Das WireGuard-Feld bleibt bei der Werkseinrichtung leer.

**Neu prüfen**, wenn ein Dongle ohne Gateway an seinem Standort betrieben werden soll (die Variante „nur Cloud“ ist seit dem 4.12.2026 nicht gewählt) oder wenn Konsolen-Zugriffe bei gestörtem Agenten im Pilot tatsächlich fehlen.

## Warum nicht MultiPAN (Stand 3.12.2026, weiter gültig)

MultiPAN teilt den einen Funkteil des MG24 in Zeitscheiben. SONOFF schreibt am 23.11.2026, die Kommunikation sei „time-shared rather than truly simultaneous“, und die aktuelle Firmware löse „nicht alle MultiPAN-Stabilitätsprobleme“. Auf dem Gateway kämen `cpcd`, `zigbeed` und `otbr-agent` in die Zigbee-Kette, beide Netze müssten auf demselben Kanal funken, und Zigbee2MQTT schreibt „Multiprotocol firmware is not supported“. Home Assistant führt Multiprotocol seit 2024 als experimentell. Mit dem Wegfall von Thread ist die Frage für den Pilot erledigt.

## Varianten

| Variante | Vorteile | Risiken | Mehrkosten je Wohnung | Reife (Dez. 2026) |
| --- | --- | --- | ---: | --- |
| **(e) Dongle-AP fürs Panel: Ethernet für Zigbee und das Panel-Netz, USB-C für Strom und den Zigbee-Rückfall, CM5-WLAN nur im Mieter-WLAN** (Empfehlung) | Kein zweiter WLAN-Stick und kein AP auf dem CM5. Panel-Netz unabhängig vom Mieter-WLAN, Kanal wählt der Dongle abseits von Zigbee. Werksfirmware, keine fremde Firmware. Kein Zigbee am USB im Regelbetrieb (Linos Grund: Stromsparmodi des CM5), USB als Rückfall ohne Handgriff vor Ort. MG24 nur im offiziellen Koordinator-Modus. | ESP32 in der Regelkette, Zigbee über Ethernet neben dem AP ungemessen. NAT oder Routing ungemessen, Weiterleitung ohne Internet ungeklärt. Ein Passwort für alle Panels. Web-Konsole im Panel-Netz erreichbar. WPA-Stufe und Teilnehmerzahl unbekannt. RJ45 des Carriers belegt. | rund −47 € (Stick −50,19 €, Patchkabel rund +3 €) | Herstellerfunktion, **für uns ungemessen**; M4, M5 und M6 vor dem ersten Panel, M7 und M8 im Pilot |
| **(a) Panels über USB-WLAN-Stick am CM5** (Rückfall, wenn M4 oder M5 durchfällt; Zigbee dann am USB) | Gemessener Standardaufbau für den AP mit `hostapd`, Schlüssel je Gerät und MAC-Bindung möglich (Wand-Panel-Konzept, Karte 5E4E7658, dort ebenfalls (a)). | Zweiter Stick, eigener AP-Dienst auf dem CM5, Treiber- und USB-Fragen des Sticks. | rund +47 € gegenüber (e) (Stick +50,19 €, kein Patchkabel) | reif |
| **(b) MultiPAN für Zigbee und Thread** | Ein Stick für beide Funknetze | Siehe oben. Mit Thread entfällt der Anlass. | – | **entfällt** |
| **(c) Dauer-AP mit fremder Firmware (ESPHome)** | Volle Kontrolle über Kanal und Modus | Fremde Firmware auf dem Koordinator. Durch die AP-Funktion der Werksfirmware überholt. | – | **entfällt** |
| **(d) Dongle abgesetzt per PoE** | Freier Einbauort weit vom Kasten | Wie (e) ESP32 in der Regelkette, aber ohne USB-Kabel und damit ohne USB-Rückfall; PoE-Injektor nötig. | +10–25 € | Option nur für Einbauorte, die mit USB-C nicht erreichbar sind; Entscheidung nach der Reichweitenmessung (Karte EC15624B) |

## Empfehlung

1. **Pilot mit (e).** Der Dongle hängt per Ethernet (Zigbee über TCP, Panel-Netz) und per USB-C (Strom, Zigbee-Rückfall) am CM5. Strecke `172.16.0.0/16`, Panel-Netz Ziel `172.20.0.0/28`. Der MG24 läuft nur als Zigbee-Koordinator. Der AP der Werksfirmware ist an, mit eigenem Passwort je Wohnung, und „Internet Connection“ ist an. Ob ein Panel ins Internet darf, entscheidet das CM5, Vorgabe aus. Das CM5-WLAN ist nur Client im Mieter-WLAN, für den Ersatzweg zu Fleet und für Matter over WLAN.
2. **Bedingung für das erste Panel in einer Wohnung:** M4, M5 und M6 im Labor bestanden. Fällt M4 oder M5 durch, gilt der Rückfall (a) mit dem USB-WLAN-Stick; der Stick wird nicht vorab bestellt. Fällt M6 über Ethernet durch, läuft Zigbee über USB, und M6 wird am USB wiederholt; fällt es auch dort durch, gilt ebenfalls (a). M7 und M8 laufen im Pilot mit und sind keine Vorbedingung. Die Zigbee-Basis (M3) läuft sofort, bis M6 bestanden ist am USB.
3. **Technikerzugang** zur Strecke Gateway–Dongle über WireGuard wie oben, zum Panel-Netz nur bei echtem Routing. Vorbedingung für die Freischaltung ist M10, nicht für das erste Panel.
4. **Thread entfällt.** MultiPAN wird nicht gemessen. Kommt Thread zurück, dann mit getrenntem Funkteil.
5. **Werkseinrichtung je Dongle** (Fleet-Spezifikation, Abschnitt Werkseinrichtung): Konsolen-Passwort, AP-Passwort je Wohnung, „Internet Connection“ an, AP aus, solange die Wohnung kein Panel hat, feste Adresse `172.16.0.2/16` auf Ethernet, IP Whitelist nur `172.16.0.1`, Auto-Update, eWeLink-Remote, MQTT und Webhooks der Konsole aus, WireGuard nicht eingerichtet. Passwörter liegen wie die übrigen Gerätegeheimnisse lokal und nur verschlüsselt im Fleet-Backup, nie in Logs oder im Repository.

**Ehrlich zur Reife:** Lino hatte recht, die Fassung vom 3.12. lag beim Dauer-AP falsch. Der Dauer-AP mit Passwort und Weiterleitung ist eine dokumentierte Herstellerfunktion, und Linos Aufteilung löst zwei Probleme auf einmal: Das CM5 muss nicht mehr AP und Client auf einem Funkteil sein, und der Zigbee-Chip bekommt den einfachsten Modus. Unbelegt sind die Technik der Weiterleitung, die Verschlüsselungsart, ob sich der Adressbereich des AP einstellen lässt, und ob Zigbee über Ethernet neben dem AP stabil läuft. Mit Linos Wunsch, Zigbee über Ethernet zu führen, wiegt der letzte Punkt schwerer als vorher, weil der ESP32 jetzt in der Regelkette steht; der USB-Rückfall fängt das ab. Das sind Labormessungen von Stunden bis wenigen Tagen, keine Grundsatzfragen.

## Messplan für den Pilot und das Labor

Aufbau, Dauer und Ort jeder Messung stehen nur hier; das Wand-Panel-Konzept verweist darauf. Vorbedingung für das erste Panel in einer Wohnung sind M4, M5 und M6. M9 ist Vorbedingung nur für das erste Matter-WLAN-Gerät, M10 nur für die Freischaltung des Technikerzugangs zu den Dongle-Netzen, beide nicht für Panels. Alle anderen laufen im Pilot mit.

| Nr. | Was | Aufbau | Erfolgskriterium | Wo |
| --- | --- | --- | --- | --- |
| M1 | Werkseinrichtung des Dongles | Dongle neu, Telefon sucht `SONOFF_Dongle-M_*`, dann Einrichtung nach Liste | Nach der Einrichtung verlangt der AP das neue Passwort, die Konsole ihr eigenes. Auto-Update, eWeLink-Remote, MQTT und Webhooks sind aus, WireGuard ist nicht eingerichtet. Nach Stromausfall und Neustart bleibt alles so, kein offener Hotspot. | Pilot |
| M2 | Antennenzuordnung | Beide SMA-Buchsen nacheinander mit und ohne Antenne, LQI in Zigbee2MQTT und WLAN-RSSI | Zuordnung Buchse ↔ Chip dokumentiert | Pilot |
| M3 | Zigbee-Basis | 3 Räume, W100 und Fühler, 7 Tage, Zigbee über Ethernet (bis M6 bestanden ist am USB) | Kein Koordinator-Neustart, Ausfallquote der Messwerte unter 1 %, Taste bis Schaltentscheidung unter 2 s | Pilot |
| M4 | Panel-Netz: NAT oder Routing für TCP und die Firewall (ICMP-Routing ist von Lino gesehen und wird nicht neu gemessen) | Laptop und ein Panel im Dongle-WLAN, CM5 mit Mitschnitt auf eth0 und der Firewall des Gateways geladen (`nftables.conf` mit der Regel für die Strecke), einmal mit Internet, einmal mit getrenntem LTE und Mieter-WLAN | TCP-Verbindungen zu 8883 (MQTT) und 8443 (HTTP, Kiosk) kommen durch die Regel; Quelladresse dokumentiert (Dongle = NAT, Panel = Routing); jede andere Quelle und jeder andere Port wird verworfen. Adressbereich, DHCP, DNS und WPA-Stufe des Dongle-WLANs dokumentiert, ebenso ob sich der Bereich auf `172.20.0.0/28` stellen lässt. Panel erreicht MQTT-Listener und Kiosk auch ohne Internet. Panel erreicht ohne Freigabe kein Internet. | Labor, Vorbedingung fürs erste Panel |
| M5 | Was das Panel-Netz sieht | Portscan aus dem Dongle-WLAN auf Dongle und CM5 | Am CM5 nur die zwei Ports offen. Am Dongle nur die Konsole mit Passwort. Dokumentiert, ob sich die Konsole aufs Ethernet beschränken lässt. | Labor, Vorbedingung fürs erste Panel |
| M6 | Zigbee über Ethernet neben dem AP | 72 h Zigbee über Ethernet mit AP unter Dauerlast; Neustart des ESP32 über die Konsole, Abziehen des Ethernet-Kabels; Wechsel auf USB und zurück per Fleet-Befehl | Zigbee2MQTT ist nach jeder Störung ohne Handgriff in unter 1 min zurück, kein Messwert länger als einen Regelzyklus verloren, kein Hänger, der einen Neustart des Dongles braucht. Dokumentiert: Laufen Zigbee über Ethernet, Dauer-AP und „Internet Connection“ mit der Werksfirmware zugleich, und braucht der Wechsel auf USB eine Einstellung in der Konsole? Fällt das über Ethernet durch, dasselbe mit Zigbee am USB. | Labor, Vorbedingung fürs erste Panel |
| M7 | Koexistenz im 2,4-GHz-Band | 3 Panels und ein Laptop mit Dauerverkehr im Dongle-WLAN, CM5-WLAN im Mieter-WLAN, Zigbee auf 25/26, 7 Tage parallel zu M3 | Zigbee-Paketverlust und Latenz höchstens 10 % schlechter als M3, gewählter WLAN-Kanal des Dongles notiert | Pilot, keine Vorbedingung |
| M8 | Strom am USB-Port | Stromaufnahme des Dongles mit AP unter Last am USB-2.0-Port, später mit LTE-Modul | Spannung am Dongle nie unter 4,75 V, kein USB-Reset im Kernel-Log | Pilot, keine Vorbedingung |
| M9 | Matter over WLAN über das CM5-WLAN | Ein Matter-WLAN-Gerät im Mieter-WLAN anlernen und bedienen, Kanalwechsel des Mieter-Routers | Gerät bleibt bedienbar oder kommt selbst zurück. Zigbee und Panels unbeeinträchtigt. | Labor, Vorbedingung fürs erste Matter-WLAN-Gerät |
| M10 | Technikerzugang zu den Dongle-Netzen | Techniker-Konfiguration für ein Gateway, zweites Gateway mit denselben Bereichen daneben | Über `T.2` erreicht der Techniker die Konsole des Dongles (Port 80), nicht Port 6638 und nichts im Fenster des zweiten Gateways. `T.16/28` erreicht die Diagnose-Ports der Panels nur bei echtem Routing; alle übrigen Fensteradressen antworten nicht. Nach Fristende oder Widerruf geht nichts mehr. Zigbee2MQTT bleibt währenddessen verbunden. | Labor, Vorbedingung für die Freischaltung des Technikerzugangs |

## Quellen (abgerufen am 3.12. und 5.12.2026)

- SONOFF Dongle-M über [WireGuard](https://dongle.sonoff.tech/guide/dongle-m/wireguard/) (Stand 12.9.2025, abgerufen am 16.12.2026)
- SONOFF Dongle-M: [Einstieg](https://dongle.sonoff.tech/guide/dongle-m/donglem-getting-started/), [Hardware-Spezifikation](https://dongle.sonoff.tech/guide/dongle-m/hardware-specification-dongle-m/), [Stromversorgung und Anschluss](https://dongle.sonoff.tech/guide/dongle-m/power_supply_and_connection/), [Web-Konsole (AP Settings, Internet Connection, Ethernet- und WLAN-Einstellungen, Kanal, IP Whitelist, Neustarts)](https://dongle.sonoff.tech/guide/dongle-m/web_console/), [ESP32-Firmware-Versionshinweise](https://dongle.sonoff.tech/guide/dongle-m/donglem_esp32_firmware_release_notes/), [Firmware flashen](https://dongle.sonoff.tech/guide/dongle-m/firmware_flashing_guide/), [FAQ](https://dongle.sonoff.tech/guide/dongle-m/donglem_faq/)
- SONOFF-Blog: [MultiPAN in Home Assistant](https://sonoff.tech/blogs/news/how-to-use-multipan-in-home-assistant-with-sonoff-dongle) (11.7.2025, Antworten vom 17.8. und 23.11.2026), [Multiprotocol is Not Dead](https://sonoff.tech/blogs/news/multiprotocol-is-not-dead-zbdongle-e-revives-zigbee-thread-potential) (14.7.2025)
- CNX Software: [Dongle Max (Dongle-M)](https://www.cnx-software.com/2025/09/17/sonoff-dongle-max-dongle-m-poe-based-zigbee-thread-gateway-esp32-mg24/), [Test mit Zigbee über TCP (27.1.2026)](https://www.cnx-software.com/2026/01/27/sonoff-dongle-max-dongle-m-review-a-zigbee-thread-poe-usb-and-wifi-adapter-tested-with-home-assistant/)
- SONOFF: [Produktseite Dongle Max (Ethernet, WLAN oder USB)](https://sonoff.tech/products/sonoff-dongle-max-zigbee-thread-poe-dongle-dongle-m); Home-Assistant-Forum: [Port 6638 nimmt nur eine Verbindung an](https://community.home-assistant.io/t/sonoff-dongle-m-dongle-max-port-6683-does-not-connect/991747), [Erfahrungsbericht mit Abbrüchen](https://community.home-assistant.io/t/bad-experience-with-the-sonoff-dongle-m-dongle-max/961105)
- Waveshare: [CM5-IO-WIRELESS-BASE (Anschlüsse)](https://www.waveshare.com/cm5-io-wireless-base.htm)
- Espressif: [ESP-IDF lwIP, NAPT und Portweiterleitung](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-guides/lwip.html), [ESP-IDF Wi-Fi Driver 5.5](https://docs.espressif.com/projects/esp-idf/en/v5.5.6/esp32/api-guides/wifi.html)
- ESPHome: [WiFi-Komponente (`ap_mode: always_on` und `wisp` mit NAT über Ethernet)](https://esphome.io/components/wifi/)
- Silicon Labs: [Multiprotocol auf Linux, Systemarchitektur](https://docs.silabs.com/zigbee/8.2.2/multiprotocol-solution-linux/system-architecture), [Multi-PAN-RCP-Performance](https://docs.silabs.com/zigbee/9.0.0/multi-pan-rcp-performance-for-openthread-and-zigbee/06-test-results-summary)
- Zigbee2MQTT: [EmberZNet-Adapter](https://www.zigbee2mqtt.io/guide/adapters/emberznet.html); Home Assistant: [Forum: Multiprotocol deprecated](https://community.home-assistant.io/t/siliconlabs-multiprotocol-deprecated-alternatives-to-sonoff-e/932969)
