import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { labelObstacles, layoutZigbeeMap, nodeFootprint, nodeRadius } from '../src/lib/devices/zigbee-layout.ts';
import type { ZigbeeLink, ZigbeeMap, ZigbeeNode } from '../src/lib/devices/zigbee-types.ts';

const fixture = (name: string): ZigbeeMap =>
  JSON.parse(readFileSync(new URL(`../src/lib/devices/fixtures/zigbee-map-${name}.json`, import.meta.url), 'utf8'));

/** Synthetisches Netz: 1 Koordinator, `routers` Router an ihm, `ends` Endgeräte reihum an den Routern. */
function synthetic(routers: number, ends: number): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const mk = (i: number, kind: ZigbeeNode['kind'], depth: number | null): ZigbeeNode => ({
    id: `0x${String(i).padStart(16, '0')}`, name: `Knoten ${i}`, kind, network_address: i, manufacturer: null, model: null,
    last_seen: null, depth, best_lqi: 100, weak: false, hint: null, device_id: null, rooms: [],
  });
  const nodes: ZigbeeNode[] = [mk(0, 'coordinator', 0)];
  const links: ZigbeeLink[] = [];
  const link = (a: ZigbeeNode, b: ZigbeeNode, lqi: number): ZigbeeLink => ({
    source: a.id, target: b.id, lqi, lqi_forward: lqi, lqi_reverse: lqi, quality: 'good', depth: 1,
  });
  for (let r = 1; r <= routers; r++) {
    const n = mk(r, 'router', 1);
    nodes.push(n);
    links.push(link(n, nodes[0], 150));
  }
  for (let e = 0; e < ends; e++) {
    const n = mk(routers + 1 + e, 'end_device', 2);
    nodes.push(n);
    links.push(link(n, nodes[1 + (e % Math.max(1, routers))], 100 + (e % 7)));
  }
  return { nodes, links };
}

test('Layout: leere Karte liefert eine leere, aber gültige Fläche', () => {
  const l = layoutZigbeeMap([], []);
  assert.deepEqual(l.nodes, []);
  assert.ok(l.width > 0 && l.height > 0);
});

test('Layout: ein einzelner Koordinator steht in der Mitte', () => {
  const { nodes, links } = synthetic(0, 0);
  const l = layoutZigbeeMap(nodes, links);
  assert.equal(l.nodes.length, 1);
  assert.equal(l.nodes[0].x, l.width / 2);
  assert.equal(l.nodes[0].y, l.height / 2);
});

test('Layout: deterministisch, gleiche Eingabe gleiche Koordinaten, Eingabereihenfolge egal', () => {
  const m = fixture('ok');
  const a = layoutZigbeeMap(m.nodes, m.links);
  const b = layoutZigbeeMap(m.nodes, m.links);
  assert.deepEqual(a, b);
  const shuffled = layoutZigbeeMap([...m.nodes].reverse(), [...m.links].reverse());
  const pos = (l: typeof a) => Object.fromEntries(l.nodes.map((n) => [n.id, [n.x, n.y]]));
  assert.deepEqual(pos(shuffled), pos(a));
});

test('Layout: Koordinator mittig, jeder Knoten genau einmal, alles innerhalb der Fläche', () => {
  const m = fixture('ok');
  const l = layoutZigbeeMap(m.nodes, m.links);
  const coordinator = l.nodes.find((n) => n.kind === 'coordinator')!;
  assert.equal(coordinator.x, l.width / 2);
  assert.equal(coordinator.y, l.height / 2);
  assert.deepEqual(l.nodes.map((n) => n.id).sort(), m.nodes.map((n) => n.id).sort());
  for (const n of l.nodes) {
    assert.ok(Number.isFinite(n.x) && Number.isFinite(n.y));
    assert.ok(n.x >= 0 && n.x <= l.width && n.y >= 0 && n.y <= l.height, `${n.id} außerhalb`);
  }
});

test('Layout: Router liegen auf Ringen nach Tiefe, tiefere weiter außen', () => {
  const m = fixture('ok');
  const l = layoutZigbeeMap(m.nodes, m.links);
  const c = l.nodes.find((n) => n.kind === 'coordinator')!;
  const dist = (id: string) => {
    const n = l.nodes.find((x) => x.id === id)!;
    return Math.hypot(n.x - c.x, n.y - c.y);
  };
  const byName = (name: string) => m.nodes.find((n) => n.name === name)!.id;
  assert.ok(Math.abs(dist(byName('Flur Router')) - dist(byName('Küche Steckdose'))) < 0.01);
  assert.ok(dist(byName('Wohnzimmer Lampe')) > dist(byName('Flur Router')));
  assert.ok(Math.abs(dist(byName('Wohnzimmer Lampe')) - dist(byName('Keller Repeater'))) < 0.01);
});

test('Layout: Endgeräte liegen näher an ihrem stärksten Nachbarn als am Koordinator', () => {
  const m = fixture('ok');
  const l = layoutZigbeeMap(m.nodes, m.links);
  const pos = (name: string) => l.nodes.find((n) => n.id === m.nodes.find((x) => x.name === name)!.id)!;
  const d = (a: string, b: string) => Math.hypot(pos(a).x - pos(b).x, pos(a).y - pos(b).y);
  // „Küche Fenster“ hat Küche Steckdose (140) und Flur Router (90): stärkster Nachbar gewinnt.
  assert.ok(d('Küche Fenster', 'Küche Steckdose') < d('Küche Fenster', 'Flur Router'));
  assert.ok(d('Bad Heizung', 'Flur Router') < d('Bad Heizung', 'Coordinator'));
  assert.equal(l.nodes.find((n) => n.name === 'Bad Heizung')!.parent, m.nodes.find((n) => n.name === 'Flur Router')!.id);
});

test('Layout: unerreichbare Knoten liegen auf dem äußersten Ring', () => {
  const m = fixture('ok');
  const l = layoutZigbeeMap(m.nodes, m.links);
  const c = l.nodes.find((n) => n.kind === 'coordinator')!;
  const r = (n: { x: number; y: number }) => Math.hypot(n.x - c.x, n.y - c.y);
  const lost = l.nodes.find((n) => n.name === 'Gäste-WC Sensor')!;
  assert.equal(lost.unreachable, true);
  for (const n of l.nodes.filter((x) => x !== lost && x.kind !== 'coordinator')) assert.ok(r(lost) > r(n), n.name);
});

test('Layout: Knoten ohne Kanten oder mit unbekanntem Nachbarn brechen nichts', () => {
  const { nodes, links } = synthetic(2, 2);
  links.push({ source: nodes[1].id, target: '0xfeind', lqi: 10, lqi_forward: 10, lqi_reverse: null, quality: 'weak', depth: null });
  const l = layoutZigbeeMap(nodes, links);
  assert.equal(l.nodes.length, nodes.length);
});

test('Layout: 60 Knoten, jeder einmal, keine zwei Knoten übereinander', () => {
  const { nodes, links } = synthetic(12, 47);
  assert.equal(nodes.length, 60);
  const l = layoutZigbeeMap(nodes, links);
  assert.equal(new Set(l.nodes.map((n) => n.id)).size, 60);
  for (let i = 0; i < l.nodes.length; i++) {
    for (let j = i + 1; j < l.nodes.length; j++) {
      const d = Math.hypot(l.nodes[i].x - l.nodes[j].x, l.nodes[i].y - l.nodes[j].y);
      assert.ok(d >= 30, `${l.nodes[i].id} und ${l.nodes[j].id} liegen ${d.toFixed(1)} auseinander`);
    }
  }
  const again = layoutZigbeeMap(nodes, links);
  assert.deepEqual(again, l);
});

