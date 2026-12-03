// Deterministisches Layout der Zigbee-Netzkarte (rein, kein Zufall), als radialer Baum: Der
// Koordinator liegt in der Mitte, jeder andere Knoten genau auf dem Ring seines Abstands zum
// Koordinator (Radius hängt nur vom Abstand ab). Jeder Knoten hängt am stärksten Nachbarn weiter
// innen; Kinder liegen im Winkelbereich ihres Elternknotens, damit Verbindungen nicht quer durch
// fremde Äste laufen. Knoten ohne Pfad liegen auf einem eigenen äußersten Ring. Die Ringradien
// wachsen so weit, bis sich keine zwei Beschriftungsflächen mehr überlappen.
// Gleiche Karte ergibt gleiche Koordinaten, egal in welcher Reihenfolge der Server liefert.
import type { ZigbeeLink, ZigbeeNode, ZigbeeNodeKind } from './zigbee-types';

export interface PlacedNode {
  id: string;
  name: string;
  kind: ZigbeeNodeKind;
  x: number;
  y: number;
  /** 0 = Koordinator, sonst der Abstand (Sprungzahl); Knoten ohne Pfad tragen den äußersten Ring. */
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
  /** Radius je Ring: `rings[d - 1]` für Abstand d, der letzte Eintrag ist bei Knoten ohne Pfad deren Ring. */
  rings: number[];
}

export const NODE_LABEL_LENGTH = 24;
/** Halbe Breite eines Zeichens der Beschriftung (13 px, auch halbfett) in Diagrammeinheiten. */
const HALF_CHAR = 3.9;
/** Zeilenabstand unter dem Namen: Die Zeilenboxen (13 und 12 px) berühren sich nicht. */
export const LABEL_LINE = 16;
const LINE = LABEL_LINE;
const FOOT_GAP = 6; // Luft zwischen zwei Beschriftungsflächen
const FIRST_RING = 110;
const RING_GAP = 90; // Mindestabstand zweier Ringe
const MARGIN = 70;
const MIN_HALF = 120;
/** Höchstens so viel Winkel je Blatt (radialer Baum): kleine Äste bleiben eng beim Elternknoten. */
const LEAF_ANGLE = (40 * Math.PI) / 180;
/** Höchstens so viel Winkel für die Kinder eines Routers: Linien laufen nicht durch die Mitte. */
const MAX_CHILD_WEDGE = (300 * Math.PI) / 180;

/** Radius des Knotensymbols (Koordinator, Router, Endgerät). */
export const nodeRadius = (kind: ZigbeeNodeKind): number => (kind === 'coordinator' ? 21 : kind === 'router' ? 16 : 11);

/** Grundlinie des Namens unter dem Knoten. Schwache Knoten tragen einen Warnring (Radius r + 9,
 *  Strich 3,5): Der Name beginnt mit Luft darunter, damit der Ring ihn nicht schneidet. */
export const labelBase = (kind: ZigbeeNodeKind, weak: boolean): number => nodeRadius(kind) + (weak ? 30 : 15);

/** Name für das Diagramm: Lange Namen werden in der Mitte gekürzt, damit das Unterscheidende am
 *  Ende („Gerät 12“) sichtbar bleibt; höchstens `NODE_LABEL_LENGTH` Zeichen. */
export function diagramName(name: string, max = NODE_LABEL_LENGTH): string {
  if (name.length <= max) return name;
  let tail = name.slice(-Math.floor((max - 1) / 2));
  const cut = tail.search(/[\s,]\S/);
  if (cut >= 0 && cut < tail.length - 3) tail = tail.slice(cut + 1);
  const head = name.slice(0, max - 1 - tail.length).trimEnd();
  return `${head}…${tail}`;
}

const nameChars = (n: { name: string }) => diagramName(n.name).length;

/** Fläche, die Symbol, Warnzeichen und Beschriftung (Name, Raum, Hinweis) eines Knotens belegen;
 *  deckt `labelObstacles` ab. Die Höhe folgt der tatsächlichen Zeilenzahl. */
export function nodeFootprint(n: ZigbeeNode): { halfW: number; top: number; bottom: number } {
  const r = nodeRadius(n.kind);
  const reach = r + (n.weak ? 24 : 4);
  const chars = Math.max(
    nameChars(n),
    n.hint ? n.hint.length : 0,
    n.rooms.length ? Math.min(n.rooms.join(', ').length, 16) : 0,
  );
  const lines = 1 + (n.rooms.length ? 1 : 0) + (n.hint ? 1 : 0);
  return { halfW: Math.max(chars * HALF_CHAR, reach), top: -reach, bottom: labelBase(n.kind, n.weak) + 4 + (lines - 1) * LINE };
}

