// Deterministisches Layout der Zigbee-Netzkarte (rein, kein Zufall): Der Koordinator liegt in der
// Mitte, Router auf Ringen nach Sprungtiefe, Endgeräte als kleiner Fächer nach außen um ihren
// stärksten Router. Was nicht erreichbar ist (Tiefe unbekannt) liegt auf dem äußersten Ring.
// Gleiche Karte ergibt gleiche Koordinaten, egal in welcher Reihenfolge der Server liefert.
import type { ZigbeeLink, ZigbeeNode, ZigbeeNodeKind } from './zigbee-types';

export interface PlacedNode {
  id: string;
  name: string;
  kind: ZigbeeNodeKind;
  x: number;
  y: number;
  /** 0 = Koordinator, 1.. = Ring der Router; Endgeräte tragen den Ring ihres Routers. */
  ring: number;
  /** Stärkster Nachbar weiter innen (Router bzw. Koordinator), sonst null. */
  parent: string | null;
  /** Ohne Weg zum Koordinator: liegt auf dem äußersten Ring. */
  unreachable: boolean;
}

export interface ZigbeeLayout {
  width: number;
  height: number;
  nodes: PlacedNode[];
  /** Enger Ausschnitt um alle Knoten (für den viewBox); Koordinaten wie `nodes`. */
  bounds: { x: number; y: number; width: number; height: number };
  /** Radien der gezeichneten Ringe (für die Hilfslinien), ohne den Koordinator. */
  rings: number[];
}

export const NODE_LABEL_LENGTH = 24;
const ROUTER_W = 78; // Platz entlang des Rings je Router ohne Endgeräte
const END_SPACING = 82; // Mindestabstand der Endgeräte in einer Reihe
const END_FIRST = 92; // Mindestabstand der ersten Endgeräte-Reihe zum Router
const FOOT_GAP = 6; // Luft zwischen zwei Beschriftungsflächen
const PER_ROW = 3;
const RING_GAP = 120;
const FIRST_RING = 140;
const MARGIN = 70;
// Erster Sektor beginnt schräg, damit zwei Router nicht auf einer Waagerechten landen (mehr Höhe genutzt).
const START = -Math.PI / 4;
const MIN_HALF = 120;

interface Entry {
  node: ZigbeeNode;
  ring: number;
  unreachable: boolean;
  parent: string | null;
  children: ZigbeeNode[];
  width: number;
  angle: number;
}

/** Fläche, die Symbol, Warnzeichen und Beschriftung (Name, Raum, Hinweis) eines Knotens belegen;
 *  deckt sich mit `labelObstacles`. Die Höhe folgt der tatsächlichen Zeilenzahl. */
export function nodeFootprint(n: ZigbeeNode): { halfW: number; top: number; bottom: number } {
  const r = nodeRadius(n.kind);
  const reach = r + (n.weak ? 24 : 4);
  const chars = Math.max(
    Math.min(n.name.length, NODE_LABEL_LENGTH),
    n.hint ? n.hint.length : 0,
    n.rooms.length ? Math.min(n.rooms.join(', ').length, 16) : 0,
  );
  const lines = 1 + (n.rooms.length ? 1 : 0) + (n.hint ? 1 : 0);
  return { halfW: Math.max(chars * 3.7, reach), top: -reach, bottom: r + (n.weak ? 22 : 15) + 4 + (lines - 1) * 14 };
}

/** Kleinster Abstand zweier gleich großer Flächen (w × h) entlang der Richtung (dx, dy), bei dem sie
 *  sich nicht überlappen: waagerecht oder senkrecht getrennt genügt. */
function clearance(w: number, h: number, dx: number, dy: number): number {
  const ax = Math.abs(dx);
  const ay = Math.abs(dy);
  const sx = ax < 1e-9 ? Infinity : w / ax;
  const sy = ay < 1e-9 ? Infinity : h / ay;
  return Math.min(sx, sy);
}

const byId = (a: { id: string }, b: { id: string }) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
const round = (v: number) => Math.round(v * 100) / 100;

