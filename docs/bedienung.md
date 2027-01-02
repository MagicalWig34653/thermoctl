# Bedienung

Diese Anleitung richtet sich an alle, die `thermoctl` benutzen — nicht betreiben. Wer
die Anlage einrichtet, eine eigene Instanz aufsetzt oder scharf schaltet, findet das in
[self-hosting.md](self-hosting.md), [inbetriebnahme-schattenbetrieb.md](inbetriebnahme-schattenbetrieb.md)
und [scharfschalten.md](scharfschalten.md). Hier geht es um die Weboberfläche selbst.
Für Bewohner ohne Technikbezug gibt es zusätzlich die [Wohnungs-Anleitung](wohnung.md).

**Ein Fachbegriff, den die Oberfläche nicht erklärt?** Das [Glossar](glossar.md) erklärt
sie in einfachen Worten — dieselben Texte stehen in der Oberfläche unter **Glossar & Hilfe**
(Seitenleiste unten). Neben schwierigen Einstellungen führt ein kleines Fragezeichen direkt
zum passenden Eintrag.

## Eine Oberfläche, Rechte entscheiden

Es gibt **eine** Weboberfläche für alle: Bewohner und Verwaltung sehen dieselbe Anwendung,
die Seitenleiste zeigt nur, was für das eigene Konto erreichbar ist. Das entscheiden die
**Rechte der Gruppe** — eine Person darf alles, was mindestens eine ihrer Gruppen erlaubt,
und Rechte für Räume lassen sich auf einzelne Räume beschränken. Daneben trägt jede Gruppe
ein **Oberflächen-Profil** (Anlage oder Wohnung). Es ist keine Berechtigung und sperrt
keinen Bereich: Welche Seiten jemand in der Seitenleiste sieht und öffnen kann, entscheiden
allein die Rechte der Gruppen — auch ein Konto mit Wohnungsprofil sieht Geräte, Betrieb,
Benutzerverwaltung und alles Übrige, wenn die Rechte es erlauben. Das Profil bestimmt nur die
Darstellung: die Startseite (Wohnungsstart oder Anlagenstatus), die Wortwahl in den Verläufen
und die persönliche Abwesenheit auf der Seite Wochenpläne, die das Wohnungsprofil anzeigt.
Was jemand tatsächlich darf, entscheidet das Recht für den jeweiligen Raum oder die Anlage.

![Übersicht der Verwaltung mit Aktorfreigabe, MQTT-Ausgabe, Rolle im Verbund, einem Notbetriebs-Hinweis und den Kennzahlen „Auf einen Blick“](bilder/anlage-startseite.png)

## Anmelden und Aufbau

Die Anmeldeseite fragt nach Benutzername und Passwort; ist für die Anlage eine
Passkey-Anmeldung eingerichtet, gibt es sie dort zusätzlich. Läuft die Sitzung ab, führt die
Oberfläche zurück zur Anmeldung. Wie man ein Konto bekommt und was es darf, entscheidet
die Verwaltung unter **Personen & Zugänge**.

Links steht die Seitenleiste mit einer **Einstellungssuche** (sie sucht in den sichtbaren
Bereichen und ihren Stichwörtern) und bis zu sieben Bereichen. Unter „Zuhause“ stehen
**Übersicht**, **Zeit & Abwesenheit** und **Auswertung**, unter „Verwaltung“ **Geräte**,
**Heizung & Regelung**, **System & Betrieb** und **Personen & Zugänge**. Ein Bereich
erscheint nur, wenn das Konto mindestens eine seiner Seiten sehen darf. Ganz unten stehen
**Konto & Sicherheit**, **Glossar & Hilfe** und **Abmelden**. Am Telefon wird die Seitenleiste
über die Schaltfläche oben links eingeblendet. Das Farbsymbol oben rechts wechselt
Darstellung (Hell, Dunkel, System) und Akzentfarbe.

## Übersicht und eigenes Dashboard

Die Übersicht ist ein **persönliches Dashboard** aus Kacheln. Das Layout wird je Benutzer
gespeichert. **Anpassen** öffnet den Bearbeitungsmodus: Kacheln aus der Galerie hinzufügen,
je Kachel Einstellungen öffnen, entfernen und umsortieren (ziehen oder, am Griff, mit den
Pfeiltasten), dann **Speichern**. Die Reihenfolge der Abschnitte (etwa „Deine Räume“ ganz oben)
ändern am Rechner die Pfeile neben jeder Überschrift; am Telefon steht dafür im Anpassen-Modus die
Liste **Reihenfolge der Abschnitte** gleich unter „Speichern“. Die gespeicherte Anordnung gilt für
dein Konto, also auf allen Geräten, auch am Rechner.

Wird später ein Raum angelegt, bekommt auch eine gespeicherte Anordnung eine Kachel dafür: am Ende
des Abschnitts mit den meisten Raumkacheln (oder eines leeren Abschnitts „Deine Räume“), sofern dort
noch Platz ist (höchstens 30 Kacheln je Abschnitt). Hat eine Anordnung keinen solchen Abschnitt,
bleibt sie unverändert. Entfernte Räume kommen nicht zurück, und zu sehen ist die Kachel nur mit
Leserecht für den Raum. Hat jemand das Layout zwischenzeitlich anderswo
gespeichert, weist die Oberfläche darauf hin und behält den eigenen Entwurf. Welche
Kachelarten und -ziele zur Wahl stehen, hängt von Rechten und Profil ab.

Die Standard-Übersicht der Verwaltung zeigt oben drei Zustandsanzeigen: ob die Regelung im
Trockenlauf oder scharf ist (**Aktorfreigabe**), ob die **MQTT-Ausgabe** (der beim
Prozessstart gebaute zweite Riegel) noch gesperrt ist, und — falls mehrere Instanzen
denselben Bestand teilen — welche **Rolle im Verbund** diese Instanz hat. Dazu kommen der
Chip „Urlaub geplant“ bzw. „Urlaub läuft“, ein Hinweis, wenn ein Raum im Notbetrieb ist,
die Kennzahlen „Auf einen Blick“ (sichtbare Räume, Heizanforderung, Auffälligkeiten,
Außentemperatur) und der Anlagenstatus. Darunter stehen die Raumkarten mit Ist-Temperatur
und Sollwert samt Begründung und einem Farbband mit dem Tagesverlauf.