test('Layout: 1 Koordinator und nur Endgeräte direkt daran', () => {
  const { nodes, links } = synthetic(0, 0);
  const e: ZigbeeNode = { ...nodes[0], id: '0xaa', kind: 'end_device', depth: 1, name: 'E' };
  nodes.push(e);
  links.push({ source: '0xaa', target: nodes[0].id, lqi: 90, lqi_forward: 90, lqi_reverse: 90, quality: 'fair', depth: 1 });
  const l = layoutZigbeeMap(nodes, links);
  assert.equal(l.nodes.length, 2);
  assert.notDeepEqual([l.nodes[0].x, l.nodes[0].y], [l.nodes[1].x, l.nodes[1].y]);
});

test('Layout: der Ausschnitt (bounds) umschließt alle Knoten mit Rand und ist kleiner als die Fläche', () => {
  const m = fixture('ok');
  const l = layoutZigbeeMap(m.nodes, m.links);
  for (const n of l.nodes) {
    const f = nodeFootprint(m.nodes.find((node) => node.id === n.id)!, { label: n.label });
    assert.ok(n.x + f.x0 >= l.bounds.x && n.x + f.x1 <= l.bounds.x + l.bounds.width, `${n.id} x`);
    assert.ok(n.y + f.top >= l.bounds.y && n.y + f.bottom <= l.bounds.y + l.bounds.height, `${n.id} y`);
  }
  assert.ok(l.bounds.width * l.bounds.height < l.width * l.height);
  const empty = layoutZigbeeMap([], []);
  assert.ok(empty.bounds.width > 0 && empty.bounds.height > 0);
});

test('LQI-Beschriftung: verdeckt weder Knoten noch Namen der Nachbarn (kurze, schwache Verbindung)', async () => {
  const { labelObstacles, lqiLabelAt, LQI_LABEL } = await import('../src/lib/devices/zigbee-layout.ts');
  const mk = (id: string, name: string, kind: ZigbeeNode['kind'], depth: number, weak = false): ZigbeeNode => ({
    id, name, kind, network_address: null, manufacturer: null, model: null, last_seen: null, depth,
    best_lqi: weak ? 40 : 170, weak, hint: weak ? 'Repeater nötig?' : null, device_id: null, rooms: weak ? ['Keller'] : [],
  });
  const nodes = [mk('a', 'Coordinator', 'coordinator', 0), mk('b', 'Flur Router', 'router', 1), mk('c', 'Keller Heizung', 'end_device', 2, true)];
  const links: ZigbeeLink[] = [
    { source: 'b', target: 'a', lqi: 170, lqi_forward: 170, lqi_reverse: 170, quality: 'good', depth: 1 },
    { source: 'c', target: 'b', lqi: 40, lqi_forward: 40, lqi_reverse: 52, quality: 'weak', depth: 2 },
  ];
  const layout = layoutZigbeeMap(nodes, links);
  const placed = new Map(layout.nodes.map((n) => [n.id, n]));
  const boxes = labelObstacles(layout.nodes);
  for (const l of links) {
    const p = lqiLabelAt(placed.get(l.source)!, placed.get(l.target)!, boxes);
    const box = { x0: p.x - LQI_LABEL.w / 2, x1: p.x + LQI_LABEL.w / 2, y0: p.y - LQI_LABEL.h / 2, y1: p.y + LQI_LABEL.h / 2 };
    for (const o of boxes) {
      const overlap = Math.min(box.x1, o.x1) > Math.max(box.x0, o.x0) && Math.min(box.y1, o.y1) > Math.max(box.y0, o.y0);
      assert.equal(overlap, false, `Beschriftung der Verbindung ${l.source}-${l.target} verdeckt ${JSON.stringify(o)}`);
    }
  }
});

test('LQI-Beschriftung: neben der Mitte, mit Abstand zur Verbindung', async () => {
  const { lqiLabelAt } = await import('../src/lib/devices/zigbee-layout.ts');
  const position = lqiLabelAt({ x: 0, y: 0 }, { x: 400, y: 0 }, []);
  assert.equal(position.x, 200);
  assert.ok(Math.abs(position.y) >= 17);
});

// -- Beschriftungen dürfen sich nicht überlappen (Befund 7) ---------------------------------

function weakFan(ends: number, routers = 1): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const { nodes, links } = synthetic(routers, 0);
  for (let e = 0; e < ends; e++) {
    const r = nodes[1 + (e % routers)];
    const n: ZigbeeNode = {
      id: `0xe${String(e).padStart(15, '0')}`, name: `Heizung Raum ${e}`, kind: 'end_device', network_address: 100 + e,
      manufacturer: null, model: null, last_seen: null, depth: 2, best_lqi: 30, weak: true, hint: 'Repeater nötig?',
      device_id: null, rooms: [`Schlafzimmer ${e}`],
    };
    nodes.push(n);
    links.push({ source: n.id, target: r.id, lqi: 30, lqi_forward: 30, lqi_reverse: 30, quality: 'weak', depth: 2 });
  }
  return { nodes, links };
}

function overlaps(nodes: ZigbeeNode[], links: ZigbeeLink[]): string[] {
  const l = layoutZigbeeMap(nodes, links);
  const found: string[] = [];
  const boxes = l.nodes.map((p) => labelObstacles([p]));
  for (let i = 0; i < boxes.length; i++) {
    for (let j = i + 1; j < boxes.length; j++) {
      for (const a of boxes[i]) for (const b of boxes[j]) {
        if (Math.min(a.x1, b.x1) > Math.max(a.x0, b.x0) && Math.min(a.y1, b.y1) > Math.max(a.y0, b.y0)) found.push(`${l.nodes[i].id}~${l.nodes[j].id}`);
      }
    }
  }
  return found;
}

test('Layout: Router mit 8 schwachen Endgeräten (Raum und Hinweis) – keine überlappenden Beschriftungen', () => {
  const { nodes, links } = weakFan(8);
  const l = layoutZigbeeMap(nodes, links);
  assert.equal(l.nodes.length, nodes.length);
  assert.equal(new Set(l.nodes.map((n) => n.id)).size, nodes.length, 'jeder Knoten genau einmal');
  assert.deepEqual(overlaps(nodes, links), []);
  assert.deepEqual(layoutZigbeeMap(nodes, links), l, 'deterministisch');
});

test('Layout: mehrere Router mit je 8 schwachen Endgeräten, Beschriftungen überlappen nicht', () => {
  for (const routers of [2, 3, 4]) {
    const { nodes, links } = weakFan(8 * routers, routers);
    assert.deepEqual(overlaps(nodes, links), [], `${routers} Router`);
  }
});

test('Layout: 500 Knoten in unter einer Sekunde', () => {
  const { nodes, links } = synthetic(50, 449);
  assert.equal(nodes.length, 500);
  const t0 = performance.now();
  const l = layoutZigbeeMap(nodes, links);
  const ms = performance.now() - t0;
  assert.equal(l.nodes.length, 500);
  assert.ok(ms < 1000, `${ms.toFixed(0)} ms`);
});

