# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chrome through Angelo's X11 relay against Chrome straight to the display, on a live X session (not a host test).

``python3 -I tests/python/angelo_agent/fab_linux_relay_bench.py ROUNDS OUT.json`` with the session's ``DISPLAY`` (and
``XAUTHORITY``) set. Each round runs both modes in turn (relay, then direct; the next round direct first), each with a
fresh private Chrome profile and the same arguments, window size and pages, through Chrome's own DevTools pipe:

* ``signin``: fab.com/login from navigation to the load event, and its first contentful paint (the page's own timing).
* ``grid``: fab.com's public search for "chair" until twelve listing images have decoded (from navigation start).
* ``scroll``: 180 animation frames scrolling that grid, 40 px a frame; the intervals between frames (median, p95, max).

The direct mode gives Chrome the session's display and cookie, as Angelo did before 2.2.0; only this benchmark does.
The relay mode is the shipped path (fab_browser_x11_relay). This process's CPU time per run is recorded too (the relay
runs in it). Network time varies between runs, so both modes alternate and every run is reported.
"""
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import fab_browser_x11_relay as relay_module  # noqa: E402

CHROME = '/opt/google/chrome/chrome'
GRID = 'https://www.fab.com/search?q=chair'
SCROLL = '''new Promise(done => { const gaps = []; let last = 0, n = 0;
  function frame(t) { if (last) gaps.push(t - last); last = t; window.scrollBy(0, 40);
    if (++n < 181) requestAnimationFrame(frame); else done(JSON.stringify(gaps)); }
  requestAnimationFrame(frame); })'''
IMAGES = '''Array.from(document.images).filter(i => i.complete && i.naturalWidth > 0 && i.width >= 100).length'''


class Chrome:
    def __init__(self, env):
        self.profile = tempfile.mkdtemp(prefix='fab-relay-bench-')
        reader, self._write = os.pipe()
        self._read, writer = os.pipe()
        args = [CHROME, '--user-data-dir=' + self.profile, '--remote-debugging-pipe', '--no-first-run',
                '--no-default-browser-check', '--ozone-platform=x11', '--password-store=basic',
                '--window-size=1000,700', '--window-position=0,0', 'about:blank']
        self.pid = os.posix_spawn(CHROME, args, env, file_actions=[(os.POSIX_SPAWN_DUP2, reader, 3),
                                                                     (os.POSIX_SPAWN_DUP2, writer, 4)])
        os.close(reader)
        os.close(writer)
        self._buffer, self._serial, self.events = b'', 0, []
        try:   # From the spawn on, this object owns the child, its pipes and its profile.
            targets = self.call('Target.getTargets')['targetInfos']
            page = next(t['targetId'] for t in targets if t['type'] == 'page')
            self.session = self.call('Target.attachToTarget', dict(targetId=page, flatten=True))['sessionId']
            self.call('Page.enable', session=self.session)
        except BaseException:
            self.close()
            raise

    def _message(self, deadline):
        import select
        while b'\0' not in self._buffer:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self._read], [], [], left)[0]:   # Bounded, never a blocking read.
                raise TimeoutError('DevTools')
            chunk = os.read(self._read, 1 << 16)
            if not chunk:
                raise EOFError('Chrome closed its pipe')
            self._buffer += chunk
        raw, self._buffer = self._buffer.split(b'\0', 1)
        return json.loads(raw)

    def call(self, method, params=None, *, session=None, seconds=30):
        self._serial += 1
        request = dict(id=self._serial, method=method, params=params or {})
        if session:
            request['sessionId'] = session
        os.write(self._write, json.dumps(request).encode() + b'\0')
        deadline = time.monotonic() + seconds
        while True:
            message = self._message(deadline)
            if message.get('id') == self._serial:
                if 'error' in message:
                    raise RuntimeError(message['error'])
                return message['result']
            self.events.append(message)

    def wait_event(self, name, seconds=60):
        deadline = time.monotonic() + seconds
        while True:
            for index, message in enumerate(self.events):
                if message.get('method') == name:
                    del self.events[:index + 1]
                    return message
            self.events.append(self._message(deadline))

    def evaluate(self, expression, *, promise=False, seconds=30):
        result = self.call('Runtime.evaluate', dict(expression=expression, returnByValue=True, awaitPromise=promise),
                           session=self.session, seconds=seconds)
        return result['result'].get('value')

    def close(self):
        try:
            self.call('Browser.close', seconds=5)
        except (OSError, EOFError, TimeoutError, RuntimeError):
            pass
        deadline = time.monotonic() + 10   # window: Chrome's own quit, bounded for a hand-run tool
        while time.monotonic() < deadline and os.waitpid(self.pid, os.WNOHANG) == (0, 0):
            time.sleep(.05)
        else:
            if time.monotonic() >= deadline:   # It never quit: ended and reaped before its profile goes.
                os.killpg(self.pid, 9) if os.getpgid(self.pid) == self.pid else os.kill(self.pid, 9)
                os.waitpid(self.pid, 0)
        for fd in (self._read, self._write):
            os.close(fd)
        shutil.rmtree(self.profile, ignore_errors=True)


def run(mode):
    from angelo_agent import fab_browser_x11 as x11
    if mode == 'direct' and x11._cookie(x11._display_number(os.environ.get('DISPLAY')), os.environ) is not None:
        raise SystemExit('The direct arm gives Chrome the display as before 2.2.0: run it only on a disposable display '
                         'with no cookie (Xvfb, a headless sway), never on a person\'s session.')
    env = {name: value for name, value in os.environ.items() if name not in ('WAYLAND_DISPLAY',)}
    relay = None
    if mode == 'relay':
        relay = relay_module.Relay(os.environ)
        env.update(DISPLAY=relay.display, XAUTHORITY=os.path.join(tempfile.gettempdir(), relay_module.NO_AUTHORITY))
    cpu = os.times()
    try:
        chrome = Chrome(env)
    except BaseException:
        if relay is not None:
            relay.close()
        raise
    try:
        chrome.events.clear()
        start = time.monotonic()
        chrome.call('Page.navigate', dict(url='https://www.fab.com/login'), session=chrome.session)
        chrome.wait_event('Page.loadEventFired')
        signin = time.monotonic() - start
        paint = chrome.evaluate("new Promise(done => { const seen = () => (performance.getEntriesByType('paint')"
                                ".find(e => e.name == 'first-contentful-paint') || {}).startTime;"
                                " if (seen()) return done(seen()); new PerformanceObserver(() => done(seen()))"
                                ".observe({type: 'paint', buffered: true}); setTimeout(() => done(null), 5000); })",
                                promise=True)
        chrome.call('Page.navigate', dict(url=GRID), session=chrome.session)
        deadline, grid = time.monotonic() + 45, None   # window: the measured grid's own limit
        while time.monotonic() < deadline:
            if (chrome.evaluate(IMAGES) or 0) >= 12:
                grid = chrome.evaluate('performance.now()')
                break
            time.sleep(.05)
        gaps = json.loads(chrome.evaluate(SCROLL, promise=True, seconds=60))
    finally:
        chrome.close()
        if relay is not None:
            relay.close()
    used = os.times()
    gaps.sort()
    return dict(mode=mode, signin_load_s=round(signin, 3), signin_fcp_ms=paint and round(paint, 1),
                grid_12_images_ms=grid and round(grid, 1),
                frame_median_ms=round(statistics.median(gaps), 2), frame_p95_ms=round(gaps[int(len(gaps) * .95)], 2),
                frame_max_ms=round(gaps[-1], 2), frames=len(gaps),
                cpu_s=round((used.user - cpu.user) + (used.system - cpu.system), 3))


def summary(rows, key):
    values = [row[key] for row in rows if row[key] is not None]
    return dict(median=round(statistics.median(values), 2), min=min(values), max=max(values)) if values else None


def main():
    rounds, out = int(sys.argv[1]), sys.argv[2]
    runs = []
    for index in range(rounds):
        for mode in (('relay', 'direct') if index % 2 == 0 else ('direct', 'relay')):
            runs.append(run(mode))
            print(json.dumps(runs[-1]), flush=True)
    keys = ('signin_load_s', 'signin_fcp_ms', 'grid_12_images_ms', 'frame_median_ms', 'frame_p95_ms', 'frame_max_ms',
            'cpu_s')
    report = dict(display=os.environ.get('DISPLAY'), rounds=rounds, runs=runs,
                  summary={mode: {key: summary([r for r in runs if r['mode'] == mode], key) for key in keys}
                           for mode in ('relay', 'direct')})
    Path(out).write_text(json.dumps(report, indent=2))
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