/** Kleinster Abstand zweier Flächen (w × h) entlang der Richtung (dx, dy), bei dem sie sich nicht
 *  überlappen: waagerecht oder senkrecht getrennt genügt. */
function clearance(w: number, h: number, dx: number, dy: number): number {
  const sx = Math.abs(dx) < 1e-9 ? Infinity : w / Math.abs(dx);
  const sy = Math.abs(dy) < 1e-9 ? Infinity : h / Math.abs(dy);
  return Math.min(sx, sy);
}

const byId = (a: { id: string }, b: { id: string }) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
const round = (v: number) => Math.round(v * 100) / 100;

interface Tree {
  node: ZigbeeNode;
  ring: number;
  children: Tree[];
  weight: number;
  angle: number;
}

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
  const others = nodes.filter((n) => n !== coordinator);
  const maxDepth = Math.max(0, ...others.map((n) => (n.depth === null ? 0 : Math.max(1, n.depth))));
  const lostRing = maxDepth + 1;
  const ringOf = (n: ZigbeeNode) => (n === coordinator ? 0 : n.depth === null ? lostRing : Math.max(1, n.depth));
  const isHub = (n: ZigbeeNode) => n.kind !== 'end_device';

  // Elternknoten: stärkster Router/Koordinator weiter innen. Ohne Pfad gibt es keinen.
  const parentOf = new Map<string, string | null>();
  for (const n of others) {
    const ring = ringOf(n);
    const p = ring === lostRing ? undefined : neighbours.get(n.id)!.find((x) => {
      const other = known.get(x.id)!;
      return isHub(other) && ringOf(other) < ring;
    });
    parentOf.set(n.id, p?.id ?? null);
  }

  // Baum: Knoten ohne Elternknoten hängen an der Mitte (dem Koordinator).
  const trees = new Map<string, Tree>(nodes.map((n) => [n.id, { node: n, ring: ringOf(n), children: [], weight: 1, angle: 0 }]));
  const roots: Tree[] = [];
  for (const n of others) {
    const p = parentOf.get(n.id);
    (p && p !== coordinator?.id ? trees.get(p)!.children : roots).push(trees.get(n.id)!);
  }
  const weigh = (t: Tree): number => (t.weight = t.children.length ? Math.max(1, t.children.reduce((s, c) => s + weigh(c), 0)) : 1);
  for (const t of roots) weigh(t);

  /** Kinder im Winkelbereich [from, to) verteilen, je nach Gewicht und nach Platzbedarf der
   *  Beschriftung in ihrer Richtung: Oben und unten stehen waagerechte Namen nebeneinander und
   *  brauchen ihre Breite, seitlich stehen sie übereinander und brauchen nur ihre Höhe. */
  function spread(children: Tree[], from: number, to: number) {
    const span = to - from;
    const boxes = children.map((c) => {
      const f = nodeFootprint(c.node);
      return { w: 2 * f.halfW + FOOT_GAP, h: f.bottom - f.top + FOOT_GAP };
    });
    let shares = children.map((c) => (span * c.weight) / children.reduce((s, x) => s + x.weight, 0));
    const place = () => {
      let acc = from;
      children.forEach((c, i) => {
        c.angle = acc + shares[i] / 2;
        acc += shares[i];
      });
    };
    place();
    for (let pass = 0; pass < 6; pass++) {
      const need = children.map((c, i) => c.weight * clearance(boxes[i].w, boxes[i].h, -Math.sin(c.angle), Math.cos(c.angle)));
      const total = need.reduce((s, v) => s + v, 0);
      shares = need.map((v) => (span * v) / total);
      place();
    }
    children.forEach((c, i) => {
      if (c.children.length) {
        const wedge = Math.min(shares[i], c.weight * LEAF_ANGLE, MAX_CHILD_WEDGE);
        spread(c.children, c.angle - wedge / 2, c.angle + wedge / 2);
      }
    });
  }
  // Der erste (schwerste) Ast zeigt nach oben: Hochformat statt Querformat, das passt auf Telefone.
  roots.sort((a, b) => b.weight - a.weight || byId(a.node, b.node));
  const rootTotal = roots.reduce((s, c) => s + c.weight, 0);
  const start = -Math.PI / 2 - (roots.length ? (Math.PI * roots[0].weight) / rootTotal : 0);
  spread(roots, start, start + 2 * Math.PI);

  // Ringe von innen nach außen: Radius wächst, bis keine Beschriftungsfläche eine andere berührt.
  type Placed = { id: string; ring: number; x: number; y: number; box: { x0: number; x1: number; y0: number; y1: number } };
  const placed: Placed[] = [];
  const boxAt = (n: ZigbeeNode, x: number, y: number) => {
    const f = nodeFootprint(n);
    return { x0: x - f.halfW - FOOT_GAP / 2, x1: x + f.halfW + FOOT_GAP / 2, y0: y + f.top - FOOT_GAP / 2, y1: y + f.bottom + FOOT_GAP / 2 };
  };
  if (coordinator) placed.push({ id: coordinator.id, ring: 0, x: 0, y: 0, box: boxAt(coordinator, 0, 0) });
  const byRing = new Map<number, Tree[]>();
  for (const t of trees.values()) if (t.ring > 0) byRing.set(t.ring, [...(byRing.get(t.ring) ?? []), t]);
  const lastRing = byRing.has(lostRing) ? lostRing : maxDepth;
  const rings: number[] = [];
  let prev = 0;
  for (let ring = 1; ring <= lastRing; ring++) {
    const items = byRing.get(ring) ?? [];
    let radius = Math.max(prev + RING_GAP, FIRST_RING);
    let candidate: Placed[] = [];
    for (let attempt = 0; attempt < 400; attempt++) {
      candidate = items.map((t) => {
        const x = Math.cos(t.angle) * radius;
        const y = Math.sin(t.angle) * radius;
        return { id: t.node.id, ring, x, y, box: boxAt(t.node, x, y) };
      });
      if (!collides(placed, candidate)) break;
      radius += Math.max(4, radius * 0.03);
    }
    placed.push(...candidate);
    rings.push(radius);
    prev = radius;
  }

  // In die Fläche verschieben.
  let extent = MIN_HALF;
  for (const p of placed) extent = Math.max(extent, Math.abs(p.x) + MARGIN, Math.abs(p.y) + MARGIN);
  const half = Math.ceil(extent);
  const out: PlacedNode[] = placed
    .map((p) => {
      const n = known.get(p.id)!;
      return {
        id: n.id, name: n.name, kind: n.kind, x: round(p.x + half), y: round(p.y + half), ring: p.ring,
        parent: n === coordinator ? null : (parentOf.get(n.id) ?? null), unreachable: n !== coordinator && n.depth === null,
      };
    })
    .sort(byId);
  // Ausschnitt: Rand für Beschriftungen.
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
  return { width: 2 * half, height: 2 * half, nodes: out, rings: rings.map(round), bounds };
}