// -- Runde 3 (Abnahme „viele Knoten“): Ringe nach Abstand, alle Namen, radialer Baum ----------

/** Nachbau des Ende-zu-Ende-Netzes „viele Knoten“ (30 Knoten): Koordinator, ein Router, zwei
 *  Heizungen (eine schwach), ein Gerät ohne Pfad und 25 Temperaturfühler am Router. */
function manyNodes(): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const mk = (id: string, name: string, kind: ZigbeeNode['kind'], depth: number | null, lqi: number | null, rooms: string[] = []): ZigbeeNode => {
    const weak = kind !== 'coordinator' && (lqi === null || lqi < 60);
    return {
      id, name, kind, network_address: null, manufacturer: null, model: null, last_seen: null, depth, best_lqi: lqi,
      weak, hint: weak && lqi !== null ? 'Repeater nötig?' : null, device_id: null, rooms,
    };
  };
  const link = (source: string, target: string, lqi: number, depth: number): ZigbeeLink => ({
    source, target, lqi, lqi_forward: lqi, lqi_reverse: lqi, quality: lqi < 60 ? 'weak' : lqi < 130 ? 'fair' : 'good', depth,
  });
  const nodes = [
    mk('0x01', 'Koordinator', 'coordinator', 0, null),
    mk('0x02', 'Flur Router', 'router', 1, 170),
    mk('0x03', 'Küche Heizung', 'end_device', 2, 155, ['Küche']),
    mk('0x04', 'Keller Heizung', 'end_device', 2, 52, ['Keller']),
    mk('0x05', 'Verwaist Fühler', 'end_device', null, null),
  ];
  const links = [link('0x02', '0x01', 170, 1), link('0x03', '0x02', 155, 2), link('0x04', '0x02', 52, 2)];
  for (let i = 0; i < 25; i++) {
    const id = `0xa${String(i).padStart(4, '0')}`;
    nodes.push(mk(id, `Temperaturfühler im Nebengebäude, Gerät ${i + 1}`, 'end_device', 2, 100 + i));
    links.push(link(id, '0x02', 100 + i, 2));
  }
  return { nodes, links };
}

test('Layout (30 Knoten): jeder Knoten liegt genau auf dem Ring seines Abstands', () => {
  const { nodes, links } = manyNodes();
  assert.equal(nodes.length, 30);
  const l = layoutZigbeeMap(nodes, links);
  const c = l.nodes.find((n) => n.kind === 'coordinator')!;
  const depthOf = new Map(nodes.map((n) => [n.id, n.depth]));
  // Ringe: Abstand 1, 2, dann der Ring „ohne Pfad“ ganz außen.
  assert.equal(l.rings.length, 3);
  for (const p of l.nodes) {
    const dist = Math.hypot(p.x - c.x, p.y - c.y);
    if (p.kind === 'coordinator') {
      assert.equal(dist, 0);
      continue;
    }
    const depth = depthOf.get(p.id) ?? l.rings.length;
    assert.ok(Math.abs(dist - l.rings[depth - 1]) < 0.02, `${p.name}: Abstand ${dist.toFixed(2)}, Ring ${l.rings[depth - 1]}`);
  }
  for (let i = 1; i < l.rings.length; i++) assert.ok(l.rings[i] > l.rings[i - 1]);
});

test('Layout (fixture ok): der Radius hängt nur vom Abstand ab, auch bei Endgeräten', () => {
  const m = fixture('ok');
  const l = layoutZigbeeMap(m.nodes, m.links);
  const c = l.nodes.find((n) => n.kind === 'coordinator')!;
  for (const p of l.nodes.filter((n) => n.kind !== 'coordinator')) {
    const depth = m.nodes.find((n) => n.id === p.id)!.depth ?? l.rings.length;
    assert.ok(Math.abs(Math.hypot(p.x - c.x, p.y - c.y) - l.rings[depth - 1]) < 0.02, p.name);
  }
});

test('Layout (30 Knoten): Beschriftungsflächen überlappen nicht', () => {
  const { nodes, links } = manyNodes();
  assert.deepEqual(overlaps(nodes, links), []);
});

test('Layout (30 Knoten): Verbindungen laufen nicht durch fremde Knoten (radialer Baum)', () => {
  const { nodes, links } = manyNodes();
  const l = layoutZigbeeMap(nodes, links);
  const at = new Map(l.nodes.map((p) => [p.id, p]));
  for (const link of links) {
    const a = at.get(link.source)!;
    const b = at.get(link.target)!;
    for (const p of l.nodes) {
      if (p.id === link.source || p.id === link.target) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy)));
      const d = Math.hypot(a.x + t * dx - p.x, a.y + t * dy - p.y);
      assert.ok(d > nodeRadius(p.kind) + 4, `${a.name} – ${b.name} läuft durch ${p.name} (${d.toFixed(1)})`);
    }
  }
});

test('Beschriftung: lange Namen bleiben ganz und unterscheidbar (Runde 4 ersetzt die Kürzung in der Mitte)', () => {
  const { nodes, links } = manyNodes();
  const l = layoutZigbeeMap(nodes, links);
  const labels = l.nodes.map((p) => p.label.lines.join(' '));
  assert.equal(new Set(labels).size, nodes.length, 'jeder Knoten hat einen eigenen Namen im Diagramm');
  for (const p of l.nodes) assert.equal(p.label.lines.join(' '), p.name);
  assert.deepEqual(l.nodes.find((p) => p.name === 'Keller Heizung')!.label.lines, ['Keller Heizung']);
});

// -- Runde 4 (Abnahme und Gegenlese): ganze Namen, echte Breiten, alle Verbindungen ------------

// Neue Bausteine über den Namensraum: Fehlen sie, scheitert der einzelne Test, nicht die Datei.
import * as Z from '../src/lib/devices/zigbee-layout.ts';

type Layout = ReturnType<typeof layoutZigbeeMap>;
type Pt = { x: number; y: number };

const LONG_NAMES = [
  'Heizkörperthermostat Kinderzimmer',
  'Bad Heizkörper Handtuchhalter',
  'Temperaturfühler Wohnzimmer im Nebengebäude',
  'Fensterkontakt Schlafzimmer Nord',
  'Fensterkontakt Schlafzimmer Süd',
];

/** Netz mit langen, realistischen Namen: zwei Router, Endgeräte daran, eine Router↔Router-Kante. */
function longNames(): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const mk = (id: string, name: string, kind: ZigbeeNode['kind'], depth: number): ZigbeeNode => ({
    id, name, kind, network_address: null, manufacturer: null, model: null, last_seen: null, depth,
    best_lqi: 120, weak: false, hint: null, device_id: null, rooms: [],
  });
  const link = (source: string, target: string, lqi: number, depth: number): ZigbeeLink => ({
    source, target, lqi, lqi_forward: lqi, lqi_reverse: lqi, quality: lqi < 60 ? 'weak' : lqi < 130 ? 'fair' : 'good', depth,
  });
  const nodes = [
    mk('0x01', 'Koordinator', 'coordinator', 0),
    mk('0x02', 'Steckdose Flur Erdgeschoss', 'router', 1),
    mk('0x03', 'Zwischenstecker Arbeitszimmer', 'router', 1),
    ...LONG_NAMES.map((n, i) => mk(`0x1${i}`, n, 'end_device', 2)),
  ];
  const links = [
    link('0x02', '0x01', 180, 1), link('0x03', '0x01', 170, 1), link('0x02', '0x03', 90, 1),
    ...LONG_NAMES.map((_, i) => link(`0x1${i}`, i % 2 ? '0x03' : '0x02', 110 + i, 2)),
  ];
  return { nodes, links };
}

