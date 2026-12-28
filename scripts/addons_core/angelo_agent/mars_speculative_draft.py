# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-12 (SPECULATIVE-3D): Tiered local/fast 3D blueprint expander, deterministic parametric engine, & RLVR scorer (NO_NUMPY_OK).

Pure stdlib + Angelo spec/APVM modules (zero ``bpy``), 100% cross-platform parity across macOS
(MLX/Ollama/llama.cpp), Windows, and Linux (llama.cpp/Ollama/vLLM/TensorRT-LLM) with zero-cost
deterministic Mars-APVM fallback and closed-loop RLVR trajectory scoring.
"""

from concurrent.futures import ThreadPoolExecutor
import http.client, inspect, json, os, platform, re, socket, time, urllib.parse
from pathlib import Path
from . import apvm_lite, headless_fast_path, perf_flags, scene_binding, tool_specs

_MAX_PROBE_TIMEOUT_MS, _DEFAULT_PROBE_TIMEOUT_MS, _DEFAULT_HTTP_TIMEOUT_S = 145, 110, 15.0
_SYNTH_SCENE_HANDLE = "scn:00000000000000000000000000000001:1"
_DEFAULT_LOCAL_CANDIDATES = (
    ("ollama", "http://127.0.0.1:11434", ("/v1/models", "/api/tags")),
    ("vllm_or_trtllm", "http://127.0.0.1:8000", ("/v1/models",)),
    ("llamacpp_or_mlx", "http://127.0.0.1:8080", ("/v1/models",)),
    ("lmstudio", "http://127.0.0.1:1234", ("/v1/models",)),
)
_APPLE_LOCAL_SERVERS = (
    ("mlx_lm", "http://127.0.0.1:8080", ("/v1/models",), "APPLE_SILICON_MLX"),
    ("ollama", "http://127.0.0.1:11434", ("/api/tags", "/v1/models"), "APPLE_SILICON_METAL"),
    ("llama_cpp", "http://127.0.0.1:8081", ("/v1/models",), "APPLE_SILICON_METAL"),
)
_GPU_LOCAL_SERVERS = (
    ("llama_cpp", "http://127.0.0.1:8080", ("/v1/models",), "CUDA_ROCM_VULKAN"),
    ("llama_cpp", "http://127.0.0.1:8081", ("/v1/models",), "CUDA_ROCM_VULKAN"),
    ("ollama", "http://127.0.0.1:11434", ("/api/tags", "/v1/models"), "CUDA_ROCM_VULKAN"),
    ("vllm", "http://127.0.0.1:8000", ("/v1/models",), "CUDA_ROCM_VULKAN"),
)
_NON_PROXY_SCENE_KINDS = frozenset((
    "camera_create", "light_create", "world_configure", "property_set",
    "treegen_studio", "anime_character_base", "anime_eye_kit", "anime_hair_style", "anime_garment_fit",
))
_FENCE_RE = re.compile(r"```(?:python|py|apvm)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_SYSTEM_PROMPT = (
    "You are Angelo's fast 3D APVM-Lite zone expander. Output ONLY valid, runnable APVM-Lite "
    "Python code (no markdown explanation). Use box(), cyl(), cone(), sphere(), torus(), plane(), "
    "gear(), lathe(), arch(), stair(), radial_tile(), solid(), grove(), vine(), anime_hero(), "
    "auto_camera(), mat(), .duplicate(), and stay strictly inside the zone's declared 3D bounds."
)


def _norm_platform(name=None):
    raw = str(platform.system() if name is None else name).strip().lower()
    return "windows" if raw in ("win32", "windows") else raw


def _recommended_engines(plat=None, arch=None):
    p, a = _norm_platform(plat), str(platform.machine() if arch is None else arch).strip().lower()
    return ["mlx", "ollama", "llama.cpp", "lmstudio"] if (p == "darwin" and a in ("arm64", "aarch64")) else ["vllm", "tensorrt-llm", "llama.cpp", "ollama", "lmstudio"]


def _probe_one_endpoint(name, base_url, paths, timeout_s):
    t0, parsed = time.perf_counter(), urllib.parse.urlparse(base_url)
    host, port, use_https = parsed.hostname or "127.0.0.1", parsed.port or (443 if parsed.scheme == "https" else 80), parsed.scheme == "https"
    rec = {"name": name, "url": base_url.rstrip("/"), "available": False, "models": [], "latency_ms": 0.0, "error": None}
    try:
        sock = socket.create_connection((host, port), timeout=timeout_s); sock.close()
    except OSError as exc:
        rec["latency_ms"], rec["error"] = round((time.perf_counter() - t0) * 1000.0, 3), type(exc).__name__; return rec

    rem = max(0.015, timeout_s - (time.perf_counter() - t0))
    for path in paths:
        conn = None
        try:
            conn = (http.client.HTTPSConnection if use_https else http.client.HTTPConnection)(host, port, timeout=rem)
            conn.request("GET", path, headers={"Accept": "application/json"})
            resp = conn.getresponse(); body = resp.read(32768)
            if 200 <= resp.status < 300:
                models = []
                try:
                    data = json.loads(body.decode("utf-8", errors="replace"))
                    if isinstance(data, dict):
                        models.extend(str(it["id"]) for it in (data.get("data") or ()) if isinstance(it, dict) and it.get("id"))
                        models.extend(str(it["name"]) for it in (data.get("models") or ()) if isinstance(it, dict) and it.get("name"))
                except ValueError: pass
                rec.update(available=True, models=models[:16], probe_path=path, error=None); break
            rec["error"] = f"HTTP_{resp.status}"
        except OSError as exc: rec["error"] = type(exc).__name__
        finally:
            if conn is not None:
                try: conn.close()
                except OSError: pass
    rec["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
    return rec


def discover_local_draft_backend(environ=None, timeout_s=0.15, *, probe_local=False, platform_name=None, arch_name=None):
    """Discover explicit or local-hardware OpenAI-compatible draft LLM server across macOS/Win/Linux."""
    t0, env = time.perf_counter(), (os.environ if environ is None else environ)
    plat, arch = _norm_platform(platform_name), str(platform.machine() if arch_name is None else arch_name).strip().lower()
    is_apple_si = plat == "darwin" and arch in ("arm64", "aarch64")
    hw_dflt = "APPLE_SILICON_MLX" if is_apple_si else ("CUDA_ROCM_VULKAN" if plat in ("linux", "windows") else "CPU")
    ts = max(0.015, min(float(timeout_s), 2.0))
    exp_model = str(env.get("ANGELO_DRAFT_LLM_MODEL") or env.get("ANGELO_LOCAL_DRAFT_MODEL") or "").strip()
    exp_url = str(env.get("ANGELO_DRAFT_LLM_URL") or env.get("ANGELO_LOCAL_DRAFT_URL") or "").strip()

    if exp_url and perf_flags.mars_speculative_3d(env):
        rec = _probe_one_endpoint("configured", exp_url.rstrip("/"), ("/v1/models", "/api/tags"), ts)
        if rec["available"]:
            return {"available": True, "provider": "configured", "endpoint": rec["url"],
                    "model": exp_model or (rec["models"][0] if rec["models"] else "default"),
                    "hardware_accel": hw_dflt, "platform": plat, "arch": arch, "probe_ms": round((time.perf_counter() - t0) * 1000.0, 3)}

    do_probe = bool(probe_local) or str(env.get("ANGELO_MARS_LOCAL_PROBE") or "").strip().lower() in ("1", "true", "yes", "on")
    if do_probe and perf_flags.mars_speculative_3d(env):
        cands = _APPLE_LOCAL_SERVERS if is_apple_si else _GPU_LOCAL_SERVERS
        with ThreadPoolExecutor(max_workers=min(len(cands), 4)) as pool:
            futs = [(prov, hw, pool.submit(_probe_one_endpoint, prov, url, paths, ts)) for prov, url, paths, hw in cands]
            for prov, hw, fut in futs:
                rec = fut.result()
                if rec["available"]:
                    return {"available": True, "provider": prov, "endpoint": rec["url"],
                            "model": exp_model or (rec["models"][0] if rec["models"] else "default"),
                            "hardware_accel": hw, "platform": plat, "arch": arch, "probe_ms": round((time.perf_counter() - t0) * 1000.0, 3)}
    return {"available": False, "provider": None, "endpoint": None, "model": None,
            "hardware_accel": hw_dflt, "platform": plat, "arch": arch, "probe_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def detect_draft_backends(environ=None, *, timeout_ms=_DEFAULT_PROBE_TIMEOUT_MS, probe_defaults=True):
    """Probe available cross-platform OpenAI-compatible local/fast draft backends (strict <150ms)."""
    t0, env = time.perf_counter(), (os.environ if environ is None else environ)
    enabled = perf_flags.mars_speculative_3d(env)
    timeout_s = max(0.015, min(float(timeout_ms), float(_MAX_PROBE_TIMEOUT_MS)) / 1000.0)
    cands, custom = [], str(env.get("ANGELO_DRAFT_LLM_URL") or env.get("ANGELO_LOCAL_DRAFT_URL") or "").strip()
    if custom: cands.append(("configured", custom.rstrip("/"), ("/v1/models", "/api/tags")))
    if probe_defaults:
        seen = {c[1] for c in cands}
        cands.extend((n, u, p) for n, u, p in _DEFAULT_LOCAL_CANDIDATES if u.rstrip("/") not in seen)
    results = []
    if enabled and cands:
        with ThreadPoolExecutor(max_workers=min(len(cands), 5)) as pool:
            results = [f.result() for f in [pool.submit(_probe_one_endpoint, n, u, p, timeout_s) for n, u, p in cands]]
    avail = [r for r in results if r["available"]]
    return {"enabled": enabled, "ready": bool(avail), "platform": _norm_platform(), "arch": platform.machine().lower(),
            "recommended_engines": _recommended_engines(), "active_backend": avail[0] if avail else None,
            "backends": results, "probe_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def _strip_code_fences(text):
    if not isinstance(text, str): return ""
    m = _FENCE_RE.search(text)
    return (m.group(1) if m else text).strip()


def make_openai_draft_backend(base_url, *, model=None, api_key=None, timeout_s=_DEFAULT_HTTP_TIMEOUT_S, grammar_constrained=True, environ=None):
    """Build a cross-platform OpenAI-compatible ``/v1/chat/completions`` draft generator callable."""
    parsed = urllib.parse.urlparse(base_url.rstrip("/"))
    host, port, use_https = parsed.hostname or "127.0.0.1", parsed.port or (443 if parsed.scheme == "https" else 80), parsed.scheme == "https"
    bp = parsed.path.rstrip("/")
    endpoint = bp if bp.endswith("/chat/completions") else f"{bp}/v1/chat/completions"
    from . import jupiter_auto_wiring as _jaw
    gbnf = _jaw.build_apvm_grammar_constraint(environ=environ) if grammar_constrained else None

    def _call(zone, feedback=None):
        msg = [f"Zone: {zone.get('zone', 'zone')}", f"Spec: {zone.get('spec', '')}"]
        if zone.get("bounds") is not None: msg.append(f"Bounds: {json.dumps(zone['bounds'])}")
        if feedback: msg.append(f"Previous draft failed deterministic validation. Fix these exact errors:\n{feedback}")
        payload = {"model": model or "default", "temperature": 0.1,
                   "messages": [{"role": "system", "content": _SYSTEM_PROMPT}, {"role": "user", "content": "\n".join(msg)}]}
        if gbnf: payload["grammar"] = gbnf
        headers = {"Content-Type": "application/json", "Accept": "application/json", **({"Authorization": f"Bearer {api_key}"} if api_key else {})}
        for attempt_g in ((True, False) if gbnf else (False,)):
            body = json.dumps(payload if attempt_g else {k: v for k, v in payload.items() if k != "grammar"}).encode("utf-8")
            conn = (http.client.HTTPSConnection if use_https else http.client.HTTPConnection)(host, port, timeout=float(timeout_s))
            try:
                conn.request("POST", endpoint, body=body, headers=headers)
                resp = conn.getresponse(); raw = resp.read(262144).decode("utf-8", errors="replace")
                if 200 <= resp.status < 300: return _strip_code_fences(json.loads(raw)["choices"][0]["message"]["content"])
                if attempt_g and resp.status in (400, 422): continue
                raise RuntimeError(f"Draft endpoint HTTP {resp.status}: {raw[:200]}")
            finally: conn.close()
    return _call


def _parse_bounds(raw):
    if isinstance(raw, dict):
        if "min" in raw and "max" in raw and len(raw["min"]) == 3 and len(raw["max"]) == 3:
            return ([float(v) for v in raw["min"]], [float(v) for v in raw["max"]])
        if all(k in raw and len(raw[k]) == 2 for k in ("x", "y", "z")):
            return ([float(raw["x"][0]), float(raw["y"][0]), float(raw["z"][0])], [float(raw["x"][1]), float(raw["y"][1]), float(raw["z"][1])])
    if isinstance(raw, (list, tuple)):
        if len(raw) == 6: return ([float(raw[0]), float(raw[1]), float(raw[2])], [float(raw[3]), float(raw[4]), float(raw[5])])
        if len(raw) == 2 and isinstance(raw[0], (list, tuple)) and len(raw[0]) == 3 and len(raw[1]) == 3:
            return ([float(v) for v in raw[0]], [float(v) for v in raw[1]])
    return None


def _builtin_parametric_expand(zone, feedback=None, attempt=0):
    """Zero-cost (<1ms) deterministic v4.0.0 Mars-APVM archetype expander for all studio domains."""
    zname = str((zone.get("zone") or zone.get("name") or "zone") if isinstance(zone, dict) else zone)
    desc = f"{zone.get('archetype', '') if isinstance(zone, dict) else ''} {zname} {zone.get('spec', '') if isinstance(zone, dict) else ''}".lower()
    pfx = re.sub(r"[^A-Za-z0-9_]", "_", zname).strip("_")[:14] or "Zone"
    if not pfx[0].isalpha(): pfx = "Z_" + pfx[:12]
    lo, hi = _parse_bounds(zone.get("bounds") if isinstance(zone, dict) else None) or ([-3.0, -3.0, 0.0], [3.0, 3.0, 4.0])
    cx, cy, z0 = round(0.5 * (lo[0] + hi[0]), 4), round(0.5 * (lo[1] + hi[1]), 4), round(lo[2], 4)
    dx, dy, dz = max(1.0, hi[0] - lo[0]), max(1.0, hi[1] - lo[1]), max(1.0, hi[2] - lo[2])
    span = min(dx, dy)

    if any(k in desc for k in ("lookdev", "camera", "lighting", "sky", "render")):
        elev = 18.0 if ("sunset" in desc or "golden" in desc) else 26.0
        return (f'auto_camera("{pfx}_Cam", {{"min": [{round(lo[0],3)}, {round(lo[1],3)}, {z0}], '
                f'"max": [{round(hi[0],3)}, {round(hi[1],3)}, {round(hi[2],3)}]}}, rule="THIRDS", lens_mm=45.0)\n'
                f'sky(elevation_deg={elev}, rotation_deg=45.0, strength=0.22)\ncycles(samples=48, device="GPU", resolution=(1024, 768))\n')
    if any(k in desc for k in ("character", "hero", "anime", "avatar")):
        hm = round(max(1.2, min(dz * 0.85, 1.68)), 3)
        return (f'hero = anime_hero(style="GENSHIN_TALL", body_type="FEMALE", height_m={hm}, pose="A_POSE", name="{pfx}_Hero", at=({cx}, {cy}, {z0}))\n'
                f'anime_eyes(hero)\nanime_hair(hero)\nanime_garment(hero, preset="TUNIC_TOP")\n')
    if any(k in desc for k in ("botanical", "forest", "grove", "foliage", "garden", "vine")):
        m_xy, tr_r = round(min(0.45, span * 0.14), 3), round(min(0.22, span * 0.06), 3)
        vh, vr = round(min(dz * 0.65, 2.0), 3), round(min(span * 0.12, 0.42), 3)
        obs = f"(({round(cx - vr, 3)}, {round(cy - vr, 3)}, {z0}), ({round(cx + vr, 3)}, {round(cy + vr, 3)}, {round(z0 + vh, 3)}))"
        gb = f"(({round(lo[0] + m_xy, 3)}, {round(lo[1] + m_xy, 3)}, {z0}), ({round(hi[0] - m_xy, 3)}, {round(hi[1] - m_xy, 3)}, {z0}))"
        h_lo, h_hi, sp = round(max(1.2, min(dz * 0.55, 3.2)), 3), round(max(1.6, min(dz * 0.85, 4.6)), 3), round(max(tr_r * 2.4, min(span * 0.28, 2.0)), 3)
        return (f'grove("English Oak", count=4, bounds={gb}, obstacles=[{obs}], max_prototypes=2, detail="PROXY", '
                f'height_range=({h_lo}, {h_hi}), min_spacing={sp}, trunk_clearance={tr_r}, seed=7, name_prefix="{pfx}_Oak")\n'
                f'vine({obs}, strands=3, wraps=1.5, leaf_count=8, name="{pfx}_Vine")\n')
    no_sdf = bool(feedback and "numpy" in str(feedback).lower())
    if any(k in desc for k in ("clockwork", "gear", "mechanical", "astrolabe", "orrery", "cog")):
        rp, hp = round(min(span * 0.18, 0.48), 3), round(min(dz * 0.28, 0.70), 3)
        mod = round(max(0.012, min(span * 0.015, dz * 0.018, 0.040)), 4)
        cd, zg = round(mod * 14.0, 4), round(z0 + hp + 0.06, 4)
        rt, cr = round(min(span * 0.21, dz * 0.20, 0.54), 3), round(min(span * 0.085, dz * 0.095, 0.22), 3)
        mr = round(max(0.018, rt * 0.09), 3)
        zt = round(min(hi[2] - rt - mr - 0.05, z0 + hp + rt + 0.12), 4)
        cradle = (f'box("{pfx}_Cradle", ({round(cr*2.0,3)}, {round(cr*1.1,3)}, {round(cr*0.7,3)}), at=({cx}, {cy}, {round(z0 + hp + cr*0.45,3)}), mat=steel)\n' if no_sdf
                  else f'solid("{pfx}_Cradle", smooth_union(sdf_box(({round(cr*2.0,3)}, {round(cr*1.1,3)}, {round(cr*0.7,3)})), sdf_cyl({round(cr*0.5,3)}, {round(cr*1.0,3)}), k={round(cr*0.16,3)}), resolution=14, at=({cx}, {cy}, {round(z0 + hp + cr*0.45,3)}), mat=steel)\n')
        return (f'brass = mat("{pfx}_Brass", color="#D4A64A", rough=0.24, metal=0.92)\nsteel = mat("{pfx}_Steel", color="#8B96A4", rough=0.30, metal=0.88)\n'
                f'lathe("{pfx}_Pedestal", [({rp}, 0.0), ({round(rp*0.62,3)}, {round(hp*0.55,3)}), ({round(rp*0.80,3)}, {hp})], segs=18, at=({cx}, {cy}, {z0}), mat=steel)\n'
                f'gear("{pfx}_DriveGear", teeth=16, module={mod}, thickness=0.045, bore_r={round(mod*1.8,4)}, at=({round(cx - cd*0.45,4)}, {cy}, {zg}), mat=brass)\n'
                f'gear("{pfx}_PinionGear", teeth=12, module={mod}, thickness=0.045, bore_r={round(mod*1.4,4)}, at=({round(cx + cd*0.55,4)}, {cy}, {zg}), mat=steel)\n'
                f'torus("{pfx}_AstrolabeRing", major={rt}, minor={mr}, major_segs=32, minor_segs=10, at=({cx}, {cy}, {zt}), rot_deg=(28.0, 14.0, 0.0), mat=brass)\n' + cradle)
    if any(k in desc for k in ("arch", "courtyard", "architecture", "plaza", "temple", "hall", "colonnade", "gate")):
        aw, ah, ad = round(min(dx * 0.56, 2.6), 3), round(min(dz * 0.72, 3.0), 3), round(min(dy * 0.16, 0.50), 3)
        at_w, rr = round(max(0.10, min(aw * 0.16, ah * 0.20, 0.30)), 3), round(min(span * 0.25, 2.0), 3)
        sw, srun, srise, sr = round(min(dx * 0.36, 1.8), 3), round(min(dy * 0.065, 0.26), 3), round(min(dz * 0.09, 0.15), 3), round(max(0.08, min(span * 0.075, dz * 0.12, 0.30)), 3)
        keystone = (f'box("{pfx}_Keystone", ({round(sr*1.8,3)}, {round(sr*1.8,3)}, {round(sr*1.2,3)}), at=({cx}, {cy}, {round(z0 + sr*0.65,3)}), mat=trim)\n' if no_sdf
                    else f'solid("{pfx}_Keystone", smooth_union(sdf_box(({round(sr*1.8,3)}, {round(sr*1.8,3)}, {round(sr*1.2,3)})), sdf_sphere({round(sr*0.85,3)}, at=(0.0, 0.0, {round(sr*0.5,3)})), k={round(sr*0.2,3)}), resolution=14, at=({cx}, {cy}, {round(z0 + sr*0.95,3)}), mat=trim)\n')
        return (f'stone = mat("{pfx}_Stone", color="#CFC6B5", rough=0.76, metal=0.0)\ntrim = mat("{pfx}_Trim", color="#C49A48", rough=0.32, metal=0.82)\n'
                f'plane("{pfx}_Floor", size=({round(dx*0.88,3)}, {round(dy*0.88,3)}), at=({cx}, {cy}, {z0}), mat=stone)\n'
                f'radial_tile("{pfx}_Medallion", radius={rr}, rings=2, sectors=12, thickness=0.04, at=({cx}, {cy}, {z0}), mat=trim)\n'
                f'arch("{pfx}_Arch", width={aw}, height={ah}, depth={ad}, thickness={at_w}, segs=12, at=({cx}, {round(cy + dy*0.24,3)}, {z0}), mat=stone)\n'
                f'stair("{pfx}_Stair", steps=4, width={sw}, rise={srise}, run={srun}, at=({cx}, {round(cy - dy*0.36,3)}, {z0}), mat=stone)\n' + keystone)
    bw, bh, ch = round(min(span * 0.42, 1.4), 3), round(min(dz * 0.16, 0.32), 3), round(min(dz * 0.50, 1.4), 3)
    return (f'm = mat("{pfx}_Mat", color="#C5BEB0", rough=0.65, metal=0.1)\n'
            f'box("{pfx}_Plinth", ({bw}, {bw}, {bh}), at=({cx}, {cy}, {round(z0 + bh*0.5,3)}), mat=m)\n'
            f'cyl("{pfx}_Core", r={round(bw*0.28,3)}, h={ch}, segs=20, at=({cx}, {cy}, {round(z0 + bh + ch*0.5,3)}), mat=m)\n')


def _prep_schema_check(call_dict, has_scn):
    if has_scn: return call_dict
    ops, needs = [], False
    for op in call_dict.get("operations") or ():
        if op.get("target") is None and scene_binding.scene_only(op): ops.append({**op, "target": _SYNTH_SCENE_HANDLE}); needs = True
        else: ops.append(op)
    if not needs: return call_dict
    return {**call_dict, "operations": ops, "write_set": list(call_dict.get("write_set") or ()) + [{"handle": _SYNTH_SCENE_HANDLE, "revision": "rev_1"}]}


def verify_draft_script(script, *, zone_spec=None, base_args=None, environ=None):
    """Run Angelo's deterministic 3-stage Oracle Gate: APVM compile + tool_specs + proxy AABB/grounding."""
    zone, cleaned = (zone_spec if isinstance(zone_spec, dict) else {}), _strip_code_fences(script)
    if not cleaned:
        return {"ok": False, "errors": ["Empty draft script"], "program": None, "meta": None, "proxy_summary": None, "op_count": 0}
    try: prog, meta = apvm_lite.compile_script_with_meta(cleaned, base_args=base_args, optimize=True, environ=environ)
    except apvm_lite.ApvmError as exc:
        return {"ok": False, "errors": [f"APVM compile error: {exc}"], "program": None, "meta": None, "proxy_summary": None, "op_count": 0}

    errors, op_count, all_ops, has_scn = [], 0, [], apvm_lite._infer_scene_handle(base_args, None) is not None
    try:
        clean_prog, _ = headless_fast_path.extract_host_post_actions(prog)
        if "programs" in clean_prog:
            mode = clean_prog.get("mode", "APPLY")
            for chunk in clean_prog["programs"]:
                all_ops.extend(chunk["operations"])
                op_count += len(tool_specs.validate_call("angelo_scene_program", _prep_schema_check({"mode": mode, "operations": chunk["operations"]}, has_scn))["operations"])
        else:
            all_ops.extend(clean_prog.get("operations") or ())
            op_count = len(tool_specs.validate_call("angelo_scene_program", _prep_schema_check(clean_prog, has_scn))["operations"])
    except (ValueError, KeyError, TypeError) as exc:
        errors.append(f"Schema validation error: {exc}")

    proxy = (meta or {}).get("proxy_summary") if isinstance(meta, dict) else None
    has_non_proxy = any(op.get("kind") in _NON_PROXY_SCENE_KINDS for op in all_ops)
    if isinstance(proxy, dict):
        errors.extend(f"Proxy geometry warning: {w}" for w in (proxy.get("warnings") or ()))
        if proxy.get("object_count", 0) < 1 and (zone.get("require_geometry") is True or (zone.get("require_geometry", True) and not has_non_proxy)):
            errors.append("Proxy check: draft produced 0 geometric objects")
        sb, zbounds = proxy.get("scene_bounds"), _parse_bounds(zone.get("bounds"))
        btol, gtol = float(zone.get("bounds_tolerance", 0.05)), float(zone.get("ground_tolerance", 0.15))
        if isinstance(sb, dict):
            smin, smax = sb["min"], sb["max"]
            if zbounds is not None:
                zmin, zmax = zbounds
                for ax, label in enumerate(("X", "Y", "Z")):
                    if smin[ax] < zmin[ax] - btol: errors.append(f"Bounds violation: min {label}={smin[ax]:.3f} < zone min {zmin[ax]:.3f}")
                    if smax[ax] > zmax[ax] + btol: errors.append(f"Bounds violation: max {label}={smax[ax]:.3f} > zone max {zmax[ax]:.3f}")
                if zmin[2] <= 0.05 and zone.get("require_grounded", True) and not zone.get("floating", False) and abs(smin[2] - zmin[2]) > gtol:
                    errors.append(f"Grounding violation: min Z={smin[2]:.3f} deviates from floor Z={zmin[2]:.3f}")
            elif zone.get("require_grounded", False) and not zone.get("floating", False) and abs(smin[2]) > gtol:
                errors.append(f"Grounding violation: min Z={smin[2]:.3f} is not grounded at Z=0")
            elif smin[2] < -gtol and not zone.get("allow_below_ground", False):
                errors.append(f"Grounding violation: min Z={smin[2]:.3f} sinks below ground plane")
    return {"ok": not errors, "errors": errors, "program": prog if not errors else None, "meta": meta, "proxy_summary": proxy, "op_count": op_count}


