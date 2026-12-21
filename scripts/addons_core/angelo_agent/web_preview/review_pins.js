// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
// Interactive 3D Client Review Pins & Visual 3D Diff overlay for Angelo's live web preview (v3.2.0).
// Pure ES module (strict CSP compliant: no inline scripts, no external CDNs).
import * as THREE from "three";

export function setupReviewPins({ scene, camera, controls, canvas, $ }) {
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  const proj = new THREE.Vector3();
  let pinMode = false;
  let diffOn = false;
  let pins = [];
  let pendingHit = null;
  let contentRoot = null;
  let diffGroup = null;

  const pinBtn = $("pin-mode");
  const diffBtn = $("diff-toggle");
  const pinLayer = $("pin-layer");
  const pinList = $("pin-list");
  const diffSummary = $("diff-summary");
  const composer = $("pin-composer");
  const noteInput = $("pin-note");
  const authorInput = $("pin-author");
  const submitBtn = $("pin-submit");
  const cancelBtn = $("pin-cancel");

  function setPinMode(on) {
    pinMode = Boolean(on);
    if (pinBtn) pinBtn.setAttribute("aria-pressed", String(pinMode));
    canvas.classList.toggle("pin-cursor", pinMode);
    if (!pinMode && composer) composer.hidden = true;
  }

  function cameraPayload() {
    const dir = new THREE.Vector3();
    camera.getWorldDirection(dir);
    const lens = typeof camera.getFocalLength === "function" ? camera.getFocalLength() : 50;
    return {
      perspective: camera.isPerspectiveCamera ? "PERSP" : "ORTHO",
      location: [camera.position.x, camera.position.y, camera.position.z],
      view_direction: [dir.x, dir.y, dir.z],
      lens_mm: Number(lens.toFixed(2)),
    };
  }

  function clearDiffOverlay() {
    if (!diffGroup) return;
    scene.remove(diffGroup);
    diffGroup.traverse((n) => {
      if (n.geometry) n.geometry.dispose();
      if (n.material) n.material.dispose();
    });
    diffGroup = null;
  }

  function heatColor(t) {
    const c = Math.max(0, Math.min(1, t));
    return new THREE.Color(Math.min(1, 1.8 * c), Math.max(0.15, 1 - 2 * Math.abs(c - 0.5)), Math.max(0.08, 1 - 1.7 * c));
  }

  function renderDiff(data) {
    clearDiffOverlay();
    if (!diffSummary) return;
    diffSummary.replaceChildren();
    if (!data || !data.has_changes) {
      const p = document.createElement("p");
      p.className = "diff-empty";
      p.textContent = "No 3D checkpoint changes published yet.";
      diffSummary.append(p);
      return;
    }
    const pts = [];
    const cols = [];
    for (const g of data.geometry || []) {
      const v = g.vertices;
      if (!v || !v.samples || !v.samples.length) continue;
      const maxD = Math.max(v.max_disp_m || 1e-4, 1e-4);
      for (const s of v.samples) {
        // Blender Z-up -> Three.js Y-up: (x, z, -y)
        pts.push(s.pos[0], s.pos[2], -s.pos[1]);
        const col = heatColor(s.disp_m / maxD);
        cols.push(col.r, col.g, col.b);
      }
      const row = document.createElement("div");
      row.className = "diff-row";
      row.textContent = `${g.object}: ${v.moved} verts moved (max ${(v.max_disp_m * 1000).toFixed(1)} mm)`;
      diffSummary.append(row);
    }
    for (const m of (data.shaders && data.shaders.modified) || []) {
      const row = document.createElement("div");
      row.className = "diff-row";
      row.textContent = `Shader ${m.material}: ${Object.keys(m.sockets || {}).concat(Object.keys(m.links || {})).join(", ")}`;
      diffSummary.append(row);
    }
    for (const k of data.keyframes || []) {
      const row = document.createElement("div");
      row.className = "diff-row";
      row.textContent = `Anim ${k.object}: ${k.channels.length} channel(s) changed`;
      diffSummary.append(row);
    }
    if (diffOn && pts.length) {
      diffGroup = new THREE.Group();
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
      geo.setAttribute("color", new THREE.Float32BufferAttribute(cols, 3));
      const mat = new THREE.PointsMaterial({ size: 0.045, vertexColors: true, depthTest: false, transparent: true, opacity: 0.92 });
      diffGroup.add(new THREE.Points(geo, mat));
      scene.add(diffGroup);
    }
  }

  async function refreshDiff() {
    try {
      const res = await fetch("diff.json", { cache: "no-store" });
      if (res.ok) renderDiff(await res.json());
    } catch (_) {}
  }

  function focusPin(pin) {
    if (!pin || !pin.world_yup) return;
    const [x, y, z] = pin.world_yup;
    controls.target.set(x, y, z);
    controls.update();
  }

  async function toggleResolve(pin) {
    try {
      const res = await fetch("pins/resolve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: pin.id, resolved: pin.status !== "resolved" }),
      });
      if (res.ok) await refreshPins();
    } catch (_) {}
  }

  function renderPinDOM() {
    if (pinLayer) pinLayer.replaceChildren();
    if (pinList) pinList.replaceChildren();
    for (const pin of pins) {
      if (pinLayer) {
        const badge = document.createElement("button");
        badge.type = "button";
        badge.className = "pin-marker" + (pin.status === "resolved" ? " resolved" : "");
        badge.dataset.pinId = pin.id;
        badge.textContent = String(pin.number);
        badge.title = `${pin.author}: ${pin.note}`;
        badge.addEventListener("click", (e) => { e.stopPropagation(); focusPin(pin); });
        pinLayer.append(badge);
      }
      if (pinList) {
        const li = document.createElement("li");
        li.className = "pin-item" + (pin.status === "resolved" ? " resolved" : "");
        const head = document.createElement("div");
        head.className = "pin-head";
        const num = document.createElement("strong");
        num.textContent = `#${pin.number} ${pin.author}`;
        const obj = document.createElement("span");
        obj.textContent = pin.object_name || "Scene";
        const act = document.createElement("button");
        act.type = "button";
        act.className = "pin-resolve";
        act.textContent = pin.status === "resolved" ? "Reopen" : "Resolve";
        act.addEventListener("click", (e) => { e.stopPropagation(); toggleResolve(pin); });
        head.append(num, obj, act);
        const body = document.createElement("p");
        body.textContent = pin.note;
        li.append(head, body);
        li.addEventListener("click", () => focusPin(pin));
        pinList.append(li);
      }
    }
    if (pinList && !pins.length) {
      const li = document.createElement("li");
      li.className = "clear";
      li.textContent = "Click 'Pin' in the toolbar to drop a 3D review note into Angelo chat.";
      pinList.append(li);
    }
  }

  async function refreshPins() {
    try {
      const res = await fetch("pins.json", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      pins = Array.isArray(data.pins) ? data.pins : [];
      renderPinDOM();
    } catch (_) {}
  }

  async function submitPin() {
    if (!pendingHit || !noteInput) return;
    const note = noteInput.value.trim();
    if (!note) { noteInput.focus(); return; }
    const author = (authorInput && authorInput.value.trim()) || "Client";
    try {
      const res = await fetch("pins", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          note,
          author,
          world_pos: pendingHit.worldPos,
          coord_space: "Y_UP",
          object_name: pendingHit.objectName,
          screen_uv: pendingHit.screenUv,
          camera: cameraPayload(),
        }),
      });
      if (res.ok) {
        noteInput.value = "";
        pendingHit = null;
        if (composer) composer.hidden = true;
        await refreshPins();
      }
    } catch (_) {}
  }

  canvas.addEventListener("pointerup", (event) => {
    if (!pinMode || event.button !== 0 || !contentRoot) return;
    const rect = canvas.getBoundingClientRect();
    const u = (event.clientX - rect.left) / Math.max(rect.width, 1);
    const v = (event.clientY - rect.top) / Math.max(rect.height, 1);
    pointer.set(u * 2 - 1, -(v * 2 - 1));
    raycaster.setFromCamera(pointer, camera);
    const hits = raycaster.intersectObject(contentRoot, true);
    if (!hits.length) return;
    const h = hits[0];
    pendingHit = {
      worldPos: [h.point.x, h.point.y, h.point.z],
      objectName: (h.object && h.object.name) || "Scene",
      screenUv: [u, v],
    };
    if (composer) {
      composer.hidden = false;
      if (noteInput) noteInput.focus();
    }
  });

  if (pinBtn) pinBtn.addEventListener("click", () => setPinMode(!pinMode));
  if (diffBtn) {
    diffBtn.addEventListener("click", () => {
      diffOn = !diffOn;
      diffBtn.setAttribute("aria-pressed", String(diffOn));
      if (diffOn) refreshDiff();
      else clearDiffOverlay();
    });
  }
  if (submitBtn) submitBtn.addEventListener("click", submitPin);
  if (cancelBtn) cancelBtn.addEventListener("click", () => { pendingHit = null; if (composer) composer.hidden = true; });
  if (noteInput) {
    noteInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submitPin(); }
      if (e.key === "Escape" && composer) { pendingHit = null; composer.hidden = true; }
    });
  }

  function tick() {
    if (!pinLayer || !pins.length) return;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    for (const el of pinLayer.children) {
      const pin = pins.find((p) => p.id === el.dataset.pinId);
      if (!pin || !pin.world_yup) continue;
      proj.set(pin.world_yup[0], pin.world_yup[1], pin.world_yup[2]).project(camera);
      const visible = proj.z >= -1 && proj.z <= 1;
      el.hidden = !visible;
      if (visible) {
        const sx = (proj.x * 0.5 + 0.5) * w;
        const sy = (-proj.y * 0.5 + 0.5) * h;
        el.style.transform = `translate(${sx.toFixed(1)}px, ${sy.toFixed(1)}px) translate(-50%, -100%)`;
      }
    }
  }

  refreshPins();
  refreshDiff();

  return {
    setRoot(root) { contentRoot = root; refreshDiff(); },
    refreshPins,
    refreshDiff,
    tick,
  };
}
