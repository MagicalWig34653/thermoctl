import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ACCENTS, GLOW_LABEL } from '../src/lib/appearance.svelte.ts';
import { EMPTY_ROOMS, decisionPanel, istOf, measurementLine, sensorPanel } from '../src/lib/rooms/logic.ts';
import { ROOM_NAME_EXAMPLE, roomNameHint } from '../src/lib/zones/logic.ts';
import type { Room } from '../src/lib/rooms/types.ts';

function base(patch: Partial<Room> = {}): Room {
  return {
    id: 1,
    name: 'Bad',
    operating_mode: { code: 'auto', label: 'Automatik' },
    temperature_c: '20.5',
    measured_at: '2026-12-05T11:20:00+00:00',
    measured_age_seconds: 7200,
    measurement_stale: false,
    sensor: { status_code: 'ok', status_label: 'In Ordnung', stuck: false, window_open: false, window_open_by_temperature: false, window_alarm: false },
    setpoint: { temperature_c: '21.0', reason: 'Plan', mode_id: 3, mode_name: 'Tag' },
    virtual_window_heating_exempt: false,
    override: null,
    decision: { would_heat: false, outcome_code: 'aus', reason: 'Sollwert erreicht', decided_at: '2026-12-05T13:25:00+00:00', planned_setpoint_c: '21.0' },
    emergency: null,
    plan_applies: true,
    day_track: [],
    actions: { override: true, cancel_override: true, edit_setpoint_step: true, edit_mode_setpoints: true, jump_next: true, set_operating_mode: true, set_pi_integral: false },
    ...patch,
  } as Room;
}
const notbetrieb = { stage: 'notbetrieb', stage_label: 'Notbetrieb', headline: 'Notbetrieb: Fußboden taktet 10/30 min', detail: 'Der Raumfühler meldet gerade keinen Wert.' };

// U19: eine Aussage zum Fühler, Notbetrieb eingeschlossen.
test('U19: im Notbetrieb sagt der Sensor nicht „In Ordnung“, und „Messwert hängt“ entfällt', () => {
  const panel = sensorPanel(base({ emergency: notbetrieb }));
  assert.equal(panel.status, 'Meldet keinen Wert (Notbetrieb)');
  assert.equal(panel.problem, true);
  assert.equal(panel.stuck, null);
});
test('U19: ohne Notbetrieb bleibt die Anzeige wie bisher', () => {
  const panel = sensorPanel(base());
  assert.deepEqual(panel, { status: 'In Ordnung', problem: false, stuck: 'nein' });
  assert.equal(sensorPanel(base({ sensor: { ...base().sensor, status_code: 'veraltet', status_label: 'Veraltet' } })).status, 'Veraltet');
  assert.equal(sensorPanel(base({ sensor: { ...base().sensor, stuck: true } })).stuck, 'ja');
});
test('U19: die Regelentscheidung behauptet im Notbetrieb keinen erreichten Sollwert', () => {
  const panel = decisionPanel(base({ emergency: notbetrieb }));
  assert.ok(panel);
  assert.notEqual(panel.result, 'Keine Heizanforderung');
  assert.doesNotMatch(panel.reason, /Sollwert erreicht/);
  assert.match(panel.reason, /Notbetrieb/);
  const normal = decisionPanel(base());
  assert.deepEqual(normal && [normal.result, normal.reason], ['Keine Heizanforderung', 'Sollwert erreicht']);
  assert.equal(decisionPanel(base({ decision: null })), null);
});

// U21: ein Wort auf dem Einstiegsweg. Die ganze Oberfläche sagt „Raum“ (Menü „Räume“, „Raum anlegen“).
test('U21: Leerzustand der Startseite spricht von Räumen, nicht von Zonen', () => {
  const all = Object.values(EMPTY_ROOMS).join(' ');
  assert.doesNotMatch(all, /Zone/);
  assert.equal(EMPTY_ROOMS.action, 'Ersten Raum anlegen');
});

// U23: Beispiel und Format für den technischen Namen.
test('U23: der Hinweis nennt Beispiel und Höchstlänge', () => {
  assert.equal(ROOM_NAME_EXAMPLE, 'wohnzimmer');
  const hint = roomNameHint(64);
  assert.match(hint, /wohnzimmer/);
  assert.match(hint, /64 Zeichen/);
});