def _invoke_backend(backend_fn, zone, feedback, attempt):
    try:
        params = list(inspect.signature(backend_fn).parameters.values())
        has_var = any(p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in params)
        pos_n = sum(1 for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD))
        kw_n = {p.name for p in params if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)}
    except (TypeError, ValueError): return backend_fn(zone, feedback)
    if has_var or ("attempt" in kw_n and "feedback" in kw_n): return backend_fn(zone, feedback=feedback, attempt=attempt)
    if pos_n >= 3: return backend_fn(zone, feedback, attempt)
    return backend_fn(zone, feedback) if (pos_n >= 2 or "feedback" in kw_n) else backend_fn(zone)


def _safe_fn_name(raw, idx):
    return f"zone_{idx}_{(re.sub(r'[^A-Za-z0-9_]', '_', str(raw or f'zone_{idx}')).strip('_').lower() or f'zone_{idx}')[:20]}"


class SpeculativeDraftOrchestrator:
    """Parallel 2-tier blueprint draft expander gated by Angelo's deterministic oracle."""

    def __init__(self, backend_fn=None, *, max_workers=4, max_retries=1, allow_builtin=True, environ=None):
        self._backend_fn, self.max_workers = backend_fn, max(1, int(max_workers))
        self.max_retries, self.allow_builtin, self._environ = max(0, int(max_retries)), bool(allow_builtin), environ

    def _resolve_backend(self, env):
        if self._backend_fn is not None:
            return self._backend_fn, {"name": "injected", "provider": "injected", "available": True}
        disc = discover_local_draft_backend(environ=env)
        if disc["available"] and disc["endpoint"]:
            api_key = str(env.get("ANGELO_DRAFT_LLM_API_KEY") or env.get("ANGELO_LOCAL_DRAFT_API_KEY") or "").strip() or None
            return make_openai_draft_backend(disc["endpoint"], model=disc["model"], api_key=api_key, environ=env), {
                "name": disc["provider"], "provider": disc["provider"], "url": disc["endpoint"],
                "models": [disc["model"]], "hardware_accel": disc["hardware_accel"], "available": True,
            }
        if self.allow_builtin:
            return _builtin_parametric_expand, {"name": "builtin_parametric", "provider": "builtin_parametric", "available": True, "hardware_accel": "DETERMINISTIC_CPU", "cost_usd": 0.0}
        return None, None

    def _expand_one(self, idx, raw_zone, backend_fn, base_args, env):
        zt0 = time.perf_counter()
        zone = dict(raw_zone) if isinstance(raw_zone, dict) else {"zone": f"zone_{idx}", "spec": str(raw_zone)}
        zname = str(zone.get("zone") or zone.get("name") or f"zone_{idx}"); zone["zone"] = zname
        feedback, prev_errors, last_script = None, [], ""
        for attempt in range(self.max_retries + 1):
            try:
                raw_out = _invoke_backend(backend_fn, zone, feedback, attempt)
                script = _strip_code_fences(raw_out if isinstance(raw_out, str) else str(raw_out or ""))
            except Exception as exc:
                err_msg = f"Draft backend error: {type(exc).__name__}: {exc}"
                prev_errors.append(err_msg); feedback = err_msg; continue
            last_script = script
            verdict = verify_draft_script(script, zone_spec=zone, base_args=base_args, environ=env)
            if verdict["ok"]:
                return {"zone": zname, "status": "repaired" if attempt > 0 else "accepted", "accepted": True, "repaired": attempt > 0,
                        "escalate_to_frontier": False, "attempts": attempt + 1, "script": script, "program": verdict["program"],
                        "meta": verdict["meta"], "proxy_summary": verdict["proxy_summary"], "op_count": verdict["op_count"],
                        "errors": [], "previous_errors": prev_errors, "draft_ms": round((time.perf_counter() - zt0) * 1000.0, 3)}
            prev_errors.extend(verdict["errors"]); feedback = "\n".join(verdict["errors"])
        return {"zone": zname, "status": "escalated", "accepted": False, "repaired": False, "escalate_to_frontier": True,
                "attempts": self.max_retries + 1, "script": None, "last_script": last_script, "program": None, "meta": None,
                "proxy_summary": None, "op_count": 0, "errors": prev_errors or ["Draft failed validation"],
                "previous_errors": prev_errors, "draft_ms": round((time.perf_counter() - zt0) * 1000.0, 3)}

    def expand_blueprint(self, blueprint, *, base_args=None, environ=None):
        """Expand all blueprint zones in parallel, gate via deterministic oracle, and return telemetry."""
        t0 = time.perf_counter()
        env = os.environ if (self._environ is None and environ is None) else (self._environ if environ is None else environ)
        zones = list(blueprint.get("zones") or ()) if isinstance(blueprint, dict) else list(blueprint or ())

        def _empty(enabled, bypassed, reason):
            esc = [{"zone": str((z.get("zone") if isinstance(z, dict) else None) or f"zone_{i}"), "status": "escalated",
                    "accepted": False, "repaired": False, "escalate_to_frontier": True, "attempts": 0, "script": None,
                    "program": None, "op_count": 0, "errors": [reason], "draft_ms": 0.0} for i, z in enumerate(zones)]
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            perf_flags.record_trace("mars_speculative_draft", ms, tool="mars_speculative_draft", extra={"enabled": enabled, "zones": len(zones)}, environ=env)
            return {"enabled": enabled, "bypassed": bypassed, "backend": None, "total_zones": len(zones), "accepted_count": 0,
                    "first_pass_accepted_count": 0, "repaired_count": 0, "escalated_count": len(esc), "accepted_pct": 0.0,
                    "accepted_zones": [], "escalated_zones": [r["zone"] for r in esc], "results": esc, "merged_script": "",
                    "draft_ms": ms, "sum_zone_ms": 0.0, "parallel_speedup_x": 1.0, "tokens_saved_est": 0}

        if not perf_flags.mars_speculative_3d(env): return _empty(False, True, "Disabled via ANGELO_MARS_SPECULATIVE_3D=0")
        backend_fn, backend_info = self._resolve_backend(env)
        if backend_fn is None or not zones: return _empty(True, False, "No local/fast draft backend available" if zones else "Empty blueprint")

        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(zones))) as pool:
            results = [f.result() for f in [pool.submit(self._expand_one, i, z, backend_fn, base_args, env) for i, z in enumerate(zones)]]

        accepted = [r for r in results if r["accepted"]]
        repaired, escalated = [r for r in accepted if r["repaired"]], [r for r in results if r["escalate_to_frontier"]]
        draft_ms, sum_ms = round((time.perf_counter() - t0) * 1000.0, 3), round(sum(r["draft_ms"] for r in results), 3)
        acc_pct = round(100.0 * len(accepted) / max(len(results), 1), 2)
        tok_est = sum(max(1, (len(r["script"]) + 3) // 4 + r["op_count"] * 18) for r in accepted)
        merged = "\n\n".join(
            f"def {_safe_fn_name(r['zone'], i)}():\n" + "\n".join(f"    {ln}" if ln.strip() else "" for ln in r["script"].splitlines()) + f"\n{_safe_fn_name(r['zone'], i)}()"
            for i, r in enumerate(accepted)
        ) + ("\n" if accepted else "")
        perf_flags.record_trace("mars_speculative_draft", draft_ms, tool="mars_speculative_draft",
                                extra={"zones": len(results), "accepted": len(accepted), "repaired": len(repaired),
                                       "escalated": len(escalated), "accepted_pct": acc_pct, "tokens_saved_est": tok_est}, environ=env)
        return {"enabled": True, "bypassed": False, "backend": backend_info, "total_zones": len(results),
                "accepted_count": len(accepted), "first_pass_accepted_count": len(accepted) - len(repaired),
                "repaired_count": len(repaired), "escalated_count": len(escalated), "accepted_pct": acc_pct,
                "accepted_zones": [r["zone"] for r in accepted], "escalated_zones": [r["zone"] for r in escalated],
                "results": results, "merged_script": merged, "draft_ms": draft_ms, "sum_zone_ms": sum_ms,
                "parallel_speedup_x": round(sum_ms / max(draft_ms, 0.001), 2), "tokens_saved_est": tok_est}


def score_rlvr_trajectory(blueprint, result, *, spatial_digest=None, output_jsonl=None):
    """Compute closed-loop RLVR reward in [0, 1] and optionally emit OpenAI/TRL-compatible JSONL."""
    res, rows = (result if isinstance(result, dict) else {}), list((result or {}).get("results") or ())
    total = max(int(res.get("total_zones", len(rows))), 0)
    accepted = int(res.get("accepted_count", sum(1 for r in rows if r.get("accepted"))))
    escalated = int(res.get("escalated_count", sum(1 for r in rows if r.get("escalate_to_frontier"))))
    r_compile = (0.30 * (accepted / total)) if total > 0 else 0.0
    r_zero_esc = 0.25 if (total > 0 and escalated == 0 and accepted == total) else 0.0
    clean_b = sum(1 for r in rows if r.get("accepted") and not any("bounds" in e.lower() or "warning" in e.lower() for e in (r.get("errors") or ())))
    r_bounds = (0.20 * (clean_b / total)) if total > 0 else 0.0
    if isinstance(spatial_digest, dict):
        r_oracle = (0.125 if int(spatial_digest.get("floating_count", 0)) == 0 else 0.0) + (0.125 if int(spatial_digest.get("overlap_count", 0)) == 0 else 0.0)
    else:
        g_ok = sum(1 for r in rows if r.get("accepted") and (not isinstance(r.get("proxy_summary"), dict) or (r["proxy_summary"].get("grounded") is not False and not r["proxy_summary"].get("warnings"))))
        r_oracle = (0.25 * (g_ok / total)) if total > 0 else 0.0
    comps = {"compile_ok": round(r_compile, 4), "zero_escalation": round(r_zero_esc, 4), "bounds_clean": round(r_bounds, 4), "oracle_grounded_clear": round(r_oracle, 4)}
    reward = round(min(1.0, max(0.0, sum(comps.values()))), 4)
    record = {
        "messages": [{"role": "system", "content": _SYSTEM_PROMPT},
                     {"role": "user", "content": json.dumps(blueprint, separators=(",", ":"), ensure_ascii=False)},
                     {"role": "assistant", "content": str(res.get("merged_script") or "")}],
        "reward": reward, "rewards": comps,
        "metadata": {"backend": (res.get("backend") or {}).get("provider") or (res.get("backend") or {}).get("name"),
                     "total_zones": total, "accepted_count": accepted, "escalated_count": escalated, "spatial_digest": spatial_digest, "ts": round(time.time(), 4)},
    }
    written = None
    if output_jsonl:
        p = Path(output_jsonl); p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh: fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        written = str(p)
    return {"reward": reward, "components": comps, "passed": reward >= 0.85, "record": record, "written_path": written}
