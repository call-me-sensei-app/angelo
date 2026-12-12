# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's own prompt in front of the Download dialog (its licence agreement) is told to the person, not "couldn't finish".

On 2026-12-02 a signed-in account that had not accepted Fab's End User License Agreement got Fab's agreement dialog
on every Download (a live read on the freeze head d6c1755433d, Linux: one modal ``div`` with ``role="dialog"`` and
``aria-modal="true"``, whose only heading is an H1 "Fab End User License Agreement"). The listing read refused it as a
changed site after retrying to its deadline, and the Library said "Fab couldn't finish". Now the read refuses a modal
that has its own H1 (Fab's Download dialog has none: the page's one H1 is the listing title) at once with
``LISTING_PERSON_PROMPT`` and the dialog's title structure (tag, heading counts; no text) for the diagnostics; the
transport turns it into the license reason (TERMS_REQUIRED, shown as "The license has not been confirmed."). The Fab
window goes behind Angelo as after every Lookup (bringing it forward is a 2.3.0 item: review f75f050a281). Nothing is
clicked or accepted.

The page cases run the real page script (``OBSERVE_LISTING_JS``) in a headless Chrome on saved page STRUCTURES
(synthetic text, the captured shape) answered by DevTools at the fab.com origin (no host name resolves); the transport
case uses stand-ins for the owner and the window placement.
"""
import suite_isolation  # noqa: F401
import base64
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_waits  # noqa: E402
from angelo_agent import fab_browser_listing_page as page, fab_browser_transport as transport  # noqa: E402
from angelo_agent.fab_browser_listing_page import ListingObservationUnavailable  # noqa: E402
from angelo_agent.fab_catalog import FabError  # noqa: E402

LISTING = '0f0e0d0c-0b0a-4908-8706-050403020100'
TITLE = 'Sample Stone'


def _chrome():
    if os.name == 'nt':
        return None
    from angelo_agent.fab_browser_process import BrowserUnavailable, chrome_program
    try:
        return chrome_program()
    except BrowserUnavailable:   # No supported Chrome installed here (CHROME_REQUIRED, PLATFORM_UNVERIFIED).
        return None


CHROME = _chrome()
SKIP = (host_test_policy.environment_skip('POSIX pipes for the DevTools channel (Windows runs the reader in its own '
                                         'Fab suites)') if os.name == 'nt' else
        host_test_policy.environment_skip('a supported Google Chrome or Chromium (the page script runs in it)'))


ROW = ('<li><div aria-label="Listing {title} includes the {group} format">{group}</div><div>{file}</div>'
       '<div>{size}</div><button type="button" aria-label="Download {group} asset" '
       'onclick="window.clicks{n}=(window.clicks{n}||0)+1">Get</button></li>')



def document(dialog_markup):
    return ('<!doctype html><html><head><title>t</title></head><body><aside><h1>%s</h1>'
            '<a href="/sellers/sample">Sample Seller</a></aside>%s</body></html>' % (TITLE, dialog_markup))


DOWNLOAD = ('<div role="dialog" aria-modal="true" class="m" aria-labelledby="dl"><h2 id="dl">Download</h2>'
            '<h3>%s</h3><ul><li><div aria-label="Listing %s includes the glb format">glb</div><div>stone.glb</div>'
            '<div>2 MB</div><button type="button" aria-label="Download glb asset">Get</button></li></ul>'
            '<a href="/licenses">Standard License</a></div>' % (TITLE, TITLE))
PAGES = {
    # The captured shape: one modal, role/aria-modal/class only, its only heading an H1 (any language).
    'agreement': document('<div role="dialog" aria-modal="true" class="m"><div><h1>Fab End User License Agreement'
                          '</h1></div><div><p>Terms</p><button type="button">Accept</button></div></div>'),
    'agreement_other_language': document('<div role="dialog" aria-modal="true" class="m"><div><h1>Endbenutzer-'
                                         'Lizenzvereinbarung von Fab</h1></div></div>'),
    'agreement_still_rendering': document('<div role="dialog" aria-modal="true" class="m"></div>'),
    'download': document(DOWNLOAD),
}


class _Chrome:
    """A headless Chrome over its own DevTools pipe (fds 3 and 4), in a throwaway profile."""
    def __init__(self, program):
        self.profile = tempfile.TemporaryDirectory()
        to_chrome, self._write = os.pipe()
        self._read, from_chrome = os.pipe()
        # Offline at the browser: no name resolves, and Chrome's own background traffic is off; the fixtures arrive
        # through DevTools only.
        args = [program, '--headless=new', '--remote-debugging-pipe', '--no-first-run', '--no-default-browser-check',
                '--use-mock-keychain', '--password-store=basic',
                '--host-resolver-rules=MAP * ~NOTFOUND', '--disable-background-networking',
                '--disable-component-update', '--no-pings', '--user-data-dir=' + self.profile.name,
                '--window-size=1440,900', 'about:blank']

        def child():
            os.dup2(to_chrome, 100)
            os.dup2(from_chrome, 101)
            os.dup2(100, 3)
            os.dup2(101, 4)
        self.process = subprocess.Popen(args, close_fds=False, preexec_fn=child, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
        os.close(to_chrome)
        os.close(from_chrome)
        self._buffer, self._id, self._events = b'', 0, []
        targets = self.call('Target.getTargets')['targetInfos']
        target = next(t['targetId'] for t in targets if t['type'] == 'page')
        self.session = self.call('Target.attachToTarget', {'targetId': target, 'flatten': True})['sessionId']

    def send(self, method, params=None, session=None):
        self._id += 1
        message = {'id': self._id, 'method': method, 'params': params or {}}
        if session:
            message['sessionId'] = session
        os.write(self._write, json.dumps(message).encode('utf-8') + b'\0')
        return self._id

    def next_message(self, deadline):
        while time.monotonic() < deadline:
            if b'\0' in self._buffer:
                raw, self._buffer = self._buffer.split(b'\0', 1)
                return json.loads(raw)
            if select.select([self._read], [], [], 0.5)[0]:
                self._buffer += os.read(self._read, 1 << 20)
        raise TimeoutError('DevTools pipe')

    def call(self, method, params=None, session=None):
        wanted, deadline = self.send(method, params, session), time.monotonic() + 30
        while True:
            reply = self.next_message(deadline)
            if reply.get('id') == wanted:
                if 'error' in reply:
                    raise RuntimeError(reply['error'].get('message'))
                return reply.get('result', {})
            if not self.answer(reply):
                self._events.append(reply)

    def answer(self, message):
        """Fulfil a paused fab.com request: the fixture its URL names, else 404. Nothing reaches the network."""
        if message.get('method') != 'Fetch.requestPaused':
            return False
        params = message['params']
        url = params['request']['url']
        body = PAGES.get(url.partition('?shape=')[2], '').encode('utf-8') if '/listings/' in url else b''
        headers = [{'name': 'Content-Type', 'value': 'text/html; charset=utf-8'}]
        self.send('Fetch.fulfillRequest', {'requestId': params['requestId'], 'responseCode': 200 if body else 404,
                                           'responseHeaders': headers, 'body': base64.b64encode(body).decode('ascii')},
                  self.session)
        return bool(body)

    def open(self, shape):
        """Open the fixture ``shape`` at its fab.com listing URL (fulfilled here) and wait for the exact document."""
        self._events = []
        self.call('Fetch.enable', {'patterns': [{'urlPattern': 'https://www.fab.com/*', 'requestStage': 'Request'}]},
                  self.session)
        url = '%s/listings/%s?shape=%s' % (page.ORIGIN, LISTING, shape)
        navigation, deadline, answered = self.send('Page.navigate', {'url': url}, self.session), time.monotonic() + 30, 0
        result = None
        while result is None or not answered:
            message = self._events.pop(0) if self._events else self.next_message(deadline)
            if message.get('id') == navigation:
                result = message
            elif self.answer(message):
                answered += 1
        if 'error' in result or result.get('result', {}).get('errorText'):
            raise AssertionError('navigation to the %s fixture failed' % shape)
        for _ in range(200):
            state = self.evaluate('[document.readyState, location.href]')
            if state == ['complete', url]:
                return
            time.sleep(0.05)
        raise AssertionError('the %s fixture never completed at its own URL' % shape)

    def evaluate(self, expression):
        return self.call('Runtime.evaluate', {'expression': expression, 'returnByValue': True, 'awaitPromise': True},
                         self.session)['result'].get('value')

    def observe(self, shape):
        self.open(shape)
        return self.evaluate(page.OBSERVE_LISTING_JS)

    def close(self):
        try:
            os.close(self._write)
        finally:
            self.process.terminate()
            try:
                self.process.wait(host_waits.CAP_S)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(host_waits.CAP_S)
            os.close(self._read)
            self.profile.cleanup()



@unittest.skipUnless(CHROME, SKIP)
class PersonPromptPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chrome = _Chrome(CHROME)

    @classmethod
    def tearDownClass(cls):
        cls.chrome.close()

    def test_fab_s_own_prompt_is_refused_at_once_as_a_prompt_for_the_person(self):
        for shape in ('agreement', 'agreement_other_language'):
            with self.subTest(shape=shape):
                value = self.chrome.observe(shape)
                facts = {'modal_tag': 'DIV', 'h1': 1, 'h2': 0, 'h3': 0, 'role_headings': 0, 'labelled': False}
                self.assertEqual(value, {'state': 'site_changed', 'reason': 'LISTING_PERSON_PROMPT', 'prompt': facts})
                with self.assertRaises(ListingObservationUnavailable) as caught:
                    page.parse_listing_observation(value, expected_listing_id=LISTING)
                self.assertEqual(caught.exception.code, 'LISTING_PERSON_PROMPT')
                self.assertEqual(caught.exception.listing_prompt, facts)

    def test_the_download_dialog_and_a_dialog_still_rendering_are_read_as_before(self):
        observed = page.parse_listing_observation(self.chrome.observe('download'), expected_listing_id=LISTING)
        self.assertEqual([choice.format for choice in observed.choices], ['glb'])
        value = self.chrome.observe('agreement_still_rendering')   # No H1 yet: the earlier refusal (and retry).
        self.assertEqual((value['state'], value['reason']), ('site_changed', 'LISTING_LABEL_RELATION'))


class PersonPromptTransportTests(unittest.TestCase):
    """The listing read's prompt becomes the license reason with its title structure in the diagnostics; the Fab
    window goes behind Angelo as after every Lookup."""
    def lookup(self, error):
        owner = SimpleNamespace(listing=None)
        t = transport.BrowserTransport.__new__(transport.BrowserTransport)
        t._owner, t._check = owner, (lambda stop: None)

        def listing(identity, stop):
            raise error
        owner.listing = listing
        stop = SimpleNamespace(check=lambda: None)
        with patch('angelo_agent.fab_browser_background.place', return_value=True) as place, \
                self.assertRaises(FabError) as caught:
            t.lookup(LISTING, stop)
        return caught.exception, place

    def prompt(self):
        refused = ListingObservationUnavailable('LISTING_PERSON_PROMPT')
        refused.listing_prompt = {'modal_tag': 'DIV', 'h1': 1, 'h2': 0, 'h3': 0, 'role_headings': 0, 'labelled': False}
        return refused

    def test_fab_s_prompt_is_the_license_reason_with_its_title_structure(self):
        failure, place = self.lookup(self.prompt())
        self.assertEqual(failure.code, 'TERMS_REQUIRED')
        self.assertEqual(failure.producer_diagnostic['reason'], 'LISTING_PERSON_PROMPT')
        self.assertEqual(failure.producer_diagnostic['prompt']['h1'], 1)
        self.assertEqual([call.args[1:] for call in place.call_args_list], [(False,)])

    def test_other_listing_failures_are_as_before(self):
        for error, code in ((ListingObservationUnavailable('LISTING_LABEL_RELATION'), 'UNAVAILABLE'),
                            (ListingObservationUnavailable('LISTING_NO_GLB'), 'UNSUPPORTED')):
            with self.subTest(code=error.code):
                failure, place = self.lookup(error)
                self.assertEqual(failure.code, code)
                self.assertNotIn('prompt', failure.producer_diagnostic)
                self.assertEqual([call.args[1:] for call in place.call_args_list], [(False,)])

    def test_the_title_structure_is_closed_and_survives_a_mapped_copy(self):
        from angelo_agent import fab_browser_failure as failure
        details = failure.failure_details(self.prompt(), 'listing_decode')
        self.assertEqual(details['prompt']['modal_tag'], 'DIV')
        copied = failure.mapped_failure_details(SimpleNamespace(producer_diagnostic=details), phase='transport_listing')
        self.assertEqual(copied['prompt'], details['prompt'])
        for bad in ({'modal_tag': 'DIV'}, dict(details['prompt'], h1=3), dict(details['prompt'], modal_tag='P'),
                    dict(details['prompt'], text='x')):
            self.assertIsNone(failure.prompt_details(bad))

    def test_the_license_reason_is_what_the_library_shows(self):
        from angelo_agent import fab_host_state
        self.assertIn("'TERMS_REQUIRED': 'LICENSE_UNVERIFIED'", Path(fab_host_state.__file__).read_text())

if __name__ == '__main__':
    unittest.main()
