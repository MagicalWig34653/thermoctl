// Kurze Erklärungen für Begriffe, die ohne Vorwissen nicht selbsterklärend sind
// (Hilfe-Icons mit Popover). Bewusst knapp; das Glossar bleibt die ausführliche Quelle.

import { TECHNICAL, TENANT } from '../history/wording';

export interface Term {
  title: string;
  text: string;
}

export const TERMS: Record<string, Term> = {
  pi_integral: {
    title: 'I-Anteil',
    text: 'Der Teil des PI-Reglers, der sich merkt, wie lange der Raum zu kalt war (0 bis 100 %). Bei offenem Fenster, Frostschutz, Sensorausfall, Ventilschutz und Neustart bleibt er stehen. Zurückgesetzt wird er nach mehr als 24 Stunden ohne Wärmeanforderung; wird der PI-Regler ausgeschaltet oder ist der Raum nicht mehr dafür geeignet, beginnt er danach bei 0. Ein Verwalter kann ihn von Hand zurücksetzen oder setzen; das gilt ab dem nächsten Regelzyklus und steht im Audit- und Schaltprotokoll.',
  },
  setpoint: {
    title: 'Sollwert',
    text: 'Die Temperatur, die der Raum gerade erreichen soll. Sie kommt aus dem Wochenplan, einer Übersteuerung, dem Urlaub oder dem Frostschutz.',
  },
  planned: {
    title: 'Geplanter Sollwert',
    // Derselbe Satz wie an der Datenreihe „Geplant“ im Verlauf: ein Wert, eine Erklärung.
    text: `${TECHNICAL.descriptions.scheduled} Der wirksame Sollwert ist der Wert danach.`,
  },
  // Wohnungssicht des Verlaufs: dort heißen beide Werte „Zielwert“.
  planned_tenant: { title: TENANT.names.scheduled, text: TENANT.descriptions.scheduled },
  effective_tenant: { title: TENANT.names.effective, text: TENANT.descriptions.effective },
  heat_request: {
    title: 'Heizanforderung',
    text: 'Das Ergebnis der letzten Regelentscheidung: Der Raum ist zu kalt und sollte geheizt werden. Es sagt nicht, dass ein Gerät tatsächlich geschaltet hat – dafür zählt die Freigabe der Anlage.',
  },
  override: {
    title: 'Übersteuerung',
    text: 'Eine befristete Ausnahme vom Wochenplan. Danach gilt wieder der Plan. Sie ändert den Plan nicht.',
  },
  step: {
    title: 'Sollwert des Modus',
    text: 'Der Stepper ändert den Sollwert des gerade aktiven Temperaturmodus um ein halbes Grad und gilt dauerhaft, nicht befristet.',
  },
  operating_mode: {
    title: 'Betriebsart',
    text: 'Bestimmt, ob der Raum nach Plan regelt oder ausgeschaltet ist. „Aus“ hält nur den Frostschutz.',
  },
  jump_next: {
    title: 'Nächste Phase vorziehen',
    text: 'Setzt die Temperatur der nächsten Plan-Phase sofort, bis diese Phase ohnehin beginnt.',
  },
  mode_setpoints: {
    title: 'Temperaturen je Modus',
    text: 'Jeder Temperaturmodus (zum Beispiel Tag oder Nacht) hat pro Raum eine eigene Temperatur. Leer lassen entfernt sie.',
  },
  sensor: {
    title: 'Sensor',
    text: 'Zustand der Temperaturmessung. Ist er gestört oder zu alt, greift der Notbetrieb statt der normalen Regelung.',
  },
  decision: {
    title: 'Regelentscheidung',
    text: 'Warum zuletzt geheizt oder nicht geheizt werden sollte – so, wie die Regelung es begründet.',
  },
  day_track: {
    title: 'Tagesverlauf',
    text: 'Die Phasen des Wochenplans für heute. Wärmere Phasen sind oranger, kältere bläulicher. Die Linie zeigt die aktuelle Uhrzeit in der Zeitzone der Anlage.',
  },
  control_armed: {
    title: 'Gespeicherte Freigabe',
    text: 'Ob die Anlage scharf gestellt ist. Ohne Freigabe läuft die Regelung im Trockenlauf: Sie entscheidet und protokolliert, schaltet aber nichts.',
  },
  sending_allowed: {
    title: 'Sendefreigabe (MQTT und Meross)',
    text: 'Ob dieser Dienst beim Start Schaltbefehle senden darf – über MQTT und über Meross, denn der Riegel gilt für alle Wege, auf denen Befehle hinausgehen. Sie wird nur beim Start gesetzt – eine gespeicherte Freigabe wirkt deshalb erst nach einem Neustart.',
  },
  cluster_standby: {
    title: 'Primärrolle',
    text: 'Bei mehreren Instanzen schaltet nur die primäre. Ein Standby entscheidet nicht und sendet nichts. Direkt nach einem Start steht dort „Primärrolle wird ermittelt“: Die Instanz wartet, bis der Anspruch einer eventuell abgestürzten Vorgängerin abläuft; erst danach gilt sie als Standby. Währenddessen schaltet sie nichts.',
  },
  history_band: {
    title: 'Min./Max.',
    text: 'Das Band zeigt den kleinsten und größten Messwert je Zeitabschnitt. Die Linie darin ist der Mittelwert. Bei langen Zeiträumen fasst ein Abschnitt viele Messungen zusammen.',
  },
  solar_setback: {
    title: 'Sonnenabsenkung',
    text: 'Zeiten, in denen der Sollwert wegen erwarteter Sonneneinstrahlung gesenkt wurde. „Unbekannt“ heißt: Für diese Zeit wurde das nicht aufgezeichnet. Das ist keine Wetterprognose.',
  },
  gap: {
    title: 'Messlücke',
    text: 'Eine Zeit, in der keine Messung vorliegt (länger als zehn Minuten ohne Wert). Die Lücke bleibt leer: Es wird nichts verbunden, geglättet oder geschätzt.',
  },
  heating_time: {
    title: 'Heizzeit',
    text: 'Die Zeit, in der die Regelung eine Heizanforderung hatte, je lokalem Tag. Sie zählt Entscheidungen, nicht geschaltete Geräte – im Trockenlauf wurde nichts geschaltet. Tage ohne Messung zählen als 0 und sind davon nicht zu unterscheiden.',
  },
  relay_wear: {
    title: 'Relaisverschleiß',
    text: 'Bestätigte Schaltwechsel je Gerät. Die Hochrechnung aufs Jahr und die angenommene Lebensdauer sind Schätzungen und keine Herstellerangabe.',
  },
  emergency: {
    title: 'Notbetrieb',
    text: 'Ersatzregelung, wenn der Sensor ausfällt oder veraltet ist.',
  },
};
