// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
// Angelo's live web preview: the latest export in the bundled Three.js build, reloaded when Angelo says it changed
// (server-sent events), beside its report, in the scene's own look (look.js) and with a Compare view against Angelo's
// viewport (compare.js). Everything is served by Angelo on this computer; nothing loads from a CDN.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { DRACOLoader } from "three/addons/loaders/DRACOLoader.js";
import { KTX2Loader } from "three/addons/loaders/KTX2Loader.js";
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { WebShaders } from "./shaders.js";
import { setupPanel } from "./panel.js";
import { Look } from "./look.js";
import { setupCompare } from "./compare.js";
import { ownPresses } from "./drag.js";
import { setupFraming } from "./framing.js";
import { setupReviewPins } from "./review_pins.js";

const LIBS = "./vendor/three/examples/jsm/libs/";
const $ = (id) => document.getElementById(id);
const panel = setupPanel();   // First, so a column the person hid stays hidden while the scene loads.

const canvas = $("view");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.AgXToneMapping;   // Until the export's own look (look.js) arrives.
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;
renderer.setClearColor(0x000000, 0);

const scene = new THREE.Scene();
const look = new Look(renderer, scene);
const camera = new THREE.PerspectiveCamera(40, 1, 0.01, 2000);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
ownPresses(canvas);   // Orbit, pan and dolly start no native drag, selection or autoscroll (drag.js).

const draco = new DRACOLoader().setDecoderPath(LIBS + "draco/gltf/");   // WebAssembly: the bundled decoder.
const ktx2 = new KTX2Loader().setTranscoderPath(LIBS + "basis/").detectSupport(renderer);
const loader = new GLTFLoader().setDRACOLoader(draco).setKTX2Loader(ktx2).setMeshoptDecoder(MeshoptDecoder);
const shaders = new WebShaders(renderer, camera);
const CAPTURE_SIDE = 1280;   // The longest side of the picture Angelo asks for (angelo_view image WEB).
let latest = null, sceneVersion = -1;

let content = null, mixer = null, version = -1, framed = false, loading = false, pending = false, text = {};
const timer = new THREE.Timer();
const compare = setupCompare({ renderer, scene, camera, controls, canvas, look, text: () => text });
const framing = setupFraming({ camera, controls, $ });   // The Camera / Selection / All / Follow toolbar.
const review = setupReviewPins({ scene, camera, controls, canvas, $ });

function lookbar() {
  // The person's lighting and background choices, and the look the export carries, as the toolbar shows them.
  const world = look.settings && look.settings.environment;
  $("light-world").setAttribute("aria-pressed", String(look.choice.light === "world" && Boolean(look.settings)));
  $("light-studio").setAttribute("aria-pressed", String(look.choice.light === "studio" || !look.settings));
  $("light-world").disabled = !look.settings;
  $("background").setAttribute("aria-pressed", String(look.choice.background));
  $("background").disabled = !world || look.choice.light !== "world";
}
look.onChange(lookbar);
$("light-world").addEventListener("click", () => look.set({ light: "world" }));
$("light-studio").addEventListener("click", () => look.set({ light: "studio" }));
$("background").addEventListener("click", () => look.set({ background: !look.choice.background }));

