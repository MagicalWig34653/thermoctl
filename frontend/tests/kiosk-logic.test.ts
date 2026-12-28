import assert from 'node:assert/strict';
import { test } from 'node:test';
import { KioskError } from '../src/lib/kiosk/client.ts';
import {
  INVALID_TEXT,
  ageText,
  clockText,
  describeFailure,
  heatText,
  kioskActualTemperature,
  kioskStatus,
  tileDot,
  frostLine,
  tileLabel,
  overrideText,
  replaceRoom,
} from '../src/lib/kiosk/logic.ts';
import type { KioskRoom } from '../src/lib/kiosk/types.ts';
import { appHref, internalTarget, isKioskPath } from '../src/lib/paths.ts';

const room = (id: number, extra: Partial<KioskRoom> = {}): KioskRoom => ({
  id,
  name: `Raum ${id}`,
  mode_label: 'Automatik',
  mode_code: 'auto',
  temperature: '20.50',
  measured_at: null,
  sensor: null,
  sensor_stuck: false,
  setpoint: { temperature: '21.0', reason: 'Zeitplan' },
  would_heat: null,
  window_open: false,
  override: null,
  emergency: null,
  actions: { setpoint: false, boost: false, cancel_override: false },
  ...extra,
});

test('Widerrufener Zugang: Hinweis, Sperre, kein Nachladen -- keine Anmeldung', () => {
  const out = describeFailure(new KioskError('invalid', 401, 'x', 'kiosk_token_invalid'), 'step');
  assert.equal(out.invalid, true);
  assert.equal(out.refresh, false);
  assert.equal(out.message, INVALID_TEXT);
  assert.doesNotMatch(out.message, /anmeld/i);
});

test('Fehlertexte nennen keine Rohmeldungen von Netz oder Server', () => {
  const net = describeFailure(new KioskError('network', 0, 'TypeError: Failed to fetch'), 'boost');
  assert.doesNotMatch(net.message, /TypeError|fetch/);
  assert.equal(net.refresh, true, 'nach unklarem Ergebnis den Zustand lesen');
  const http = describeFailure(new KioskError('http', 500, 'Traceback ...'), 'step');
  assert.doesNotMatch(http.message, /Traceback/);
  assert.doesNotMatch(http.message, /500/, "no raw status number (p1-b2-rest)");
  const other = describeFailure(new Error('boom'), 'step');
  assert.equal(other.invalid, false);
});

test('Ablehnung der Regelung zeigt deren Grund, ohne Nachladen', () => {
  const out = describeFailure(new KioskError('rejected', 422, 'Sollwert muss zwischen 5 und 35 liegen.'), 'step');
  assert.equal(out.message, 'Sollwert muss zwischen 5 und 35 liegen.');
  assert.equal(out.refresh, false);
});

test('Fremder Raum, fehlendes Recht: Anzeige wird neu gelesen', () => {
  assert.equal(describeFailure(new KioskError('not_found', 404, 'x'), 'cancel').refresh, true);
  assert.equal(describeFailure(new KioskError('forbidden', 403, 'x'), 'boost').refresh, true);
  assert.equal(describeFailure(new KioskError('csrf', 403, 'x'), 'boost').refresh, false);
  assert.equal(describeFailure(new KioskError('setup', 503, 'x'), 'load').refresh, false);
});

test('Lesefehler lädt nicht erneut aus sich selbst heraus (der Takt macht das)', () => {
  assert.equal(describeFailure(new KioskError('network', 0, 'x'), 'load').refresh, false);
  assert.equal(describeFailure(new KioskError('http', 502, 'x'), 'load').refresh, false);
});

test('replaceRoom ersetzt nur denselben Raum und fügt nichts hinzu', () => {
  const rooms = [room(1), room(2)];
  const updated = room(2, { name: 'neu' });
  assert.deepEqual(replaceRoom(rooms, updated).map((r) => r.name), ['Raum 1', 'neu']);
  assert.equal(replaceRoom(rooms, room(9)).length, 2);
});

test('ageText', () => {
  const now = '2026-10-16T12:00:00+00:00';
  assert.equal(ageText(null, now), 'kein Messwert');
  assert.equal(ageText('2026-10-16T11:59:30+00:00', now), 'gerade eben');
  assert.equal(ageText('2026-10-16T11:57:00+00:00', now), 'vor 3 Min.');
  assert.equal(ageText('2026-10-16T09:00:00+00:00', now), 'vor 3 Std.');
  assert.equal(ageText('2026-10-13T12:00:00+00:00', now), 'vor 3 Tg.');
  assert.equal(ageText('2026-10-16T12:05:00+00:00', now), 'gerade eben', 'Zukunft wird nicht negativ');
  assert.equal(ageText('kaputt', now), 'kein Messwert');
});

