// Deterministisches Layout der Zigbee-Netzkarte (rein, kein Zufall), als radialer Baum: Der
// Koordinator liegt in der Mitte, jeder andere Knoten genau auf dem Ring seines Abstands zum
// Koordinator (Radius hängt nur vom Abstand ab). Jeder Knoten hängt am stärksten Nachbarn weiter
// innen; Kinder liegen im Winkelbereich ihres Elternknotens, damit Verbindungen nicht quer durch
// fremde Äste laufen. Knoten ohne Pfad liegen auf einem eigenen äußersten Ring. Jeder Ringradius
// wächst in groben Schritten bis zum ersten Radius, bei dem sich keine zwei Beschriftungsflächen
// überlappen; zwischen dem letzten überlappenden und diesem verfeinert eine Bisektion auf etwa einen
// Punkt. Überlappung ist nicht monoton im Radius: Das Ergebnis ist kollisionsfrei und dicht am ersten
// freien Radius, aber nicht zwingend der kleinste überhaupt.
// Gleiche Karte ergibt gleiche Koordinaten, egal in welcher Reihenfolge der Server liefert.
import type { ZigbeeLink, ZigbeeNode, ZigbeeNodeKind } from './zigbee-types';

/** Breite eines Textes in Diagrammeinheiten (px bei Maßstab 1). Im Browser gemessen, sonst geschätzt. */
export type Measure = (text: string, size: number, bold: boolean) => number;
export type LabelSide = 'below' | 'above' | 'left' | 'right';

/** Beschriftung eines Knotens: ganzer Name, an Wortgrenzen umbrochen, dazu Raum und Hinweis. */
export interface NodeLabel {
  lines: string[];
  room: string | null;
  hint: string | null;
  /** Seite am Symbol: wo keine eigene Linie die Fläche schneidet (`labelSide`), bei Gleichstand außen. */
  side: LabelSide;
  /** Grundlinien relativ zur Knotenmitte, je Zeile: erst die Namenszeilen, dann Raum, dann Hinweis. */
  baselines: number[];
  /** Waagerechter Ankerpunkt der Zeilen relativ zur Knotenmitte und SVG-`text-anchor`. */
  x: number;
  anchor: 'middle' | 'start' | 'end';
  /** Fläche der Zeilen (samt Halo) relativ zur Knotenmitte. */
  box: { x0: number; x1: number; y0: number; y1: number };
}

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
  weak: boolean;
  label: NodeLabel;
}

export interface ZigbeeLayout {
  width: number;
  height: number;
  nodes: PlacedNode[];
  /** Ausschnitt um alle Knoten und Verbindungen (für den viewBox), waagerecht symmetrisch um den
   *  Koordinator: Er steht dadurch anfangs in der Mitte, auch im verschiebbaren Bereich. */
  bounds: { x: number; y: number; width: number; height: number };
  /** Radius je Ring: `rings[d - 1]` für Abstand d, der letzte Eintrag ist bei Knoten ohne Pfad deren Ring. */
  rings: number[];
  /** Kontrollpunkt je Verbindung (`source|target`) für eine quadratische Kurve; liegt er auf der
   *  Mitte, ist die Verbindung gerade. Gebogen wird nur, wo die Gerade durch ein fremdes Symbol liefe. */
  routes: Record<string, { x: number; y: number }>;
}

/** Breiteste Namenszeile, bevor an der nächsten Wortgrenze umbrochen wird. */
export const LABEL_MAX_WIDTH = 150;
/** Schriftgrößen der Beschriftung in Diagrammeinheiten. Raum und Hinweis haben dieselbe Größe wie
 *  der Name: Das Diagramm darf bis `DIAGRAM_MIN_SCALE` verkleinert werden, und keine Schrift darin
 *  soll dabei unter 11 px fallen. */
export const NAME_SIZE = 13;
export const SMALL_SIZE = 13;
const ROOM_CHARS = 16;
/** Zeilenabstand der Beschriftung: Die Zeilenboxen (13 px) berühren sich nicht. */
const LINE = 16;
const HALO = 3; // Halo (4 px Strich) und Rundung der Messung, je Seite
const FOOT_GAP = 6; // Luft zwischen zwei Beschriftungsflächen
const FIRST_RING = 110;
const RING_GAP = 90; // Mindestabstand zweier Ringe
const MARGIN = 70;
const MIN_HALF = 120;
/** Höchstens so viel Winkel je Blatt (radialer Baum): kleine Äste bleiben eng beim Elternknoten. */
const LEAF_ANGLE = (40 * Math.PI) / 180;
/** Höchstens so viel Winkel für die Kinder eines Routers: Linien laufen nicht durch die Mitte. */
const MAX_CHILD_WEDGE = (300 * Math.PI) / 180;
/** So viel Luft lässt eine Verbindung zu fremden Symbolen (über deren Radius samt Warnring hinaus). */
const LINK_CLEAR = 6;
/** Höchstens so viele Runden aus Seitenwahl und Neuplatzierung. */
const SIDE_ROUNDS = 8;
/** Ab dieser Runde wechselt eine Seite nur noch, wenn eine andere weniger Linien schneidet. */
const SETTLE_ROUND = 3;