function resize() {
  const { clientWidth: w, clientHeight: h } = canvas;
  renderer.setSize(w, h, false);
  camera.aspect = w / Math.max(h, 1);
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(canvas);

async function loadScene() {
  if (loading) { pending = true; return; }
  loading = true;
  $("loading").classList.add("on");
  try {
    const response = await fetch("scene.glb", { cache: "no-store" });
    if (!response.ok) throw new Error(String(response.status));
    const gltf = await loader.parseAsync(await response.arrayBuffer(), "./");
    const root = gltf.scene;
    root.traverse((node) => {
      if (node.isMesh) { node.castShadow = true; node.receiveShadow = true; }
      if (node.isDirectionalLight || node.isSpotLight || node.isPointLight) {
        node.castShadow = true;
        node.shadow.mapSize.set(2048, 2048);
        node.shadow.bias = -0.0005;
      }
    });
    if (content) { scene.remove(content); dispose(content); }
    content = root;
    scene.add(root);
    mixer = gltf.animations.length ? new THREE.AnimationMixer(root) : null;
    gltf.animations.forEach((clip) => mixer.clipAction(clip).play());
    // The first scene with something in it is framed; later ones keep the person's view.
    framed = (await framing.loaded(root, gltf, !framed)) || framed;
    await look.apply(gltf);
    if (latest) applyShaders(latest);
    if (latest) chips(latest);
    compare.sceneLoaded();
    review.setRoot(root);
    $("empty").hidden = !new THREE.Box3().setFromObject(root).isEmpty();
    return true;
  } catch (error) {
    console.warn("Angelo web preview: the scene did not load", error);
    if (!content) {
      $("empty").hidden = false;
      if (latest && latest.status !== "parked") {
        status("down", text.empty || "No scene loaded yet");
      }
    }
    return false;
  } finally {
    loading = false;
    $("loading").classList.remove("on");
    if (pending) { pending = false; loadScene(); }
  }
}

function dispose(root) {
  root.traverse((node) => {
    if (!node.isMesh) return;
    node.geometry.dispose();
    for (const material of new Set([].concat(node.material, node.userData.angeloStandIn || []))) {
      for (const value of Object.values(material)) if (value && value.isTexture) value.dispose();
      material.dispose();
    }
  });
}

function number(value) {
  return new Intl.NumberFormat(document.documentElement.lang || undefined).format(value);
}

function bytes(value) {
  const units = ["B", "KB", "MB", "GB"];
  let index = 0;
  while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
  return (index ? value.toFixed(1) : String(value)) + " " + units[index];
}

function status(kind, label) {
  const node = $("status");
  node.className = "eyebrow " + kind;
  node.textContent = label;
  panel.status(kind);   // The hidden column's button keeps the live state's dot.
}

function show(report) {
  text = report.strings || text;
  panel.text(text);
  if (report.lang) document.documentElement.lang = report.lang;
  document.title = "Angelo · " + (text.title || "Web Preview");
  $("title").textContent = text.title || "";
  for (const [id, key] of [["budget-title", "budget"], ["carry-title", "carry"], ["settings-title", "settings"],
    ["l-download", "download"], ["l-triangles", "triangles"], ["l-draw", "draw_calls"], ["l-textures", "textures"],
    ["disclaimer", "disclaimer"], ["light-world", "light_world"], ["light-studio", "light_studio"],
    ["background", "background"], ["compare", "compare"], ["mode-wipe", "wipe"], ["mode-difference", "difference"],
    ["compare-done", "compare_done"], ["angelo-side", "angelo_side"], ["web-side", "web_side"]])
    $(id).textContent = text[key] || "";
  $("empty").textContent = text.empty || "";
  framing.setText(text);
  const caps = report.capabilities || {};
  const hideCompare = caps.compare === false;
  const hidePins = caps.pins === false;
  const hideDiff = caps.diff === false;
  $("compare").hidden = hideCompare;
  $("compare-tools").hidden = hideCompare;
  $("pin-mode").hidden = hidePins;
  $("diff-toggle").hidden = hideDiff;
  const pinsSection = document.querySelector(".review-pins");
  if (pinsSection) pinsSection.hidden = hidePins && hideDiff;
  if (report.status === "failed") { status("down", text.failed || ""); return; }
  const budget = report.budget || {};
  $("v-download").textContent = budget.bytes != null ? bytes(budget.bytes) : "–";
  $("v-triangles").textContent = budget.triangles != null ? number(budget.triangles) : "–";
  $("v-draw").textContent = budget.draw_calls != null ? number(budget.draw_calls) : "–";
  $("v-textures").textContent = budget.textures ? number(budget.textures.count) + " · " + bytes(budget.textures.bytes) : "–";
  const merged = (report.merged || {}).objects || 0;
  $("merged").hidden = !merged;
  $("merged").textContent = (text.merged || "") + ": " + number(merged);
  const list = $("findings");
  list.replaceChildren();
  for (const item of report.findings || []) {
    const row = document.createElement("li");
    row.className = item.severity;
    const message = document.createElement("span");
    message.className = "msg";
    message.textContent = item.message;
    const fix = document.createElement("span");
    fix.className = "fix";
    const label = document.createElement("b");
    label.textContent = (text.fix || "") + " ";
    fix.append(label, item.fix);
    row.append(message, fix);
    list.append(row);
  }
  if (!list.children.length) {
    const row = document.createElement("li");
    row.className = "clear";
    row.textContent = text.none || "";
    list.append(row);
  }
  chips(report);
  settled(report);
}

const TONES = { AgXToneMapping: "AgX", NeutralToneMapping: "Khronos PBR Neutral", ACESFilmicToneMapping: "ACES Filmic",
  LinearToneMapping: "Linear" };

function chips(report) {
  // The export's settings, and the look it carries: tone mapping, exposure and how the World travels.
  const settings = report.settings || {};
  const tone = settings.look || {};
  const world = settings.environment || {};
  const size = world.width ? world.width + " × " + world.height : "";
  const worlds = { COLOR: text.world_color, IMAGE: (text.world_hdri || "").replace("{size}", size),
    BAKE: (text.world_baked || "").replace("{size}", size), NONE: text.world_none };
  const shown = world.status === "pending" ? text.world_pending : worlds[world.kind];
  $("chips").replaceChildren(...[[text.meshes, settings.meshes], [text.images, settings.textures],
    [text.tone, TONES[tone.tone_mapping] && TONES[tone.tone_mapping] + (tone.output === "srgb-linear" ? " · linear" : "")],
    [text.exposure, tone.exposure !== undefined && tone.exposure !== 1 ? number(tone.exposure) : ""],
    [text.world, shown]]
    .filter(([, value]) => value).map(([label, value]) => {
      const chip = document.createElement("span");
      chip.textContent = label + " · " + value;
      return chip;
    }));
  lookbar();
}

function settled(report) {
  // The state of the export shown: live, sleeping/parked, waking, or down when it failed.
  if (report.status === "failed") { status("down", text.failed || ""); return; }
  if (report.status === "parked") { status("busy", text.parked || "Sleeping · Scene saved"); return; }
  if (report.status === "waking") { status("busy", text.waking || "Restoring scene..."); return; }
  const when = new Date((report.updated || Date.now() / 1000) * 1000)
    .toLocaleTimeString(document.documentElement.lang || undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  status("live", (text.live || "") + " · " + (text.updated || "{time}").replace("{time}", when));
}

function applyMaterialParams(entries) {
  // Live Link v2: patch Three.js MeshPhysicalMaterial / MeshStandardMaterial uniforms directly in place.
  if (!content || !Array.isArray(entries) || !entries.length) return;
  const byKey = new Map();
  for (const item of entries) {
    if (!item || !item.properties) continue;
    if (item.uid) byKey.set(String(item.uid), item.properties);
    if (item.material) byKey.set(String(item.material), item.properties);
  }
  if (!byKey.size) return;
  content.traverse((node) => {
    if (!node.isMesh || !node.material) return;
    for (const mat of [].concat(node.material)) {
      const uid = mat.userData && mat.userData.angelo_material && mat.userData.angelo_material.uid;
      const props = (uid && byKey.get(String(uid))) || (mat.name && byKey.get(String(mat.name)));
      if (!props) continue;
      if (Array.isArray(props.color) && props.color.length >= 3 && mat.color)
        mat.color.setRGB(props.color[0], props.color[1], props.color[2]);
      if (Array.isArray(props.emissive) && props.emissive.length >= 3 && mat.emissive)
        mat.emissive.setRGB(props.emissive[0], props.emissive[1], props.emissive[2]);
      if (Array.isArray(props.sheenColor) && props.sheenColor.length >= 3 && mat.sheenColor)
        mat.sheenColor.setRGB(props.sheenColor[0], props.sheenColor[1], props.sheenColor[2]);
      for (const k of ["roughness", "metalness", "ior", "specularIntensity", "clearcoat", "clearcoatRoughness",
                       "sheen", "sheenRoughness", "transmission", "anisotropy", "iridescence", "iridescenceIOR",
                       "emissiveIntensity", "opacity"]) {
        if (props[k] !== undefined && k in mat) mat[k] = props[k];
      }
      if (Array.isArray(props.iridescenceThicknessRange) && "iridescenceThicknessRange" in mat)
        mat.iridescenceThicknessRange = props.iridescenceThicknessRange;
      if (props.opacity !== undefined) mat.transparent = props.opacity < 0.999;
      mat.needsUpdate = true;
    }
  });
}

function applyShaders(report) {
  // Web shaders swap in over the stand-ins; their compile status goes back to Angelo.
  if (!content) return;
  if (report && Array.isArray(report.material_params)) applyMaterialParams(report.material_params);
  const statuses = shaders.apply(content, report);
  fetch("feedback", { method: "POST", headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ version: report.version, shaders: statuses, look: look.report() }) })
    .catch(() => {});
}