export function layoutZigbeeMap(inputNodes: ZigbeeNode[], inputLinks: ZigbeeLink[]): ZigbeeLayout {
  const nodes = [...inputNodes].sort(byId);
  if (!nodes.length) return { width: 2 * MIN_HALF, height: 2 * MIN_HALF, nodes: [], rings: [], bounds: { x: 0, y: 0, width: 2 * MIN_HALF, height: 2 * MIN_HALF } };
  const known = new Map(nodes.map((n) => [n.id, n]));

  // Nachbarn mit Stärke, nach (Stärke absteigend, Kennung) geordnet.
  const neighbours = new Map<string, { id: string; lqi: number }[]>(nodes.map((n) => [n.id, []]));
  for (const l of inputLinks) {
    if (l.source === l.target || !known.has(l.source) || !known.has(l.target)) continue;
    neighbours.get(l.source)!.push({ id: l.target, lqi: l.lqi });
    neighbours.get(l.target)!.push({ id: l.source, lqi: l.lqi });
  }
  for (const list of neighbours.values()) list.sort((a, b) => b.lqi - a.lqi || (a.id < b.id ? -1 : 1));

  const coordinator = nodes.find((n) => n.kind === 'coordinator') ?? null;
  const isHub = (n: ZigbeeNode) => n.kind !== 'end_device';
  const ringOf = (n: ZigbeeNode) => (n.depth === null ? null : Math.max(1, n.depth));

  const hubs = nodes.filter((n) => isHub(n) && n !== coordinator);
  const maxDepth = Math.max(0, ...hubs.map((n) => ringOf(n) ?? 0));
  // Router je Ring in einem Durchlauf gruppieren (statt je Ring neu zu filtern).
  const hubsByRing = new Map<number, ZigbeeNode[]>();
  const lostHubs: ZigbeeNode[] = [];
  for (const n of hubs) {
    const ring = ringOf(n);
    if (ring === null) lostHubs.push(n);
    else if (hubsByRing.has(ring)) hubsByRing.get(ring)!.push(n);
    else hubsByRing.set(ring, [n]);
  }

  // Endgeräte: stärkster Router (oder Koordinator) als Elternteil.
  const childrenOf = new Map<string, ZigbeeNode[]>();
  const orphans: ZigbeeNode[] = [];
  const parentOf = new Map<string, string | null>();
  for (const n of nodes.filter((x) => x.kind === 'end_device')) {
    const p = neighbours.get(n.id)!.find((x) => isHub(known.get(x.id)!));
    parentOf.set(n.id, p?.id ?? null);
    if (p) {
      const list = childrenOf.get(p.id);
      if (list) list.push(n);
      else childrenOf.set(p.id, [n]);
    } else orphans.push(n);
  }
  const kids = (id: string) => childrenOf.get(id) ?? [];
  /** Größte Beschriftungsfläche (Breite, Höhe) in der Gruppe aus Router und seinen Endgeräten. */
  const groupBox = (hub: ZigbeeNode) => {
    let w = 0;
    let h = 0;
    for (const c of [hub, ...kids(hub.id)]) {
      const f = nodeFootprint(c);
      w = Math.max(w, 2 * f.halfW + FOOT_GAP);
      h = Math.max(h, f.bottom - f.top + FOOT_GAP);
    }
    return { w, h };
  };
  const widthOf = (hub: ZigbeeNode) => {
    const n = kids(hub.id).length;
    return n === 0 ? ROUTER_W : Math.max(ROUTER_W, Math.min(PER_ROW, n) * Math.max(END_SPACING, groupBox(hub).w) + 20);
  };

  const placed = new Map<string, PlacedNode>();
  const cx0 = 0;
  const cy0 = 0; // zunächst um den Ursprung, am Ende in die Fläche verschoben
  const put = (n: ZigbeeNode, x: number, y: number, ring: number, unreachable: boolean) =>
    placed.set(n.id, {
      id: n.id, name: n.name, kind: n.kind, x, y, ring, unreachable,
      parent: n.kind === 'coordinator' ? null : n.kind === 'end_device' ? (parentOf.get(n.id) ?? null) : upstream(n),
    });
  // Stärkster Nachbar weiter innen für Router.
  function upstream(n: ZigbeeNode): string | null {
    const ring = ringOf(n);
    const list = neighbours.get(n.id)!;
    for (const x of list) {
      const other = known.get(x.id)!;
      if (other === coordinator) return other.id;
      if (isHub(other) && ring !== null && (ringOf(other) ?? Infinity) < ring) return other.id;
    }
    return null;
  }

  /** Fächer der Endgeräte eines Routers nach außen, `angle` ist die Richtung vom Mittelpunkt.
   *  Abstände ergeben sich aus der Beschriftungsfläche und der Richtung. Rückgabe: Abstand der
   *  letzten Reihe zum Router (0 ohne Endgeräte). */
  function placeKids(hub: ZigbeeNode, x: number, y: number, angle: number, ring: number, unreachable: boolean): number {
    const list = kids(hub.id);
    if (!list.length) return 0;
    const ur = [Math.cos(angle), Math.sin(angle)];
    const ut = [-Math.sin(angle), Math.cos(angle)];
    const { w, h } = groupBox(hub);
    const colStep = Math.max(END_SPACING, clearance(w, h, ut[0], ut[1]));
    const rowStep = clearance(w, h, ur[0], ur[1]);
    const first = Math.max(END_FIRST, rowStep);
    let last = first;
    list.forEach((child, i) => {
      const row = Math.floor(i / PER_ROW);
      const inRow = Math.min(PER_ROW, list.length - row * PER_ROW);
      const col = i - row * PER_ROW;
      const radial = first + rowStep * row;
      last = radial;
      const tangent = (col - (inRow - 1) / 2) * colStep;
      put(child, x + ur[0] * radial + ut[0] * tangent, y + ur[1] * radial + ut[1] * tangent, ring, unreachable);
    });
    return last;
  }

  // Koordinator und seine Endgeräte: innerer Kranz.
  let innerEdge = 0;
  if (coordinator) {
    put(coordinator, cx0, cy0, 0, false);
    const own = kids(coordinator.id);
    if (own.length) {
      const r = Math.max(84, (own.length * 60) / (2 * Math.PI));
      own.forEach((child, i) => {
        const a = -Math.PI / 2 + (2 * Math.PI * i) / own.length;
        put(child, cx0 + Math.cos(a) * r, cy0 + Math.sin(a) * r, 0, false);
      });
      innerEdge = r + 22;
    }
  }

  const rings: number[] = [];
  let prevRadius = 0;
  let prevExtent = 0;
  const angleOf = new Map<string, number>();
  if (coordinator) angleOf.set(coordinator.id, 0);

  /** Einen Ring belegen: Router mit Wunschwinkel, Abstände entlang des Rings werden aufgelöst. */
  function layRing(items: ZigbeeNode[], ring: number, unreachable: boolean) {
    if (!items.length) return;
    const entries: Entry[] = items.map((node) => ({
      node, ring, unreachable, parent: null, children: kids(node.id), width: widthOf(node), angle: 0,
    }));
    const total = entries.reduce((s, e) => s + e.width, 0);
    const gap = prevRadius === 0 ? FIRST_RING : prevRadius + RING_GAP + (prevExtent > 0 ? prevExtent + 40 : 0);
    const base = Math.max(gap, innerEdge + RING_GAP - 20);
    const radius = Math.max(base, total / (2 * Math.PI));
    // Wunschwinkel: Richtung des Elternteils; ohne Elternteil gleichmäßig verteilt.
    entries.forEach((e, i) => {
      const up = unreachable || ring === 1 ? null : upstream(e.node);
      const wanted = up !== null ? angleOf.get(up) : undefined;
      e.angle = wanted ?? -Math.PI / 2 + (2 * Math.PI * i) / entries.length;
    });
    if (ring === 1 || unreachable) {
      // Gleichmäßig nach Breite verteilt (Sektoren), beginnend oben.
      let acc = 0;
      for (const e of entries) {
        e.angle = START + ((acc + e.width / 2) / total) * 2 * Math.PI;
        acc += e.width;
      }
    } else {
      entries.sort((a, b) => a.angle - b.angle || byId(a.node, b.node));
      relax(entries, radius);
    }
    let extent = 0;
    for (const e of entries) {
      const x = cx0 + Math.cos(e.angle) * radius;
      const y = cy0 + Math.sin(e.angle) * radius;
      put(e.node, x, y, ring, unreachable);
      angleOf.set(e.node.id, e.angle);
      extent = Math.max(extent, placeKids(e.node, x, y, e.angle, ring, unreachable));
    }
    rings.push(radius);
    prevRadius = radius;
    prevExtent = extent;
  }

  for (let d = 1; d <= maxDepth; d++) layRing(hubsByRing.get(d) ?? [], d, false);
  // Äußerster Ring: unerreichbare Router (mit ihren Endgeräten) und verwaiste Endgeräte.
  const outer = maxDepth + 1;
  const lost = [...lostHubs, ...orphans].sort(byId);
  for (const o of orphans) parentOf.set(o.id, null);
  if (lost.length) {
    // Verwaiste Endgeräte zählen wie Router ohne Kinder; `kids` ist für sie leer.
    layRing(lost, outer, true);
  }

  // In die Fläche verschieben.
  let extent = MIN_HALF;
  for (const p of placed.values()) extent = Math.max(extent, Math.abs(p.x) + MARGIN, Math.abs(p.y) + MARGIN);
  const half = Math.ceil(extent);
  const out = [...placed.values()]
    .sort(byId)
    .map((p) => ({ ...p, x: round(p.x + half), y: round(p.y + half) }));
  // Ausschnitt: Rand für Beschriftungen (seitlich knapp, unten Platz für drei Textzeilen).
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const p of out) {
    const f = nodeFootprint(known.get(p.id)!);
    x0 = Math.min(x0, p.x - f.halfW);
    x1 = Math.max(x1, p.x + f.halfW);
    y0 = Math.min(y0, p.y + f.top);
    y1 = Math.max(y1, p.y + f.bottom);
  }
  x0 -= 12; x1 += 12; y0 -= 12; y1 += 12;
  const bounds = { x: round(x0), y: round(y0), width: round(Math.max(x1 - x0, 240)), height: round(Math.max(y1 - y0, 200)) };
  return { width: 2 * half, height: 2 * half, nodes: out, rings, bounds };
}