const fullName = (p: PlacedNode): string => (p as PlacedNode & { label?: { lines: string[] } }).label?.lines.join(' ') ?? '';
type PlacedNode = Layout['nodes'][number];

test('Beschriftung (Runde 4): lange Namen stehen vollständig, umbrochen nur an Wortgrenzen', () => {
  const { nodes, links } = longNames();
  const l = layoutZigbeeMap(nodes, links);
  for (const p of l.nodes) {
    const lines = (p as PlacedNode & { label?: { lines: string[] } }).label?.lines ?? [];
    assert.equal(fullName(p), p.name, `${p.name} erscheint vollständig`);
    const words = new Set(p.name.split(' '));
    for (const line of lines) for (const w of line.split(' ')) assert.ok(words.has(w), `„${w}“ ist kein ganzes Wort von ${p.name}`);
    if (p.name.length > 24) assert.ok(lines.length > 1, `${p.name} wird umbrochen`);
  }
  const shown = l.nodes.map(fullName);
  assert.equal(new Set(shown).size, nodes.length, 'Namen, die sich nur am Ende unterscheiden, bleiben unterscheidbar');
  // Ein einzelnes überlanges Wort bleibt ganz.
  const one = layoutZigbeeMap([{ ...nodes[0] }, { ...nodes[3], name: 'Donaudampfschifffahrtsgesellschaftskapitän' }], [links[3]]);
  assert.deepEqual(one.nodes.map((p) => (p as PlacedNode & { label?: { lines: string[] } }).label?.lines), [['Koordinator'], ['Donaudampfschifffahrtsgesellschaftskapitän']]);
});

test('Beschriftung (Runde 4): lange Namen überlappen nicht', () => {
  const { nodes, links } = longNames();
  assert.deepEqual(overlaps(nodes, links), []);
});

test('Breite (Runde 4): breite Zeichen werden nicht schmal geschätzt', () => {
  assert.equal(typeof Z.estimateTextWidth, 'function', 'estimateTextWidth fehlt');
  // Vollbreite und CJK: mindestens eine Schriftgröße je Zeichen; „W“ breiter als ein Durchschnittszeichen.
  assert.ok(Z.estimateTextWidth('ＷＷＷＷ', 13, true) >= 4 * 13);
  assert.ok(Z.estimateTextWidth('温度センサー', 13, false) >= 6 * 13);
  assert.ok(Z.estimateTextWidth('WWWW', 13, true) >= 4 * 0.95 * 13);
  const wide = { ...longNames().nodes[3], name: 'ＷＷＷＷＷＷＷＷ' };
  const f = nodeFootprint(wide);
  assert.ok(f.x1 - f.x0 >= 8 * 13, 'Fußabdruck nach Breite, nicht nach Zeichenzahl');
});

test('Breite (Runde 4): eine übergebene Messung bestimmt Umbruch und Platz', () => {
  const { nodes, links } = longNames();
  const wideMeasure = (t: string, size: number) => [...t].length * size; // jedes Zeichen 1 em
  const l = (layoutZigbeeMap as (...a: unknown[]) => Layout)(nodes, links, wideMeasure);
  const p = l.nodes.find((n) => n.name === 'Bad Heizkörper Handtuchhalter')!;
  assert.deepEqual((p as PlacedNode & { label?: { lines: string[] } }).label?.lines, ['Bad', 'Heizkörper', 'Handtuchhalter']);
  const info = new Map(nodes.map((n) => [n.id, n]));
  const boxes = (Z.labelObstacles as (...a: unknown[]) => Z.Box[])([p], info);
  assert.ok(boxes[1].x1 - boxes[1].x0 >= 'Handtuchhalter'.length * 13, 'Fläche folgt der gemessenen Breite');
});

function routePoints(l: Layout, link: ZigbeeLink): Pt[] {
  const at = (id: string) => l.nodes.find((n) => n.id === id)!;
  const a = at(link.source);
  const b = at(link.target);
  const routes = (l as Layout & { routes?: Record<string, Pt> }).routes;
  const c = routes?.[`${link.source}|${link.target}`] ?? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  return Array.from({ length: 97 }, (_, i) => {
    const t = i / 96;
    return { x: (1 - t) ** 2 * a.x + 2 * t * (1 - t) * c.x + t * t * b.x, y: (1 - t) ** 2 * a.y + 2 * t * (1 - t) * c.y + t * t * b.y };
  });
}

function distToPolyline(pts: Pt[], p: Pt): number {
  let best = Infinity;
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1];
    const dx = pts[i].x - a.x;
    const dy = pts[i].y - a.y;
    const t = dx || dy ? Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy))) : 0;
    best = Math.min(best, Math.hypot(a.x + t * dx - p.x, a.y + t * dy - p.y));
  }
  return best;
}

function linksThroughNodes(nodes: ZigbeeNode[], links: ZigbeeLink[]): string[] {
  const l = layoutZigbeeMap(nodes, links);
  const found: string[] = [];
  for (const link of links) {
    const pts = routePoints(l, link);
    for (const p of l.nodes) {
      if (p.id === link.source || p.id === link.target) continue;
      const d = distToPolyline(pts, p);
      if (d <= nodeRadius(p.kind) + 4) found.push(`${link.source}–${link.target} durch ${p.name} (${d.toFixed(1)})`);
    }
  }
  return found;
}

/** Vier Router am Koordinator, zwei gegenüberliegende sind verbunden: die Gerade liefe durch die Mitte. */
function crossRouters(): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const { nodes, links } = synthetic(4, 4);
  const [, r1, , r3] = nodes;
  links.push({ source: r1.id, target: r3.id, lqi: 95, lqi_forward: 95, lqi_reverse: 95, quality: 'fair', depth: 1 });
  links.push({ source: nodes[2].id, target: nodes[4].id, lqi: 80, lqi_forward: 80, lqi_reverse: 80, quality: 'fair', depth: 1 });
  return { nodes, links };
}

test('Verbindungen (Runde 4): keine Verbindung läuft durch ein fremdes Knotensymbol, auch Router↔Router', () => {
  const m = fixture('ok');
  assert.ok(m.links.some((l) => l.source === '0x00124b0000000001' && l.target === '0x00124b0000000002'), 'Fixture mit Router↔Router-Kante');
  assert.deepEqual(linksThroughNodes(m.nodes, m.links), [], 'fixture ok');
  assert.deepEqual(linksThroughNodes(longNames().nodes, longNames().links), [], 'lange Namen');
  assert.deepEqual(linksThroughNodes(crossRouters().nodes, crossRouters().links), [], 'gegenüberliegende Router');
  assert.deepEqual(linksThroughNodes(manyNodes().nodes, manyNodes().links), [], '30 Knoten');
});