![Übersicht weiter unten: Anlagenstatus, Temperaturverlauf eines Raums und die Liste „Heute relevant“](bilder/anlage-startseite-2.png)

Für Anlagen mit PI-Regler bietet die Galerie dem Anlagenprofil zwei Anzeigen des **I-Anteils**
(siehe [Raum](#raum)): Die Kachel **Temperaturverlauf** hat die Einstellung **I-Anteil zeigen**
(zweite Achse von 0 bis 100 %), und die Kachel **Regler** zeigt je Raum mit PI-Regler einen
Balken mit dem letzten Reset; ein Klick führt zur Raumtechnik des Raums. Beides zeigt nur an.

Auf dem Telefon sieht ein Wohnungskonto dieselbe Übersicht ohne Anlagentechnik:

![Übersicht auf dem Telefon mit Notbetriebs-Hinweis und Kennzahlen](bilder/wohnung-startseite-mobil.png)

## Raum

Ein Klick auf eine Raumkarte öffnet den **Raum**. Er zeigt Ist-Temperatur, den wirksamen
Sollwert samt Begründung und den Tagesverlauf als Farbband, außerdem Sensorstatus
(Messwert, Fenster, „Messwert hängt“) und die letzte **Regelentscheidung** mit Ergebnis,
Begründung und Zeitpunkt. Über dem Raum führen Knöpfe zu Zeitplan, Geräten, Datenfluss und
Verlauf. Je nach Recht gibt es darin:

- **Sollwert anpassen** (− / +): ändert die normale Temperatur des gerade laufenden
  Zeitplan-Abschnitts **dauerhaft**, nicht nur für heute. Solange eine Übersteuerung läuft,
  ist der Knopf gesperrt („erst beenden, dann den Sollwert ändern“).
- **Befristete Übersteuerung:** eine feste Temperatur bis zu einem gewählten Zeitpunkt oder
  unbefristet; danach gilt wieder der Wochenplan. Sie lässt sich vorzeitig beenden.
- **Nächste Phase:** zeigt, was der Zeitplan als Nächstes vorsieht; **Jetzt vorziehen**
  nimmt es vorweg. Läuft schon eine Übersteuerung, steht dort **Übersteuerung ersetzen**.
- **Betriebsart** (Anlagenprofil, `zone.manage`): z. B. den Raum ausschalten — er hält dann
  nur noch den Frostschutz.
- **Temperaturen je Modus** (Anlagenprofil, `setpoint.write`): Komfort, Tag, Nacht,
  Frostschutz. Geänderte, noch nicht gespeicherte Felder sind kräftig umrandet, neben dem Knopf steht
  die Zahl der offenen Änderungen. Ein **Speichern** unter der Liste übernimmt alle geänderten Felder auf einmal;
  ist eine Eingabe ungültig, wird nichts gespeichert und das Feld markiert. **Entfernen** löscht
  den Wert sofort; der Raum erbt dann den anlagenweiten Vorgabewert. Beim Frostschutz geht **0 °C** nicht: Die Heizung
  behandelt 0 teils als „nicht eingestellt“. Steht dort noch eine alte 0, nennt ein Hinweis das, bis ein anderer Wert
  eingetragen ist.
- **Raumtechnik** (Regelparameter dieses Raums, auch der Notbetrieb, siehe unten) und
  **Problem melden** an die Verwaltung, wenn das Recht dafür da ist.

**PI-Regler: I-Anteil** (Anlagenprofil, nur bei eingeschaltetem PI-Regler): Der I-Anteil
merkt sich, wie lange der Raum zu kalt war (0 bis 100 %). Die Karte zeigt den gespeicherten
Wert laufend und den **letzten Reset** mit Zeitpunkt und Grund. Bei offenem Fenster,
Frostschutz, Sensorausfall, Ventilschutz und Neustart bleibt der Wert stehen; zurückgesetzt
wird er nach mehr als 24 Stunden ohne Wärmeanforderung. Wird der PI-Regler ausgeschaltet
oder ist der Raum nicht mehr dafür geeignet, beginnt der Wert danach bei 0. Der Reset-Zeitpunkt stammt aus dem Schaltprotokoll der
Entscheidungen und reicht so weit zurück wie dessen Aufbewahrungsfrist. Ändern lässt sich
der Wert nicht.

Im **Verlauf** des Raums (auch unter Auswertung) ist der I-Anteil eine eigene Reihe mit
Achse rechts von 0 bis 100 %, in der Legende bzw. unter **Datenreihen** ein- und
ausblendbar. Eine Raute unten markiert einen Reset, der Grund steht beim Überfahren oder
Antippen im Tooltip. Wo kein Wert aufgezeichnet ist (zum Beispiel ohne PI-Regler), bleibt
eine Lücke. Entscheidungen aus Versionen bis 0.25.0 haben während offener Fenster,
Frostschutz und ähnlicher Haltephasen keinen Wert gespeichert; dort ist die Reihe
unterbrochen.

Räume anlegen, bearbeiten und löschen geht auf der Seite **Übersicht → Räume**; ein Raum
braucht nur einen Namen, Geräte und Zeitplan kommen danach dazu. Löschen lässt sich mit
„Rückgängig“ zurücknehmen.

![Raumseite des Bads mit Ist- und Sollwert, Sollwert-Regler, laufender Übersteuerung, Sensorstatus, Regelentscheidung und Temperaturen je Modus](bilder/anlage-bad-raum.png)

## Zeit & Abwesenheit

### Wochenpläne

Unter **Wochenpläne** wählt man oben einen Raum. Der **Wochenplan** zeigt sieben Tage als
Farbbalken, je Modus eine Farbe (mit Temperatur); der Plan ist ein Ring: Jeder Zeitbereich
gilt bis zum nächsten Schaltpunkt. Darüber steht eine Vorschau der nächsten 24 Stunden. Wer
`schedule.manage` für den Raum hat, kann bearbeiten:

- **Neue Zeit:** Modus oben wählen und auf dem Plan ziehen. Ziehen auf einem langen
  Zeitbereich oder leerem Plan legt eine neue Zeit an und teilt den Bereich; Umschalt
  + Ziehen übermalt auch fremde Schaltpunkte.
- **Verschieben und Kopieren:** einen kurzen Zeitbereich ziehen verschiebt ihn, mit Alt
  (Option) wird er dupliziert. Esc bricht die Geste ab. Die Ränder lassen sich ziehen, um
  Beginn oder Ende zu ändern.
- **Tastatur:** Pfeiltasten am markierten Block verschieben ihn (links/rechts um 15
  Minuten, mit Umschalt 5; hoch/runter auf den Vor- bzw. Folgetag), Alt + Pfeile ändern Ende
  bzw. Beginn, Enter oder Leertaste öffnen den Inspektor, Rücktaste oder Entf löschen den
  Block, Strg/Cmd + Z nimmt zurück, mit Umschalt wird wiederholt.
- **Ohne Zeiger oder Touch:** der Knopf „Neue Zeit anlegen“ direkt unter dem Plan führt zum Formular unter der Vorschau; es legt einen
  Schaltpunkt (Tag, Uhrzeit, Modus) oder einen Zeitraum innerhalb eines Tages an. Per
  Tastatur lassen sich Blöcke verschieben und kürzen; eine neue Zeit entsteht dort über
  dieses Formular.
- **Inspektor** für Temperatur und genaue Zeiten und ein Bereich zum **Kopieren** eines ganzen
  Plans auf einen anderen Raum.
- **Vorschau** der nächsten 24 Stunden: was die Regelung tatsächlich vorsieht — Plan, Urlaub
  und Übersteuerungen in ihrer Rangfolge.

![Wochenplan des Bads mit Modusauswahl und dem Wochenraster, in dem Zeiträume per Ziehen angelegt werden](bilder/anlage-bad-wochenplan.png)

Dasselbe sieht ein Konto im Wohnungsprofil für die eigenen Räume, soweit es dort
`schedule.manage` hat:

![Wochenplan des Wohnzimmers mit Raumauswahl und Wochenraster](bilder/wohnung-wohnzimmer-wochenplan.png)

Weiter unten stehen Vorschau und das Formular „Neue Zeit anlegen“:

![Wochenplan weiter unten: Vorschau der nächsten 24 Stunden und „Neue Zeit anlegen“](bilder/wohnung-wohnzimmer-wochenplan-2.png)

### Urlaub und Abwesenheit

Die **Verwaltung** (Anlagenprofil, Recht `vacation.manage`) setzt unter
**Urlaub & Abwesenheit** einen einzigen Absenkwert für **die ganze
Anlage** über einen zusammenhängenden Zeitraum an — erster und letzter Tag, dazu die
Temperatur, auf die jede Zone währenddessen abgesenkt wird. Fenster, Sensorausfall,
Mindestschaltdauern und Ventilschutz gelten dabei unverändert weiter, und eine Zone in
Betriebsart „Aus“ bleibt aus. Ein geplanter oder laufender Urlaub zeigt seinen Zustand
(„Geplant“ oder „Läuft“) und lässt sich vorzeitig beenden; ein zweiter Urlaub muss den
bestehenden erst beenden. Eine von Hand gesetzte Übersteuerung einer Zone gilt weiter, bis
sie selbst endet.

![Seite „Urlaub & Abwesenheit“ mit dem geplanten Anlagenurlaub, Absenkwert und der Schaltfläche „Urlaub beenden“](bilder/anlage-urlaub.png)

Bewohner (Wohnungsprofil) planen stattdessen auf der Seite **Wochenpläne** ihre
**Abwesenheit**: „Zurück am“ und
eine Temperatur, auf der **alle eigenen Räume** währenddessen gehalten werden; der
Wochenplan bleibt unverändert und gilt danach wieder. Eine laufende Abwesenheit steht mit
Enddatum und „Abwesenheit beenden“ da. Beide Funktionen sind getrennt und lösen oder
beenden einander nicht.

## Auswertung

### Temperatur & Heizzeit

**Temperatur & Heizzeit** zeigt je Raum ein Diagramm, Zeitraum 24 Std., 7 oder 30 Tage.
Beim Öffnen steht **ein** Raum da, der erste, den du sehen darfst (auch am Handy und am
Desktop); über die Raumauswahl wechselst du den Raum oder zeigst **Alle Räume**
untereinander. Die Wahl steht in der Adresse (`?zone=`) und bleibt so beim Neuladen und in
Links erhalten; die Heizzeit darunter folgt ihr. Mit nur einem sichtbaren Raum gibt es keine
Auswahl. Das Diagramm zeichnet nur, was protokollierte Zeilen belegen: gemessene
Temperatur (bei langen Zeiträumen verdichtet mit Min./Max.), geplanten und wirksamen
Sollwert, die **Heizanforderung** und die **Sonnenabsenkung**; Zeiten ohne Daten stehen
schraffiert als **Messlücke**, nicht als Schätzwert. Mit Maus oder Tastatur (Pfeiltasten,
Pos1, Ende) liest man Werte an einer Stelle ab. Mit der Maus lässt sich durch Ziehen
zoomen; Touch zoomt nicht, damit Wischen die Seite scrollt. Die **Datenreihen** lassen sich
ein- und ausblenden, die **Datentabelle** ist die Textfassung, **CSV** lädt die Zahlen
herunter, **Vollbild** vergrößert die Kachel. Läuft die Anlage im Trockenlauf, steht
darüber ein Hinweis, dass Sollwert und Heizanforderung Entscheidungen der Regelung sind,
keine Aufzeichnung dessen, was in den Räumen geschah.

![Seite „Temperatur & Heizzeit“ mit Temperaturverlauf eines Raums über sieben Tage](bilder/anlage-verlauf.png)

Im Wohnungsprofil trägt dieselbe Seite eine Erklärung zu Linie, Zielwerten und Heizanforderung
(„Zielwert ohne Sonnenabsenkung“, „Tatsächlicher Zielwert“):

![Seite „Temperatur & Heizzeit“ im Wohnungsprofil mit Erklärung und Raumauswahl](bilder/wohnung-verlauf.png)

### Heizzeit

Darunter zeigt **Heizzeit** je Raum, wie viele Stunden in einem wählbaren Zeitraum eine
Heizanforderung bestand — als einfache Orientierung, ausdrücklich **kein** Energie- oder
Kostenmesser und keine Bestätigung einer körperlichen Heizwirkung: Wie warm ein Raum
tatsächlich wurde, hängt zusätzlich von Außentemperatur, Gebäudezustand und Lüften ab. Im
Trockenlauf zeigen die Balken, wann *geheizt worden wäre*, nicht was wirklich geschah.

![Seite „Temperatur & Heizzeit“ auf dem Telefon](bilder/wohnung-verlauf-mobil.png)

### Ereignisse

**Ereignisse** führt drei Protokolle zusammen: das **Schaltprotokoll** (jeder Befehl, der an
ein Gerät hinausging oder im Trockenlauf unterdrückt bzw. verworfen wurde, mit Zeitpunkt,
Raum, Gerät, Befehl, Ergebnis und aufklappbarer Begründung), das **Audit** und das
**Änderungsprotokoll**. Filter grenzen lange Listen ein, die Audit-Liste gibt es als CSV.
Eine protokollierte Änderung lässt sich **zurücknehmen**; wurde seitdem etwas anderes
geändert, weist die Oberfläche darauf hin, dass das neuere Werte überschreiben würde. Wie
man ein unauffälliges Schaltprotokoll von einem mit echtem Problem unterscheidet, erklärt
[scharfschalten.md](scharfschalten.md#4-wie-man-das-schaltprotokoll-liest).

![Schaltprotokoll mit Einträgen aus System, Weboberfläche und REST-API: ausgeführt, im Trockenlauf unterdrückt oder gescheitert](bilder/anlage-schaltprotokoll.png)

### Relaisverschleiß

**Relaisverschleiß** zählt Schaltspiele je Gerät und Tag und rechnet sie auf ein Jahr hoch,
verglichen mit einer angenommenen Relais-Lebensdauer (Vorgabe 500.000 Schaltspiele — eine
Annahme, keine Herstellerangabe, einstellbar unter Regelvorgaben). Auch die gewöhnliche
Hysterese verschleißt ein Relais, nur langsamer. Die Heizstatistik selbst zeigt
Regelentscheidungen, keine bestätigte körperliche Heizwirkung.

![Relaisverschleiß mit Zeitraumauswahl und dem Hinweis, dass im Zeitraum keine geschalteten Geräte protokolliert wurden](bilder/anlage-relaisverschleiss.png)

## Geräte

### Geräte und Zuordnung

**Geräte & Zuordnung** hat zwei Reiter. **Geräte** listet alle bekannten Geräte mit Raum,
Verbindungsstatus (Zigbee2MQTT-Signalstärke und Batterie, oder „hat sich noch nie
gemeldet“, solange keine MQTT-Nachricht einging; bei Meross-Geräten, die sich nie über MQTT
melden, sondern nur stündlich beim Geräteabgleich mit der Cloud: „wurde noch nie als online
abgeglichen“) und Fähigkeiten — Temperaturmessung, Schaltausgang oder Thermostatventil.
Auffälliges steht zuerst, ein Suchfeld und „nur Auffälliges“ grenzen ein. **Zuordnung je
Raum** legt pro Raum die Temperaturfühler fest (beliebig viele; die Raumtemperatur ist der
Mittelwert der verwertbaren, ein Thermostat taugt nicht als Fühler), ordnet Geräte zu (per Auswahlfeld) und
tauscht ein Gerät aus; dort steht auch die Tastenzuordnung.

Zigbee-Geräte erkennt thermoctl an ihrer IEEE-Adresse: Umbenennen in Zigbee2MQTT behält Raum, Kanäle und
Verlauf. Einträge, die nicht mehr in der Geräteliste stehen (etwa Doppeleinträge aus früheren Versionen), tragen
unter **Geräte** einen Hinweis mit dem nächsten Schritt; zusammengeführt wird nichts von selbst.

![Geräteliste mit Suchfeld und Karten je Gerät, Auffälliges zuerst](bilder/anlage-geraete.png)

### Gerätekarte, Datenfluss und Anlagenbild

Die **Gerätekarte** stellt Raumfühler links, Räume in der Mitte und Heizkreise rechts dar,
verbunden durch Linien (Ausgang rechts, Eingang links, Farbe nach Art des Wertes). Es lässt
sich zoomen, einpassen, automatisch anordnen, suchen und per **Liste** statt Karte ansehen.
Karte und Liste sind **nur zum Ansehen**: Zugeordnet wird unter **Geräte & Zuordnung**, Anzeigen
werden unter **Bediengeräte** mit ihrer Quelle versorgt. Am Handy erscheint zuerst die Liste, die
Karte ist einen Tipp entfernt. **Datenfluss** zeigt je Raum, welcher Wert
von welchem Gerät kommt und was `thermoctl` an welchen Aktor schreiben würde, je nach
Betriebsart des Ventils: Schaltbefehle bei einem Schaltaktor, Sollwert und Istwert bei einem
Ventil, das selbst regelt, nur die Raumtemperatur bei „Nur Raumtemperatur melden“.
Gestrichelt ist, was fehlt. Ob gerade wirklich geschrieben wird oder nur im Trockenlauf
entschieden, zeigt die Seite nicht. Das **Anlagenbild** gruppiert die Geräte je Raum und
nennt Geräte ohne Raum. Auf schmalen Bildschirmen stehen Messen, Raum und Aktor
untereinander.

Am Handy reicht die Karte bis zum unteren Rand des ersten Bildschirms; Suche, Legende, Einklappen,
Anordnung und „technische Werte“ stehen hinter „Mehr“, Wischen verschiebt die Karte.

![Gerätekarte mit Raumfühlern links, Räumen in der Mitte und Heizkreisen rechts, verbunden durch Linien](bilder/anlage-geraetekarte.png)

**Bediengeräte** zeigt für Fernbedienungen und Taster, was ankommt und was hingeschickt
wird, und die Tastenbelegung. Auch ein Display ohne diese Rolle oder ohne Raum steht dort, damit es
einen Messwert bekommen kann (ein Display ohne Raum nur mit anlagenweitem Recht).

Werte aus Fühlern und Räumen schickt thermoctl nur an Geräte ohne Ventil, Stellantrieb oder
Relais und nur in ein Feld mit passender Einheit. Ein früher angelegter Kanal, der das nicht
erfüllt, bleibt stehen, wird aber nicht gesendet; am Feld steht der Grund, was sich wo ändern lässt, und **Kanal entfernen** (mit Rückfrage).
Die Auswahl **Quelle** bietet nur an, was das Feld annimmt. Solange das Formular vom
gespeicherten Stand abweicht, steht dort „Noch nicht gespeichert“.
Kanäle, deren Gerät kein Bediengerät mehr ist oder das Feld nicht mehr meldet, stehen oben unter
**Gespeicherte Kanäle ohne passendes Gerätefeld**.

## Heizung & Regelung

In **Raumtechnik → PI-Regler (Beta)** stehen neben Verstärkung, Nachstellzeit und Mindestdauern
der Abbau des Integralanteils bei Überschuss, die Integraltrennung und die Vorsteuerung mit der
Außentemperatur (Standard: aus; Wert und Glättung sind dann ausgegraut). Eine Verstärkung über
0,5 erhöht die Schwingneigung des Reglers: Die Oberfläche warnt davor und empfiehlt ab 1,0 eine
Nachstellzeit von mindestens 180 Minuten. Auf der Betriebsseite zeigt die letzte Entscheidung bei
PI Tastgrad (roh und eingefroren), Integralanteil vor und nach dem Zyklus und den Anteil der
Vorsteuerung.

Zur **Hysterese im PI-Betrieb:** Solange PI für einen Raum wirksam ist, beeinflusst `hysteresis_k`
die Entscheidung über die Heizpulse nicht; sie folgt allein dem Tastgrad. Die Hysterese gilt weiter
für den Rückfall (zum Beispiel bei einer Zeitlücke), für die Vorrangregeln (Fenster, Frostschutz,
Sensorausfall) und für die Haltephase, die unter Hysterese begonnen hat. Im Ein/Aus-Betrieb sind
die Vergleiche an den Schwellen strikt (kleiner beziehungsweise größer als); das bleibt so, eine
Änderung auf „kleiner gleich“ würde den Ein/Aus-Betrieb verändern. Der Begründungstext rundet die
Hysterese auf zwei Nachkommastellen: Bei 0,0001 K steht dort „Hysterese 0,00 K“, der gespeicherte
und wirksame Wert ist trotzdem 0,0001 K.

**Abbau bei Überschuss auf 0** hält den Integralanteil fest, solange der Raum über dem Sollwert
liegt. Das hat ein Risiko: Der Integralanteil wird dann zur Ratsche und kann im Messrauschen nur
steigen, nie sinken. Besser mit kleinen Werten (zum Beispiel 0,3) beginnen und den Verlauf
beobachten.

**Regelvorgaben** fasst die anlagenweiten Werte zusammen, die ein Raum erbt, solange er
nichts Eigenes einträgt: Regelzyklus, Hysterese, Mindest-Schaltdauern, Sensor-Timeouts und
die PI-Regelung. Eigene Seiten gibt es für **Temperaturmodi**, **Fenster & Alarm**
(Fenster-Erkennung per Temperatursturz, Alarm bei vergessen offenem Fenster; die Erkennung
vergleicht jeden Fühler mit seinem Stand zu Beginn des Zeitfensters, Vorgabe 0,8 K in 15 Minuten),
**Notbetrieb & Sensorfehler** (siehe unten), **Sonnenabsenkung** (Standort und Vorausschau;
die Absenkung bleibt nie unter dem Frostschutz des Raums) und **Außenfühler** (Quelle der
Außentemperatur). Ein leeres Feld in einem Raum bedeutet überall: Wert erben.

Der **virtuelle Fensterkontakt** meldet das Fenster ab dem bestätigten Temperatursturz
als vermutlich offen. Für die Regelung zählt der Kontakt nach der Abschaltverzögerung
(Vorgabe 60 Minuten), solange der Raum eine verwertbare Temperatur hat. Fällt der
Raumwert aus, endet die Wirkung. Bei frischen Werten zählt die Verzögerung weiter
ab der ursprünglichen Erkennung. Der Fensteralarm zählt ab Beginn der wirksamen
Offenphase und startet nach einem Ausfall neu.

Der Kontakt schließt, sobald sich ein abgekühlter Fühler anhaltend um mindestens
0,3 K erholt, oder sobald die Höchstdauer ab Erkennung erreicht ist
(Vorgabe 120 Minuten, danach Erkennungspause).
In Räumen mit ausschließlich Ein/Aus-Aktoren schaltet ein offenes Fenster die Heizung nicht ab.
Die Meldung und der Fensteralarm bleiben dort verfügbar.

![Regelvorgaben mit Hysterese, Mindest-Ein- und -Ausschaltdauer und Sensor- und Fensterwerten](bilder/anlage-einstellungen.png)

## System & Betrieb

### Betrieb und Freigaben

**Betrieb & Freigaben** ist der Ort, an dem entschieden wird, ob die Anlage wirklich
schaltet. Das hängt von **drei getrennten Riegeln** ab, die nebeneinander stehen und nicht
zusammengefasst werden:

1. **Gespeicherte Freigabe** — ob eine Freigabe erteilt wurde. Sie ändern nur Personen mit
   dem Recht „Freigabe“ (`control.arm`), über **Freigabe erteilen …** mit Begründung.
2. **Sendefreigabe (MQTT und Meross)** — wird beim Start des Dienstes gebildet und gilt für
   alle Wege, auf denen Befehle hinausgehen. Eine Änderung der gespeicherten Freigabe
   wirkt hier erst nach einem Neustart.
3. **Primärrolle im Verbund** — teilen mehrere Instanzen einen Bestand, schaltet nur die
   primäre; ein Standby regelt nicht und schaltet nichts.

Dazu zeigt die Seite **Trockenlauf**: Im Trockenlauf — der Vorgabe nach jeder
Einrichtung — protokolliert die Regelung nur, was sie täte; es geht nichts an ein Gerät
hinaus. Darunter steht je Raum Ist-Wert, Sollwert und die aktuelle Entscheidung mit
Begründung. Die genaue Reihenfolge des Scharfschaltens steht in
[scharfschalten.md](scharfschalten.md).

![Seite „Betrieb & Freigaben“ im Trockenlauf mit den vier Zustandskarten und der Schaltfläche „Freigabe erteilen …“](bilder/anlage-betrieb.png)

Weiter unten:

![Betriebsseite weiter unten: Regelentscheidung je Raum mit Begründung, Sollwertquelle und Notbetrieb-Zustand](bilder/anlage-betrieb-2.png)

Läuft ein Raum im **Notbetrieb** (siehe [Notbetrieb bei Sensorausfall](#notbetrieb-bei-sensorausfall)
unten) oder gibt es einen Vergleich von Ersatzquelle und Wandfühler, steht unter seiner
Zeile ein eigener Kasten „Notbetrieb“: die Stufe, die aktive Quelle, bei der Rückkehrprüfung
der Fortschritt, die Sendefreigabe und je Aktor Takt-Phase und Übergabe. Darunter der
**Vergleich Ersatzquelle ↔ Wandfühler** der letzten Tage: je Thermostat die Zahl der
Messwerte, die mittlere Abweichung und ein **vorgeschlagener Ausgleichswert** — eine
Grundlage für die Kalibrierung, kein Wert, der sich von selbst übernimmt.

### Verbund, Verbindungen und Meldungen

**Verbund** zeigt die Primärrolle dieser Instanz, **Verbindungen** die Schnittstellen
(MQTT, Zigbee2MQTT, Meross, Home Assistant, Homebridge, MCP, Webhook).

**Meldungen** schaltet sechs Arten von Störungsmeldungen einzeln ein oder aus
(Sensorstörung, Brücke/Broker weg, gescheiterter Schaltbefehl, festhängender Messwert,
Fenster vergessen offen, Problemmeldung aus einer Wohnung). Ein Testknopf prüft eine
eingetragene Adresse, ohne auf eine echte Störung zu warten. „Token entfernen“ und
„Adresse löschen“ fragen vorher nach.

![Meldungen mit den sechs ein- und ausschaltbaren Meldungsarten](bilder/anlage-meldungen.png)

**Ausfallbenachrichtigungen je Raum:** Unter **Raum → Raumtechnik → Gruppe „Benachrichtigungen“**
lässt sich für einen einzelnen Raum einstellen, ob Störungen dieses Raums gemeldet werden
(Vorgabe: an). Steht der Schalter auf aus, entfällt **nur die Benachrichtigung** an die Adresse: Sensorstörung,
Notbetrieb, festhängender Messwert, offenes Fenster und gescheiterte Schaltbefehle an Geräte dieses
Raums werden dann nicht mehr hinausgeschickt. Die Störung selbst bleibt sichtbar — in der Oberfläche,
im Schaltprotokoll; Home Assistant wird vom Schalter nicht berührt. Das Audit-Log verzeichnet die Meldung als unterdrückt.
Anlagenweite Meldungen (Brücke/Broker) und Problemmeldungen aus einer Wohnung sind davon nicht
betroffen, und die Schalter unter Meldungen gelten zusätzlich: Eine Meldung kommt nur, wenn beide an
sind. Ist ein Gerät mehreren Räumen zugeordnet, wird die Meldung zu seinem Schaltbefehl nur
unterdrückt, wenn alle diese Räume abgeschaltet sind. Wird der Schalter mitten in einem Notbetrieb
umgelegt, entscheidet er für jede Meldung einzeln im Moment des Versands: Eine unterdrückte
Störungsmeldung wird nicht nachgeholt, und eine Entwarnung geht nur hinaus, wenn der Schalter dann
an ist.


## Notbetrieb bei Sensorausfall

Fällt der Temperatursensor einer Zone aus, regelt `thermoctl` nicht mehr auf eine Messung,
die es nicht mehr gibt. Der Notbetrieb ist für **alle Zonen von Anfang an aktiv** — bei
bestehenden Anlagen seit dem Upgrade auf 0.11, bei neu angelegten Zonen von der Anlage
an. Er geht in Stufen vor:

1. **Ersatzquelle.** Zuerst nimmt die Zone die kälteste Messung der ihr zugeordneten
   Thermostat-Thermometer (korrigiert um den Ausgleichswert) anstelle des Wandfühlers. Die
   Entscheidung fällt dann nach der gewöhnlichen Hysterese; ein eingeschalteter PI-Regler
   ist in dieser Zeit ausgesetzt. Ein Thermostat, dem `thermoctl` gerade selbst eine
   Temperatur schreibt, misst dann möglicherweise nur das Echo davon; seine Messung gilt
   erst als unabhängig, wenn sie mindestens 30 Minuten nach dem letzten Sendeversuch
   entstanden ist (auch ein gescheiterter Versuch zählt).
2. **Notbetrieb.** Gibt es keine brauchbare Quelle, **takten Fußbodenkreise** — im
   Festtakt (Vorgabe 10 Minuten an, 20 Minuten aus) oder, wenn ein Außenwert vorliegt,
   nach der Außentemperatur-Kennlinie. Der Takt wird nicht an den Betriebsmodus „Aus"
   oder an ein offenes Fenster geknüpft. **Thermostate** bekommen je Störung
   und Zuordnung **höchstens einen** Übergabeversuch: Betriebsmodus „manual" und den
   Notsollwert (Vorgabe 20 °C); danach werden sie nicht mehr angesprochen. Für ein
   Gerät, zu dem es keinen bestätigten Gerätevertrag für diesen Befehl gibt, findet kein
   Übergabeversuch statt. Im Trockenlauf wird nichts gesendet.
3. **Rückkehrprüfung.** Geprüft wird jeweils eine Quelle. Sie wird beim Beginn der
   Prüfung gewählt — der Wandfühler, wenn er dann wieder liefert, sonst die Ersatzquelle —
   und bleibt an diese Prüfung gebunden; fällt sie erneut aus, geht die Zone zurück in den
   Notbetrieb derselben Störung. Die Quelle muss die eingestellte Zahl neuer Messwerte
   liefern (Vorgabe 2) und die eingestellte Dauer durchgehend brauchbar bleiben
   (Vorgabe 60 Sekunden). Beides läuft gleichzeitig ab dem Beginn der Prüfung; sie besteht,
   sobald beide Bedingungen erfüllt sind. Beides ist unter „Notbetrieb & Sensorfehler“ einstellbar. Besteht die
   Prüfung mit dem Wandfühler, geht die Zone zurück in den Normalbetrieb. Besteht sie
   mit der Ersatzquelle, kehrt die Zone in die Stufe Ersatzquelle zurück, und die Rückkehr
   zum Wandfühler wird danach eigens geprüft. Beim Abschluss der Störung (Rückkehr in den Normalbetrieb) soll ein
   Thermostat den Betriebsmodus zurückbekommen, den es vor der Übergabe gemeldet hat; war
   dieser Wert nicht bekannt, bleibt es still. Die Mindest-Ein- und -Aus-Dauern der
   Fußbodenkreise gelten dabei weiter.

Die Anlage kann je Störung eine Meldung zum Beginn und eine zur Entwarnung senden (mit dem
Schalter „Sensorstörung" unter Meldungen abschaltbar). Eine Zusage, dass jede genau
einmal ankommt, gibt es nicht: Nach einem Abbruch oder einem gescheiterten Versand wird
erneut gesendet. Bricht der Prozess auch während dieser Wiederholung ab, bevor der
Endzustand gespeichert ist, kann der nächste Lauf nochmals senden; eine Meldung kann deshalb
mehrfach ankommen. Scheitert die Wiederholung selbst, bleibt die Meldung aus. Auf der
Übersicht steht ein kurzer Hinweis in Klartext; Details für die Technik zeigt die Betriebsseite
(oben) und das Schaltprotokoll.

**Einstellen** lässt sich der Notbetrieb an zwei Stellen:

- **Heizung & Regelung → Notbetrieb & Sensorfehler** (anlagenweit): Festtakt
  (Sekunden an/aus), Rückkehrprüfung (Dauer und Zahl der Messwerte), Wiederanlaufspanne,
  anlagenweiter Notsollwert und die **Außenkennlinie**. Die Kennlinie besteht aus Zeilen
  (Außentemperatur, Sekunden an, Sekunden aus), die sich hinzufügen und entfernen lassen;
  sie braucht mindestens zwei Zeilen und genau einen oberen Punkt, ab dem nicht mehr eingeschaltet
  bleibt, und der Tastgrad darf mit steigender Außentemperatur nicht zunehmen. Eine leere
  Kennlinie heißt Festtakt. Ein Fehler in einer Zeile verwirft die ganze Eingabe.

  Die **Wiederanlaufspanne** (Vorgabe 1 K) wirkt nur zusammen mit einer Kennlinie und einem
  brauchbaren Außenwert: Hat die Außentemperatur den oberen Punkt erreicht, bleibt die Ein-Phase
  auf 0 gesperrt, bis die Außentemperatur unter diesen Punkt abzüglich der Spanne gefallen ist.
  So wechselt ein Wert, der um den oberen Punkt schwankt, nicht in jedem Takt zwischen Ein
  und Aus. Der Wert wird zu Beginn jedes Takt-Paares ausgewertet.

  ![Seite „Notbetrieb & Sensorfehler“ mit Standardprofil, Festtakt und den Punkten der Außentemperaturkurve](bilder/anlage-einstellungen-notbetrieb.png)

- **Raum → Raumtechnik → Gruppe „Notbetrieb“** (je Raum): den
  Notbetrieb für diesen Raum **ausschalten**, ein anderes vorhandenes Profil wählen oder
  einen eigenen Notsollwert setzen (leer = Anlagenwert erben), und je zugeordnetem
  Thermostat den **Ausgleichswert** (Gruppe „Ausgleichswerte der Ersatzquelle“; Recht `device.manage` nötig). Daneben stehen die
  wirksamen Werte und woher sie stammen. Die Gruppe gehört zum selben Formular wie die
  übrigen Regelparameter des Raums. Mehrere Profile
  anzulegen ist nicht vorgesehen; es gibt das eine anlagenweite Profil.

**Wichtig zu wissen:** Im Notbetrieb takten Fußbodenkreise nach der Uhr, **unabhängig von der
Raumtemperatur**. Das ist eine Notlösung für den Ausfall, keine Regelung; wer eine Zone
dauerhaft so betreibt, sollte den Sensor reparieren.

## Personen & Zugänge

**Personen & Rechte** hat zwei Reiter. Unter **Benutzer** werden Konten angelegt, einer
Gruppe zugeordnet, **gesperrt** (Sitzungen, Passkeys und Token enden dauerhaft; das Konto bleibt
erhalten und lässt sich wieder aktivieren, die Anmeldung geht dann mit dem Passwort) und mit **Passwort setzen** versehen — das beendet alle Sitzungen des
Kontos. Ein Konto ohne Gruppe hat keinerlei Rechte.

![Benutzerliste mit drei Konten, je mit Gruppe, Passwort-setzen und Sperren](bilder/anlage-benutzer.png)

Unter **Gruppen und Rechte** hängen **Rechte an Gruppen, nicht an Personen.** Wer mehreren
Gruppen angehört, darf alles, was mindestens eine davon erlaubt. Vier eingebaute Gruppen
decken die üblichen Fälle ab (Bedienung, Integration, Nur lesen, Verwaltung); eigene Gruppen
lassen sich anlegen. Zonenbezogene Rechte lassen sich auf einzelne Räume beschränken, statt
anlagenweit zu gelten. Jede Gruppe trägt außerdem das **Oberflächen-Profil** (Anlage oder
Wohnung, siehe oben; es sperrt nichts); beim Upgrade behält jede bestehende Gruppe das Anlagenprofil, für eine
Mietergruppe wird das Profil ausdrücklich auf Wohnung gestellt.

Das Recht, den **Wasserverbrauch** zu sehen (`meter.read`), hat keine Gruppe von selbst, auch nicht die Verwaltung.
Wer ihn sehen soll, bekommt es hier, auf Wunsch nur für einzelne Räume.

![Personen & Rechte, Gruppe „Bewohner Bad“: das Recht „Wasserverbrauch und Zählerstände sehen“ nur für den Raum Bad angehakt](bilder/wasserzaehler/rechte-hell.png)

Über [REST](api.md#wasserzähler) und [MCP](mcp.md) sieht so jedes Konto nur, was sein Recht hergibt
([Probelauf mit erfundenen Werten](bilder/wasserzaehler/rest-mcp-probelauf.png),
[dunkle Ansicht der Rechte](bilder/wasserzaehler/rechte-dunkel.png),
Rechte auf dem Handy [hell](bilder/wasserzaehler/rechte-handy-hell.png) und
[dunkel](bilder/wasserzaehler/rechte-handy-dunkel.png)).

### Wasserzähler

Unter **Geräte → Zähler** verwaltet, wer das Recht `meter.manage` hat, die Wasserzähler. Die Werte kommen vom
Zähler-Empfänger über MQTT ([MQTT](mqtt.md)). Oben steht, ob der Empfänger verbunden ist. Ein neu gefundener Zähler
wird erst gespeichert, wenn ihn jemand übernimmt (mit Name und Raum); „Nicht übernehmen“ blendet ihn bis zum nächsten
Neustart aus. Je Zähler: Raum wählen, umbenennen, nach einem Zählertausch den neuen eintragen, entfernen (die Werte
bleiben oder werden mitgelöscht). Darunter stehen, wer den Verbrauch sieht, und die Vorgaben für Hinweis, Stichtag und
Aufbewahrung. Den Zählerstand zeigt die Seite nur Personen mit `meter.read`.

![Seite „Zähler“ mit zwei Wasserzählern, erfundene Werte](bilder/wasserzaehler/seite-zaehler-rechner-hell.png)

Handy: [hell](bilder/wasserzaehler/seite-zaehler-handy-hell.png), [dunkel](bilder/wasserzaehler/seite-zaehler-handy-dunkel.png);
Rechner [dunkel](bilder/wasserzaehler/seite-zaehler-rechner-dunkel.png).

**Vorschau:** In der Benutzerliste zeigt „Vorschau“, wie die Oberfläche für eine Person
aussieht — Navigation (als Baum, nicht klickbar), ihre Rechte als Liste und ihre Übersicht.
Das ist reine Ansicht: Man meldet sich nicht als diese Person an und kann nichts verändern.
Nötig ist das Recht `user.manage`.

**API-Tokens** stellt man für den Zugriff über REST-API und MCP aus; **Kiosk-Zugänge** sind
der Zugang für ein Wandtablet (siehe Kiosk).

## Konto & Sicherheit

**Konto & Sicherheit** (Seitenleiste unten) ist der persönliche Bereich und für jeden
Angemeldeten erreichbar, unabhängig von jedem Recht: Benutzername, Oberfläche (Profil), Konto
seit, letzte Anmeldung; **Passwort ändern** (beendet alle anderen Sitzungen); jede
**andere Sitzung beenden**; **Passkeys verwalten**, sofern für die Anlage eine
Passkey-Anmeldung eingerichtet ist (ohne diese Einrichtung erscheint der Abschnitt nicht);
sowie **Abmelden**. Ein Link führt zu **Glossar & Hilfe**.

![Konto & Sicherheit mit Profil und Passwortänderung](bilder/wohnung-konto.png)

## Kiosk

Für das Wandtablet gibt es unter **Personen & Zugänge → Kiosk-Zugänge** einen eigenen Zugang
ohne Benutzerkonto: Ein Zugang bekommt einen Namen, eine Auswahl an Räumen, die er sehen
darf, optional die Erlaubnis zu bedienen (sonst „nur ansehen“) und optional eine Gültigkeit
in Tagen. Die Adresse `/kiosk/<token>` erscheint danach genau einmal im Klartext — sie
gehört als Lesezeichen aufs Tablet, danach lebt das Token nur noch im Cookie. Ein Zugang
lässt sich jederzeit widerrufen; das Tablet zeigt dann nichts mehr an.

![Seite „Kiosk-Zugänge“ mit dem ausgestellten Zugang „Demo-Wandtablet“ und der Schaltfläche „Zugang ausstellen“](bilder/anlage-kiosk-token.png)

Die Kioskansicht ist eine eigene Seite **mit JavaScript** (die frühere Kioskseite lief ohne).
Oben wählt man die Ansicht — **Automatisch** (nach Bildschirmbreite), **Panel** (kompakte
Kacheln, Antippen öffnet den Raum) oder **Tafel** (alle Räume als Karten) — und die
Darstellung (System, Hell, Dunkel). Am Panel und auf schmalen Bildschirmen liegen diese
Umschalter hinter der Schaltfläche **Anzeige**, damit die Räume den Platz bekommen. Die
Schaltflächen − und + am Sollwert erscheinen nur, wo die Aktion erlaubt ist. Bei
**Betriebsart Aus** steht statt „Soll“ **Frostschutz**; − und +, Vorziehen und Übersteuerung
fehlen dort, weil sie nicht wirken.

Jeder Raum zeigt seinen Zustand in Worten: **Heizanforderung** (die Regelung will heizen),
**Im Ziel** (Messwert hat den Sollwert erreicht), **Keine Heizanforderung** (darunter, etwa
in der Hysterese), **Betriebsart Aus**, **Noch nicht entschieden** oder
ein Hinweis mit Warnsymbol — **Notbetrieb**, **Fühler ohne Wert, Ersatz misst**, **Fühler
wieder da, wird geprüft**, **Fühler: …**, **Kein Messwert**, **Fenster offen**, **Fenster
vergessen** (Fenster-Alarm) oder **Fenster vermutlich offen (Temperaturverlauf)**, mit Alarm
**Fenster vergessen · vermutlich offen (Temperaturverlauf)**. Die Raumkarten der
Hauptoberfläche und die Fensterzeile der Raumseite benutzen dieselben Wörter. Hinweise
stehen schon auf der Kachel der Übersicht; die Erklärung zeigt der geöffnete Raum. Im **Notbetrieb**
stehen statt der Ist-Temperatur „—“ und „Kein aktueller Wert“: Der letzte Messwert wird nicht mehr gezeigt. Im Panel
erklärt eine Legende über den Kacheln den Punkt mit denselben Wörtern: gefüllt Heizanforderung,
leer Im Ziel / Keine Heizanforderung, gestrichelt Noch nicht entschieden. Räume in Betriebsart
Aus haben ohne Heizanforderung keinen Punkt.

![Kiosk-Panel auf 480×480 Pixeln mit Raumkacheln, Ist- und Sollwert](bilder/kiosk-panel-uebersicht.png)

![Kiosk-Ansicht „Automatisch“ auf einem Tablet mit Raumkarten, Sollwert-Schaltflächen und Notbetriebs-Hinweis](bilder/kiosk-dashboard.png)