/** Radius des Knotensymbols (Koordinator, Router, Endgerät). */
export const nodeRadius = (kind: ZigbeeNodeKind): number => (kind === 'coordinator' ? 21 : kind === 'router' ? 16 : 11);

// Doppelt breite Zeichen (CJK samt Ebene 2/3, Hangul, Vollbreite, Emoji): mindestens eine Schriftgröße
// je Zeichen. Geprüft je Codepoint (`for … of`, Flag `u`), nicht je UTF-16-Einheit.
const WIDE = /[\u1100-\u115f\u2e80-\u303e\u3041-\u33ff\u3400-\u4dbf\u4e00-\u9fff\ua000-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6\u{1f300}-\u{1faff}\u{20000}-\u{3ffff}]/u;

/** Vorsichtige Schätzung der Textbreite, wenn nicht gemessen werden kann (Unit-Tests, kein Canvas):
 *  lieber zu breit als zu schmal, damit nichts überlappt. */
export function estimateTextWidth(text: string, size: number, bold: boolean): number {
  let em = 0;
  for (const ch of text) {
    if (WIDE.test(ch) || /[MWmw@%]/.test(ch)) em += 1;
    else if (/[A-ZÄÖÜ]/.test(ch)) em += 0.75;
    else if (/[\s.,:;'!|ijlIft()[\]-]/.test(ch)) em += 0.4;
    else em += 0.62;
  }
  return em * size * (bold ? 1.05 : 1);
}

/** Messung im Browser (Canvas, Schrift des Dokuments); ohne Canvas die Schätzung. */
export function canvasMeasure(): Measure {
  if (typeof document === 'undefined') return estimateTextWidth;
  const ctx = document.createElement('canvas').getContext('2d');
  if (!ctx) return estimateTextWidth; // ohne Canvas (sehr alte Browser) wird geschätzt
  const family = getComputedStyle(document.body).fontFamily || 'sans-serif';
  const cache = new Map<string, number>();
  return (text, size, bold) => {
    const key = `${size}|${bold ? 1 : 0}|${text}`;
    let w = cache.get(key);
    if (w === undefined) {
      ctx.font = `${bold ? 700 : 400} ${size}px ${family}`;
      w = ctx.measureText(text).width;
      cache.set(key, w);
    }
    return w;
  };
}

/** Name in Zeilen, umbrochen nur an Leerzeichen; ein einzelnes überlanges Wort bleibt ganz, ein
 *  kurzes Wort am Ende steht nie allein. Leerzeichenfolgen bleiben erhalten („Router  Flur“ ist
 *  nicht „Router Flur“): Ein Umbruch ersetzt genau ein Leerzeichen, die übrigen bleiben am
 *  Zeilenende, die Zeilen mit einem Leerzeichen verbunden ergeben also wieder den Namen. */
export function wrapName(name: string, measure: Measure = estimateTextWidth, bold = false, max = LABEL_MAX_WIDTH): string[] {
  // Wörter samt der Leerzeichenfolge davor. Kurze Wörter (bis drei Zeichen, etwa „12“ in
  // „Gerät 12“) bleiben beim Wort davor.
  const parts = name.trim().split(/( +)/);
  const words: { text: string; gap: string }[] = [];
  for (let i = 0; i < parts.length; i += 2) {
    const w = parts[i];
    const gap = i ? parts[i - 1] : '';
    if (words.length && [...w].length <= 3) words[words.length - 1].text += gap + w;
    else words.push({ text: w, gap });
  }
  const lines: string[] = [];
  let line = '';
  for (const { text, gap } of words) {
    const next = line ? line + gap + text : text;
    if (!line || measure(next, NAME_SIZE, bold) <= max) line = next;
    else {
      lines.push(line + gap.slice(1));
      line = text;
    }
  }
  if (line || !lines.length) lines.push(line);
  return lines;
}

const roomText = (rooms: string[]): string | null => {
  if (!rooms.length) return null;
  const t = rooms.join(', ');
  return t.length <= ROOM_CHARS ? t : `${t.slice(0, ROOM_CHARS - 1)}…`;
};

/** Beschriftung eines Knotens für eine Seite: Zeilen, Grundlinien, Fläche. Schwache Knoten tragen
 *  einen Warnring (Radius r + 9, Strich 3,5) und oben rechts ein Warnzeichen: Die Beschriftung hält
 *  zu beiden Abstand. Seitlich stehen die Zeilen mittig neben dem Symbol. */
export function nodeLabel(n: ZigbeeNode, measure: Measure = estimateTextWidth, side: LabelSide = 'below'): NodeLabel {
  const bold = n.kind !== 'end_device';
  const lines = wrapName(n.name, measure, bold);
  const room = roomText(n.rooms);
  const hint = n.hint ?? null;
  const w = Math.max(
    ...lines.map((l) => measure(l, NAME_SIZE, bold)),
    room ? measure(room, SMALL_SIZE, false) : 0,
    hint ? measure(hint, SMALL_SIZE, true) : 0,
  ) + 2 * HALO;
  const count = lines.length + (room ? 1 : 0) + (hint ? 1 : 0);
  const r = nodeRadius(n.kind);
  const span = (count - 1) * LINE;
  const first =
    side === 'below' ? r + (n.weak ? 30 : 15)
      : side === 'above' ? -(r + (n.weak ? 32 : 9)) - span
        : 4.5 - span / 2; // seitlich: Mitte der Zeilen auf Höhe der Knotenmitte
  const baselines = Array.from({ length: count }, (_, i) => first + i * LINE);
  const gap = r + (n.weak ? 26 : 8);
  const x = side === 'right' ? gap : side === 'left' ? -gap : 0;
  const x0 = side === 'right' ? x - HALO : side === 'left' ? x - w + HALO : -w / 2;
  return {
    lines, room, hint, side, baselines, x,
    anchor: side === 'right' ? 'start' : side === 'left' ? 'end' : 'middle',
    box: { x0, x1: x0 + w, y0: first - 13, y1: baselines[count - 1] + 4 },
  };
}

/** Fläche, die Symbol, Warnzeichen und Beschriftung (Name, Raum, Hinweis) eines Knotens belegen,
 *  relativ zur Knotenmitte; deckt `labelObstacles` ab. Folgt den tatsächlichen Zeilen. */
export function nodeFootprint(
  n: ZigbeeNode, opts: { measure?: Measure; side?: LabelSide; label?: NodeLabel } = {},
): { x0: number; x1: number; top: number; bottom: number } {
  const label = opts.label ?? nodeLabel(n, opts.measure, opts.side);
  const reach = nodeRadius(n.kind) + (n.weak ? 24 : 4);
  return {
    x0: Math.min(-reach, label.box.x0), x1: Math.max(reach, label.box.x1),
    top: Math.min(-reach, label.box.y0), bottom: Math.max(reach, label.box.y1),
  };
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

/** Breite des Diagrammbereichs auf einem Telefon (390 px Fenster, 356 px Bereich) in
 *  Diagrammeinheiten beim kleinsten Maßstab 11/13 (`DIAGRAM_MIN_SCALE`, Schrift 11 px). */
export const PHONE_VIEW_UNITS = Math.floor(356 / (11 / 13));

/** Waagrechte Ausdehnung von Koordinatorsymbol und allen schwachen Knoten samt Warnzeichen und
 *  Beschriftung: So breit muss ein Ausschnitt sein, der sie alle zusammen zeigt. */
export function weakSpan(layout: ZigbeeLayout, nodes: ZigbeeNode[]): number {
  const known = new Map(nodes.map((n) => [n.id, n]));
  const c = layout.nodes.find((p) => p.kind === 'coordinator');
  let x0 = c ? c.x - nodeRadius('coordinator') : Infinity;
  let x1 = c ? c.x + nodeRadius('coordinator') : -Infinity;
  for (const p of layout.nodes) {
    if (!p.weak) continue;
    const f = nodeFootprint(known.get(p.id)!, { label: p.label });
    x0 = Math.min(x0, p.x + f.x0);
    x1 = Math.max(x1, p.x + f.x1);
  }
  return x1 > x0 ? x1 - x0 : 0;
}

/** Layout der Karte. Passen Koordinator und alle schwachen Knoten nicht zusammen in die Breite eines
 *  Telefons (`PHONE_VIEW_UNITS`), wird ein zweites Layout mit den schwachen Knoten an der Senkrechten
 *  durch den Koordinator gerechnet (`weakTowardsAxis`) und genommen, wenn es schmaler ist (Abnahme
 *  Runde 6: auf 390 px lag „Keller Heizung“ im Netz mit 30 Geräten außerhalb des ersten Ausschnitts).
 *  Netze, in denen sie schon passen, bleiben wie sie sind. Die Telefonbreite ist hier ein fester
 *  Maßstab, nicht das Fenster: Die Entscheidung hängt nur vom Netz ab, Telefon und Desktop zeigen
 *  dasselbe Bild (bei 1280 px rückt „Keller Heizung“ im 30-Geräte-Netz also ebenfalls an die
 *  Senkrechte; Browsertest `test_e2e_layout_is_the_same_at_390_and_1280`). */
export function layoutZigbeeMap(inputNodes: ZigbeeNode[], inputLinks: ZigbeeLink[], measure: Measure = estimateTextWidth): ZigbeeLayout {
  const plain = layoutWith(inputNodes, inputLinks, measure, false);
  const before = weakSpan(plain, inputNodes);
  if (before <= PHONE_VIEW_UNITS) return plain;
  const toAxis = layoutWith(inputNodes, inputLinks, measure, true);
  return weakSpan(toAxis, inputNodes) < before ? toAxis : plain;
}

function layoutWith(inputNodes: ZigbeeNode[], inputLinks: ZigbeeLink[], measure: Measure, weakToAxis: boolean): ZigbeeLayout {
  const nodes = [...inputNodes].sort(byId);
  if (!nodes.length) return { width: 2 * MIN_HALF, height: 2 * MIN_HALF, nodes: [], rings: [], routes: {}, bounds: { x: 0, y: 0, width: 2 * MIN_HALF, height: 2 * MIN_HALF } };
  const known = new Map(nodes.map((n) => [n.id, n]));
  // Beschriftung zuerst unten; die Seite steht fest, sobald die Winkel bekannt sind (Höhe gleich).
  const labels = new Map(nodes.map((n) => [n.id, nodeLabel(n, measure)]));
  const footprint = (n: ZigbeeNode) => nodeFootprint(n, { label: labels.get(n.id)! });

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

  /** Schwache Knoten (Abnahme Runde 6) auf die Plätze des Winkelbereichs, die der Senkrechten durch
   *  den Koordinator am nächsten liegen (kleinstes |cos|, also oben oder unten): Dort zeigt auch ein
   *  schmaler Bildschirm sie im ersten Ausschnitt zusammen mit dem Koordinator. Nur im zweiten
   *  Layout (`weakToAxis`, siehe `layoutZigbeeMap`). Der schwächste bekommt den besten Platz. Die übrigen behalten ihre Reihenfolge (nach Kennung),
   *  die ersten `fixed` Plätze bleiben, wie sie sind. Die Plätze folgen den Gewichten der jetzigen
   *  Reihenfolge; bei gleich schweren Ästen (Blätter) ist das genau. Ohne schwache Knoten ändert
   *  sich nichts. */
  function weakTowardsAxis(children: Tree[], from: number, to: number, fixed: number): Tree[] {
    const weakKey = (t: Tree) => t.node.best_lqi ?? -1;
    const weak = children
      .filter((c, i) => i >= fixed && c.node.weak)
      .sort((a, b) => weakKey(a) - weakKey(b) || byId(a.node, b.node));
    if (!weak.length) return children;
    const total = children.reduce((s, c) => s + c.weight, 0);
    let acc = from;
    const slots = children.map((c, i) => {
      const angle = acc + ((to - from) * c.weight) / total / 2;
      acc += ((to - from) * c.weight) / total;
      return { i, off: Math.abs(Math.cos(angle)) };
    });
    const best = slots
      .filter((x) => x.i >= fixed)
      .sort((a, b) => a.off - b.off || a.i - b.i)
      .slice(0, weak.length)
      .map((x) => x.i);
    const rest = children.filter((c, i) => i >= fixed && !c.node.weak);
    const out = children.slice(0, fixed);
    for (let i = fixed; i < children.length; i++) {
      const rank = best.indexOf(i);
      out.push(rank >= 0 ? weak[rank] : rest.shift()!);
    }
    return out;
  }

  /** Kinder im Winkelbereich [from, to) verteilen, je nach Gewicht und nach Platzbedarf der
   *  Beschriftung in ihrer Richtung: Oben und unten stehen waagerechte Namen nebeneinander und
   *  brauchen ihre Breite, seitlich stehen sie übereinander und brauchen nur ihre Höhe. */
  function spread(input: Tree[], from: number, to: number, fixed = 0) {
    const children = weakToAxis ? weakTowardsAxis(input, from, to, fixed) : input;
    const span = to - from;
    const boxes = children.map((c) => {
      const f = footprint(c.node);
      return { w: f.x1 - f.x0 + FOOT_GAP, h: f.bottom - f.top + FOOT_GAP };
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
  // Er bleibt dort (`fixed`), auch wenn ein schwacher Knoten den Platz oben gern hätte.
  roots.sort((a, b) => b.weight - a.weight || byId(a.node, b.node));
  const rootTotal = roots.reduce((s, c) => s + c.weight, 0);
  const start = -Math.PI / 2 - (roots.length ? (Math.PI * roots[0].weight) / rootTotal : 0);
  spread(roots, start, start + 2 * Math.PI, 1);

  // Ringe von innen nach außen: Radius wächst, bis keine Beschriftungsfläche eine andere berührt.
  type Placed = { id: string; ring: number; x: number; y: number; box: { x0: number; x1: number; y0: number; y1: number } };
  const boxAt = (n: ZigbeeNode, x: number, y: number) => {
    const f = footprint(n);
    return { x0: x + f.x0 - FOOT_GAP / 2, x1: x + f.x1 + FOOT_GAP / 2, y0: y + f.top - FOOT_GAP / 2, y1: y + f.bottom + FOOT_GAP / 2 };
  };
  const byRing = new Map<number, Tree[]>();
  for (const t of trees.values()) if (t.ring > 0) byRing.set(t.ring, [...(byRing.get(t.ring) ?? []), t]);
  const lastRing = byRing.has(lostRing) ? lostRing : maxDepth;
  function placeRings(): { placed: Placed[]; rings: number[] } {
    const placed: Placed[] = [];
    if (coordinator) placed.push({ id: coordinator.id, ring: 0, x: 0, y: 0, box: boxAt(coordinator, 0, 0) });
    const rings: number[] = [];
    let prev = 0;
    for (let ring = 1; ring <= lastRing; ring++) {
      const items = byRing.get(ring) ?? [];
      const at = (r: number): Placed[] => items.map((t) => {
        const x = Math.cos(t.angle) * r;
        const y = Math.sin(t.angle) * r;
        return { id: t.node.id, ring, x, y, box: boxAt(t.node, x, y) };
      });
      let radius = Math.max(prev + RING_GAP, FIRST_RING);
      let candidate = at(radius);
      let below = -1; // größter geprüfter Radius mit Überlappung
      for (let attempt = 0; attempt < 400 && collides(placed, candidate); attempt++) {
        below = radius;
        radius += Math.max(4, radius * 0.03);
        candidate = at(radius);
      }
      // Grobe Schritte schießen bis zu 3 % über das Nötige hinaus; bei großen Netzen ist das
      // die halbe Breite eines Namens. Halbieren bis auf einen Punkt: Jeder übernommene Radius
      // ist selbst geprüft, auch wenn Überlappung nicht streng monoton im Radius ist.
      while (below >= 0 && radius - below > 1) {
        const mid = (below + radius) / 2;
        const trial = at(mid);
        if (collides(placed, trial)) below = mid;
        else {
          radius = mid;
          candidate = trial;
        }
      }
      placed.push(...candidate);
      rings.push(radius);
      prev = radius;
    }
    return { placed, rings };
  }

  // Seite der Beschriftung: die Seite, deren Fläche keine eigene (gezeichnete) Verbindung schneidet
  // (`labelSide`). Die Lage der Fläche ändert sich mit der Seite: nach einem Wechsel wird neu
  // platziert, und die Seiten werden an der neuen Lage erneut geprüft, bis sie dazu passen.
  // Ab `SETTLE_ROUND` entscheiden nur noch geschnittene Linien (kein Hin und Her über die
  // Gleichstandsregeln). Kommt es nach `SIDE_ROUNDS` Runden nicht zur Ruhe, gilt von den
  // geprüften Lagen die mit den wenigsten geschnittenen Beschriftungen: Jede Lage, die am Ende
  // steht, ist mit ihren eigenen Seiten geprüft, keine endet mit veralteten Positionen.
  let { placed, rings } = placeRings();
  const center = { x: 0, y: 0 };
  /** Lage der Symbole und gezeichnete eigene Verbindungen je Knoten (unabhängig von den Beschriftungen). */
  const geometry = (at: Placed[]) => {
    const sym = new Map(at.map((p) => {
      const n = known.get(p.id)!;
      return [p.id, { x: p.x, y: p.y, kind: n.kind, weak: n.weak }];
    }));
    const all = [...sym.values()];
    const lines = new Map<string, Pt[][]>(nodes.map((n) => [n.id, []]));
    for (const l of inputLinks) {
      const a = sym.get(l.source);
      const b = sym.get(l.target);
      if (!a || !b || a === b) continue;
      const pts = curvePoints(a, routeLink(a, b, all), b, 32);
      lines.get(l.source)!.push(pts);
      lines.get(l.target)!.push(pts);
    }
    return { sym, lines };
  };
  let fallback: { cost: number[]; labels: Map<string, NodeLabel>; placed: Placed[]; rings: number[] } | null = null;
  let settled = false;
  for (let round = 0; round < SIDE_ROUNDS; round++) {
    const { sym, lines } = geometry(placed);
    let changed = false;
    const cost = [0, 0];
    const next = new Map(labels);
    for (const n of nodes) {
      const now = labels.get(n.id)!.side;
      const [crossed, inside] = sideCost(n, sym.get(n.id)!, lines.get(n.id)!, measure, now);
      cost[0] += crossed;
      cost[1] += inside;
      const best = labelSide(n, sym.get(n.id)!, lines.get(n.id)!, measure, center, round >= SETTLE_ROUND ? now : undefined);
      if (now !== best) {
        next.set(n.id, nodeLabel(n, measure, best));
        changed = true;
      }
    }
    if (!changed) {
      settled = true;
      break;
    }
    if (!fallback || cost[0] < fallback.cost[0] || (cost[0] === fallback.cost[0] && cost[1] < fallback.cost[1] - 1e-6)) {
      fallback = { cost, labels: new Map(labels), placed, rings };
    }
    if (round === SIDE_ROUNDS - 1) {
      for (const [id, lb] of fallback.labels) labels.set(id, lb);
      ({ placed, rings } = fallback);
      break;
    }
    for (const [id, lb] of next) labels.set(id, lb);
    spread(roots, start, start + 2 * Math.PI, 1); // Winkelanteile nach den neuen Flächen
    ({ placed, rings } = placeRings());
  }
  // Ohne Ruhe (Seiten pendeln zwischen zwei Lagen): Die Lage bleibt, und jeder Knoten nimmt die
  // Seite mit weniger geschnittenen Linien, sofern die Fläche dort nichts anderes berührt.
  if (!settled) {
    const { sym, lines } = geometry(placed);
    placed = placed.map((p) => ({ ...p }));
    for (const p of placed) {
      const n = known.get(p.id)!;
      const now = labels.get(n.id)!.side;
      const best = labelSide(n, sym.get(n.id)!, lines.get(n.id)!, measure, center, now);
      if (best === now) continue;
      const before = labels.get(n.id)!;
      labels.set(n.id, nodeLabel(n, measure, best));
      const box = boxAt(n, p.x, p.y);
      if (collides(placed.filter((o) => o !== p), [{ box }])) labels.set(n.id, before);
      else p.box = box;
    }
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
        weak: n.weak, label: labels.get(n.id)!,
      };
    })
    .sort(byId);

  // Verbindungen: gerade, außer sie liefen durch ein fremdes Symbol; dann so wenig wie nötig gebogen.
  const at = new Map(out.map((p) => [p.id, p]));
  const routes: Record<string, { x: number; y: number }> = {};
  // Endpunkte als Paar: Der Schlüssel `source|target` wird nie wieder zerlegt (Kennungen dürfen „|“ enthalten).
  const curves: { a: PlacedNode; b: PlacedNode; c: Pt }[] = [];
  for (const l of inputLinks) {
    const a = at.get(l.source);
    const b = at.get(l.target);
    if (!a || !b || a === b) continue;
    const c = routeLink(a, b, out);
    const rc = { x: round(c.x), y: round(c.y) };
    routes[`${l.source}|${l.target}`] = rc;
    curves.push({ a, b, c: rc });
  }

  // Ausschnitt: Rand für Beschriftungen und gebogene Verbindungen, waagerecht symmetrisch um den
  // Koordinator (bzw. die Mitte), damit er anfangs mittig steht.
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const p of out) {
    const f = nodeFootprint(known.get(p.id)!, { label: p.label });
    x0 = Math.min(x0, p.x + f.x0);
    x1 = Math.max(x1, p.x + f.x1);
    y0 = Math.min(y0, p.y + f.top);
    y1 = Math.max(y1, p.y + f.bottom);
  }
  for (const { a, b, c } of curves) {
    for (const q of curvePoints(a, c, b, 16)) {
      x0 = Math.min(x0, q.x - 4);
      x1 = Math.max(x1, q.x + 4);
      y0 = Math.min(y0, q.y - 4);
      y1 = Math.max(y1, q.y + 4);
    }
  }
  const cx = coordinator ? at.get(coordinator.id)!.x : half;
  const halfWidth = Math.max(cx - x0, x1 - cx, 120 - 12) + 12;
  y0 -= 12; y1 += 12;
  const bounds = { x: round(cx - halfWidth), y: round(y0), width: round(2 * halfWidth), height: round(Math.max(y1 - y0, 200)) };
  return { width: 2 * half, height: 2 * half, nodes: out, rings: rings.map(round), bounds, routes };
}

type Pt = { x: number; y: number };

/** Punkte einer quadratischen Kurve a → b mit Kontrollpunkt c (Anfang und Ende eingeschlossen). */
export function curvePoints(a: Pt, c: Pt, b: Pt, steps = 32): Pt[] {
  return Array.from({ length: steps + 1 }, (_, i) => {
    const t = i / steps;
    const u = 1 - t;
    return { x: u * u * a.x + 2 * t * u * c.x + t * t * b.x, y: u * u * a.y + 2 * t * u * c.y + t * t * b.y };
  });
}

const segmentDistance = (p: Pt, a: Pt, b: Pt): number => {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const t = dx || dy ? Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy))) : 0;
  return Math.hypot(a.x + t * dx - p.x, a.y + t * dy - p.y);
};