/** Winkel entlang des Rings so schieben, dass Nachbarn ihre Breite behalten (Mittelwertverfahren). */
function relax(entries: Entry[], radius: number) {
  const n = entries.length;
  if (n < 2) return;
  const need = (a: Entry, b: Entry) => (a.width + b.width) / 2 / radius;
  for (let pass = 0; pass < 400; pass++) {
    let moved = false;
    for (let i = 0; i < n; i++) {
      const a = entries[i];
      const b = entries[(i + 1) % n];
      const bAngle = i + 1 === n ? b.angle + 2 * Math.PI : b.angle;
      const gap = bAngle - a.angle;
      const want = need(a, b);
      if (gap < want - 1e-9) {
        const d = (want - gap) / 2;
        a.angle -= d;
        b.angle += d;
        moved = true;
      }
    }
    if (!moved) break;
  }
}

// -- Beschriftung der Verbindungen -----------------------------------------------------------

export const LQI_LABEL = { w: 72, h: 22 };
export interface Box { x0: number; y0: number; x1: number; y1: number }

/** Radius des Knotensymbols (Koordinator, Router, Endgerät). */
export const nodeRadius = (kind: ZigbeeNodeKind): number => (kind === 'coordinator' ? 21 : kind === 'router' ? 16 : 11);

