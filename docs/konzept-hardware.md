# Konzept für das Wohnungs-Gateway

Planungsstand 30.11.2026, **überarbeitet am 5.12.2026**: Der Dongle Max spannt mit seiner Werksfirmware das WLAN für die Wand-Panels auf, hängt per USB-C und Ethernet am CM5, sein Funkchip macht nur Zigbee, Thread entfällt, und das eingebaute WLAN des CM5 bleibt Client im Mieter-WLAN ([Abschnitt unten](#dongle-max-zigbee-thread-und-wlan-access-point-stand-5122026), Karte 71B7A377). Das Gateway regelt, speichert und bedient die Wohnung lokal. LTE ist der reguläre Weg für Wartung und Updates. Das Mieter-WLAN trägt lokales Matter und dient, wenn eingerichtet und mit Internetzugang, als Ersatzweg zu Fleet. Bei einem reinen Internetausfall sollen lokale Regelung und Zigbee-Taster verfügbar bleiben. Bei intaktem Wohnungs-WLAN gilt das auch für den lokalen Matter-Verkehr.

## Empfehlung

Für den Pilot ein **Raspberry Pi Compute Module 4 mit WLAN, 2 GB RAM und 16 GB eMMC** auf einem kompakten Carrier, ein EU-Cat-1-Modem über USB sowie ein **SONOFF Dongle Max (Dongle-M, EFR32MG24) am lokalen USB-Port**. Die Kombination kostet in der Beispielrechnung rund **232–247 € pro Wohnung** vor Raumgeräten, Einbau und SIM-Tarif. Sie erlaubt einen Vergleich mit der heutigen Python-/Node-Installation auf derselben ARM64-Hardware. Für ungekürzte Historie, größere Images oder A/B-Systemupdates sind 32 GB oder mehr die bessere Wahl. Bei Engpässen ist ein 4-GB-Modul eine Alternative für den Pilot.

Der Variantenvergleich unten verwendet veröffentlichte Einzelpreise (brutto, sofern nicht anders angegeben), dazu ausdrücklich gekennzeichnete Schätzwerte. Verfügbarkeit und Lieferumfang vor einer Beschaffungsentscheidung bestätigen. Dieses Konzept löst keine Bestellung aus.

## Stückliste und Alternativen

| Position für den CM4-Pilot | Menge | Planpreis | Quelle oder Annahme |
| --- | ---: | ---: | --- |
| CM4102016, WLAN, 2 GB RAM, 16 GB eMMC | 1 | 93,30 € | [Reichelt](https://www.reichelt.com/de/en/raspberry_pi_compute), [Raspberry Pi Produktdaten](https://datasheets.raspberrypi.org/cm4/cm4-datasheet.pdf) |
| Waveshare CM4-IO-BASE-BOX-B-EU, Carrier, Gehäuse und Netzteil in Full-Ausführung | 1 | 44,90 € | [BerryBase](https://www.berrybase.de/waveshare-cm4-io-base-box-b-eu-metallgehaeuse-hdmi-usb-gpio-m.2-rtc-gigabit-ethernet-5v), [Waveshare](https://www.waveshare.com/product/cm4-io-base-b.htm) |
| Waveshare A7670E LTE Cat-1 HAT, als USB-Modem angeschlossen | 1 | 35,69 € | [Eckstein](https://eckstein-shop.de/WaveShare-A7670E-LTE-Cat-1-HAT) |
| SONOFF Dongle Max Dongle-M am USB-Port | 1 | 42,91 € | [SONOFF DE, Listenpreis](https://sonoff.tech/de-de/collections/dongle-series) |
| Externe LTE-/WLAN-Antennenführung nach Standort, kurze Kabel, RTC-Pufferbatterie und Montage | 1 Satz | 15–30 € | Schätzung, abhängig von Gehäuse und Lieferumfang |
| SIM mit EU-LTE und ausgehendem UDP | 1 | im Tarif | [Soracom, planX3_EU](https://soracom.io/eu-pricing/) |
| **Summe ohne SIM-Tarif und Raumgeräte** | | **231,80–246,80 €** | |

Das LTE-HAT kann für den Pilot neben dem Carrier im gemeinsamen Montagebereich sitzen. Platz, USB-Portzahl, Versorgung unter Sendelast und Antennenführung im konkreten Gehäuse vor Festlegung prüfen. Das Netzteil des Carrier-Kits liefert nominell 5 V/3 A. Reicht das bei schlechtem Empfang und gleichzeitigem USB-Betrieb nicht aus, erhält das Modem eine entsprechend ausgelegte Versorgung. Serienziel ist ein Gehäuse mit einer Versorgung und innenliegenden Verbindungen.

| Option | Stückliste je Wohnung | RAM / Massenspeicher | Hardwarebudget | Leistung im Dauerbetrieb (Schätzung an der Steckdose) |
| --- | --- | --- | ---: | ---: |
| **CM4-Pilot** | Stückliste oben, Modulfläche 55 × 40 mm | 2 GB / 16 GB eMMC, WLAN-Variante | 232–247 € | 3–6 W |
| **Pi Zero 2 W** | Board 18,90 €, A7670E 35,69 €, Dongle-M 42,91 €, Gesamtsatz aus Netzteil, High-Endurance-microSD, aktiv versorgtem OTG-Hub, Gehäuse und Kabeln 35–60 € (Schätzung) | 512 MB / microSD, eMMC fehlt. Board 65 × 30 mm | 133–158 € | 2–4 W |
| **Fertiges Linux-Industriegateway** | Seeed reComputer R1026-10, 355,81 € beobachtet, EC25-EUX mini-PCIe plus Antennensatz 50–70 € (Kalkulation auf Basis der Herstellerliste), WLAN-Antenne/Netzteil 15–35 € (Schätzung), Dongle-M 42,91 € | 4 GB / 64 GB eMMC, WLAN mit Außenantenne am Metallgehäuse | 464–504 € | 4–9 W |
| **Eigenes CM4-Carrierboard** | CM4 93,30 €, Cat-1-bis-Modul Quectel EG915U EU 15–25 € (Zielpreis), bestückter Carrier 45–80 €, Antennen/Netzteil/Gehäuse/RTC-Puffer 20–35 € (Schätzungen), Dongle-M 42,91 € | 2 GB / 16 GB eMMC als Referenz, 32 GB bei A/B | 216–276 € plus Entwicklung, Prüflabor und Anlauf | 3–6 W |
| **Nur Cloud** | Dongle-M 42,91 €, USB-Netzteil oder PoE 8–15 € (Schätzung), pro Flotte Cloud-Rechner für je Wohnung isolierte Zigbee-/Regelprozesse und Zustand | Speicher und RAM der Regelung in der Cloud | 51–58 € vor Cloudbetrieb | 1–3 W vor Cloudbetrieb |

Quellen für die Varianten. [Pi Zero 2 W bei BerryBase](https://www.berrybase.de/detail/019234a4efa871198e5c7a4f7a8eb05e), [Raspberry Pi Zero Dokumentation](https://www.raspberrypi.com/documentation/computers/zero.html), [R1026-10 Datenblatt](https://files.seeedstudio.com/Bazaar/product_pdf/100016292.pdf), [Antratek](https://www.antratek.de/sbc/seeedstudio), [Seeed WLAN- und LTE-Optionen](https://wiki.seeedstudio.com/recomputer_r/), [Seeed EC25- und Antennenpreise](https://www.seeedstudio.com/EdgeBox-RPI-200-LTE-Cat-4-EC25-Bundle.html), [EG915U Datenblatt](https://www.quectel.com/product/lte-cat-1-bis-eg915u-series/).

- **Zero 2 W** eignet sich als Vergleich für die schlanke Rust-Konfiguration. Der zusätzliche USB-Hub erhöht den Montageaufwand, 512 MB begrenzen parallele Node-Dienste und A/B-Betrieb. microSD statt eMMC ändert das Ausfall- und Schreibverschleißprofil.
- **Seeed** bietet ein kompaktes Hutschienen-Gehäuse mit erweitertem Temperaturbereich und Speicherreserve. Der Hersteller hat das konkrete Cat-4-Modem EC25 erprobt, das eigens ergänzt werden muss. Für einen Cat-1-Tausch müssen Formfaktor, USB-Schnittstelle, Treiber und SIM-Pfad gemeinsam nachgewiesen werden.
- **Eigener Carrier** nach Pilotmessung und Stückzahlentscheidung. Auf die Platine gehören u. a. USB für Modem und Dongle, SIM-Slot, LTE-Antennenpfad, dimensionierte Spannungsversorgung mit ESD/Überspannungsschutz und Service-/Recovery-Anschluss. Chip-Down samt RAM- und eMMC-Layout erhöht Entwicklungsaufwand und Lieferkettenrisiko. Bei der Vergleichsrechnung von absoluten Stückkosten auch Muster, Firmwarepflege, Prüfung des Gesamtgeräts und Ersatzgeräte einrechnen. Die veranschlagte Carrier-BOM ist ein Zielwert ohne Lieferantenangebot.
- **Nur Cloud** spart Wohnungsrechner und vereinfacht zentrale Updates. Der Dongle startet WireGuard aus dem Mieter-WLAN und stellt den Funkadapter im Tunnel bereit. SONOFF dokumentiert diesen Netzwerkpfad für Zigbee2MQTT. Bricht WLAN, Internet, Tunnel oder Cloud weg, verlieren Zigbee-Endgeräte die thermoctl-Regelung und die über sie vermittelte Bedienung. Außerdem wäre ausschließliches Mieter-WLAN mit der Pflicht zu unabhängigem LTE unvereinbar. Das ist eine Vergleichsvariante für Laborzwecke. [SONOFF WireGuard](https://dongle.sonoff.tech/guide/dongle-m/wireguard/)

Stromwerte umfassen Rechner, Funk und Netzteilverluste, ohne Heizaktor und Cloud. 3–6 W entsprechen rund 26–53 kWh pro Jahr (bei einem angenommenen Arbeitspreis von 0,35 €/kWh etwa 9–18 €). Am Muster Steckdosenmessung bei Leerlauf, WLAN/Matter, kurzer Funklast und LTE-Download bei schwachem Empfang durchführen. Versorgungsspitzen separat messen, Stromausfall und Wiederanlauf mit echter USB-Last prüfen. RTC und passende Pufferbatterie einplanen, bei der Inbetriebnahme stellen und auf plausiblen Zeitstand testen. Bei ungültiger Uhr meldet der Regler die Störung und benutzt die lokal konfigurierte, sicher geprüfte Notregelung, bis die Zeit lokal gestellt oder über eine vertrauenswürdige Quelle synchronisiert ist.

## Funk und Raumgeräte

Den **Dongle-M** in der Zigbee-Koordinator-Firmware betreiben, am USB-C des CM5. USB hält den Zigbee-Funkpfad vom Mieter-WLAN und von Fleet unabhängig. Der Funkchip des Dongles macht **nur Zigbee**. **Stand 5.12.2026: Thread entfällt.** Matter läuft über WLAN: Das eingebaute WLAN des CM5 ist Client im Mieter-WLAN und trägt die **Matter-over-IP-Bridge** und Matter-over-WLAN-Geräte. Einen Thread Border Router, einen zweiten Funkstick für Thread und MultiPAN braucht das Gateway damit nicht ([Rust-Konzept, Matter over Thread](konzept-rust.md#matter-over-thread-mit-dem-dongle-max), zurückgestellt). Zusätzlich hängt der Dongle per Ethernet am CM5 und spannt mit seiner Werksfirmware das WLAN für die Wand-Panels auf. Begründung, Routing, Sicherheit und Messplan im Abschnitt [Dongle Max: Zigbee, Thread und WLAN-Access-Point](#dongle-max-zigbee-thread-und-wlan-access-point-stand-5122026). [SONOFF Dongle-Auswahlhilfe](https://sonoff.tech/de-de/blogs/news/sonoff-zigbee-thread-dongle-choosing-guide), [SONOFF Dongle-M](https://dongle.sonoff.tech/guide/dongle-m/donglem-getting-started/)

Pro zu regelndem Raum dient ein **Aqara W100 im Zigbee-Modus** als Messstelle und Bediengerät (39,99 €). Ein zweiter Temperatur-/Feuchtefühler (Aqara 19,99 €) ist sinnvoll, wenn die Messstelle beim Taster ungünstig liegt oder eine Ersatzmessung gefordert ist. Kontaktfühler und erforderliche Heizaktorik hängen von der jeweiligen Anlage ab. Bestehende Aktoren bleiben im Kostenbeispiel erhalten. Für drei Räume ergeben sich **119,97 €** für drei W100, damit **ca. 352–367 €** einschließlich Pilot-Gateway. Drei zusätzliche Temperaturfühler kosten insgesamt 59,97 €. W100-Tasten, Anzeige und Funkreichweite mit der verwendeten Firmware an einem realen Drehbuch prüfen. [Aqara W100](https://eu.aqara.com/de-eu/products/aqara-klimasensor-w100), [Aqara Temperaturfühler](https://eu.aqara.com/de-eu/products/aqara-temperature-and-humidity-sensor), [Zigbee2MQTT W100](https://www.zigbee2mqtt.io/devices/TH-S04D.html)

## Dongle Max: Zigbee, Thread und WLAN-Access-Point (Stand 5.12.2026)

Anlass sind zwei Hinweise von Lino. Am 3.12.2026: Der Dongle Max mit zwei Antennen könne Zigbee und Thread gleichzeitig sowie WLAN-Client und Access Point gleichzeitig. Am 4.12.2026 im Review 26FC3E4D: „Doch dauer AP gibt es. Ich kann SSID, Passwort und Internet Access konfigurieren. Ich hatte als Idee dann an das WLAN vom Dongle-M das Panel kommt und darüber ggf. Internet bekommt und zum Gateway kommt (müsste untersucht werden ob die Adressbereiche geroutet werden). Der Dongle hängt dann per Ethernet und USB C am Gateway. Das Onboard WLAN des CM5 kann dann für das optionale Mieter WLAN und Matter over WLAN genutzt werden. Thread wird ja dann nicht mehr gebraucht und somit kann der Chip sich komplett auf Zigbee konzentrieren.“

**Korrektur zur Fassung vom 3.12.2026:** Dort stand, die Werksfirmware nutze den Access Point nur zur Einrichtung, ein Dauer-AP gehe nur mit fremder Firmware. Das war falsch. Die Web-Konsole hat unter „Network Settings“ die „AP Settings“ mit AP an/aus, „Internet Connection“ und Passwort. Dieser Abschnitt bewertet deshalb Linos Vorschlag als Variante (e) „Dongle-AP fürs Panel“ und ersetzt die Empfehlung vom 3.12. Er ändert keine Bestellung. Bestellt ist seit dem 2.12. ein CM5 (CM5102064) mit CM5-IO-WIRELESS-BASE, ein Dongle Max und vorerst kein LTE-Modul (Karte 4366C90C). Der zweite USB-WLAN-Stick war zurückgestellt und wird mit dieser Fassung nicht mehr gebraucht. Die Stückliste oben zeigt noch den Planungsstand vom 30.11.

![Pilot ab 5.12.2026: Panels im WLAN des Dongles, Dongle per USB-C und Ethernet am CM5, CM5-WLAN im Mieter-WLAN](bilder/dongle-max/panel-netz.svg)

![Dongle Max: zwei Chips, zwei Antennen, drei Anschlüsse](bilder/dongle-max/aufbau.svg)

### Was der Dongle Max kann

| Merkmal | Befund | Beleg |
| --- | --- | --- |
| Chips | **EFR32MG24** (Zigbee/Thread, ein 802.15.4-Funkteil), **ESP32-D0WDR2-V3** (WLAN 2,4 GHz und Bluetooth), USB-Seriell-Wandler CP2102N | SONOFF Hardware-Spezifikation |
| Zwei Antennen | Je eine pro Chip: eine für WLAN, eine für Zigbee/Thread. Das sind **zwei getrennte Funkteile**. Einen zweiten 802.15.4-Funkteil hat der Dongle nicht. | SONOFF, CNX Software |
| Anschlüsse | USB-C (5 V, 1 A), RJ45 mit PoE (48 V), WLAN-Client. Ethernet hat Vorrang vor WLAN. USB-C und Ethernet zugleich ist ein beschriebener Aufbau: Die Web-Konsole braucht auch im USB-Betrieb Ethernet oder WLAN. | SONOFF Stromversorgung und Web-Konsole |
| **Access Point der Werksfirmware** | Beim ersten Start offen für die Einrichtung (`SONOFF_Dongle-M_XXXX`, erste Verbindung ohne Passwort, ohne Verbindung nach 10 Minuten aus). Danach in der Web-Konsole unter „AP Settings“ **dauerhaft an oder aus**. **„Internet Connection“**: Hat der Dongle selbst Internet, kommen die Geräte im Dongle-WLAN darüber ins Netz. SONOFF schreibt dazu, der Dongle erweitere damit die Abdeckung für IoT-Geräte, Telefone und Tablets mit viel Verkehr seien nicht empfohlen. **„AP Information“**: SSID ansehen, Passwort ändern. Lino kann laut Review auch die SSID ändern; die Doku (Stand 12.9.2025) nennt nur das Ansehen. | SONOFF Web-Konsole, Stromversorgung; Lino 4.12.2026 |
| WLAN-Kanal | Hängt der Dongle am Ethernet, wählt er den WLAN-Kanal selbst so, dass er Zigbee ausweicht. Hängt er als Client an einem Router, bestimmt der Router den Kanal. | SONOFF Web-Konsole, „Channel Energy Scan“ |
| Nicht dokumentiert | Verschlüsselungsart des AP (WPA2 oder WPA3), Zahl der Teilnehmer, Sendeleistung, Adressbereich des Dongle-WLANs, ob die Weiterleitung Adressen umsetzt (NAT) oder routet | eigene Messung M4 |
| Netzwerk-Einstellungen | Ethernet und WLAN je mit DHCP, fester Adresse („Manual Input“) oder „Smart IP“. „IP Whitelist“ lässt Verbindungen zum Zigbee-Port nur von eingetragenen Z2M/ZHA-Adressen zu. | SONOFF Web-Konsole |
| Firmware-Modi des MG24 | Zigbee-Koordinator, Zigbee-Router, Thread-RCP, laut SONOFF-Antworten auch MultiPAN. Es läuft immer nur ein Modus. | SONOFF Web-Konsole, SONOFF-Blog |
| Updates | „Check for Updates“ (stabil/beta) und **„Automatic Updates“ um Mitternacht** | SONOFF Web-Konsole, Flash-Anleitung |

### Variante (e): Dongle-AP fürs Panel

**Aufbau, wie Lino ihn vorschlägt:**

- Der Dongle hängt mit zwei Kabeln am CM5. **USB-C** liefert Strom und trägt Zigbee seriell, genau wie in Variante (a). **Ethernet** ist eine Punkt-zu-Punkt-Strecke nur für das Panel-Netz, nie das Mieter-LAN. PoE und Injektor entfallen.
- Der ESP32 des Dongles spannt das **Panel-WLAN** auf: AP dauerhaft an, eigenes Passwort je Wohnung, „Internet Connection“ an.
- Der MG24 bleibt **nur Zigbee-Koordinator**, der offizielle und von Zigbee2MQTT empfohlene Modus. Thread entfällt (unten).
- Das **eingebaute WLAN des CM5** ist nur noch Client im optionalen Mieter-WLAN. Darüber laufen der Ersatzweg zu Fleet, Matter over WLAN und Apple/Google Home. Das CM5 spannt keinen eigenen AP mehr auf, und der zweite USB-WLAN-Stick (ALFA AWUS036ACM, 50,19 €) entfällt.

**Werden die Adressbereiche geroutet?** Das ist Linos offene Frage, und sie lässt sich aus den Unterlagen nicht abschließend beantworten.

- **Belegt:** Mit „Internet Connection“ reicht der Dongle den Verkehr seiner WLAN-Teilnehmer an seinen Uplink weiter. Ethernet hat Vorrang, der Uplink ist also die Strecke zum CM5.
- **Wahrscheinlich, nicht belegt: Adressumsetzung (NAT), kein echtes Routing.** Der Netzwerkstapel des ESP32 (ESP-IDF, lwIP) bringt Adress- und Portumsetzung (NAPT) mit, und ESPHomes vergleichbarer Modus `ap_mode: wisp` leitet die Teilnehmer per NAT über Ethernet weiter. SONOFF nennt die Technik nicht. Messung M4 klärt es mit einem Mitschnitt auf dem CM5: Kommt der Verkehr mit der Adresse des Dongles an, ist es NAT.
- **Ebenfalls offen:** ob der Dongle nur weiterleitet, solange er selbst Internet sieht. SONOFF schreibt „nachdem das Gerät mit dem Internet verbunden ist“. ESPHomes WISP startet erst, wenn der Uplink eine Adresse und DNS-Server hat. Deshalb beantwortet das CM5 auf der Strecke DNS-Anfragen selbst (lokaler DNS-Dienst), und M4 prüft die Weiterleitung mit getrenntem LTE und Mieter-WLAN.

**Der Entwurf trägt in beiden Fällen**, weil jede Verbindung vom Panel ausgeht:

| Weg | Bei NAT | Bei echtem Routing |
| --- | --- | --- |
| Panel → Gateway (MQTT-Listener für ESP32-Panels, Kiosk für Android-Panels) | geht. Das CM5 sieht alle Panels unter der Adresse des Dongles. | geht. Das CM5 braucht eine feste Route ins Dongle-WLAN. |
| Gateway → Panel (ESPHome-API, OTA-Push, Diagnose) | geht nicht. Panels holen Updates selbst (ESPHome-OTA per `http_request`) oder bekommen sie am Werktisch. | geht |
| Matter, mDNS, IPv6-Link-Local über das Panel-Netz | geht nicht | nicht vorgesehen |
| Panel → Internet | Der Dongle leitet weiter, das CM5 entscheidet. Weiterleitung von eth0 nach LTE oder Mieter-WLAN ist je Wohnung eine Einstellung, Vorgabe aus. Bei NAT gilt sie für alle Panels einer Wohnung gemeinsam. ESPHome-Panels brauchen kein Internet, ein NSPanel Pro vielleicht für Updates. | dasselbe, aber je Panel filterbar |

**Adressen.** Die Strecke CM5–Dongle bekommt ein festes Kleinnetz außerhalb üblicher Heimnetze, Vorschlag `10.250.0.0/30`: CM5 `.1`, Dongle `.2` per „Manual Input“, Gateway und DNS des Dongles ist das CM5. Ein DHCP-Server auf eth0 ist nicht nötig. Das Dongle-WLAN darf diese Strecke nicht überschneiden. Eine Überschneidung mit dem Mieter-WLAN stört bei NAT nicht, weil die Panels nur die Adresse des CM5 auf der Strecke ansprechen. Bei echtem Routing muss das Dongle-WLAN auch vom Mieter-WLAN getrennt sein (M4).

**Firewall auf eth0.** Vom Dongle her nimmt das CM5 nur den MQTT-Listener für Panels und den Kiosk-Port an. Kein SSH, keine REST-API, kein MCP, keine Verwaltungsoberfläche. Die Zuordnung je Panel liegt auf Anwendungsebene: eigenes Broker-Konto je ESP32-Panel, eigenes Kiosk-Token je Android-Panel (Wand-Panel-Konzept, Karte 5E4E7658, Fassung 4 auf Branch `t3/wandtablet-steuerungskonzept`).

**Anschluss am CM5.** Das CM5-IO-WIRELESS-BASE hat einen RJ45 (Gigabit), einen USB-3.2-A, zwei USB-2.0-A, einen USB-Steckverbinder auf der Platine und einen M.2-B-Steckplatz für LTE (Waveshare). Der Dongle belegt einen USB-2.0-A (Zigbee braucht nur seriell) und den RJ45. Damit ist der bisher geplante Ethernet-Servicezugang belegt. Servicezugang vor Ort bleibt USB-C mit serieller Konsole ([Gateway-Updates](konzept-gateway-updates.md)). Wer vor Ort Ethernet braucht, steckt einen USB-Ethernet-Adapter an. Der gehört zum Werkzeug des Technikers, nicht zur Wohnung. Der Dongle sitzt wie bisher außerhalb des Metallkastens; nach außen führen jetzt ein USB-C-Kabel und ein Patchkabel. Mit Dauer-AP zieht der ESP32 mehr Strom als im Ruhebetrieb, SONOFF nennt 5 V/1 A als Versorgung. Ob der USB-2.0-Port das neben einem späteren LTE-Modul trägt, misst M8.

**CM5-WLAN für Mieter-WLAN und Matter over WLAN.** Der Funkchip des CM5 hat einen Funkteil. In der alten Planung hätte er Access Point und Client zugleich sein müssen, auf einem gemeinsamen Kanal, den der Router des Mieters bestimmt; deshalb war der zweite Stick vorgesehen. Jetzt ist er nur Client. Matter over WLAN braucht IPv6 und mDNS im selben Netz wie die Geräte, also im Mieter-WLAN. Das Dongle-WLAN taugt dafür nicht (NAT, kein mDNS über die Strecke). Fällt das Mieter-WLAN aus, sind Matter-WLAN-Geräte und Apple/Google Home weg. Zigbee-Regelung und Panels laufen weiter, denn die Panels hängen nur am Dongle. Das entspricht dem bisherigen Konzept: Matter-over-IP-Bridge im Mieter-WLAN.

**Zigbee-only, Thread entfällt.** Mit Matter über WLAN braucht das Gateway keinen Thread Border Router. Der MG24 bleibt Zigbee-Koordinator. Damit entfallen MultiPAN (b), der zweite Stick für Thread, die Host-Dienste `cpcd`, `zigbeed` und `otbr-agent` und deren Messung. Matter-over-Thread-Raumgeräte sind im Pilot nicht vorgesehen ([Rust-Konzept](konzept-rust.md#matter-over-thread-mit-dem-dongle-max), dort als zurückgestellt markiert). Kommt Thread später zurück, dann mit einem getrennten Funkteil, zum Beispiel dem von SONOFF für etwa März 2027 angekündigten Dongle mit getrennten Zigbee- und Thread-Chips, nicht mit MultiPAN.

**Sicherheit, Grundsatz 7.**

- **Die Regelkette bleibt, wie sie ist.** Zigbee läuft wie in (a) seriell über USB. Ob ein Neustart oder Absturz des ESP32 die USB-Strecke zum MG24 unterbricht, nennt SONOFF nicht. Die Web-Konsole bietet getrennte Neustarts für ESP32, MG24 und das ganze Gerät, das spricht für getrennte Wege, beweist es aber nicht. Messung M6 prüft es. Fällt M6 durch, bleibt der AP aus und es gilt der Rückfall unten.
- **Ein Passwort für alle Panels einer Wohnung.** Keine Bindung an MAC-Adressen, keine Allowlist im WLAN. Wer das Passwort hat, ist im Panel-Netz, kann dort aber nur den MQTT-Listener mit Konto oder den Kiosk mit Token erreichen. Das Passwort hat 24 zufällige Zeichen. Wird ein Panel ausgebaut, verliert es Konto bzw. Token. Das WLAN-Passwort wird nur gewechselt, wenn ein Panel verloren geht; dann wird es bei allen Panels der Wohnung neu eingetragen.
- **Die Web-Konsole des Dongles ist aus dem Panel-Netz erreichbar.** Der AP ist ursprünglich der Zugang zur Konsole, und über die Konsole lassen sich Modus und Firmware des Zigbee-Chips ändern. Deshalb bei der Werkseinrichtung: eigenes, langes Konsolen-Passwort (nie das WLAN-Passwort), „IP Whitelist“ mit der Adresse des CM5, eWeLink-Remote, MQTT und Webhooks der Konsole aus, „Automatic Updates“ aus. Ob sich die Konsole auf Ethernet beschränken lässt, ist nicht dokumentiert (M5). Modus und Firmwarestand meldet der Agent wie bisher an Fleet.
- **Verschlüsselung und Sendeleistung.** WPA-Stufe und Sendeleistung nennt SONOFF nicht. Ist es nur WPA2-PSK, ist das mit einem 24-stelligen Zufallspasswort hinnehmbar, weil die Rechte auf Anwendungsebene liegen. Die Sendeleistung lässt sich laut Doku nicht begrenzen; das Netz reicht also in Nachbarwohnungen, geschützt nur durch das Passwort.
- **Offener Einrichtungs-Hotspot.** Beim ersten Start ist der AP ohne Passwort offen. Die Werkseinrichtung setzt sofort das Passwort, M1 prüft, dass er nach Stromausfall und Werks-Neustart nicht wieder offen ist.

**Kosten je Wohnung** gegenüber Variante (a) mit Panel-Stick: −50,19 € für den Stick, rund +3 € für ein kurzes Patchkabel (Schätzung). Ein USB-Ethernet-Adapter (rund 15 €, Schätzung) einmal je Techniker.

### Warum nicht MultiPAN (Stand 3.12.2026, weiter gültig)

MultiPAN teilt den einen Funkteil des MG24 in Zeitscheiben. SONOFF schreibt am 23.11.2026, die Kommunikation sei „time-shared rather than truly simultaneous“, und die aktuelle Firmware löse „nicht alle MultiPAN-Stabilitätsprobleme“. Auf dem Gateway kämen `cpcd`, `zigbeed` und `otbr-agent` in die Zigbee-Kette, beide Netze müssten auf demselben Kanal funken, und Zigbee2MQTT schreibt „Multiprotocol firmware is not supported“. Home Assistant führt Multiprotocol seit 2024 als experimentell. Mit dem Wegfall von Thread ist die Frage für den Pilot erledigt.

### Varianten

| Variante | Vorteile | Risiken | Mehrkosten je Wohnung | Reife (Dez. 2026) |
| --- | --- | --- | ---: | --- |
| **(e) Dongle-AP fürs Panel: USB-C für Zigbee und Strom, Ethernet für das Panel-Netz, CM5-WLAN nur im Mieter-WLAN** (Empfehlung) | Kein zweiter WLAN-Stick und kein AP auf dem CM5. Panel-Netz unabhängig vom Mieter-WLAN, Kanal wählt der Dongle abseits von Zigbee. Werksfirmware, keine fremde Firmware. Zigbee bleibt seriell am USB. MG24 nur im offiziellen Koordinator-Modus. | NAT oder Routing ungemessen, Weiterleitung ohne Internet ungeklärt. Ein Passwort für alle Panels. Web-Konsole im Panel-Netz erreichbar. WPA-Stufe und Teilnehmerzahl unbekannt. Einfluss von ESP32-Neustart und AP-Last auf Zigbee ungemessen. RJ45 des Carriers belegt. | rund −47 € | Herstellerfunktion, **für uns ungemessen**; M4 bis M8 vor dem ersten Panel |
| **(a) Dongle nur am USB, Panels über USB-WLAN-Stick am CM5** (Rückfall) | Gemessener Standardaufbau für den AP mit `hostapd`, Schlüssel je Gerät und MAC-Bindung möglich (Wand-Panel-Konzept, Karte 5E4E7658, Variante A). | Zweiter Stick, eigener AP-Dienst auf dem CM5, Treiber- und USB-Fragen des Sticks. | +50,19 € gegenüber (e) | reif |
| **(b) MultiPAN für Zigbee und Thread** | Ein Stick für beide Funknetze | Siehe oben. Mit Thread entfällt der Anlass. | – | **entfällt** |
| **(c) Dauer-AP mit fremder Firmware (ESPHome)** | Volle Kontrolle über Kanal und Modus | Fremde Firmware auf dem Koordinator. Durch die AP-Funktion der Werksfirmware überholt. | – | **entfällt** |
| **(d) Dongle als Netzwerk-Koordinator über Ethernet/PoE** | Freier Einbauort weit vom Kasten | ESP32-Brücke in der Regelkette. In (e) läuft Zigbee bewusst weiter über USB. | +10–25 € | Option nur für Einbauorte, die mit USB-C nicht erreichbar sind; Entscheidung nach der Reichweitenmessung (Karte EC15624B) |

### Empfehlung

1. **Pilot mit (e).** Der Dongle hängt per USB-C (Zigbee-Koordinator, Strom) und per Ethernet (Panel-Netz) am CM5. Der MG24 läuft nur als Zigbee-Koordinator. Der AP der Werksfirmware ist an, mit eigenem Passwort je Wohnung, und „Internet Connection“ ist an. Ob ein Panel ins Internet darf, entscheidet das CM5, Vorgabe aus. Das CM5-WLAN ist nur Client im Mieter-WLAN, für den Ersatzweg zu Fleet und für Matter over WLAN.
2. **Bedingung für das erste Panel in einer Wohnung:** M4, M5 und M6 im Labor bestanden. Die Zigbee-Basis (M3) hängt nicht daran und läuft sofort. Fällt M4 oder M6 durch, gilt der Rückfall (a) mit dem USB-WLAN-Stick. Der Stick wird nicht vorab bestellt.
3. **Thread entfällt.** MultiPAN wird nicht gemessen. Kommt Thread zurück, dann mit getrenntem Funkteil.
4. **Werkseinrichtung je Dongle** (Fleet-Spezifikation, Abschnitt Werkseinrichtung): Konsolen-Passwort, AP-Passwort je Wohnung, „Internet Connection“ an, AP aus, solange die Wohnung kein Panel hat, feste Adresse auf Ethernet, IP Whitelist, Auto-Update, eWeLink-Remote, MQTT und Webhooks der Konsole aus. Passwörter liegen wie die übrigen Gerätegeheimnisse lokal und nur verschlüsselt im Fleet-Backup, nie in Logs oder im Repository.

**Ehrlich zur Reife:** Lino hatte recht, die Fassung vom 3.12. lag beim Dauer-AP falsch. Der Dauer-AP mit Passwort und Weiterleitung ist eine dokumentierte Herstellerfunktion, und Linos Aufteilung löst zwei Probleme auf einmal: Das CM5 muss nicht mehr AP und Client auf einem Funkteil sein, und der Zigbee-Chip bekommt den einfachsten Modus. Unbelegt sind die Technik der Weiterleitung, die Verschlüsselungsart und die Frage, ob AP-Last oder ein ESP32-Neustart den Zigbee-Pfad berühren. Das sind Labormessungen von Stunden bis wenigen Tagen, keine Grundsatzfragen.

### Messplan für den Pilot und das Labor

| Nr. | Was | Aufbau | Erfolgskriterium | Wo |
| --- | --- | --- | --- | --- |
| M1 | Werkseinrichtung des Dongles | Dongle neu, Telefon sucht `SONOFF_Dongle-M_*`, dann Einrichtung nach Liste | Nach der Einrichtung verlangt der AP das neue Passwort, die Konsole ihr eigenes. Auto-Update, eWeLink-Remote, MQTT und Webhooks sind aus. Nach Stromausfall und Neustart bleibt alles so, kein offener Hotspot. | Pilot |
| M2 | Antennenzuordnung | Beide SMA-Buchsen nacheinander mit und ohne Antenne, LQI in Zigbee2MQTT und WLAN-RSSI | Zuordnung Buchse ↔ Chip dokumentiert | Pilot |
| M3 | Zigbee-Basis | 3 Räume, W100 und Fühler, 7 Tage, Dongle am USB | Kein Koordinator-Neustart, Ausfallquote der Messwerte unter 1 %, Taste bis Schaltentscheidung unter 2 s | Pilot |
| M4 | Panel-Netz: NAT oder Routing | Laptop und ein Panel im Dongle-WLAN, CM5 mit Mitschnitt auf eth0, einmal mit Internet, einmal mit getrenntem LTE und Mieter-WLAN | Quelladresse dokumentiert (Dongle = NAT, Panel = Routing). Adressbereich, DHCP, DNS und WPA-Stufe des Dongle-WLANs dokumentiert. Panel erreicht MQTT-Listener und Kiosk auch ohne Internet. Panel erreicht ohne Freigabe kein Internet. | Labor |
| M5 | Was das Panel-Netz sieht | Portscan aus dem Dongle-WLAN auf Dongle und CM5 | Am CM5 nur die zwei Ports offen. Am Dongle nur die Konsole mit Passwort. Dokumentiert, ob sich die Konsole aufs Ethernet beschränken lässt. | Labor |
| M6 | ESP32 und Zigbee entkoppelt | Neustart des ESP32 über die Konsole, Abziehen des Ethernet-Kabels, AP unter Dauerlast, jeweils bei laufendem Zigbee2MQTT | Zigbee2MQTT bleibt verbunden oder ist ohne Handgriff in unter 1 min zurück, kein Messwert länger als einen Regelzyklus verloren | Labor |
| M7 | Koexistenz im 2,4-GHz-Band | 3 Panels und ein Laptop mit Dauerverkehr im Dongle-WLAN, CM5-WLAN im Mieter-WLAN, Zigbee auf 25/26, 7 Tage parallel zu M3 | Zigbee-Paketverlust und Latenz höchstens 10 % schlechter als M3, gewählter WLAN-Kanal des Dongles notiert | Labor, danach Pilot |
| M8 | Strom am USB-Port | Stromaufnahme des Dongles mit AP unter Last am USB-2.0-Port, später mit LTE-Modul | Spannung am Dongle nie unter 4,75 V, kein USB-Reset im Kernel-Log | Labor |
| M9 | Matter over WLAN über das CM5-WLAN | Ein Matter-WLAN-Gerät im Mieter-WLAN anlernen und bedienen, Kanalwechsel des Mieter-Routers | Gerät bleibt bedienbar oder kommt selbst zurück. Zigbee und Panels unbeeinträchtigt. | Labor |

### Quellen (abgerufen am 3.12. und 5.12.2026)

- SONOFF Dongle-M: [Einstieg](https://dongle.sonoff.tech/guide/dongle-m/donglem-getting-started/), [Hardware-Spezifikation](https://dongle.sonoff.tech/guide/dongle-m/hardware-specification-dongle-m/), [Stromversorgung und Anschluss](https://dongle.sonoff.tech/guide/dongle-m/power_supply_and_connection/), [Web-Konsole (AP Settings, Internet Connection, Ethernet- und WLAN-Einstellungen, Kanal, IP Whitelist, Neustarts)](https://dongle.sonoff.tech/guide/dongle-m/web_console/), [ESP32-Firmware-Versionshinweise](https://dongle.sonoff.tech/guide/dongle-m/donglem_esp32_firmware_release_notes/), [Firmware flashen](https://dongle.sonoff.tech/guide/dongle-m/firmware_flashing_guide/), [FAQ](https://dongle.sonoff.tech/guide/dongle-m/donglem_faq/)
- SONOFF-Blog: [MultiPAN in Home Assistant](https://sonoff.tech/blogs/news/how-to-use-multipan-in-home-assistant-with-sonoff-dongle) (11.7.2025, Antworten vom 17.8. und 23.11.2026), [Multiprotocol is Not Dead](https://sonoff.tech/blogs/news/multiprotocol-is-not-dead-zbdongle-e-revives-zigbee-thread-potential) (14.7.2025)
- CNX Software: [Dongle Max (Dongle-M)](https://www.cnx-software.com/2025/09/17/sonoff-dongle-max-dongle-m-poe-based-zigbee-thread-gateway-esp32-mg24/)
- Waveshare: [CM5-IO-WIRELESS-BASE (Anschlüsse)](https://www.waveshare.com/cm5-io-wireless-base.htm)
- Espressif: [ESP-IDF lwIP, NAPT und Portweiterleitung](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-guides/lwip.html), [ESP-IDF Wi-Fi Driver 5.5](https://docs.espressif.com/projects/esp-idf/en/v5.5.6/esp32/api-guides/wifi.html)
- ESPHome: [WiFi-Komponente (`ap_mode: always_on` und `wisp` mit NAT über Ethernet)](https://esphome.io/components/wifi/)
- Silicon Labs: [Multiprotocol auf Linux, Systemarchitektur](https://docs.silabs.com/zigbee/8.2.2/multiprotocol-solution-linux/system-architecture), [Multi-PAN-RCP-Performance](https://docs.silabs.com/zigbee/9.0.0/multi-pan-rcp-performance-for-openthread-and-zigbee/06-test-results-summary)
- Zigbee2MQTT: [EmberZNet-Adapter](https://www.zigbee2mqtt.io/guide/adapters/emberznet.html); Home Assistant: [Forum: Multiprotocol deprecated](https://community.home-assistant.io/t/siliconlabs-multiprotocol-deprecated-alternatives-to-sonoff-e/932969)

## Mobilfunk, Speicher und Abnahme

- **Cat-1 für den Pilot.** SIMCom A7670E, theoretisch bis 10/5 Mbit/s (Down-/Uplink). Für das eigene Carrierboard ist EG915U EU (Cat-1 bis) eine Alternative mit vergleichbaren nominellen Datenraten. LTE-M (z. B. Quectel BG95, bis 588/1119 kbit/s) passt besser zu selten sendenden Batteriesensoren. Beim Gateway brauchen dauerhaft erreichbare Wartung und größere Updates mehr Reserve. Bei 200 MB sind es theoretisch knapp 3 Minuten bei 10 Mbit/s und etwa 45 Minuten bei 588 kbit/s, jeweils zuzüglich Praxisverlusten. LTE-Bänder und APN, ausgehenden UDP-Verkehr und Wiederanmeldung je Einsatzort prüfen. [SIMCom A7670X](https://cn.simcom.com/product/A7670X.html), [Quectel EG915U](https://www.quectel.com/product/lte-cat-1-bis-eg915u-series/), [Quectel BG95 Datenblatt](https://developer.quectel.com/en/wp-content/uploads/sites/2/2024/11/Quectel_BG95_Series_LPWA_Specification_V2.0.pdf)
- **Datenvolumen in dezimalen MB je 30 Tage.** Rund 50–100 MB Basis, 20–100 MB bei typischer Fernnutzung (Annahme) und 100–300 MB je gewöhnlichem Update. Ein Starttarif mit 1 GB/Monat deckt diese Fälle ab. Größere OS-Images und Wiederholungen separat budgetieren. Vollrechnung und Tarifvergleich stehen im [Fleet-Konzept](konzept-fleet.md#datenvolumen-und-tarif).
- **16 GB eMMC als Mindestziel des Piloten.** Richtwerte: 3 GiB OS, 4 GiB für zwei Anwendungsstände, 3 GiB für Datenbank und Protokolle mit Retention, 2 GiB für Staging/Recovery, mindestens 2 GiB frei. Hersteller-GB und formatierte GiB unterscheiden sich. Für große Datenbanken, OS-Slots oder mehrmonatige Historie mit realem Datenbestand neu dimensionieren. Diese Aufteilung ist ohne Imagegrößenmessung eine Hypothese.
- **RAM.** Ziel 2 GB, Auswahl nach Lasttest statt Binärgröße. Python und Rust jeweils mit und ohne z2m und Matter auf demselben Gerät messen. Hypothesen und Verfahren stehen im [Rust-Konzept](konzept-rust.md#speichervergleich-auf-kleiner-hardware).

Abnahme im Labor mit der späteren Einbaulage. LTE mit abgezogenem Mieter-WLAN, WLAN-Fallback mit getrenntem LTE, beide Internetwege aus bei laufendem Wohnungs-WLAN und Kaltstart ohne Internet prüfen. Nach Stromausfall müssen Uhrzeit, Heizplan, Zigbee-Zuordnung und letzter gültiger Zustand sicher wiederhergestellt werden. Nachweis durch Sensorwechsel, Heizschaltung und Tastenereignis, Matter-Schreibvorgang im WLAN, Geräte- und WAN-Logs sowie Messungen zu Strom, Mobilfunkverbrauch, Speicher und Temperatur. Bei Ausfall des Wohnungs-WLANs bleiben Zigbee-Bedienung und Regelung verfügbar. Für die Vor-Ort-Diagnose dient USB-C mit serieller Konsole und lokaler Authentifizierung. Der Ethernet-Anschluss des Carriers ist seit 5.12.2026 mit dem Dongle belegt; wer Ethernet braucht, steckt einen USB-Ethernet-Adapter an.

**Offene Entscheidung vor einem Pilot.** CM4 mit Cat-1 und lokalem Dongle-M als erste Musterplattform (Empfehlung), oder Seeed als sofort vergleichbare Industrievariante mit LTE-Nachrüstung. Eigenen Carrier nach Pilot und Stückzahlkalkulation bewerten.