/** Länge der Strecke a–b innerhalb der Fläche (Liang–Barsky), 0 wenn sie sie nicht schneidet. */
function lengthInBox(a: Pt, b: Pt, box: Box): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  let t0 = 0;
  let t1 = 1;
  for (const [p, q] of [[-dx, a.x - box.x0], [dx, box.x1 - a.x], [-dy, a.y - box.y0], [dy, box.y1 - a.y]]) {
    if (Math.abs(p) < 1e-12) {
      if (q <= 0) return 0;
      continue;
    }
    const r = q / p;
    if (p < 0) t0 = Math.max(t0, r);
    else t1 = Math.min(t1, r);
    if (t0 >= t1) return 0;
  }
  return (t1 - t0) * Math.hypot(dx, dy);
}

/** Wie viele eigene Verbindungen (`lines`) die Beschriftungsfläche auf `side` schneiden, und
 *  mit welcher Länge zusammen. */
function sideCost(n: ZigbeeNode, at: Pt, lines: Pt[][], measure: Measure, side: LabelSide): [number, number] {
  const b = nodeLabel(n, measure, side).box;
  const box = { x0: at.x + b.x0, x1: at.x + b.x1, y0: at.y + b.y0, y1: at.y + b.y1 };
  let crossed = 0;
  let inside = 0;
  for (const pts of lines) {
    let len = 0;
    for (let i = 1; i < pts.length; i++) len += lengthInBox(pts[i - 1], pts[i], box);
    if (len > 1e-6) crossed++;
    inside += len;
  }
  return [crossed, inside];
}