async function capture() {
  // A picture of the canvas as drawn now, for Angelo's agent (never stored by the page). A canvas with no size (a
  // hidden tab) sends nothing; Angelo then says the page drew nothing.
  if (!canvas.width || !canvas.height) return;
  renderer.render(scene, camera);
  const scale = Math.min(1, CAPTURE_SIDE / Math.max(canvas.width, canvas.height));
  const copy = document.createElement("canvas");
  copy.width = Math.max(1, Math.round(canvas.width * scale));
  copy.height = Math.max(1, Math.round(canvas.height * scale));
  const context = copy.getContext("2d");
  context.fillStyle = getComputedStyle(document.body).backgroundColor;
  context.fillRect(0, 0, copy.width, copy.height);
  context.drawImage(canvas, 0, 0, copy.width, copy.height);
  const blob = await new Promise((done) => copy.toBlob(done, "image/png"));
  if (blob) fetch("capture", { method: "POST", headers: { "Content-Type": "image/png" }, body: blob }).catch(() => {});
}

async function refresh() {
  const response = await fetch("report.json", { cache: "no-store" });
  const report = await response.json();
  if (report.status === "parked" && events) {
    events.close();
    events = null;
  }
  if (report.version === version && latest && latest.status === report.status) {
    settled(latest);
    return;
  }
  const hadScene = version >= 0;
  version = report.version;
  latest = report;
  show(report);
  if (report.status === "failed" && hadScene) return;
  if (report.scene_version !== undefined && report.scene_version === sceneVersion && content) {
    applyShaders(report);   // A uniform edit or a shader file save: no new export to load.
    return;
  }
  sceneVersion = report.scene_version;
  const loaded = await loadScene();
  if (loaded) settled(report);
}

