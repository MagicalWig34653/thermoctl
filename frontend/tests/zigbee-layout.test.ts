import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { NODE_LABEL_LENGTH, diagramName, labelObstacles, layoutZigbeeMap, nodeFootprint, nodeRadius } from '../src/lib/devices/zigbee-layout.ts';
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
    const f = nodeFootprint(m.nodes.find((node) => node.id === n.id)!);
    assert.ok(n.x - f.halfW >= l.bounds.x && n.x + f.halfW <= l.bounds.x + l.bounds.width, `${n.id} x`);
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
  const boxes = labelObstacles(layout.nodes, new Map(nodes.map((n) => [n.id, n])));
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
  const info = new Map(nodes.map((n) => [n.id, n]));
  const found: string[] = [];
  const boxes = l.nodes.map((p) => labelObstacles([p], info));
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

test('Beschriftung: lange Namen werden in der Mitte gekürzt und bleiben unterscheidbar', () => {
  const { nodes } = manyNodes();
  const labels = nodes.map((n) => diagramName(n.name));
  assert.equal(new Set(labels).size, nodes.length, 'jeder Knoten hat einen eigenen Namen im Diagramm');
  for (const t of labels) assert.ok(t.length <= NODE_LABEL_LENGTH, t);
  assert.equal(diagramName('Keller Heizung'), 'Keller Heizung');
  assert.match(diagramName('Temperaturfühler im Nebengebäude, Gerät 12'), /^Temperatur.*….*Gerät 12$/);
});
