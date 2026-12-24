// Interactive constellations in the free space around the login form.
const canvas = document.querySelector("#thought-network");
const ctx = canvas.getContext("2d");
const card = document.querySelector(".login-box");
const header = document.querySelector(".login-header");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
const mix = (a, b, t) => a + (b - a) * t;
const TAU = 2 * Math.PI;
const fields = [];
let width, height, ink, hover, frame, lastFrame = 0;

// Each tuple contains the relative coordinates and the index of the parent.
// Short patterns leave room for the navigation on small screens.
const patterns = [
  [[.02,.52], [.2,.25,0], [.4,.42,1], [.57,.8,2], [.78,.61,3], [.98,.75,4],
    [.3,.88,2], [.59,.12,2], [.84,.23,4]],
  [[.04,.26], [.23,.53,0], [.44,.27,1], [.68,.48,2], [.87,.29,3], [.98,.58,4],
    [.24,.9,1], [.62,.83,3], [.82,.97,7]],
  [[.02,.61], [.29,.24,0], [.53,.72,1], [.77,.51,2], [.98,.77,3], [.63,.08,2]],
  [[.02,.24], [.35,.6,0], [.56,.32,1], [.74,.79,2], [.98,.36,3], [.19,.96,1]],
];

function addField(x, y, w, h, across, seed) {
  if (h < 44 || w < 100) return;
  const count = across ? 2 : clamp(Math.round(h / 242), 2, 4);
  const field = { left: x, top: y, right: x + w, bottom: y + h, nodes: [], links: [] };
  const cellW = across ? w / count : w;
  const cellH = across ? h : h / count;
  const compact = cellW * cellH < 52000;
  const margin = Math.min(16, cellH * .16);
  for (let i = 0; i < count; i++) {
    const id = seed + i;
    const start = field.nodes.length;
    const pattern = patterns[(compact ? 2 : 0) + id % 2];
    pattern.forEach(([u, v, parent], j) => {
      if (cellW < cellH) [u, v] = [v, u];
      if (id % 3 === 1) u = 1 - u;
      if (id % 4 < 2) v = 1 - v;
      const phase = (id * 5 + j) * 2.39;
      u = clamp(u + .055 * Math.cos(phase), .02, .98);
      v = clamp(v + .085 * Math.sin(phase), .03, .97);
      const homeX = x + (across ? i * cellW : 0) + margin + u * (cellW - 2 * margin);
      const homeY = y + (across ? 0 : i * cellH) + margin + v * (cellH - 2 * margin);
      const node = { homeX, homeY, x: homeX, y: homeY, phase, drift: margin * .62 };
      field.nodes.push(node);
      if (parent !== undefined) {
        field.links.push({ a: field.nodes[start + parent], b: node, phase, runner: j === 3 });
      }
    });
  }
  fields.push(field);
}

function layout() {
  const area = canvas.getBoundingClientRect();
  const box = card.getBoundingClientRect();
  const headerEnd = header ? header.getBoundingClientRect().bottom - area.top : 0;
  width = area.width;
  height = area.height;
  const scale = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  // Soft sage palette matching the warm paper workspace aesthetic.
  ink = ctx.createLinearGradient(0, 0, width, height);
  ink.addColorStop(0, "#839675");
  ink.addColorStop(1, "#627356");
  fields.length = 0;
  hover = null;
  canvas.style.cursor = "";
  // Straight connections stay inside one of these regions, even during rewiring.
  const side = box.left - area.left - 12;
  const wide = side > 140;
  if (wide) {
    addField(8, headerEnd + 8, side - 16, height - headerEnd - 16, false, 2);
    addField(width - side + 8, headerEnd + 8, side - 16, height - headerEnd - 16, false, 7);
  }
  const inset = wide ? side : 6;
  const top = side >= 224 ? 8 : headerEnd + 4;
  const bottom = box.bottom - area.top + 8;
  addField(inset, top, width - 2 * inset, box.top - area.top - top - 8, true, 10);
  addField(inset, bottom, width - 2 * inset, height - bottom - 4, true, 13);
  render(performance.now());
}