test('clockText nutzt die Zeitzone der Anlage, fällt bei ungültiger zurück', () => {
  assert.equal(clockText('2026-10-16T12:05:00+00:00', 'Europe/Berlin'), '14:05');
  assert.match(clockText('2026-10-16T12:05:00+00:00', 'Nirgendwo/Land'), /^\d\d:\d\d$/);
  assert.equal(clockText('kaputt', 'UTC'), '');
});

test('overrideText', () => {
  assert.equal(overrideText(null, 'UTC', '2026-10-16T10:00:00+00:00'), null);
  assert.equal(overrideText({ ends_at: null, temperature: '23.0' }, 'UTC', '2026-10-16T10:00:00+00:00'), 'Übersteuert, ohne Ende');
  assert.equal(overrideText({ ends_at: '2026-10-16T12:30:00+00:00', temperature: null }, 'UTC', '2026-10-16T10:00:00+00:00'), 'Übersteuert bis 12:30 Uhr');
  assert.equal(overrideText({ ends_at: 'kaputt', temperature: null }, 'UTC', '2026-10-16T10:00:00+00:00'), 'Übersteuert');
});

test('heatText', () => {
  assert.equal(heatText(true), 'Heizanforderung');
  // Nicht mehr „Aus“: das las sich wie Heizung, Betriebsart oder Trockenlauf (Karte A9957BC1).
  assert.equal(heatText(false), 'keine Heizanforderung');
  assert.equal(heatText(null), 'noch nicht entschieden');
});

test('Router: /app/kiosk wird als Kiosk erkannt, bevor irgendetwas anderes läuft', () => {
  assert.equal(isKioskPath('/app/kiosk', ''), true);
  assert.equal(isKioskPath('/app/kiosk/', ''), true);
  assert.equal(isKioskPath('/ing/app/kiosk', '/ing'), true);
  assert.equal(isKioskPath('/app', ''), false);
  assert.equal(isKioskPath('/app/kiosk/x', ''), false);
  assert.equal(isKioskPath('/app/kioskfoo', ''), false);
  assert.equal(isKioskPath('/kiosk', ''), false, 'das ist der alte HTML-Kiosk des Servers');
  assert.equal(isKioskPath('/ing/app/kiosk', ''), false, 'anderer Präfix');
});

test('Verweise der Hauptanwendung führen nie ohne Neuladen in den Kiosk', () => {
  assert.equal(internalTarget('https://h.example/app/kiosk', '', 'https://h.example'), null);
  assert.equal(internalTarget('https://h.example/app/raeume/3', '', 'https://h.example'), '/raeume/3');
  assert.equal(appHref('', '/kiosk'), '/app/kiosk');
});

test('kioskStatus: Klartext statt „Aus“, Hinweise vor der Heizanforderung (Karte A9957BC1)', () => {
  const notbetrieb = { stage: 'notbetrieb', stage_label: 'Notbetrieb', headline: 'Notbetrieb: Fußboden 10 Min. an, 30 Min. aus', detail: 'x' };
  // Reihenfolge wie die Startseite: Notbetrieb vor Fühler vor Fenster.
  assert.deepEqual(
    kioskStatus(room(1, { emergency: notbetrieb, sensor: { code: 'stale', label: 'Veraltet' }, window_open: true })),
    { kind: 'emergency', label: 'Notbetrieb', attention: true },
  );
  assert.deepEqual(kioskStatus(room(1, { sensor: { code: 'stale', label: 'Veraltet' }, window_open: true })), {
    kind: 'sensor',
    label: 'Fühler: Veraltet',
    attention: true,
  });
  assert.deepEqual(kioskStatus(room(1, { temperature: null })), { kind: 'sensor', label: 'Kein Messwert', attention: true });
  assert.deepEqual(kioskStatus(room(1, { window_open: true, would_heat: true })), {
    kind: 'window',
    label: 'Fenster offen',
    attention: true,
  });
  // Die Betriebsart „Aus“ heißt so und ist kein Hinweis.
  assert.deepEqual(kioskStatus(room(1, { mode_code: 'off', mode_label: 'Aus', would_heat: false })), {
    kind: 'off',
    label: 'Betriebsart Aus',
    attention: false,
  });
  assert.deepEqual(kioskStatus(room(1, { would_heat: true })), { kind: 'heating', label: 'Heizanforderung', attention: false });
  // „Im Ziel“ nur, wenn der Messwert den Sollwert erreicht; darunter (Hysterese, Mindestdauer)
  // sagt die Kachel wörtlich, was gilt (Kreuzreview A9957BC1: „Soll 22, Ist 21,3, Im Ziel“).
  assert.deepEqual(kioskStatus(room(1, { would_heat: false, temperature: '21.0' })), {
    kind: 'idle',
    label: 'Im Ziel',
    attention: false,
  });
  assert.deepEqual(kioskStatus(room(1, { would_heat: false, temperature: '22.40' })), {
    kind: 'idle',
    label: 'Im Ziel',
    attention: false,
  });
  assert.deepEqual(kioskStatus(room(1, { would_heat: false })), {
    kind: 'idle',
    label: 'Keine Heizanforderung',
    attention: false,
  });
  assert.deepEqual(kioskStatus(room(1)), { kind: 'unknown', label: 'Noch nicht entschieden', attention: false });
  for (const r of [room(1, { would_heat: false }), room(1, { mode_code: 'off', mode_label: 'Aus' })]) {
    assert.notEqual(kioskStatus(r).label, 'Aus');
  }
});