test('Ausschnitt (Runde 4): waagerecht symmetrisch um den Koordinator', () => {
  for (const [name, { nodes, links }] of [['ok', fixture('ok')], ['30', manyNodes()], ['lang', longNames()], ['kreuz', crossRouters()]] as const) {
    const l = layoutZigbeeMap(nodes, links);
    const c = l.nodes.find((n) => n.kind === 'coordinator')!;
    assert.ok(Math.abs(l.bounds.x + l.bounds.width / 2 - c.x) < 0.5, `${name}: Mitte ${l.bounds.x + l.bounds.width / 2}, Koordinator ${c.x}`);
  }
});

test('Ausschnitt (Runde 4): gebogene Verbindungen bleiben im Ausschnitt', () => {
  const { nodes, links } = crossRouters();
  const l = layoutZigbeeMap(nodes, links);
  for (const link of links) for (const p of routePoints(l, link)) {
    assert.ok(p.x >= l.bounds.x && p.x <= l.bounds.x + l.bounds.width && p.y >= l.bounds.y && p.y <= l.bounds.y + l.bounds.height);
  }
});

test('Beschriftung (Runde 4): Endgeräte tragen den Namen auf der von ihren Linien abgewandten Seite', () => {
  for (const [name, { nodes, links }] of [['ok', fixture('ok')], ['30', manyNodes()], ['lang', longNames()]] as const) {
    const l = layoutZigbeeMap(nodes, links);
    const info = new Map(nodes.map((n) => [n.id, n]));
    for (const p of l.nodes.filter((n) => n.kind === 'end_device')) {
      const box = (Z.labelObstacles as (...a: unknown[]) => Z.Box[])([p], info)[1];
      for (const link of links.filter((x) => x.source === p.id || x.target === p.id)) {
        const inside = routePoints(l, link).some((q) => q.x > box.x0 && q.x < box.x1 && q.y > box.y0 && q.y < box.y1);
        assert.equal(inside, false, `${name}: Linie ${link.source}–${link.target} durch die Beschriftung von ${p.name}`);
      }
    }
  }
});

test('Beschriftung (Runde 4): eine kurze Nummer am Ende steht nicht allein in der Zeile', () => {
  const lines = Z.wrapName('Temperaturfühler im Nebengebäude, Gerät 17', (t: string, size: number) => [...t].length * size * 0.62);
  assert.equal(lines.join(' '), 'Temperaturfühler im Nebengebäude, Gerät 17');
  assert.ok(lines.every((l) => l.length > 3), JSON.stringify(lines));
  assert.ok(lines.at(-1)!.endsWith('Gerät 17'));
});

// -- Seite der Beschriftung geometrisch (Abnahmebild Runde 4) ----------------------------------

/** Schneidet die Strecke a–b das Innere der Fläche? (Liang–Barsky) */
function segmentHitsBox(a: Pt, b: Pt, box: Z.Box): boolean {
  let t0 = 0;
  let t1 = 1;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  for (const [p, q] of [[-dx, a.x - box.x0], [dx, box.x1 - a.x], [-dy, a.y - box.y0], [dy, box.y1 - a.y]]) {
    if (Math.abs(p) < 1e-12) {
      if (q <= 0) return false;
      continue;
    }
    const r = q / p;
    if (p < 0) t0 = Math.max(t0, r);
    else t1 = Math.min(t1, r);
    if (t0 >= t1) return false;
  }
  return t1 - t0 > 1e-6;
}

/** Gezeichnete Verbindungen eines Knotens als Streckenzug, wie das SVG sie zeichnet (Kurve über `routes`). */
function ownPolylines(l: Layout, links: ZigbeeLink[], id: string): { key: string; pts: Pt[] }[] {
  const at = new Map(l.nodes.map((n) => [n.id, n]));
  return links
    .filter((x) => (x.source === id || x.target === id) && at.has(x.source) && at.has(x.target) && x.source !== x.target)
    .map((x) => {
      const a = at.get(x.source)!;
      const b = at.get(x.target)!;
      const c = l.routes[`${x.source}|${x.target}`] ?? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      return { key: `${x.source}–${x.target}`, pts: Z.curvePoints(a, c, b, 64) };
    });
}

/** Knoten, deren Beschriftung von einer eigenen Linie geschnitten wird, obwohl eine Seite frei wäre. */
function ownLinesThroughLabels(nodes: ZigbeeNode[], links: ZigbeeLink[], measure: Z.Measure): string[] {
  const l = layoutZigbeeMap(nodes, links, measure);
  const info = new Map(nodes.map((n) => [n.id, n]));
  const found: string[] = [];
  const hits = (p: PlacedNode, box: Z.Box, lines: { key: string; pts: Pt[] }[]) => {
    const abs = { x0: p.x + box.x0, x1: p.x + box.x1, y0: p.y + box.y0, y1: p.y + box.y1 };
    return lines.filter((ln) => ln.pts.some((q, i) => i > 0 && segmentHitsBox(ln.pts[i - 1], q, abs))).map((ln) => ln.key);
  };
  for (const p of l.nodes) {
    const lines = ownPolylines(l, links, p.id);
    const crossed = hits(p, p.label.box, lines);
    if (!crossed.length) continue;
    const sides = ['below', 'above', 'left', 'right'] as const;
    const free = sides.filter(
      (side) => !hits(p, Z.nodeLabel(info.get(p.id)!, measure, side).box, lines).length,
    );
    if (free.length) found.push(`${p.name}: ${crossed.join(', ')} durch die Beschriftung (${p.label.side}), frei wäre ${free.join('/')}`);
  }
  return found;
}

/** Breiter messend als die Schätzung, wie der Browser per Canvas. */
const wider: Z.Measure = (t, size, bold) => Z.estimateTextWidth(t, size, bold) * 1.15;

/** Das Netz aus dem Abnahmebild „lange Namen“: z2m-Nachbau (schwach_und_verwaist) samt zweitem Router. */
function acceptanceLongNames(): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const mk = (id: string, name: string, kind: ZigbeeNode['kind'], depth: number | null, best: number | null, rooms: string[] = []): ZigbeeNode => {
    const weak = kind !== 'coordinator' && (best === null || best < 60);
    return {
      id, name, kind, network_address: null, manufacturer: null, model: null, last_seen: null, depth,
      best_lqi: best, weak, hint: weak && best !== null ? 'Repeater nötig?' : null, device_id: null, rooms,
    };
  };
  const link = (source: string, target: string, lqi: number, depth: number | null): ZigbeeLink => ({
    source, target, lqi, lqi_forward: lqi, lqi_reverse: null, quality: lqi < 60 ? 'weak' : lqi < 130 ? 'fair' : 'good', depth,
  });
  const c = '0x00124b0000000001';
  const r = '0x00124b0000000002';
  const z = '0xb000000000000001';
  const nodes = [
    mk(c, 'Coordinator', 'coordinator', 0, 170),
    mk(r, 'Flur Router', 'router', 1, 170),
    mk('0x00124b0000000003', 'Küche Heizung', 'end_device', 2, 150, ['Küche']),
    mk('0x00124b0000000004', 'Keller Heizung', 'end_device', 2, 40, ['Keller']),
    mk('0x00124b0000000005', 'Verwaist Fühler', 'end_device', null, null),
    mk(z, 'Zwischenstecker Arbeitszimmer Obergeschoss', 'router', 1, 160),
    ...LONG_NAMES.map((n, i) => mk(`0xb10000000000000${i}`, n, 'end_device', 2, 110 + 5 * i)),
  ];
  const links = [
    link(r, c, 170, 1), link('0x00124b0000000003', r, 150, 2), link('0x00124b0000000004', r, 40, 2),
    link(z, c, 160, 1), link(z, r, 95, 1),
    ...LONG_NAMES.map((_, i) => link(`0xb10000000000000${i}`, i % 2 ? z : r, 110 + 5 * i, 2)),
  ];
  return { nodes, links };
}