// U15: deutsches Wort, unterscheidbare Akzente.
test('U15: das Leuchten heißt nicht mehr „Glow“', () => {
  assert.equal(GLOW_LABEL, 'Leuchten');
});
function oklab(hex: string): number[] {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
test('U15: keine zwei Akzentfarben liegen (OKLab) näher als 0,075 beieinander', () => {
  const close: string[] = [];
  for (let i = 0; i < ACCENTS.length; i++) {
    for (let j = i + 1; j < ACCENTS.length; j++) {
      const a = oklab(ACCENTS[i].hex);
      const b = oklab(ACCENTS[j].hex);
      const d = Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
      if (d < 0.075) close.push(`${ACCENTS[i].id}/${ACCENTS[j].id} ${d.toFixed(3)}`);
    }
  }
  assert.deepEqual(close, []);
});

// Abnahme-Nachforderung B1: Auf dem ganzen Bildschirm steht zum Fühler eine einzige Aussage.
test('B1: im Notbetrieb zeigt die Ist-Anzeige keinen Wert und sagt es in Worten', () => {
  const room = base({ emergency: notbetrieb });
  assert.equal(istOf(room), null);
  assert.deepEqual(measurementLine(room), { text: 'Kein aktueller Wert (Notbetrieb)', problem: true });
  assert.deepEqual(measurementLine(room, true), { text: 'Kein aktueller Wert (Notbetrieb)', problem: true });
});
test('B1: ohne Notbetrieb bleibt der Ist-Wert', () => {
  assert.equal(istOf(base()), '20.5');
  assert.equal(istOf(base({ emergency: { ...notbetrieb, stage: 'ersatzquelle' } })), '20.5');
});

// B2: Die Vorstufen sagen am Sensor dasselbe wie der Hinweis.
const ersatz = { stage: 'ersatzquelle', stage_label: 'Fühler ohne Wert, Ersatz misst', headline: 'Fühler ohne Wert, Wandregler misst', detail: 'x' };
const rueckkehr = { stage: 'rueckkehrpruefung', stage_label: 'Fühler wieder da, wird geprüft', headline: 'Fühler wieder da, wird geprüft (1 von 2 Messwerten)', detail: 'x' };
test('B2: Ersatzquelle: der Sensor meldet keinen Wert, ein Ersatz misst; „Messwert hängt“ entfällt', () => {
  const panel = sensorPanel(base({ emergency: ersatz }));
  assert.equal(panel.status, 'Meldet keinen Wert, Ersatz misst');
  assert.equal(panel.problem, true);
  assert.equal(panel.stuck, null);
  assert.equal(measurementLine(base({ emergency: ersatz })).text, 'Ersatz misst (vor 2 Std.)');
});
test('B2: Rückkehrprüfung: der Sensor meldet wieder, wird geprüft; „Messwert hängt“ entfällt', () => {
  const panel = sensorPanel(base({ emergency: rueckkehr }));
  assert.equal(panel.status, 'Meldet wieder, wird geprüft');
  assert.equal(panel.stuck, null);
  assert.equal(measurementLine(base({ emergency: rueckkehr })).text, 'Fühler wieder da, wird geprüft (vor 2 Std.)');
});
test('B2: in diesen Stufen bleibt die Regelentscheidung wie berechnet (kein erfundener Takt)', () => {
  for (const emergency of [ersatz, rueckkehr]) {
    const panel = decisionPanel(base({ emergency }));
    assert.deepEqual(panel && [panel.result, panel.reason], ['Keine Heizanforderung', 'Sollwert erreicht']);
  }
});

// Abnahme f-f42c7263 B5: der Platzhalter sah wie ein eingetragener Wert aus.
test('B5: Hinweis ohne „frei klingen“, Beispiel nur im Hinweis, kein Platzhalter', async () => {
  const { readFileSync } = await import('node:fs');
  assert.doesNotMatch(roomNameHint(64), /frei klingen/);
  assert.match(roomNameHint(64), /wohnzimmer/);
  const src = readFileSync(new URL('../src/lib/components/zones/RoomFormDialog.svelte', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /placeholder=\{ROOM_NAME_EXAMPLE\}/);
});