// Hit-test the visible strokes as well as the dots, with extra room for touch.
function pick(event) {
  const bounds = canvas.getBoundingClientRect();
  const x = event.clientX - bounds.left;
  const y = event.clientY - bounds.top;
  let hit = null;
  let best = event.pointerType === "touch" ? 22 : 13;
  for (const field of fields) {
    for (const link of field.links) {
      if (link.flight) continue;
      const { a, b } = link;
      const dx = b.x - a.x, dy = b.y - a.y;
      const t = clamp(((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy || 1), 0, 1);
      const point = { x: a.x + t * dx, y: a.y + t * dy };
      const d = Math.hypot(x - point.x, y - point.y);
      if (d < best) {
        hit = { field, link, point };
        best = d;
      }
    }
  }
  return hit;
}

function branch(field, start, cut) {
  const seen = new Set([start]);
  for (const node of seen) {
    for (const edge of field.links) {
      if (edge === cut) continue;
      if (edge.a === node) seen.add(edge.b);
      if (edge.b === node) seen.add(edge.a);
    }
  }
  return seen;
}

function reconnect({ field, link, point }) {
  // Detach the smaller branch. Only a different tree can receive it.
  let moving = branch(field, link.a, link);
  const rest = branch(field, link.b, link);
  const outside = field.nodes.filter(node => !moving.has(node) && !rest.has(node));
  if (!outside.length) return;
  if (moving.size > rest.size) {
    [link.a, link.b] = [link.b, link.a];
    moving = rest;
  }
  const { a, b } = link;
  const score = node => distance(a, node) + 32 * field.links.filter(e => e.a === node || e.b === node).length;
  const target = outside.reduce((best, node) => score(node) < score(best) ? node : best);
  link.b = target;
  hover = null;
  canvas.style.cursor = "";
  const now = performance.now();
  if (!reducedMotion.matches) {
    link.flight = { start: now, old: b, point };
    // Let the detached branch follow its tip, while the other end recoils.
    const factor = Math.min(.44, 96 / (distance(a, target) || 1));
    for (const node of moving) {
      const weight = factor / (1 + distance(a, node) / 135);
      node.kick = { start: now, dx: (target.x - a.x) * weight, dy: (target.y - a.y) * weight };
    }
    b.kick = { start: now, dx: (b.x - a.x) * .16, dy: (b.y - a.y) * .16 };
  }
  render(now);
}

function moveNodes(field, now) {
  const time = now / 1000;
  for (const n of field.nodes) {
    let dx = reducedMotion.matches ? 0 : Math.sin(n.phase + time * .53) * n.drift;
    let dy = reducedMotion.matches ? 0 : Math.cos(n.phase * 2 + time * .42) * n.drift;
    if (n.kick) {
      const t = clamp((now - n.kick.start) / 1780, 0, 1);
      const lift = Math.sin(t * Math.PI);
      dx += n.kick.dx * lift - n.kick.dy * Math.sin(TAU * t) * .3;
      dy += n.kick.dy * lift + n.kick.dx * Math.sin(TAU * t) * .3;
      if (t === 1) n.kick = null;
    }
    n.x = clamp(n.homeX + dx, field.left + 5, field.right - 5);
    n.y = clamp(n.homeY + dy, field.top + 5, field.bottom - 5);
  }
}

function stroke(a, b, color, alpha, weight = 1.15) {
  ctx.beginPath();
  ctx.moveTo(a.x, a.y);
  ctx.lineTo(b.x, b.y);
  ctx.strokeStyle = color;
  ctx.globalAlpha = alpha;
  ctx.lineWidth = weight;
  ctx.stroke();
}

function dot(p, radius, color, alpha, ring = false) {
  ctx.beginPath();
  ctx.arc(p.x, p.y, radius, 0, TAU);
  ctx.globalAlpha = alpha;
  if (ring) {
    ctx.lineWidth = 1.25;
    ctx.strokeStyle = color;
    ctx.stroke();
  } else {
    ctx.fillStyle = color;
    ctx.fill();
  }
}

const between = (a, b, t) => ({ x: mix(a.x, b.x, t), y: mix(a.y, b.y, t) });

function spark(p, color, size) {
  dot(p, size * 2.8, color, .14);
  dot(p, size, color, .95);
  dot(p, size * .5, "#fffef2", 1);
}

function drawFlight(edge, now) {
  const { a, b, flight } = edge;
  const { point, start, old } = flight;
  const elapsed = now - start;
  const color = "#5c6b50";
  if (elapsed < 420) {
    // The cut opens at the actual click, then retracts to both endpoints.
    const t = 1 - (1 - elapsed / 420) ** 2;
    for (const end of [a, old]) {
      const tip = between(point, end, t);
      stroke(end, tip, color, .82, 1.8);
      spark(tip, color, 4);
    }
    dot(point, 6 + t * 38, color, .8 * (1 - t), true);
    return;
  }

  // Trace a bowed path to the new node; straighten it as the tip arrives.
  const t = clamp((elapsed - 420) / 920, 0, 1);
  const travel = t * t * (3 - 2 * t);
  const head = between(a, b, travel);
  const bend = Math.sin(travel * Math.PI) * .16;
  head.x -= (b.y - a.y) * bend;
  head.y += (b.x - a.x) * bend;
  stroke(a, head, color, .8, 1.8);
  if (t < 1) {
    spark(head, color, 4.6);
  } else {
    const fade = clamp((elapsed - 1340) / 440, 0, 1);
    dot(b, 6 + 25 * fade, color, .8 * (1 - fade), true);
    if (fade === 1) edge.flight = null;
  }
}

function render(now) {
  cancelAnimationFrame(frame);
  if (document.hidden) return;
  lastFrame = now;
  ctx.clearRect(0, 0, width, height);
  for (const field of fields) {
    moveNodes(field, now);
    ctx.save();
    ctx.beginPath();
    ctx.rect(field.left, field.top, field.right - field.left, field.bottom - field.top);
    ctx.clip();
    const hubs = new Map();
    for (const edge of field.links) {
      const { a, b } = edge;
      hubs.set(a, (hubs.get(a) || 0) + 1);
      hubs.set(b, (hubs.get(b) || 0) + 1);
      if (edge.flight) continue;
      const active = hover === edge;
      stroke(a, b, ink, active ? .9 : .36, active ? 2 : 1.15);
      if (edge.runner && !reducedMotion.matches) {
        const progress = (now / 5200 + edge.phase) % 1;
        if (progress < .58) spark(between(a, b, progress / .58), ink, 2.3);
      }
    }
    for (const n of field.nodes) {
      const active = hover && (n === hover.a || n === hover.b);
      const hub = hubs.get(n) >= 3;
      const radius = active ? 5 : hub ? 4.4 : 2.9;
      if (hub || active) dot(n, radius * 2.4, ink, active ? .22 : .1);
      dot(n, radius, ink, active ? 1 : .72);
      if (active) dot(n, 9, ink, .7, true);
    }
    for (const edge of field.links) if (edge.flight) drawFlight(edge, now);
    ctx.restore();
  }
  if (!reducedMotion.matches) frame = requestAnimationFrame(tick);
}

function tick(now) {
  const moving = fields.some(field => field.links.some(edge => edge.flight));
  if (moving || now - lastFrame >= 1000 / 30 - 1) render(now);
  else frame = requestAnimationFrame(tick);
}

function highlight(link) {
  if (hover === link) return;
  hover = link;
  canvas.style.cursor = link ? "pointer" : "";
  if (reducedMotion.matches) render(performance.now());
}

canvas.addEventListener("pointermove", event => {
  if (event.pointerType === "mouse") highlight(pick(event)?.link);
});
canvas.addEventListener("pointerleave", () => highlight(null));
canvas.addEventListener("click", event => {
  const hit = pick(event);
  if (hit) reconnect(hit);
});

const observer = new ResizeObserver(layout);
observer.observe(canvas);
observer.observe(card);
if (header) observer.observe(header);
reducedMotion.addEventListener("change", layout);
document.addEventListener("visibilitychange", () => render(performance.now()));