test('Beschriftungsseite: eine Linie fast senkrecht nach unten, zwei schräg nach oben links – unten bleibt frei', () => {
  // Router m in der Mitte; zwei Nachbarn schräg oben links, ein Endgerät fast senkrecht darunter.
  const mk = (id: string, name: string, kind: ZigbeeNode['kind'], depth: number): ZigbeeNode => ({
    id, name, kind, network_address: null, manufacturer: null, model: null, last_seen: null, depth,
    best_lqi: 150, weak: false, hint: null, device_id: null, rooms: [],
  });
  const m = mk('0x02', 'Zwischenstecker Arbeitszimmer Obergeschoss', 'router', 1);
  const at = { x: 400, y: 400 };
  const neighbours = [
    { x: at.x - 0.53 * 160, y: at.y - 0.85 * 160 },
    { x: at.x - 0.72 * 200, y: at.y - 0.69 * 200 },
    { x: at.x + 0.4 * 150, y: at.y + 0.9 * 150 },
  ];
  const lines = neighbours.map((b) => Z.curvePoints(at, { x: (at.x + b.x) / 2, y: (at.y + b.y) / 2 }, b, 8));
  assert.equal(typeof Z.labelSide, 'function', 'labelSide (geometrische Seitenwahl) fehlt');
  for (const measure of [Z.estimateTextWidth, wider]) {
    const side = Z.labelSide(m, at, lines, measure, { x: 0, y: 0 });
    const box = Z.nodeLabel(m, measure, side).box;
    const abs = { x0: at.x + box.x0, x1: at.x + box.x1, y0: at.y + box.y0, y1: at.y + box.y1 };
    const crossed = lines.filter((pts) => pts.some((q, i) => i > 0 && segmentHitsBox(pts[i - 1], q, abs)));
    assert.deepEqual(crossed, [], `Seite ${side}: eine eigene Linie läuft durch die Beschriftung`);
  }
});

test('Beschriftungsseite (Abnahmenetz lange Namen): keine eigene Linie durch die eigene Beschriftung', () => {
  const { nodes, links } = acceptanceLongNames();
  assert.deepEqual(ownLinesThroughLabels(nodes, links, Z.estimateTextWidth), [], 'geschätzte Breite');
  assert.deepEqual(ownLinesThroughLabels(nodes, links, wider), [], 'Breite +15 % (wie Canvas)');
  // Auch der Koordinator wählt alle vier Seiten: Sein Name ist frei von Linien.
  for (const measure of [Z.estimateTextWidth, wider]) {
    const l = layoutZigbeeMap(nodes, links, measure);
    const c = l.nodes.find((p) => p.kind === 'coordinator')!;
    const abs = { x0: c.x + c.label.box.x0, x1: c.x + c.label.box.x1, y0: c.y + c.label.box.y0, y1: c.y + c.label.box.y1 };
    const crossed = ownPolylines(l, links, c.id).filter((ln) => ln.pts.some((q, i) => i > 0 && segmentHitsBox(ln.pts[i - 1], q, abs)));
    assert.deepEqual(crossed.map((ln) => ln.key), [], `Koordinator (${c.label.side})`);
  }
});

test('Beschriftungsseite: keine eigene Linie durch die eigene Beschriftung (übrige Netze)', () => {
  for (const [name, { nodes, links }] of [['ok', fixture('ok')], ['30', manyNodes()], ['lang', longNames()], ['kreuz', crossRouters()]] as const) {
    for (const measure of [Z.estimateTextWidth, wider]) {
      assert.deepEqual(ownLinesThroughLabels(nodes, links, measure), [], name);
    }
  }
});

/** Das Netz aus dem Abnahmebild „viele Knoten“: z2m-Nachbau (schwach_und_verwaist) und 25
 *  Endgeräte „Temperaturfühler im Nebengebäude, Gerät N“ am Flur Router (Fixture „many“). */
function acceptanceMany(): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const base = acceptanceLongNames();
  const keep = new Set(['0x00124b0000000001', '0x00124b0000000002', '0x00124b0000000003', '0x00124b0000000004', '0x00124b0000000005']);
  const nodes = base.nodes.filter((n) => keep.has(n.id));
  const links = base.links.filter((l) => keep.has(l.source) && keep.has(l.target));
  const r = '0x00124b0000000002';
  for (let i = 0; i < 25; i++) {
    const id = `0xa00000000000${i.toString(16).padStart(4, '0')}`;
    const lqi = 100 + i;
    nodes.push({
      id, name: `Temperaturfühler im Nebengebäude, Gerät ${i + 1}`, kind: 'end_device', network_address: null, manufacturer: null,
      model: null, last_seen: null, depth: 2, best_lqi: lqi, weak: false, hint: null, device_id: null, rooms: [],
    });
    links.push({ source: id, target: r, lqi, lqi_forward: lqi, lqi_reverse: null, quality: lqi < 130 ? 'fair' : 'good', depth: 2 });
  }
  return { nodes, links };
}

/** Knoten, deren Beschriftung mehr eigene Linien schneidet als auf einer anderen erlaubten Seite. */
function moreCrossingsThanNeeded(nodes: ZigbeeNode[], links: ZigbeeLink[], measure: Z.Measure): string[] {
  const l = layoutZigbeeMap(nodes, links, measure);
  const info = new Map(nodes.map((n) => [n.id, n]));
  const found: string[] = [];
  for (const p of l.nodes) {
    const lines = ownPolylines(l, links, p.id);
    const count = (box: Z.Box) => {
      const abs = { x0: p.x + box.x0, x1: p.x + box.x1, y0: p.y + box.y0, y1: p.y + box.y1 };
      return lines.filter((ln) => ln.pts.some((q, i) => i > 0 && segmentHitsBox(ln.pts[i - 1], q, abs))).length;
    };
    const sides = ['below', 'above', 'left', 'right'] as const;
    const best = Math.min(...sides.map((side) => count(Z.nodeLabel(info.get(p.id)!, measure, side).box)));
    const now = count(p.label.box);
    if (now > best) found.push(`${p.name}: ${now} eigene Linien durch die Beschriftung (${p.label.side}), möglich wären ${best}`);
  }
  return found;
}

test('Beschriftungsseite (Gegenlese A, Abnahmenetz viele Knoten): keine gezeichnete Kurve durch den eigenen Namen', () => {
  const { nodes, links } = acceptanceMany();
  assert.equal(nodes.length, 30);
  assert.deepEqual(ownLinesThroughLabels(nodes, links, Z.estimateTextWidth), [], 'geschätzte Breite');
  assert.deepEqual(ownLinesThroughLabels(nodes, links, wider), [], 'Breite +15 % (wie Canvas)');
  // Läuft jede Seite durch Linien (Flur Router mit 27 Linien), dann die Seite mit den wenigsten.
  for (const measure of [Z.estimateTextWidth, wider]) {
    assert.deepEqual(moreCrossingsThanNeeded(nodes, links, measure), []);
    assert.deepEqual(moreCrossingsThanNeeded(manyNodes().nodes, manyNodes().links, measure), [], '30');
  }
});