/** Grobe Flächen, die Symbol, Warnzeichen und Beschriftung eines Knotens belegen (Zeichen ≈ 7,4 Einheiten). */
export function labelObstacles(placed: PlacedNode[], info: Map<string, ZigbeeNode>): Box[] {
  const boxes: Box[] = [];
  for (const p of placed) {
    const n = info.get(p.id);
    const r = nodeRadius(p.kind);
    const weak = n?.weak ?? false;
    const reach = r + (weak ? 20 : 4);
    boxes.push({ x0: p.x - reach, x1: p.x + reach + (weak ? 4 : 0), y0: p.y - reach - (weak ? 4 : 0), y1: p.y + reach });
    const base = r + (weak ? 22 : 15);
    const chars = Math.max(
      Math.min(p.name.length, NODE_LABEL_LENGTH),
      n?.hint ? n.hint.length : 0,
      n?.rooms.length ? Math.min(n.rooms.join(', ').length, 16) : 0,
    );
    const lines = 1 + (n?.rooms.length ? 1 : 0) + (n?.hint ? 1 : 0);
    boxes.push({ x0: p.x - chars * 3.7, x1: p.x + chars * 3.7, y0: p.y + base - 13, y1: p.y + base + 4 + (lines - 1) * 14 });
  }
  return boxes;
}

const overlap = (a: Box, b: Box) => Math.max(0, Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0)) * Math.max(0, Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0));
const OFFSET_ALONG = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74];


/** Ort der LQI-Beschriftung neben der Verbindung, möglichst in ihrer Mitte und frei von Labels. */
export function lqiLabelAt(a: { x: number; y: number }, b: { x: number; y: number }, obstacles: Box[]): { x: number; y: number } {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const nx = -dy / len;
  const ny = dx / len;
  let best = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  let bestScore = Infinity;
  const minOffset = Math.abs(nx) * LQI_LABEL.w / 2 + Math.abs(ny) * LQI_LABEL.h / 2 + 6;
  for (const side of [minOffset, -minOffset, minOffset + 14, -minOffset - 14]) {
    for (const t of OFFSET_ALONG) {
      const x = a.x + dx * t + nx * side;
      const y = a.y + dy * t + ny * side;
      const box = { x0: x - LQI_LABEL.w / 2, x1: x + LQI_LABEL.w / 2, y0: y - LQI_LABEL.h / 2, y1: y + LQI_LABEL.h / 2 };
      const score = obstacles.reduce((s, o) => s + overlap(box, o), 0) * 100 + Math.abs(side) + Math.abs(t - 0.5) * 20;
      if (score < bestScore) {
        bestScore = score;
        best = { x, y };
      }
    }
  }
  return { x: Math.round(best.x * 100) / 100, y: Math.round(best.y * 100) / 100 };
}
