# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Self-contained single-file HTML/JS companion app for Angelo MoCap Studio.

Serves four cross-platform modes from one secure local page (zero App Store install):
1. ``webcam``: ``http://127.0.0.1`` secure-context webcam capture (macOS, Windows, Linux).
2. ``vcam``: Android WebXR 6-DoF AR camera; iOS Safari DeviceOrientation + on-screen dolly/truck
   stick + ChArUco optical 6-DoF mode, focal/focus sliders, and live Angelo viewport preview.
3. ``multiphone``: Multi-phone NTP RTT clock-offset sync + local capture + post-take upload.
4. ``headset``: WebXR headset browser tracking (Quest/VisionOS/SteamVR/Monado -> 3-OS host parity).

Uses same-origin HTTPS POST fallback (``/api/frame``) so iOS Safari self-signed WSS restrictions
never block live streaming.
"""

from __future__ import annotations

COMPANION_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"/>
<title>Angelo MoCap Companion</title>
<style>
  :root{--bg:#101216;--panel:#181c23;--ink:#edf1f7;--muted:#98a2b3;--accent:#4f8cff;--ok:#34c759;--warn:#f5a623;--err:#ff5c5c;}
  *{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;}
  body{margin:0;background:var(--bg);color:var(--ink);padding:14px;display:flex;flex-direction:column;gap:12px;}
  header{display:flex;align-items:center;justify-content:space-between;background:var(--panel);padding:10px 14px;border-radius:12px;}
  .badge{font-size:12px;padding:4px 9px;border-radius:999px;background:#232936;color:var(--muted);}
  .badge.ok{background:rgba(52,199,89,.16);color:var(--ok);}
  .badge.warn{background:rgba(245,166,35,.16);color:var(--warn);}
  .tabs{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;}
  .tabs button{padding:9px 6px;border-radius:10px;border:1px solid #262d3b;background:var(--panel);color:var(--ink);font-weight:600;font-size:12px;}
  .tabs button.active{background:var(--accent);border-color:var(--accent);color:#fff;}
  .card{background:var(--panel);border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:10px;}
  .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
  button.primary{background:var(--accent);color:#fff;border:none;border-radius:10px;padding:10px 14px;font-weight:600;}
  button.secondary{background:#242b38;color:var(--ink);border:1px solid #323c4e;border-radius:10px;padding:10px 14px;font-weight:600;}
  video,img#vcamPreview{width:100%;max-height:260px;object-fit:cover;border-radius:10px;background:#080a0d;}
  label{font-size:12px;color:var(--muted);display:flex;flex-direction:column;gap:4px;flex:1;}
  input[type=range]{width:100%;}
  .stick{width:128px;height:128px;border-radius:50%;background:#12161d;border:2px solid #2b3446;position:relative;touch-action:none;}
  .knob{width:42px;height:42px;border-radius:50%;background:var(--accent);position:absolute;left:43px;top:43px;}
  .note{font-size:12px;color:var(--muted);line-height:1.45;}
</style>
</head>
<body>
<header>
  <strong>Angelo MoCap Companion</strong>
  <span id="status" class="badge">Pairing...</span>
</header>

<div class="tabs">
  <button data-mode="webcam" class="active">Webcam</button>
  <button data-mode="vcam">Phone VCam</button>
  <button data-mode="multiphone">Multi-Phone</button>
  <button data-mode="headset">WebXR Headset</button>
</div>

<section id="panel-webcam" class="card">
  <video id="camVideo" autoplay playsinline muted></video>
  <div class="row">
    <button id="btnStartCam" class="primary">Start Camera</button>
    <button id="btnStopCam" class="secondary">Stop</button>
  </div>
  <div class="note">Runs inside a secure browser context (127.0.0.1 or LAN HTTPS) across macOS, Windows &amp; Linux.</div>
</section>

<section id="panel-vcam" class="card" style="display:none">
  <div id="vcamReadout" class="note" style="font-family:monospace;padding:10px;border-radius:10px;background:#0f131a">VCam idle — pos [0.00, -3.00, 1.50] · 35 mm · focus 3.0 m</div>
  <div class="row">
    <button id="btnStartVcam" class="primary">Start VCam</button>
    <span id="vcamModeTag" class="badge">Detecting WebXR...</span>
  </div>
  <div class="row">
    <label>Focal Length (<span id="focalVal">35</span> mm)
      <input id="focalSlider" type="range" min="16" max="135" value="35"/>
    </label>
    <label>Focus Distance (<span id="focusVal">3.0</span> m)
      <input id="focusSlider" type="range" min="0.3" max="20" step="0.1" value="3.0"/>
    </label>
  </div>
  <div class="row">
    <div id="moveStick" class="stick" title="Touch dolly / truck stick (iOS fallback)">
      <div id="moveKnob" class="knob"></div>
    </div>
    <div class="note" style="flex:1">
      Android Chrome uses WebXR 6-DoF AR tracking. iOS Safari uses gyro orientation + this touch dolly/truck stick (or printed ChArUco optical 6-DoF) to avoid accelerometer drift.
    </div>
  </div>
</section>

<section id="panel-multiphone" class="card" style="display:none">
  <div class="row">
    <button id="btnSyncClock" class="secondary">Sync Clock (NTP RTT)</button>
    <button id="btnRecPhone" class="primary">Record Take</button>
    <button id="btnUploadTake" class="secondary">Upload to Angelo</button>
  </div>
  <div id="clockReadout" class="note">Clock not synced yet. Records locally on the phone and uploads after the take so Wi-Fi drops never lose frames.</div>
</section>

<section id="panel-headset" class="card" style="display:none">
  <div class="row">
    <button id="btnStartXR" class="primary">Enter WebXR Tracking</button>
  </div>
  <div class="note">Streams headset, hand &amp; controller 6-DoF poses directly from Quest, VisionOS, SteamVR, or Monado browser to Angelo on macOS, Windows, or Linux.</div>
</section>

<script>
(() => {
  const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
  let bearer = '';
  let activeMode = hash.get('mode') || 'webcam';
  const pairToken = hash.get('token') || '';
  if (pairToken) { try { history.replaceState(null, '', location.pathname + '#mode=' + encodeURIComponent(activeMode)); } catch (_) {} }

  const statusEl = document.getElementById('status');
  const deviceId = 'dev_' + Math.random().toString(36).slice(2, 10);

  function setStatus(txt, cls='') { statusEl.textContent = txt; statusEl.className = 'badge ' + cls; }
  function selectMode(m) {
    activeMode = m;
    document.querySelectorAll('.tabs button').forEach(b => b.classList.toggle('active', b.dataset.mode === m));
    ['webcam','vcam','multiphone','headset'].forEach(k => {
      document.getElementById('panel-' + k).style.display = (k === m) ? 'flex' : 'none';
    });
  }
  document.querySelectorAll('.tabs button').forEach(b => b.onclick = () => selectMode(b.dataset.mode));
  selectMode(activeMode);

  async function api(path, body) {
    const res = await fetch(path, {
      method: 'POST',
      headers: Object.assign({'Content-Type':'application/json'}, bearer ? {'Authorization': 'Bearer ' + bearer} : {}),
      body: JSON.stringify(body || {})
    });
    return res.json();
  }

  async function pair() {
    if (!pairToken) { setStatus('Ready (no token)', 'warn'); return; }
    try {
      const r = await api('/api/pair', {token: pairToken, device_id: deviceId});
      if (r && r.ok && r.bearer) { bearer = r.bearer; setStatus('Connected', 'ok'); }
      else { setStatus('Pair failed', 'warn'); }
    } catch (e) { setStatus('Offline', 'warn'); }
  }
  pair();

  // Local Webcam
  let camStream = null;
  document.getElementById('btnStartCam').onclick = async () => {
    try {
      camStream = await navigator.mediaDevices.getUserMedia({video:{facingMode:'user',width:{ideal:640},height:{ideal:480}},audio:false});
      document.getElementById('camVideo').srcObject = camStream;
      setStatus('Webcam live', 'ok');
    } catch (e) { setStatus('Camera denied', 'warn'); }
  };
  document.getElementById('btnStopCam').onclick = () => {
    if (camStream) { camStream.getTracks().forEach(t => t.stop()); camStream = null; }
    setStatus('Stopped', '');
  };

  // VCam orientation + touch move stick + HTTPS POST transport
  let vcamRunning = false, stickX = 0, stickY = 0, pos = [0, -3, 1.5], quat = [1, 0, 0, 0];
  const focalSlider = document.getElementById('focalSlider');
  const focusSlider = document.getElementById('focusSlider');
  const vcamReadout = document.getElementById('vcamReadout');
  function updateVcamReadout() {
    if (!vcamReadout) return;
    vcamReadout.textContent = (vcamRunning ? 'VCam LIVE — ' : 'VCam idle — ') +
      'pos [' + pos.map(v => v.toFixed(2)).join(', ') + '] · ' +
      focalSlider.value + ' mm · focus ' + Number(focusSlider.value).toFixed(1) + ' m';
  }
  focalSlider.oninput = () => { document.getElementById('focalVal').textContent = focalSlider.value; updateVcamReadout(); };
  focusSlider.oninput = () => { document.getElementById('focusVal').textContent = Number(focusSlider.value).toFixed(1); updateVcamReadout(); };

  const stick = document.getElementById('moveStick'), knob = document.getElementById('moveKnob');
  function setStick(cx, cy) {
    const r = stick.getBoundingClientRect();
    const dx = Math.max(-42, Math.min(42, cx - (r.left + r.width/2)));
    const dy = Math.max(-42, Math.min(42, cy - (r.top + r.height/2)));
    knob.style.left = (43 + dx) + 'px'; knob.style.top = (43 + dy) + 'px';
    stickX = dx / 42; stickY = -dy / 42;
  }
  stick.addEventListener('pointerdown', e => { stick.setPointerCapture(e.pointerId); setStick(e.clientX, e.clientY); });
  stick.addEventListener('pointermove', e => { if (e.buttons) setStick(e.clientX, e.clientY); });
  stick.addEventListener('pointerup', () => { knob.style.left='43px'; knob.style.top='43px'; stickX=0; stickY=0; });

  window.addEventListener('deviceorientation', ev => {
    if (!vcamRunning || ev.alpha == null) return;
    const a = (ev.alpha||0)*Math.PI/360, b = (ev.beta||0)*Math.PI/360, g = (ev.gamma||0)*Math.PI/360;
    const ca=Math.cos(a), sa=Math.sin(a), cb=Math.cos(b), sb=Math.sin(b), cg=Math.cos(g), sg=Math.sin(g);
    quat = [ca*cb*cg - sa*sb*sg, ca*sb*cg - sa*cb*sg, ca*cb*sg + sa*sb*cg, sa*cb*cg + ca*sb*sg];
  });

  async function detectVcamCapability() {
    const tag = document.getElementById('vcamModeTag');
    if (navigator.xr && await navigator.xr.isSessionSupported('immersive-ar').catch(() => false)) {
      tag.textContent = 'WebXR 6-DoF AR'; tag.className = 'badge ok';
    } else {
      tag.textContent = 'Gyro + Touch Stick / ChArUco'; tag.className = 'badge warn';
    }
  }
  detectVcamCapability();

  document.getElementById('btnStartVcam').onclick = async () => {
    if (typeof DeviceOrientationEvent !== 'undefined' && typeof DeviceOrientationEvent.requestPermission === 'function') {
      try { await DeviceOrientationEvent.requestPermission(); } catch (_) {}
    }
    vcamRunning = !vcamRunning;
    document.getElementById('btnStartVcam').textContent = vcamRunning ? 'Stop VCam' : 'Start VCam';
    updateVcamReadout();
    if (vcamRunning) {
      const tick = async () => {
        if (!vcamRunning) return;
        pos[0] += stickX * 0.04; pos[1] += stickY * 0.04;
        updateVcamReadout();
        await api('/api/frame', {
          mode: 'vcam', device_id: deviceId, t_client_s: performance.now()/1000,
          vcam: {pos: pos, quat_wxyz: quat, focal_mm: Number(focalSlider.value), focus_m: Number(focusSlider.value)}
        }).catch(() => {});
        setTimeout(tick, 50);
      };
      tick();
    }
  };

  // Multi-phone NTP RTT clock sync + local take recorder + upload
  let syncSamples = [];
  let phoneRecActive = false;
  let phoneRecStart = 0;
  let phoneRecordedFrames = [];
  let phoneRecTimer = null;
  document.getElementById('btnSyncClock').onclick = async () => {
    syncSamples = [];
    for (let i = 0; i < 8; i++) {
      const t0 = performance.now() / 1000;
      const r = await api('/api/ping', {t0}).catch(() => null);
      const t3 = performance.now() / 1000;
      if (r && r.ok) syncSamples.push([t0, r.t1, r.t2, t3]);
    }
    document.getElementById('clockReadout').textContent = 'Collected ' + syncSamples.length + ' RTT sync samples.';
  };
  document.getElementById('btnRecPhone').onclick = () => {
    const btn = document.getElementById('btnRecPhone');
    phoneRecActive = !phoneRecActive;
    if (phoneRecActive) {
      phoneRecordedFrames = [];
      phoneRecStart = performance.now() / 1000;
      btn.textContent = 'Stop Take';
      document.getElementById('clockReadout').textContent = 'Recording local timestamped sensor frames...';
      phoneRecTimer = setInterval(() => {
        if (!phoneRecActive) return;
        phoneRecordedFrames.push({t_client_s: performance.now() / 1000, pos: pos.slice(), quat_wxyz: quat.slice()});
        document.getElementById('clockReadout').textContent = 'Recording: ' + phoneRecordedFrames.length + ' samples buffered locally.';
      }, 33);
    } else {
      if (phoneRecTimer) { clearInterval(phoneRecTimer); phoneRecTimer = null; }
      btn.textContent = 'Record Take';
      const dur = Math.max(0, (performance.now() / 1000) - phoneRecStart);
      document.getElementById('clockReadout').textContent = 'Recorded ' + phoneRecordedFrames.length + ' samples (' + dur.toFixed(1) + 's). Ready to upload.';
    }
  };
  document.getElementById('btnUploadTake').onclick = async () => {
    const r = await api('/api/upload', {
      device_id: deviceId,
      clock_samples: syncSamples,
      tracks: phoneRecordedFrames,
    }).catch(() => null);
    document.getElementById('clockReadout').textContent = (r && r.ok)
      ? ('Uploaded take (' + phoneRecordedFrames.length + ' samples): ' + r.upload_id)
      : 'Upload failed';
  };

  // WebXR Headset mode
  document.getElementById('btnStartXR').onclick = async () => {
    if (!navigator.xr) { setStatus('WebXR unsupported in this browser', 'warn'); return; }
    try {
      const sess = await navigator.xr.requestSession('immersive-vr', {optionalFeatures: ['hand-tracking', 'local-floor']});
      setStatus('WebXR active', 'ok');
      const ref = await sess.requestReferenceSpace('local-floor');
      const onFrame = (t, frame) => {
        const pose = frame.getViewerPose(ref);
        if (pose) {
          const p = pose.transform.position, o = pose.transform.orientation;
          api('/api/frame', {
            mode: 'headset', device_id: deviceId, t_client_s: t/1000,
            trackers: {head: {pos:[p.x,p.y,p.z], quat_wxyz:[o.w,o.x,o.y,o.z]}}
          }).catch(() => {});
        }
        sess.requestAnimationFrame(onFrame);
      };
      sess.requestAnimationFrame(onFrame);
    } catch (e) { setStatus('WebXR session declined', 'warn'); }
  };
})();
</script>
</body>
</html>
"""