/** Warndreieck eines schwachen Knotens, wie ZigbeePage.svelte es zeichnet (absolut). */
function warnTriangle(p: PlacedNode): Pt[] {
  const r = nodeRadius(p.kind);
  const cx = p.x + r + 8;
  const cy = p.y - r - 8;
  return [{ x: cx, y: cy - 11 }, { x: cx + 11, y: cy + 9 }, { x: cx - 11, y: cy + 9 }];
}

const cross = (o: Pt, a: Pt, b: Pt) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
const inTriangle = (q: Pt, [a, b, c]: Pt[]) => {
  const d1 = cross(a, b, q);
  const d2 = cross(b, c, q);
  const d3 = cross(c, a, q);
  return !((d1 < 0 || d2 < 0 || d3 < 0) && (d1 > 0 || d2 > 0 || d3 > 0));
};
const segmentsCross = (p1: Pt, p2: Pt, q1: Pt, q2: Pt) =>
  cross(p1, p2, q1) * cross(p1, p2, q2) < 0 && cross(q1, q2, p1) * cross(q1, q2, p2) < 0;

/** Verbindungen, deren gezeichnete Linie das Warndreieck eines fremden Knotens berührt. */
function linksThroughWarnings(nodes: ZigbeeNode[], links: ZigbeeLink[], measure: Z.Measure = Z.estimateTextWidth): string[] {
  const l = layoutZigbeeMap(nodes, links, measure);
  const found: string[] = [];
  for (const link of links) {
    const pts = routePoints(l, link);
    for (const p of l.nodes.filter((n) => n.weak)) {
      if (p.id === link.source || p.id === link.target) continue;
      const tri = warnTriangle(p);
      const hit = pts.some((q) => inTriangle(q, tri))
        || pts.some((q, i) => i > 0 && tri.some((t, k) => segmentsCross(pts[i - 1], q, t, tri[(k + 1) % 3])));
      if (hit) found.push(`${link.source}–${link.target} durch das Warndreieck von ${p.name}`);
    }
  }
  return found;
}

/** Sechs Router am Koordinator, drei davon schwach (Warndreieck), dazu Nicht-Baum-Kanten zwischen
 *  übernächsten Routern: Die Gerade Router 3–5 läuft am Warndreieck von Router 4 entlang. */
function weakRouterRing(): { nodes: ZigbeeNode[]; links: ZigbeeLink[] } {
  const { nodes, links } = synthetic(6, 3);
  for (const r of [1, 2, 4]) nodes[r] = { ...nodes[r], weak: true, best_lqi: 40, hint: 'Repeater nötig?' };
  for (let r = 1; r + 2 <= 6; r++) {
    links.push({ source: nodes[r].id, target: nodes[r + 2].id, lqi: 80, lqi_forward: 80, lqi_reverse: 80, quality: 'fair', depth: 1 });
  }
  return { nodes, links };
}

test('Verbindungen (Gegenlese B): keine Linie durch das Warndreieck eines fremden Knotens', () => {
  for (const [name, { nodes, links }] of [
    ['schwache Router', weakRouterRing()],
    ['viele (Abnahme)', acceptanceMany()], ['lang (Abnahme)', acceptanceLongNames()], ['30', manyNodes()], ['ok', fixture('ok')],
  ] as const) {
    for (const measure of [Z.estimateTextWidth, wider]) assert.deepEqual(linksThroughWarnings(nodes, links, measure), [], name);
  }
});

test('Beschriftung (Gegenlese C): Namen, die sich nur in Leerzeichen unterscheiden, bleiben unterscheidbar', () => {
  const base = acceptanceLongNames();
  const pairs: [string, string][] = [
    ['Router  Flur', 'Router Flur'],
    ['Zwischenstecker Arbeitszimmer  Obergeschoss links', 'Zwischenstecker Arbeitszimmer Obergeschoss links'],
    ['Temperaturfühler Wohnzimmer im Nebengebäude Nord', 'Temperaturfühler Wohnzimmer im Nebengebäude Süd'],
  ];
  for (const measure of [Z.estimateTextWidth, wider]) {
    for (const [a, b] of pairs) {
      const nodes = base.nodes.map((n) => n.id === '0xb100000000000000' ? { ...n, name: a } : n.id === '0xb100000000000001' ? { ...n, name: b } : n);
      const l = layoutZigbeeMap(nodes, base.links, measure);
      const shown = (id: string) => l.nodes.find((n) => n.id === id)!.label.lines;
      assert.notDeepEqual(shown('0xb100000000000000'), shown('0xb100000000000001'), `${a} / ${b}`);
      // Die Zeilen ergeben den Namen genau wieder (Umbruch ersetzt ein Leerzeichen).
      assert.equal(shown('0xb100000000000000').join(' '), a);
      assert.equal(shown('0xb100000000000001').join(' '), b);
    }
  }
});

test('Breite (Gegenlese D): breite Zeichen der ergänzenden CJK-Ebenen (U+20000–U+3FFFF) zählen voll', () => {
  for (const ch of ['\u{20000}', '\u{2A6D6}', '\u{30000}', '\u{3FFFD}']) {
    assert.ok(Z.estimateTextWidth(ch, 13, false) >= 13, `U+${ch.codePointAt(0)!.toString(16)} zu schmal geschätzt`);
  }
  // Über Codepoints, nicht UTF-16-Einheiten: vier Zeichen der Ebene 2 sind vier Breiten, nicht acht.
  const w = Z.estimateTextWidth('\u{20000}'.repeat(4), 13, false);
  assert.ok(w >= 4 * 13 && w < 5 * 13, String(w));
});

test('Layout (Gegenlese E): eine Kennung mit „|“ bricht die Karte nicht', () => {
  const { nodes, links } = synthetic(2, 3);
  const rename = (id: string) => id.replace(/^0x0+1$/, 'a|b').replace(/^0x0+4$/, 'c|d|e');
  const n2 = nodes.map((n) => ({ ...n, id: rename(n.id) }));
  const l2 = links.map((l) => ({ ...l, source: rename(l.source), target: rename(l.target) }));
  assert.ok(n2.some((n) => n.id === 'a|b') && n2.some((n) => n.id === 'c|d|e'));
  const l = layoutZigbeeMap(n2, l2);
  assert.equal(l.nodes.length, n2.length);
  for (const v of [l.bounds.x, l.bounds.y, l.bounds.width, l.bounds.height]) assert.ok(Number.isFinite(v), JSON.stringify(l.bounds));
  for (const n of l.nodes) {
    const f = nodeFootprint(n2.find((x) => x.id === n.id)!, { label: n.label });
    assert.ok(n.x + f.x0 >= l.bounds.x - 0.5 && n.x + f.x1 <= l.bounds.x + l.bounds.width + 0.5, n.id);
  }
});

// -- Runde 5: großes Netz passt bei 1280 px in den Rahmen ------------------------------------------