let events = null;
function connectEvents() {
  if (events || (latest && latest.status === "parked")) return;
  events = new EventSource("events");
  events.addEventListener("version", (event) => {
    if (Number(event.data) !== version) status("busy", text.updating || "");
    refresh();
  });
  events.addEventListener("capture", () => { capture(); });
  events.addEventListener("viewport", () => { compare.arrived(); });
  events.addEventListener("focus", () => { framing.focused(); });
  events.addEventListener("parked", () => {
    if (events) { events.close(); events = null; }
    status("busy", text.parked || "Sleeping · Scene saved");
  });
  events.addEventListener("closed", () => {
    status("down", text.offline || "");
    if (events) { events.close(); events = null; }
  });
  events.onerror = () => {
    if (latest && latest.status === "parked") {
      if (events) { events.close(); events = null; }
      return;
    }
    status("down", text.offline || "");
  };
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden && events) {
    events.close();
    events = null;
  } else if (!document.hidden && (!latest || latest.status !== "parked")) {
    connectEvents();
    refresh();
  }
});
connectEvents();

renderer.setAnimationLoop(() => {
  timer.update();
  if (mixer) mixer.update(timer.getDelta());
  shaders.tick(timer.getElapsed(), canvas.width, canvas.height, content);
  controls.update();
  review.tick();
  renderer.render(scene, camera);
});
resize();
refresh();
