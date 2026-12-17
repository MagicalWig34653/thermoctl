// Kurze Erklärungen für die Regelungs- und Betriebsseiten (Hilfe-Icons mit Popover).
import type { Term } from '../rooms/glossary';

export const OPS_TERMS: Record<string, Term> = {
  armed: {
    title: 'Gespeicherte Freigabe',
    text: 'Der in der Datenbank gespeicherte Schalter „Regelung freigegeben“. Er überdauert den Neustart, schaltet aber allein nichts: Dazu muss auch die Sendefreigabe (MQTT und Meross) stehen.',
  },
  sending: {
    title: 'Sendefreigabe (MQTT und Meross)',
    text: 'Ein Riegel, den der Prozess beim Start baut. Er gilt für alle Wege, auf denen Befehle hinausgehen: MQTT und Meross. Eine Freigabe im laufenden Betrieb öffnet ihn nicht; erst ein Neustart liest die gespeicherte Freigabe neu ein.',
  },
  role: {
    title: 'Primärrolle im Verbund',
    text: 'Laufen mehrere Instanzen, ist genau eine primär. Die übrigen sind Standby und schalten nicht, auch wenn Freigabe und Sendefreigabe stehen. Direkt nach einem Start heißt es „wird ermittelt“: Die Instanz wartet, bis der Anspruch einer eventuell abgestürzten Vorgängerin abläuft. Währenddessen schaltet sie nichts.',
  },
  dry_run: {
    title: 'Trockenlauf',
    text: 'Die Regelung entscheidet und protokolliert, sendet aber nichts an die Aktoren. So lässt sich prüfen, was sie täte, bevor sie wirklich schaltet.',
  },
  arm_reason: {
    title: 'Begründung',
    text: 'Beim Scharfschalten ist eine kurze Begründung Pflicht. Sie wird im Ereignisprotokoll festgehalten, damit später nachvollziehbar ist, worauf sich die Freigabe stützte.',
  },
  hysteresis: {
    title: 'Hysterese',
    text: 'Abstand um den Sollwert, in dem die Regelung nicht umschaltet. Ohne ihn würde sie am Sollwert in jedem Zyklus ein- und ausschalten. Einstellbar von 0,0001 K bis 5 K; sehr kleine Werte lassen die Regelung am Sollwert häufiger wechseln.',
  },
  min_times: {
    title: 'Mindestzeiten',
    text: 'So lange bleibt ein Ausgang mindestens an beziehungsweise aus, bevor er wieder wechseln darf. Das schont Relais und Ventile.',
  },
  inherit: {
    title: 'Erben',
    text: 'Ein leeres Feld bedeutet: Der Raum übernimmt den Wert der Anlage. Ein eigener Wert gilt nur für diesen Raum.',
  },
  pi: {
    title: 'PI-Regler (Beta)',
    text: 'Ein Regler, der stetig nachregelt, statt nur ein- und auszuschalten. Er schaltet häufiger und braucht passende Parameter. Weitere Einstellungen: Abbau des Integralanteils bei Überschuss, Integraltrennung und eine Vorsteuerung mit der geglätteten Außentemperatur (ab Werk aus). Eine Verstärkung über 0,5 erhöht die Schwingneigung. Ob er für diesen Raum zulässig ist, sagt der Server.',
  },
  pi_surplus_decay: {
    title: 'Abbau bei Überschuss',
    text: 'Liegt die Raumtemperatur über dem Sollwert, wird der Integralanteil des Reglers abgebaut. Dieser Faktor skaliert den Abbau: 1 lässt ihn unverändert, 0 hält den Integralanteil in dieser Lage fest, Werte dazwischen bremsen ihn.',
  },
  pi_integral_separation: {
    title: 'Integraltrennung',
    text: 'Liegt die Raumtemperatur um mehr als diesen Wert (in Kelvin) unter dem Sollwert, wird der Integralanteil nicht weiter aufgebaut. 0 schaltet die Funktion aus.',
  },
  pi_pulse_guard: {
    title: 'Impulsschutz',
    text: 'Drei Regeln gegen unnötige Heizimpulse: Ab 0,1 °C über dem Sollwert beginnt kein neuer Impuls. Die Länge der Impulse folgt laufend der aktuellen Abweichung statt dem Stand zu Beginn der Viertelstunde. Und ein Impuls beginnt erst, wenn genug Heizzeit für die Mindest-Einschaltdauer zusammengekommen ist; die Heizzeit im Mittel bleibt gleich. Aus = bisheriges Verhalten.',
  },
  pi_feedforward: {
    title: 'Vorsteuerung mit Außentemperatur',
    text: 'Zusätzlicher Anteil im Tastgrad: Faktor mal Differenz aus Sollwert und geglätteter Außentemperatur. Die Glättung ist ein gleitendes Mittel über die eingestellten Stunden. Fehlt die Außentemperatur, entfällt der Anteil.',
  },
  valve_protection: {
    title: 'Ventilschutz',
    text: 'Bewegt ein Ventil in Abständen kurz, wenn es lange nicht gebraucht wurde, damit es nicht festsitzt.',
  },
  window_alarm: {
    title: 'Fenster-Alarm',
    text: 'Meldet ein Fenster, das länger als eingestellt offen steht, wenn es draußen kalt genug ist. Beim virtuellen Kontakt zählt die Alarmdauer, sobald die Abschaltverzögerung abgelaufen ist und eine verwertbare Raumtemperatur vorliegt. Fällt der Raumwert aus, beginnt die Alarmdauer mit der nächsten wirksamen Offenphase neu.',
  },
  temp_drop: {
    title: 'Virtueller Fensterkontakt',
    text: 'Meldet ein vermutlich offenes Fenster, sobald bei einem Fühler ein Temperatursturz bestätigt ist. Für die Regelung zählt der Kontakt nach der Abschaltverzögerung und nur bei verwertbarer Raumtemperatur. Eine anhaltende Erholung um 0,3 K an einem abgekühlten Fühler oder die Höchstdauer schließt ihn. In Räumen mit ausschließlich Ein/Aus-Aktoren schaltet ein offenes Fenster die Heizung nicht ab.',
  },
  emergency_curve: {
    title: 'Außentemperaturkurve',
    text: 'Im Notbetrieb ohne Raumfühler taktet der Ausgang. Mit Kurvenpunkten hängt der Takt von der Außentemperatur ab; ohne Punkte gilt der Festtakt.',
  },
  recovery: {
    title: 'Rückkehrprüfung',
    text: 'Nach einem Sensorfehler wartet die Regelung diese Zeit und diese Anzahl guter Messwerte ab, bevor sie in den Normalbetrieb zurückkehrt.',
  },
  emergency_setpoint: {
    title: 'Notsollwert',
    text: 'Zieltemperatur, die im Notbetrieb gilt, solange kein Raumfühler verfügbar ist.',
  },
  solar: {
    title: 'Sonnenabsenkung',
    text: 'Senkt den Sollwert vorübergehend ab, wenn Sonnenwärme erwartet wird. Der Wochenplan bleibt unverändert.',
  },
  solar_max: {
    title: 'Maximale Absenkung',
    text: 'Um wie viel Kelvin (1 K entspricht 1 °C Unterschied) der Sollwert durch die Sonne höchstens sinken darf. Räume können eigene Werte haben.',
  },
  solar_lookahead: {
    title: 'Vorausschau',
    text: 'Wie viele Stunden im Voraus die erwartete Sonnenwärme berücksichtigt wird.',
  },
  outdoor: {
    title: 'Außenfühler',
    text: 'Das Gerät, dessen Temperatur als Außentemperatur gilt. Sie fließt in Fenster-Alarm und Notbetrieb ein.',
  },
  webhook: {
    title: 'Adresse des Empfängers',
    text: 'Dorthin werden die Meldungen gesendet. Die Adresse lässt sich hier setzen und ändern, wird aber nie wieder vollständig angezeigt.',
  },
  test_send: {
    title: 'Testmeldung',
    text: 'Sendet wirklich eine Meldung an den Empfänger. Kurz nach einem Versuch ist ein neuer gesperrt.',
  },
};