test('tileDot: kein leerer Kreis neben „Betriebsart Aus“ (Karte E755E4A2, N3)', () => {
  const off = { mode_code: 'off' };
  assert.equal(tileDot(room(1, { ...off, would_heat: false })), null);
  assert.equal(tileDot(room(1, { ...off, would_heat: null })), null);
  // Heizt der Frostschutz, bleibt der gefüllte Punkt.
  assert.equal(tileDot(room(1, { ...off, would_heat: true })), 'on');
  assert.equal(tileDot(room(1, { would_heat: false })), 'off');
  assert.equal(tileDot(room(1, { would_heat: null })), 'unknown');
});

test('frostLine: Zusage nur mit verlässlichem Messwert (Karte E755E4A2, N1)', () => {
  const setpoint = { temperature: '16.0', reason: 'x' };
  const off = { mode_code: 'off', setpoint };
  assert.equal(frostLine(room(1, off)), 'Frostschutz hält den Raum auf mindestens 16,0 °C');
  assert.equal(frostLine(room(1, { ...off, window_open: true })), 'Frostschutz hält den Raum auf mindestens 16,0 °C (Betriebsart Aus)');
  const unsure = 'Betriebsart Aus, Frostschutz ab 16,0 °C eingestellt';
  assert.equal(frostLine(room(1, { ...off, temperature: null })), unsure);
  assert.equal(frostLine(room(1, { ...off, sensor: { code: 'stale', label: 'Veraltet' } })), unsure);
  assert.equal(frostLine(room(1, { ...off, emergency: { stage: 'notbetrieb', stage_label: 'Notbetrieb', headline: 'h', detail: 'd' } })), unsure);
});

test('tileLabel: Vorlesetext nennt bei „Betriebsart Aus“ den Frostschutz, nicht „Soll“ (Karte E755E4A2)', () => {
  const setpoint = { temperature: '16.0', reason: 'x' };
  const off = tileLabel(room(1, { mode_code: 'off', mode_label: 'Aus', setpoint, would_heat: false }));
  assert.match(off, /Frostschutz 16,0 Grad, Betriebsart Aus\. Öffnen\.$/);
  assert.doesNotMatch(off, /Soll|Heizanforderung/);
  assert.match(tileLabel(room(1, { setpoint })), /Soll 16,0 Grad/);
});

test('kioskActualTemperature: none in emergency mode, kept on a replacement source (card 0995CCA7)', () => {
  const emergency = (stage: string) => ({ stage, stage_label: stage, headline: 'h', detail: 'd' });
  const failed = room(1, { emergency: emergency('notbetrieb') });
  assert.equal(kioskActualTemperature(failed), null);
  assert.equal(kioskActualTemperature(room(1)), '20.50');
  assert.equal(kioskActualTemperature(room(1, { emergency: emergency('ersatzquelle') })), '20.50');
  assert.equal(kioskActualTemperature(room(1, { emergency: emergency('rueckkehrpruefung') })), '20.50');
  assert.match(tileLabel(failed), /^Raum 1: kein aktueller Wert, Soll 21,0 Grad/);
  assert.match(tileLabel(room(1)), /^Raum 1: 20,5 Grad, /);
});