/** Berührt eine Fläche aus `fresh` eine andere (aus `fresh` oder `fixed`)? Sweep entlang x. */
function collides(
  fixed: { box: { x0: number; x1: number; y0: number; y1: number } }[],
  fresh: { box: { x0: number; x1: number; y0: number; y1: number } }[],
): boolean {
  const all = [...fixed.map((p) => ({ b: p.box, fresh: false })), ...fresh.map((p) => ({ b: p.box, fresh: true }))]
    .sort((a, b) => a.b.x0 - b.b.x0);
  const active: typeof all = [];
  for (const cur of all) {
    for (let i = active.length - 1; i >= 0; i--) {
      const o = active[i];
      if (o.b.x1 <= cur.b.x0) {
        active.splice(i, 1);
        continue;
      }
      if ((o.fresh || cur.fresh) && Math.min(o.b.y1, cur.b.y1) > Math.max(o.b.y0, cur.b.y0)) return true;
    }
    active.push(cur);
  }
  return false;
}

// -- Beschriftung der Verbindungen -----------------------------------------------------------

export const LQI_LABEL = { w: 72, h: 22 };
export interface Box { x0: number; y0: number; x1: number; y1: number }

/** Grobe Flächen, die Symbol, Warnzeichen und Beschriftung eines Knotens belegen (Zeichen ≈ 2 × HALF_CHAR Einheiten). */
export function labelObstacles(placed: PlacedNode[], info: Map<string, ZigbeeNode>): Box[] {
  const boxes: Box[] = [];
  for (const p of placed) {
    const n = info.get(p.id);
    const r = nodeRadius(p.kind);
    const weak = n?.weak ?? false;
    const reach = r + (weak ? 20 : 4);
    boxes.push({ x0: p.x - reach, x1: p.x + reach + (weak ? 4 : 0), y0: p.y - reach - (weak ? 4 : 0), y1: p.y + reach });
    const base = labelBase(p.kind, weak);
    const chars = Math.max(
      nameChars(p),
      n?.hint ? n.hint.length : 0,
      n?.rooms.length ? Math.min(n.rooms.join(', ').length, 16) : 0,
    );
    const lines = 1 + (n?.rooms.length ? 1 : 0) + (n?.hint ? 1 : 0);
    boxes.push({ x0: p.x - chars * HALF_CHAR, x1: p.x + chars * HALF_CHAR, y0: p.y + base - 13, y1: p.y + base + 4 + (lines - 1) * LINE });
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
  for (const side of [0, 14, 30, 50, 75].flatMap((d) => [minOffset + d, -minOffset - d])) {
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
