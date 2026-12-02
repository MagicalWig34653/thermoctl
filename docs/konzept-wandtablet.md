# Konzept: Wandtablett über das eigene WLAN des Gateways

Planungsstand 2.12.2026 (Karte 5E4E7658). Das Konzept löst keine Bestellung und keinen Einbau aus. Alle Preise sind Listenpreise oder Schätzungen vom Recherchetag und vor einer Beschaffung zu prüfen. Es ergänzt das [Gateway-Konzept](konzept-hardware.md) und das [Fleet-Konzept](konzept-fleet.md) (Mieter-WLAN, Link-Management). Der Kiosk selbst ist bereits gebaut ([Bedienung, Kiosk](bedienung.md#kiosk)); dieses Konzept beschreibt, was um ihn herum fehlt.

## Empfehlung in Kürze

- **Netz.** Das Gateway betreibt ein verstecktes WPA3-WLAN auf einem **eigenen USB-Funkmodul** (5 GHz). Das eingebaute WLAN des CM4 bleibt Client im Mieter-WLAN. So gibt der Mieter-Router den Kanal des Tablett-WLANs nicht vor, und 5 GHz bleibt aus dem Band von Zigbee heraus. Das Tablett bekommt einen eigenen Schlüssel, ist per MAC-Allowlist zugelassen, hat kein Internet und erreicht ausschließlich einen schlanken Kiosk-Listener des Gateways.
- **Funkmodul.** Ob das eingebaute WLAN allein genügt, entscheidet ein Labortest. Auf dem CM4 ist ein Access Point gleichzeitig mit dem Mieter-WLAN nur auf demselben Kanal möglich, WPA3 im Access-Point-Betrieb des Broadcom-Treibers ist nicht belegt, und gleichzeitiger Betrieb stürzte unter Raspberry Pi OS Trixie ab. Der zweite Stick kostet rund 40 € und nimmt das Risiko aus dem Pilot.
- **Tablett.** Für den Pilot ein **Linux-Panel mit Waveshare-Optik** (Variante A) und zum Probieren schon jetzt ein vorhandenes Android-Tablett mit Fully Kiosk Browser (Variante D, 8,90 € Lizenz). Lässt sich ein Netzwerkkabel zur Wand legen, entfällt das ganze WLAN und ein PoE-Panel (Variante E) ist die einfachste Lösung.
- **Oberfläche.** Die Kiosk-Ansicht kann Räume, Soll und Ist, Sollwert, Boost und das Aufheben einer Übersteuerung schon. Neu sind die Kopplung per QR, ein Kiosk-Listener ohne Verwaltungsrouten, ein Signal für „Display aus“ und die Liste gekoppelter Geräte.
- **Fragen an Lino** stehen gesammelt am Ende unter „Offene Entscheidungen“.

## Ausgangslage und Annahmen

- Das Gateway (CM4 in einem Waveshare-Metallgehäuse, LTE, Zigbee-Stick) regelt lokal. Mobilfunk ist der reguläre Weg nach außen, das Mieter-WLAN ist optional und trägt Matter und Home Assistant.
- Das Wandtablett soll die Wohnung auch dann bedienen, wenn kein Mieter-WLAN eingerichtet ist oder es ausfällt. Es braucht dafür weder Internet noch Fleet.
- Das Tablett zeigt nur thermoctl: Räume, Ist, Soll, Boost. Einstellungen, Personen, Geräte und Verlauf bleiben ihm verschlossen.
- Der Aufstellort liegt in Funkreichweite des Gateways. Die Antennenführung aus dem Metallgehäuse steht in der Karte „Antennenkonzept“ (4366C90C) und wird hier nur vorausgesetzt.

## Netz

![Netzplan: Wandtablett, Gateway mit zwei Funkmodulen, Mieter-Router, Mobilfunk](bilder/wandtablet/netzplan.svg)

### Reicht das WLAN des CM4?

| Frage | Befund | Folge |
| --- | --- | --- |
| Access Point und Mieter-WLAN auf einem Funkchip gleichzeitig | Der Broadcom-Chip des CM4 (CYW43455) unterstützt einen virtuellen AP neben dem Client, aber nur auf demselben Kanal. Wechselt der Mieter-Router den Kanal, wechselt der AP mit, und das Tablett verbindet sich neu. | Kanalwahl liegt beim Mieter, nicht bei uns. |
| WPA3 im AP-Betrieb | Berichte zu SAE im AP-Betrieb auf dem Pi sind gemischt: Einige Anwender haben ein funktionierendes WPA3-WLAN, andere melden Passwortfehler. Der Betrieb hängt an Firmware und Kernel. | Muss im Labor mit der echten Firmware gezeigt werden, sonst Rückfall auf WPA2. |
| Stabilität bei gleichzeitigem Client und AP | Ein Bericht beschreibt Abstürze der Firmware im gleichzeitigen Betrieb unter Raspberry Pi OS Trixie (auf einem Pi 5 mit demselben Chip), stabil unter Bookworm. | Betriebssystemstand festnageln, Dauertest. |
| 2,4 GHz mit Zigbee | Das eingebaute WLAN teilt das Band mit dem Zigbee-Stick. Siehe Kanalplanung im [Rust-Konzept](konzept-rust.md). | Weiteres Argument für 5 GHz auf eigenem Modul. |
| Metallgehäuse | Das Waveshare-Gehäuse liefert keine Antennenöffnungen mit. | Antenne außerhalb, siehe Antennenkonzept. |

**Empfehlung.** Ein USB-WLAN-Stick mit MediaTek MT7921AU, zum Beispiel Alfa AWUS036AXML, als Access Point auf 5 GHz (Kanal 36–48, nicht DFS-pflichtig). Für WPA3-APs auf diesem Chipsatz gibt es Praxisberichte, der Kernel muss mindestens 5.19 sein. Für den Pi 4 und den CM4 gibt es Meldungen über Probleme am USB-Bus und über den Bluetooth-Treiber (`btusb`); der Stick gehört darum in den Labortest. Der Stick sitzt außerhalb des Metallgehäuses an einem kurzen USB-2-Kabel, damit USB-3-Störungen und Abschirmung wegfallen. Als Rückfall gelten ältere WLAN-5-Sticks (MT7612U), die im AP-Betrieb bewährt sind; ihre WPA3-Tauglichkeit ist nicht geprüft.

### Der Access Point

| Eigenschaft | Festlegung | Anmerkung |
| --- | --- | --- |
| Verschlüsselung | WPA3-SAE mit erzwungenem Schutz der Management-Frames (802.11w) | Kein Mischmodus mit WPA2, solange das Tablett WPA3 kann. |
| Schlüssel | Pro Gerät ein eigenes Passwort (24 Zeichen, zufällig), per `sae_password` an die MAC-Adresse gebunden | Gibt das Tablett jemand weiter, kann ein anderes Gerät den Schlüssel nicht nutzen. |
| Allowlist | `accept_mac_file` mit den gekoppelten Geräten | Nur Zusatz: MAC-Adressen lassen sich fälschen. Der Schutz ist der Schlüssel. |
| Versteckte SSID | `ignore_broadcast_ssid` | Kein Schutz, nur weniger Rauschen. Mit Kennung, die nichts über die Wohnung verrät. |
| MAC-Randomisierung | Im Tablett für dieses Netz ausschalten (Android: „Geräte-MAC verwenden“) | Sonst ändert sich die Adresse und die Bindung greift ins Leere. |
| Sendeleistung | Auf das Nötige begrenzen (`iw dev <if> set txpower`), 10–15 dBm | Weniger Reichweite in Nachbarwohnungen. |
| Clients | Höchstens 3 Geräte, Client-Isolation | Mehr Wandtabletts nur bei Bedarf. |
| Adressen | Eigenes Netz 10.42.0.0/29, DHCP und Namensauflösung nur für den eigenen Namen | Kein Routing und kein NAT in die anderen Netze. |
| Erreichbar | Nur der Kiosk-Listener (Vorschlag Port 8080) | Kein SSH, kein MQTT, kein MCP, keine REST-API, keine Verwaltungsoberfläche. |
| Zeitgesteuert | AP läuft nur, solange mindestens ein gekoppeltes Gerät eingetragen ist | Ohne Tablett strahlt das Gateway nichts aus. |

Das Gateway überwacht den Access Point wie jeden Dienst und startet ihn neu. Fällt er aus, zeigt das Tablett den vorhandenen Hinweis „Keine Verbindung zum Server“. Die Regelung ist davon nicht betroffen.

### Mieter-WLAN als Rückfall

| Betriebsart | Wann | Verhalten |
| --- | --- | --- |
| **A. Nur Access Point** | Kein Mieter-WLAN eingerichtet (Normalfall mit LTE) | Tablett ist im Gateway-WLAN, mehr gibt es nicht. |
| **B. Access Point und Mieter-WLAN** | Mieter-WLAN eingerichtet ([Einmal-Link](konzept-fleet.md#öffentlicher-einmal-link-fürs-mieter-wlan)) | Beide Funkmodule arbeiten unabhängig. Die Link-Verwaltung für LTE und WLAN bleibt unverändert; das Tablett-Netz taucht darin nicht auf. |
| **C. Tablett wechselt selbst** | Gateway-WLAN fällt aus, das Mieter-WLAN lebt | Das Tablett speichert beide Netze und bevorzugt das Gateway-WLAN. Funktioniert nur, wenn das Mieter-WLAN Geräte untereinander zulässt (keine Client-Isolation) und das Gateway dort unter demselben Namen erreichbar ist. |

Beim Rückfall C ist ein **fester Hostname** entscheidend: Das Kiosk-Cookie gilt je Adresse. Wer mal `10.42.0.1` und mal eine Adresse im Mieter-WLAN aufruft, muss das Token zweimal einlösen. Der Hostname müsste im Gateway-WLAN vom eigenen DHCP und im Mieter-WLAN per mDNS auflösen. Das ist ein Laborpunkt. Rückfall C ist optional; der Pilot kommt mit A und B aus.

### Kopplung per QR-Code

![Ablauf der Kopplung per QR-Code](bilder/wandtablet/kopplung-ablauf.svg)

| ① WLAN beitreten | ② Kiosk öffnen |
| --- | --- |
| ![Beispiel-QR für das WLAN](bilder/wandtablet/qr-beispiel-wlan.svg) | ![Beispiel-QR für die Kiosk-Adresse](bilder/wandtablet/qr-beispiel-kiosk.svg) |
| `WIFI:T:SAE;S:…;P:…;H:true;;` Android 10 und neuer sowie iOS lesen es mit der Kamera. | `http://10.42.0.1:8080/kiosk/<token>`, wie die heutige Einlösung. |

Beide Codes sind Beispiele ohne Gültigkeit. Der Schlüssel erscheint wie das Kiosk-Token heute **genau einmal** und ist nur im Kopplungsfenster abrufbar. Ein Gerät wird erst nach dem Beitritt mit seiner MAC-Adresse verknüpft, weil sie vorher unbekannt ist. Dafür muss der Eintrag im Fenster auf jede Adresse passen und danach an die erste beitretende gebunden werden. Ob der Platzhalter-Eintrag bei WPA3 zuverlässig funktioniert, ist unsicher: In der hostapd-Diskussion steht, dass er sich anders verhält als bei WPA2-PSK. Der Labortest entscheidet; als Rückfall dient WPA2-PSK je Gerät über `wpa_psk_file` (dort ist der Platzhalter dokumentiert), mit demselben Rest des Ablaufs.

Der QR-Code für das WLAN braucht keinen Zugriff auf das Gateway: Wer das Tablett in der Hand hat und die Kopplungsseite sieht, ist am Verwaltungsrechner angemeldet. Ein Tablett ohne diese Anmeldung kann nichts koppeln.

### Sicherheit

| Gefahr | Gegenmaßnahme |
| --- | --- |
| Raten des WLAN-Passworts | SAE ist gegen Offline-Raten gebaut; 24 zufällige Zeichen, ein Schlüssel je Gerät. |
| Gestohlenes oder weitergegebenes Tablett | „Gerät entfernen“ löscht Schlüssel, Allowlist-Eintrag und Kiosk-Token. Der Kiosk-Zugang ist ohnehin auf Räume und Sollwert beschränkt. |
| Nachbar mit eigenem Gerät | Schlüssel plus MAC-Bindung, eingeschränkte Sendeleistung. |
| Angriff aus dem Tablett heraus | Isolation, Firewall und Kiosk-Listener: Das AP-Netz erreicht keine Verwaltungsroute, keine REST-API und keinen Broker. |
| Dauerhaft hinterlegte Zugangsdaten auf dem Tablett | Der Kiosk-Zugang trägt nur `zone.read`, `setpoint.write`, `override.create`, `override.cancel` je gewählter Zone ([`domain/kiosk.py`](../thermoctl/domain/kiosk.py)). |
| Passwort im Klartext in Backups | Der Schlüssel wird wie die anderen Gerätegeheimnisse lokal und nur verschlüsselt im Fleet-Backup gehalten, nie in Logs. |

## Das Tablett

### Kriterien

Gewichtet nach dem, was im Betrieb weh tut: Dauerbetrieb ohne Akku-Risiko, Stromweg, Anzeige aus bei Abwesenheit, Updates ohne Internet, Optik zum Gateway, Preis.

| | A. Waveshare PI5-HMI 10,1" | B. Waveshare 7" DSI mit Gehäuse | C. Raspberry Pi Touch Display 2 | D. Android-Tablett + Wandhalter | E. ALLNET PrimeOne-100 PoE | F. Seeed reTerminal DM 10,1" |
| --- | --- | --- | --- | --- | --- | --- |
| Art | Alu-Gehäuse mit Display, Pi 5 wird selbst eingesetzt | Display mit Schutzgehäuse, Pi 4 wird selbst eingesetzt | Display ohne Gehäuse, beliebiger Pi außer Zero | Handelsübliches Tablett (z. B. Samsung Tab A) | Android-13-PoE-Tablett | Industrielle Bedieneinheit mit CM4 |
| Größe, Auflösung | 10,1", 1280 × 800 | 7", 1024 × 600 | 7", 720 × 1280 | 10–11" | 10,1", 1280 × 800 | 10,1", 1280 × 800 |
| Wandmontage | Halterungen (4 Stück) laut Händlerseite, Eignung für die Wand vor Kauf prüfen | Gehäuse als Standfuß, Wandlösung selbst bauen | selbst bauen | Handelsübliche Wandhalter, auch Unterputz-Varianten | Unterputz- und Hohlwandrahmen mit Blenden | VESA, Hutschiene, Einbau |
| Strom | 5 V/5 A Netzteil, im Gehäuse oder Unterputz | 5 V vom Pi | 5 V vom Pi | Unterputz-USB-C-Netzteil oder PoE-Adapter | **PoE** (Kabel nötig) | 12–24 V DC, PoE optional (12,95 W) |
| Dauerbetrieb | kein Akku | kein Akku | kein Akku | **Akku bläht sich bei Dauerladung** (Ladegrenze prüfen) | Akku je nach Modell | kein Akku |
| Anzeige aus | Kein Näherungssensor dokumentiert (die Produktabbildung zeigt eine Öffnung für eine Frontkamera, vor Kauf klären); Präsenzsensor am GPIO oder Meldung über das Gateway | wie A | wie A | Fully: Bewegungserkennung per Frontkamera, Zeitplan | über Android-App | wie A |
| Kiosk | Chromium im Vollbild, systemd | wie A | wie A | Fully Kiosk Browser mit Admin-PIN | Fully oder eigene App | wie A |
| Updates ohne Internet | `apt` aus dem Wartungsfenster | wie A | wie A | Herstellerzusage prüfen; Updates im Wartungsfenster | Hersteller | Hersteller |
| Preis (Richtwert) | 203 USD Display (Seitenabruf, Zuordnung zur 10,1"-Option prüfen) plus Pi 5, Netzteil, Kühler (rund 300 € gesamt) | 70 USD Display plus Pi 4, Netzteil (rund 150 €) | 55–70 € Display plus Pi, Netzteil, Gehäuse (rund 130–180 €) | Tablett rund 180 € (Schätzung) plus Halter 190–240 € plus Fully 8,90 € | rund 351 € brutto, Rahmen und Blenden extra | 516 USD |
| Optik zum Gateway | schwarze Front, Alu-Gehäuse | schwarzes Kunststoffgehäuse | nackte Platine | Tablett mit Halter | Kunststoff, Blende wählbar | Druckguss, industriell |

### Die Kandidaten

#### A. Waveshare PI5-HMI-080C, 10,1"

Alu-Gehäuse mit Display und schwarzer Front, optisch nah am schwarzen Metallgehäuse des Gateways. Der Pi 5 wird im Gehäuse eingesetzt und ist nicht dabei (BYO). Display 10,1" mit 1280 × 800, 10-Punkt-Touch. Kein Akku, keine Mobilfunk-Updates, volle Kontrolle über Betriebssystem und Kiosk. Nachteile: Pi 5 braucht ein 5-V/5-A-Netzteil (27 W) und Kühlung; Unterputz ist mit dem Gehäuse nicht vorgesehen, das Panel würde auf der Wand stehen.

#### B. Waveshare 7" DSI LCD (C) mit Gehäuse

Kleiner und günstiger, 1024 × 600. Das Schutzgehäuse passt laut Hersteller nur zum Pi 4B, die Wandmontage ist Eigenbau.

#### C. Raspberry Pi Touch Display 2, 7"

Offizielles Display, 720 × 1280 im Hochformat, ohne Gehäuse. Läuft an allen Pi mit DSI außer dem Zero, bezieht den Strom vom Pi. Wer den Rahmen baut, bekommt die billigste Linux-Lösung.

#### D. Android-Tablett mit Wandhalter und Fully Kiosk

Schnell, flexibel und mit Fully mehr Kioskfunktionen als jede Linux-Lösung (Bewegungserkennung per Kamera, Bildschirmschoner, Zeitplan, Admin-PIN). Fully PLUS kostet 8,90 € je Gerät. Die Nachteile sind die Dauerladung (Akku kann sich blähen) und die Herstellerupdates. Der Wandhalter von Displine (Unterputzversion, mit Netzteil) kostet laut Katalogseite 190–480 €, je nach Ausführung. Die Zuordnung der Preise zu den Varianten ist unklar und vor Beschaffung zu prüfen.

#### E. ALLNET PrimeOne-100, PoE

Fertiges Android-13-Tablett, RK3568, 4 GB RAM, 16 GB, 1200 × 800, PoE über ein Kabel. Passende Rahmen für Unterputz und Hohlwand mit Blenden. Setzt ein Netzwerkkabel zum Aufstellort voraus; dann braucht es kein WLAN. Deutscher Händler, Gewährleistung.

#### F. Seeed reTerminal DM, 10,1"

Industriell, IP65-Front, CM4 mit Linux, PoE optional. Die Preislage und das Gewicht (1,8 kg) sind für ein Wohnungs-Wandtablett Overkill. Als Referenz für den Funktionsumfang interessant.

### Wahl

1. **Zum Probieren sofort:** Ein vorhandenes Android-Tablett auf dem Tisch, Fully Kiosk (Lizenz 8,90 €), Gateway-WLAN im Labor. Kein Einbau, keine Bestellung außer der Lizenz.
2. **Pilot:** Variante A, weil das Gerät zum Gateway passt, keinen Akku hat und wir das Betriebssystem kennen. Dazu ein kleiner Präsenzsensor für „Anzeige aus“ (s. u.).
3. **Wenn ein Kabel möglich ist:** Variante E. Dann entfällt das WLAN-Konzept vollständig.

### Strom und Montage

- **Unterputz mit 230 V.** Das Netzteil kommt hinter das Panel in eine Unterputzdose. Das ist **Aufgabe einer Elektrofachkraft** und in einer Mietwohnung nur mit Zustimmung des Vermieters. Wo das nicht geht: Steckernetzteil in einer vorhandenen Steckdose, flaches Kabel in einem Kabelkanal.
- **PoE.** Nur mit Kabel und PoE-Einspeisung. Bei Tablett-Varianten ein PoE-Splitter auf USB-C.
- **Netzteil des Pi 5** braucht 5 V/5 A. Ein knapp ausgelegtes Netzteil lässt das Panel im Betrieb neu starten.
- **Akku.** Bei Android-Tablett auf ein Gerät mit Ladegrenze achten oder einen Akku-losen Betrieb vorsehen. Dauerhaft geladene Akkus blähen sich auf (Anwenderberichte).

### Anzeige aus

- **Android mit Fully:** Bewegungserkennung über die Frontkamera weckt den Bildschirm, ein Zeitplan dunkelt ihn ein. Die Kamera arbeitet lokal; das gehört in die Hinweise an den Mieter.
- **Linux-Panel:** Kein Näherungssensor an Bord. Ein Präsenzsensor am GPIO (zum Beispiel ein mmWave-Radar, einige Euro) oder ein Zigbee-Präsenzmelder in der Wohnung, dessen Zustand das Gateway an das Tablett meldet. Die Hintergrundbeleuchtung wird über den Systemdienst geschaltet; bei Berührung geht sie wieder an.
- **Gemeinsam:** Die Kiosk-Ansicht sollte nachts und bei Leerlauf dunkel oder schwarz sein (OLED gibt es nicht, IPS leuchtet durch).

### Stückliste

**Pilot-Empfehlung (Variante A mit Gateway-WLAN).** Alle Beträge sind Richtwerte, nichts davon ist bestellt.

| Position | Menge | Richtpreis | Quelle oder Annahme |
| --- | ---: | ---: | --- |
| Waveshare PI5-HMI-080C, 10,1", Alu-Gehäuse (BYO Pi 5) | 1 | 203 USD | [Waveshare](https://waveshare.com/product/displays/lcd-oled/pi5-hmi-080c.htm) |
| Raspberry Pi 5, 2 GB | 1 | 55 € | Schätzung |
| Netzteil 5 V/5 A, USB-C | 1 | 15 € | Schätzung |
| Aktiver Kühler, SD-Karte hoher Haltbarkeit (oder SSD über Adapter) | 1 Satz | 20–30 € | Schätzung |
| mmWave-Präsenzsensor am GPIO | 1 | 5–15 € | Schätzung |
| Funkmodul fürs Gateway: USB-WLAN-Stick MT7921AU (z. B. Alfa AWUS036AXML), USB-2-Kabel | 1 | 40–60 € | Schätzung, Preis vor Kauf prüfen |
| **Summe für Tablett und Funkmodul** | | **ca. 350–420 €** | Schätzung, ohne Montage, Einbau und Versand |

**Zum Probieren (Variante D).** Vorhandenes Android-Tablett, Fully PLUS 8,90 € ([Fully Kiosk](https://www.fully-kiosk.com/)), Gateway-WLAN im Labor, Funkmodul 40–60 € (Schätzung).

**Mit Kabel (Variante E).** ALLNET PrimeOne-100 rund 351 € brutto ([Lieske](https://industry-electronics.com/allnet/primeone-100-touch-display-tablet-10-inch-poe-4gb-16gb-rk3568-android-13-lieske_2026999.htm)), Rahmen und Blenden nach Angebot, PoE-Einspeisung (PoE-Switch oder Injektor) 20–40 € (Schätzung). Kein Funkmodul.

## Die Kiosk-Ansicht

Sie existiert: `GET /kiosk/<token>` setzt ein Cookie und leitet auf `/app/kiosk`, die Daten kommen über `/kiosk-api`. Der Zugang ist ein ganz gewöhnliches Token mit einer engen Rechteliste (Räume sehen, Sollwert anpassen, Boost, Übersteuerung aufheben), das ein Administrator pro Wandtablett und Raumauswahl ausstellt und jederzeit widerrufen kann. Das Cookie ist ohne `secure`-Flag gesetzt (Standard `secure_cookies = false`), das Kiosk läuft deshalb auch über das unverschlüsselte Gateway-WLAN.

![Kiosk-Ansicht auf einem Tablett mit Raumkarten, Sollwert und Notbetriebs-Hinweis](bilder/kiosk-dashboard.png)

![Kiosk-Panel auf 480 × 480 Pixeln](bilder/kiosk-panel-uebersicht.png)

### Was schon da ist und was fehlt

| Wunsch aus der Karte | Stand |
| --- | --- |
| Räume, Soll und Ist | **vorhanden** (Ansichten Tafel und Panel, Zustandspunkt, Notbetriebs-Hinweis) |
| Boost | **vorhanden** („Nächste Schaltung vorziehen“, „Übersteuerung aufheben“) |
| Sperre für Einstellungen | **strukturell vorhanden:** Das Token trägt keine Rechte für Einstellungen, Personen, Geräte; die Kiosk-API kennt keine solchen Routen. Neu: ein Kiosk-Listener, der die Verwaltungsrouten gar nicht ausliefert, und auf dem Tablett eine Sperre des Browsers (Fully: Admin-PIN, Linux: Vollbild ohne Adresszeile). |
| Bildschirm aus oder dunkel bei Abwesenheit | **fehlt:** Signal der Kiosk-Ansicht für „Leerlauf“ und eine Nachtdarstellung. |
| Kopplung per QR | **fehlt:** Seite „Wandtabletts“ unter „Personen und Zugänge“ mit den zwei QR-Codes, Liste der gekoppelten Geräte und „Gerät entfernen“. |
| Hinweis, wenn das Gateway nicht erreichbar ist | **vorhanden** („Keine Verbindung zum Server. Es wird weiter versucht.“); die Fehlerseite des Browsers sollte auf dieselbe Aussage zeigen (Fully: eigene URL für Ladefehler). |
| PWA | **nicht vorhanden:** Im Repository gibt es kein Web-App-Manifest und keinen Service Worker. Eine installierbare PWA setzt außerdem HTTPS voraus, was im Gateway-WLAN keine öffentliche Zertifikatsstelle liefert. Für das Wandtablett genügt ein Kiosk-Browser, der die Adresse öffnet. Ein Service Worker mit Offline-Seite wäre mit eigener Zertifizierungsstelle möglich und ist **nicht empfohlen**. |

### Was dafür gebaut werden müsste

1. **Kiosk-Listener.** Ein zweiter Listener mit Pfadliste (`/kiosk`, `/kiosk-api`, die statischen Dateien der Oberfläche, `/healthz`). Alle anderen Pfade antworten 404, auch `/ui-api`, `/api`, `/mcp` und `/oauth`. Die Firewall lässt das AP-Netz nur diesen Port erreichen.
2. **Verwaltung des Access Points.** Dienst im Gateway, der die Konfiguration schreibt, den Zeitraum der Kopplung steuert und `hostapd` neu lädt. Der Schlüssel gehört wie alle Geheimnisse nicht in Logs und nicht ins Repository.
3. **Seite „Wandtabletts“.** Kopplung, Liste, Entfernen; Recht dafür wie beim Ausstellen von Kiosk-Zugängen.
4. **Leerlauf-Signal.** Die Kiosk-Ansicht kennt eine Leerlaufzeit (Vorschlag 2 Minuten ohne Berührung), zeigt dann eine ruhige Anzeige und gibt sie über einen kleinen Endpunkt oder einen Browser-Hook weiter, damit der Systemdienst die Beleuchtung schaltet.
5. **Tests.** Die Pfadliste des Kiosk-Listeners wird mit einem Test gegen die echte Routentabelle abgesichert, damit eine neue Verwaltungsroute nicht versehentlich dort erscheint.

Keiner dieser Schritte berührt die Regellogik. Die Rechtegrenzen des Kiosk-Tokens bleiben, wie sie sind.

## Labortests vor jeder Zusage

1. USB-Stick mit MT7921AU als AP mit WPA3-SAE und `sae_password` an die MAC-Adresse gebunden; das Tablett verbindet sich, ein zweites Gerät mit demselben Passwort nicht.
2. Platzhalter-Eintrag im Kopplungsfenster, Bindung an die erste MAC-Adresse; Rückfall WPA2-PSK je Gerät.
3. MAC-Randomisierung an und aus am echten Tablett.
4. Kaltstart des Gateways, des Tabletts und des Mieter-Routers in allen Reihenfolgen.
5. Gleichzeitiger Betrieb von AP, Mieter-WLAN, LTE und Zigbee über 48 Stunden; Paketverlust und Latenz im AP, Zigbee-Taster nebenher.
6. Reichweite durch Wände vom Aufstellort aus, Antenne im und außerhalb des Metallgehäuses.
7. Das Tablett erreicht nichts außer dem Kiosk-Listener (Portscan vom Tablett, jede Verwaltungsroute 404).
8. Anzeige aus, Aufwachen bei Berührung, Dauerbetrieb eine Woche.
9. WLAN-Ausfall während des Betriebs: Anzeige der Meldung, Wiederverbindung ohne Eingriff.
10. Gerät entfernen: Schlüssel, Allowlist-Eintrag und Token sind weg, das Tablett zeigt nichts mehr.

## Offene Entscheidungen

| # | Frage | Empfehlung |
| --- | --- | --- |
| 1 | Lässt sich ein Netzwerkkabel zum Aufstellort legen? | Wenn ja: Variante E mit PoE, kein WLAN. |
| 2 | Zweites Funkmodul (USB-WLAN-Stick) für den Access Point? | Ja, rund 40–60 €. |
| 3 | Tablett für den Pilot? | A (Linux-Panel); zum Probieren D mit vorhandenem Gerät. |
| 4 | Rückfall C (Tablett wechselt selbst ins Mieter-WLAN) bauen? | Nein, erst nach dem Pilot. |

## Quellen

- Broadcom-Chip des Pi, WPA3-SAE im AP-Betrieb: [hostap-Liste: SAE auf dem Pi](https://lists.infradead.org/pipermail/hostap/2024-July/042783.html), [OpenWrt: Pi 4 und WPA3-hostapd](https://forum.openwrt.org/t/raspberry-pi-4-wpa3-hostapd/158805), [Firmware-Absturz bei gleichzeitigem Client und AP](https://github.com/raspberrypi/linux/issues/7092)
- MT7921AU als WPA3-Access-Point: [Framework-Forum](https://community.frame.work/t/mainboard-as-internet-router-wireless-ap-nas-project/18272/39), [USB-WiFi-Projekt](https://github.com/morrownr/USB-WiFi/issues/384), [OpenWrt: MT7921U-AP-Abstürze](https://forum.openwrt.org/t/mt7921u-ap-mode-crashes-on-23-05-0/175472)
- hostapd, Schlüssel je Gerät: [OpenWrt-Commit zu SAE je Station](https://git.openwrt.org/4cc1da1e44c28aa153956e179f28b8ee38dc3ac6), [hostap-Liste zum Platzhalter](https://lists.infradead.org/pipermail/hostap/2024-January/042297.html), [Zugriffskontrolle bei gemischtem WPA2/WPA3](https://lists.infradead.org/pipermail/hostap/2025-January/043243.html)
- WLAN-QR-Code mit WPA3: [Android Easy Connect](https://source.android.com/docs/core/connect/wifi-easy-connect), [Aufbau des Codes und Eigenheiten von Android](https://stevetech-me.pages.dev/posts/wifi-qr-codes-are-broken)
- Tablett: [Waveshare PI5-HMI-080C](https://waveshare.com/product/displays/lcd-oled/pi5-hmi-080c.htm), [Waveshare 7" DSI (C) mit Gehäuse](https://www.waveshare.com/product/ai/7inch-dsi-lcd-c-with-case-a.htm), [Raspberry Pi Touch Display 2 bei Pimoroni](https://shop.pimoroni.com/en-eu/products/raspberry-pi-touch-display-2), [Displine](https://displine.de/collections/companion-wall-companion-wall-2-0), [ALLNET PrimeOne-100 bei Lieske](https://industry-electronics.com/allnet/primeone-100-touch-display-tablet-10-inch-poe-4gb-16gb-rk3568-android-13-lieske_2026999.htm), [Seeed reTerminal DM](https://www.seeedstudio.com/reTerminal-DM-p-5616.html), [Fully Kiosk Browser](https://www.fully-kiosk.com/), [Home-Assistant-Forum: PoE-Wandtabletts](https://community.home-assistant.io/t/poe-wall-mounted-tablets-do-good-ones-exist/874613)