test('Schrift (Runde 5): jede Beschriftung misst mit mindestens 13 Einheiten, beim kleinsten Maßstab also mindestens 11 px', async () => {
  const { DIAGRAM_MIN_SCALE } = await import('../src/lib/devices/zigbee.ts');
  const sizes = new Set<number>();
  const spy: Z.Measure = (t, size, bold) => {
    sizes.add(size);
    return Z.estimateTextWidth(t, size, bold);
  };
  for (const { nodes, links } of [acceptanceLongNames(), acceptanceMany(), fixture('ok')]) layoutZigbeeMap(nodes, links, spy);
  assert.ok(sizes.size > 0);
  assert.equal(Z.NAME_SIZE, 13);
  assert.equal(Z.SMALL_SIZE, 13, 'Raum und Hinweis so groß wie der Name');
  for (const size of sizes) assert.ok(size * DIAGRAM_MIN_SCALE >= 11 - 1e-9, `${size} Einheiten werden ${size * DIAGRAM_MIN_SCALE} px`);
});

/** Ringe, die sich um mehr als `slack` Einheiten nach innen ziehen ließen, ohne dass sich zwei
 *  Flächen (Symbol samt Beschriftung, 3 Einheiten Luft je Seite) überlappen. Winkel und
 *  Beschriftungen bleiben dabei, wie das Layout sie gesetzt hat. */
function loosePlacedRings(nodes: ZigbeeNode[], links: ZigbeeLink[], measure: Z.Measure, slack = 2): string[] {
  const l = layoutZigbeeMap(nodes, links, measure);
  const info = new Map(nodes.map((n) => [n.id, n]));
  const c = l.nodes.find((p) => p.kind === 'coordinator')!;
  const boxOf = (p: PlacedNode, x: number, y: number) => {
    const f = Z.nodeFootprint(info.get(p.id)!, { label: p.label });
    return { x0: x + f.x0 - 3, x1: x + f.x1 + 3, y0: y + f.top - 3, y1: y + f.bottom + 3 };
  };
  const hit = (a: Z.Box, b: Z.Box) => Math.min(a.x1, b.x1) > Math.max(a.x0, b.x0) && Math.min(a.y1, b.y1) > Math.max(a.y0, b.y0);
  const loose: string[] = [];
  l.rings.forEach((radius, i) => {
    const ring = i + 1;
    const floor = Math.max(i ? l.rings[i - 1] + 90 : 0, 110);
    if (radius - slack <= floor) return; // liegt am Mindestabstand, nicht an Überlappung
    const inner = l.nodes.filter((p) => p.ring < ring).map((p) => boxOf(p, p.x, p.y));
    const mine = l.nodes.filter((p) => p.ring === ring).map((p) => {
      const a = Math.atan2(p.y - c.y, p.x - c.x);
      const r = radius - slack;
      return boxOf(p, c.x + Math.cos(a) * r, c.y + Math.sin(a) * r);
    });
    const collides = mine.some((b, k) => inner.some((o) => hit(b, o)) || mine.some((o, m) => m !== k && hit(b, o)));
    if (!collides) loose.push(`Ring ${ring} (${radius}) ließe sich um ${slack} enger legen`);
  });
  return loose;
}

test('Ringe (Runde 5): jeder Ring liegt so eng, wie die Beschriftungen es zulassen (2 Einheiten enger überlappt)', () => {
  for (const [name, { nodes, links }] of [
    ['viele (Abnahme)', acceptanceMany()], ['lang (Abnahme)', acceptanceLongNames()], ['30', manyNodes()], ['ok', fixture('ok')],
  ] as const) {
    for (const measure of [Z.estimateTextWidth, wider]) assert.deepEqual(loosePlacedRings(nodes, links, measure), [], name);
  }
});

/** Waagrechte Ausdehnung (Diagrammeinheiten) von Koordinatorsymbol und allen schwachen Knoten samt
 *  Warnzeichen und Beschriftung: So breit muss ein Ausschnitt sein, der alle zusammen zeigt. */
function weakSpan(nodes: ZigbeeNode[], links: ZigbeeLink[], measure: Z.Measure): { span: number; weak: string[] } {
  const l = layoutZigbeeMap(nodes, links, measure);
  const info = new Map(nodes.map((n) => [n.id, n]));
  const c = l.nodes.find((p) => p.kind === 'coordinator')!;
  let x0 = c.x - nodeRadius('coordinator');
  let x1 = c.x + nodeRadius('coordinator');
  const weak = l.nodes.filter((p) => p.weak);
  for (const p of weak) {
    const f = nodeFootprint(info.get(p.id)!, { label: p.label });
    x0 = Math.min(x0, p.x + f.x0);
    x1 = Math.max(x1, p.x + f.x1);
  }
  return { span: x1 - x0, weak: weak.map((p) => p.name) };
}

test('Anfangsausschnitt (Abnahme Runde 6): schwache Knoten liegen nah an der Senkrechten durch den Koordinator', () => {
  // Der Diagrammbereich ist auf 390 px etwa 356 px breit (im Browser gemessen), beim kleinsten
  // Maßstab (11/13, Schrift 11 px) also 420 Einheiten. Koordinator und alle schwachen Knoten des
  // Abnahmenetzes (30 Geräte) passen zusammen hinein, mit geschätzter und mit breiterer Messung.
  const VIEW_390 = 356 / (11 / 13);
  for (const [name, net] of [['Abnahmenetz', acceptanceMany()], ['30 Knoten', manyNodes()]] as const) {
    for (const measure of [Z.estimateTextWidth, wider]) {
      const { span, weak } = weakSpan(net.nodes, net.links, measure);
      assert.deepEqual(weak.sort(), ['Keller Heizung', 'Verwaist Fühler'], name);
      assert.ok(span <= VIEW_390, `${name}: ${span.toFixed(0)} > ${VIEW_390.toFixed(0)} Einheiten`);
    }
  }
  // Unter den Kindern eines Routers steht das schwache dem Koordinator waagrecht am nächsten.
  const { nodes, links } = acceptanceMany();
  const l = layoutZigbeeMap(nodes, links);
  const c = l.nodes.find((p) => p.kind === 'coordinator')!;
  const keller = l.nodes.find((p) => p.name === 'Keller Heizung')!;
  for (const p of l.nodes.filter((q) => q.parent === keller.parent && q.id !== keller.id)) {
    assert.ok(Math.abs(keller.x - c.x) <= Math.abs(p.x - c.x), `${p.name} liegt näher an der Mitte als Keller Heizung`);
  }
});

test('Layout (Abnahme Runde 6): ohne schwache Knoten bleibt die Reihenfolge der Kinder wie bisher (nach Kennung)', () => {
  const { nodes, links } = synthetic(1, 6);
  const l = layoutZigbeeMap(nodes, links);
  const kids = l.nodes.filter((p) => p.ring === 2);
  const angle = (p: PlacedNode) => Math.atan2(p.y - l.height / 2, p.x - l.width / 2);
  const byAngle = [...kids].sort((a, b) => angle(a) - angle(b)).map((p) => p.id);
  const byId = [...kids].map((p) => p.id).sort();
  // Im Uhrzeigersinn (SVG: y nach unten) nach Kennung, ab dem Anfang des Winkelbereichs.
  const start = byAngle.indexOf(byId[0]);
  assert.deepEqual([...byAngle.slice(start), ...byAngle.slice(0, start)], byId);
});