const SIDES: [LabelSide, number, number][] = [['below', 0, 1], ['above', 0, -1], ['right', 1, 0], ['left', -1, 0]];

/** Seite der Beschriftung eines Knotens bei `at`, geometrisch: Für jede Seite wird die Fläche
 *  (`nodeLabel(…).box`) gegen die eigenen Verbindungen geprüft, so wie sie gezeichnet werden
 *  (`lines`: Streckenzüge, Gerade oder Kurve). Es gewinnt, der Reihe nach: die wenigsten
 *  geschnittenen Verbindungen, dann die kürzeste Länge in der Fläche, dann die wenigsten Linien,
 *  die in Richtung der Seite laufen (Summe der Projektionen), dann außen (von `center` weg).
 *  Mit `keep` bleibt diese Seite, solange keine andere weniger geschnittene Linien hat: Die
 *  Gleichstandsregeln entscheiden dann nicht mehr, das beendet ein Hin und Her zwischen Runden. */
export function labelSide(
  n: ZigbeeNode, at: Pt, lines: Pt[][], measure: Measure = estimateTextWidth, center: Pt = { x: 0, y: 0 }, keep?: LabelSide,
): LabelSide {
  const dirs = lines.map((pts) => {
    const a = pts[0];
    const b = pts[pts.length - 1];
    const far = Math.hypot(a.x - at.x, a.y - at.y) > Math.hypot(b.x - at.x, b.y - at.y) ? a : b;
    const len = Math.hypot(far.x - at.x, far.y - at.y);
    return len < 1e-9 ? { x: 0, y: 0 } : { x: (far.x - at.x) / len, y: (far.y - at.y) / len };
  });
  const ox = at.x - center.x;
  const oy = at.y - center.y;
  const out = Math.hypot(ox, oy) || 1;
  let best: LabelSide = 'below';
  let bestScore: number[] | null = null;
  let kept: number[] | null = null;
  for (const [side, sx, sy] of SIDES) {
    const [crossed, inside] = sideCost(n, at, lines, measure, side);
    const crowd = dirs.reduce((sum, u) => sum + Math.max(0, u.x * sx + u.y * sy), 0);
    const score = [crossed, Math.round(inside), Math.round(crowd * 20) / 20 - ((ox * sx + oy * sy) / out) * 0.01];
    if (side === keep) kept = score;
    const i = bestScore ? score.findIndex((v, k) => Math.abs(v - bestScore![k]) > 1e-9) : 0;
    const better = !bestScore || (i >= 0 && score[i] < bestScore[i]);
    if (better) {
      bestScore = score;
      best = side;
    }
  }
  return keep && kept && kept[0] === bestScore![0] && kept[1] === bestScore![1] ? keep : best;
}

/** Biegungen, in dieser Reihenfolge versucht (Scheitelabstand als Anteil der Länge, beide Seiten). */
const BENDS = [0, 0.12, -0.12, 0.22, -0.22, 0.34, -0.34, 0.48, -0.48, 0.65, -0.65];

type Sym = { x: number; y: number; kind: ZigbeeNodeKind; weak: boolean };

/** Warndreieck eines schwachen Knotens (ZigbeePage.svelte: Spitze 11 über, Grundlinie 9 unter
 *  (r + 8, -r - 8)) als Kreis um seinen Schwerpunkt, der alle drei Ecken einschließt. */
const WARN_DX = 8;
const WARN_DY = -8 + 7 / 3;
const WARN_R = 13.4;

/** Kontrollpunkt der Verbindung a–b: Die Kurve hält zu jedem fremden Symbol (samt Warnring und
 *  Warndreieck) `LINK_CLEAR` Abstand. Gibt es das nicht, gewinnt die Biegung mit dem meisten Abstand. */
function routeLink(a: Sym, b: Sym, all: Sym[]): Pt {
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
  const nx = -(b.y - a.y) / len;
  const ny = (b.x - a.x) / len;
  let best = { x: mx, y: my };
  let bestClear = -Infinity;
  for (const f of BENDS) {
    // Scheitel der Kurve liegt bei der Hälfte des Kontrollpunktabstands.
    const c = { x: mx + nx * 2 * f * len, y: my + ny * 2 * f * len };
    const pts = curvePoints(a, c, b, 40);
    const xs = [a.x, b.x, c.x];
    const ys = [a.y, b.y, c.y];
    const pad = 21 + WARN_DX + WARN_R + 21 + LINK_CLEAR; // Symbol bzw. Warndreieck samt Abstand
    const lo = { x: Math.min(...xs) - pad, y: Math.min(...ys) - pad };
    const hi = { x: Math.max(...xs) + pad, y: Math.max(...ys) + pad };
    let clear = Infinity;
    for (const p of all) {
      if (p === a || p === b || p.x < lo.x || p.x > hi.x || p.y < lo.y || p.y > hi.y) continue;
      const r = nodeRadius(p.kind);
      const rad = r + (p.weak ? 11 : 0);
      for (let i = 1; i < pts.length && clear > -Infinity; i++) clear = Math.min(clear, segmentDistance(p, pts[i - 1], pts[i]) - rad);
      if (!p.weak) continue;
      const warn = { x: p.x + r + WARN_DX, y: p.y - r + WARN_DY };
      for (let i = 1; i < pts.length && clear > -Infinity; i++) clear = Math.min(clear, segmentDistance(warn, pts[i - 1], pts[i]) - WARN_R);
    }
    if (clear >= LINK_CLEAR) return c;
    if (clear > bestClear) {
      bestClear = clear;
      best = c;
    }
  }
  return best;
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

/** Flächen, die Symbol, Warnzeichen und Beschriftung eines Knotens belegen (je Knoten zwei:
 *  Symbol, dann Beschriftung). */
export function labelObstacles(placed: PlacedNode[]): Box[] {
  const boxes: Box[] = [];
  for (const p of placed) {
    const r = nodeRadius(p.kind);
    const reach = r + (p.weak ? 20 : 4);
    boxes.push({ x0: p.x - reach, x1: p.x + reach + (p.weak ? 4 : 0), y0: p.y - reach - (p.weak ? 4 : 0), y1: p.y + reach });
    const b = p.label.box;
    boxes.push({ x0: p.x + b.x0, x1: p.x + b.x1, y0: p.y + b.y0, y1: p.y + b.y1 });
  }
  return boxes;
}

const overlap = (a: Box, b: Box) => Math.max(0, Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0)) * Math.max(0, Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0));
const OFFSET_ALONG = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74];


/** Ort der LQI-Beschriftung neben der Verbindung, möglichst in ihrer Mitte und frei von Labels. */
export function lqiLabelAt(a: Pt, b: Pt, obstacles: Box[], c: Pt = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }): Pt {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const nx = -dy / len;
  const ny = dx / len;
  const on = (t: number): Pt => ({
    x: (1 - t) ** 2 * a.x + 2 * t * (1 - t) * c.x + t * t * b.x,
    y: (1 - t) ** 2 * a.y + 2 * t * (1 - t) * c.y + t * t * b.y,
  });
  let best = on(0.5);
  let bestScore = Infinity;
  const minOffset = Math.abs(nx) * LQI_LABEL.w / 2 + Math.abs(ny) * LQI_LABEL.h / 2 + 6;
  for (const side of [0, 14, 30, 50, 75].flatMap((d) => [minOffset + d, -minOffset - d])) {
    for (const t of OFFSET_ALONG) {
      const q = on(t);
      const x = q.x + nx * side;
      const y = q.y + ny * side;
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
