# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a personal model server may be, and where Angelo connects for it (ai_providers.rst, "Personal model servers").

Covers custom_endpoints.py's personal host rules (the person's own computer and networks, plain http there, their key
or none) and endpoint_pin.py: a server's name looked up on every connection, every address it gives on the person's
own network, and the connection made to the address checked, for Angelo's own requests (Find models, Test
connection) and for a chat's runtime at launch. Lookups are stand-ins and the server a local fake; no name here is
resolved by a real DNS server.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import socket
import ssl
import sys
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import custom_endpoints, endpoint_check, endpoint_connections, endpoint_discovery  # noqa: E402
from angelo_agent import endpoint_pin, team_runtime  # noqa: E402
from angelo_agent.endpoint_connections import mode_for  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402

ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"


def entry(**changes):
    value = {"id": ID, "name": "Workshop box", "baseUrl": "http://localhost:11434",
             "formats": {"openai-responses": {"path": "/v1"}}, "credential": "none",
             "models": [{"id": "family-a:7b", "format": "openai-responses"}]}
    value.update(changes)
    return value


def parsed(**changes):
    return custom_endpoints.endpoint(entry(**changes), source="personal")


def lookup(*answers):
    """A stand-in for ``socket.getaddrinfo``: each call gives the next answer (a list of addresses, or an error)."""
    calls = []

    def resolve(host, port, **kwargs):
        answer = answers[min(len(calls), len(answers) - 1)]
        calls.append(host)
        if isinstance(answer, Exception):
            raise answer
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 (a, port, 0, 0) if ":" in a else (a, port)) for a in answer]
    resolve.calls = calls
    return resolve


class OwnNetworkTests(unittest.TestCase):
    def test_the_persons_own_computer_and_networks_are_admitted(self):
        for url in ("http://localhost:11434", "http://127.0.0.1:1234", "http://[::1]:8000", "http://10.0.0.7:8000",
                    "http://172.16.4.2", "http://172.31.255.1", "http://192.168.1.20:11434", "http://169.254.3.3",
                    "http://100.101.102.103:11434", "http://[fd12:3456::1]:8080", "http://gpu-box.local:1234",
                    "http://studio.home.arpa:8000", "http://models.localhost:8080", "https://gpu-box.local"):
            self.assertIsNotNone(parsed(baseUrl=url), url)

    def test_servers_outside_them_are_refused(self):
        # Public addresses and names, an organization's DNS names, single labels (resolved by search domains), the
        # edges of the private ranges, and addresses a resolver may rewrite.
        for url in ("https://api.example.com", "http://8.8.8.8", "http://172.32.0.1", "http://172.15.255.255",
                    "http://100.128.0.1", "http://llm.corp:8000", "http://litellm:4000", "https://llm.internal",
                    "http://[2001:db8::1]", "http://127.1:11434", "http://0.0.0.0:11434", "http://[fe80::1%25en0]",
                    "http://user:pass@localhost:11434", "http://localhost:11434?x=1"):
            self.assertIsNone(parsed(baseUrl=url), url)

    def test_an_organizations_endpoint_keeps_its_own_rules(self):
        # Plain http stays loopback-only for the console's and the policy's endpoints.
        value = entry(baseUrl="http://192.168.1.20:8000", credential="member_key")
        self.assertIsNone(custom_endpoints.endpoint(value))
        self.assertIsNotNone(custom_endpoints.endpoint(dict(value, baseUrl="https://llm.example.test")))
        self.assertIsNone(custom_endpoints.endpoint(value, source="unknown"))

    def test_only_the_persons_own_key_or_none(self):
        self.assertEqual(parsed(credential="member_key").credential, "member_key")
        self.assertEqual(parsed().credential, "none")
        self.assertIsNone(parsed(credential="command", command=["/usr/bin/true"]))
        self.assertIsNone(parsed(credential="org_key"))
        self.assertTrue(parsed().personal)
        self.assertFalse(custom_endpoints.endpoint(entry(baseUrl="http://localhost:11434")).personal)


class AddressTests(unittest.TestCase):
    def test_every_address_of_a_name_must_be_the_persons_own(self):
        self.assertEqual(endpoint_pin.addresses("gpu-box.local", 80, lookup(["192.168.1.20", "fd12::7"])),
                         ["192.168.1.20", "fd12::7"])
        self.assertEqual(endpoint_pin.addresses("gpu-box.local", 80, lookup(["10.0.0.4", "10.0.0.4"])), ["10.0.0.4"])
        self.assertEqual(endpoint_pin.addresses("gpu-box.local", 80, lookup(["fe80::1%en0"])), ["fe80::1"])
        for answer in (["93.184.216.34"], ["192.168.1.20", "93.184.216.34"], ["2001:db8::1"], ["0.0.0.0"]):
            with self.assertRaises(endpoint_pin.Refused) as refused:
                endpoint_pin.addresses("gpu-box.local", 80, lookup(answer))
            self.assertEqual(refused.exception.text.template, endpoint_pin.NOT_OWN, answer)

    def test_a_name_that_is_not_found_is_refused(self):
        for answer in (socket.gaierror(8, "nodename nor servname provided"), []):
            with self.assertRaises(endpoint_pin.Refused) as refused:
                endpoint_pin.addresses("gpu-box.local", 80, lookup(answer))
            self.assertEqual(refused.exception.text.template, endpoint_pin.NOT_FOUND)

    def test_an_address_is_not_looked_up(self):
        resolve = lookup(["93.184.216.34"])
        self.assertEqual(endpoint_pin.addresses("192.168.1.20", 80, resolve), ["192.168.1.20"])
        self.assertEqual(resolve.calls, [])
        with self.assertRaises(endpoint_pin.Refused):
            endpoint_pin.addresses("8.8.8.8", 80, resolve)


class LaunchPinTests(unittest.TestCase):
    def test_a_network_name_becomes_the_first_address_that_answers(self):
        answers = {"fd12::7": False, "192.168.1.20": True}
        url, hosts = endpoint_pin.launch("http://gpu-box.local:11434/v1", lookup(["fd12::7", "192.168.1.20"]),
                                         lambda address, port: answers[address])
        self.assertEqual((url, hosts), ("http://192.168.1.20:11434/v1", ["192.168.1.20"]))
        url, hosts = endpoint_pin.launch("http://gpu-box.local/v1", lookup(["fd12::7"]), lambda a, p: True)
        self.assertEqual((url, hosts), ("http://[fd12::7]/v1", ["fd12::7"]))
        # Nothing answers: the first checked address, which then fails as an unreachable server does.
        url, _ = endpoint_pin.launch("http://gpu-box.local:1234", lookup(["10.0.0.4", "10.0.0.5"]), lambda a, p: False)
        self.assertEqual(url, "http://10.0.0.4:1234")

    def test_addresses_localhost_and_https_names_stay_as_typed(self):
        never = lambda address, port: self.fail("probed")  # noqa: E731
        for url, answer in (("http://192.168.1.20:8000/v1", []), ("http://localhost:11434/v1", ["::1", "127.0.0.1"]),
                            ("http://models.localhost:8080", ["127.0.0.1"]), ("https://gpu-box.local/v1", ["10.0.0.4"])):
            self.assertEqual(endpoint_pin.launch(url, lookup(answer), never)[0], url)

    def test_a_name_that_left_the_persons_network_is_refused(self):
        for url in ("http://gpu-box.local:11434", "https://gpu-box.local", "http://localhost:11434"):
            with self.assertRaises(endpoint_pin.Refused):
                endpoint_pin.launch(url, lookup(["93.184.216.34"]), lambda a, p: True)

    def test_a_chats_runtime_gets_the_checked_address(self):
        endpoints = custom_endpoints.endpoints([entry(baseUrl="http://gpu-box.local:11434")], "personal")[0]
        mode = mode_for(ID, "openai-responses", personal=True)
        endpoint_connections.set_personal(endpoints, True)
        self.addCleanup(endpoint_connections.set_personal, ())
        with patch.object(endpoint_pin, "_resolve", lookup(["192.168.1.20"])), \
                patch.object(endpoint_pin, "_answers", lambda a, p: True), endpoint_pin.one_launch():
            env = team_runtime.apply_endpoint_environment({}, mode, "")
            entry_ = team_runtime.model_provider_entry(mode)
        self.assertEqual(env["NO_PROXY"], "192.168.1.20")
        self.assertEqual(json.loads(entry_[f"model_providers.{mode}.base_url"]), "http://192.168.1.20:11434/v1")
        with patch.object(endpoint_pin, "_resolve", lookup(["93.184.216.34"])):
            with self.assertRaises(RpcError) as refused:
                team_runtime.apply_endpoint_environment({}, mode, "")
            self.assertEqual(refused.exception.args[0].template, endpoint_pin.NOT_OWN)
            with self.assertRaises(RpcError), endpoint_pin.one_launch():
                team_runtime.model_provider_entry(mode)
        # An organization's endpoint is never looked up here.
        self.assertIs(team_runtime._pinned(mode_for(ID, "openai-responses"), {"base_url": "x"})["base_url"], "x")


def rotating(*orders):
    """A stand-in lookup whose answer comes back in the next of ``orders`` on each call, as a name with several
    addresses can (round-robin DNS, or IPv4 and IPv6 answers whose order changes)."""
    calls = []

    def resolve(host, port, **kwargs):
        order = orders[len(calls) % len(orders)]
        calls.append(host)
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 (a, port, 0, 0) if ":" in a else (a, port)) for a in order]
    resolve.calls = calls
    return resolve


class OneLookupPerLaunchTests(unittest.TestCase):
    """Every setting of one launch comes from one lookup: the address a runtime is sent to is the one its fence admits
    (audit #245: two lookups answering in different orders sent Codex to one address and admitted only the other)."""

    ORDERS = (["192.168.1.20", "fd12::7"], ["fd12::7", "192.168.1.20"], ["10.0.0.5", "192.168.1.20", "fd12::7"])

    def personal(self, value):
        endpoints = custom_endpoints.endpoints([value], "personal")[0]
        endpoint_connections.set_personal(endpoints, True)
        self.addCleanup(endpoint_connections.set_personal, ())

    def codex_launch(self, mode):
        import platform_env
        import tempfile
        from angelo_agent import agent_runtime
        from angelo_agent.runtime_launch import codex_command
        with tempfile.TemporaryDirectory() as state, patch.object(agent_runtime, "kind", return_value="bundled"), \
                platform_env.cleared(PATH="/usr/bin", HTTPS_PROXY="http://corp:3128"):
            command, env = codex_command("codex", mode, state, reuse_login=False,
                                         connection_id=endpoint_connections.personal_connection_id(mode))
        pairs = dict(item.split("=", 1) for item in command[command.index("-c"):][1::2])
        return json.loads(pairs[f"model_providers.{mode}.base_url"]), env

    def test_a_codex_launch_is_sent_to_the_address_its_fence_admits(self):
        self.personal(entry(baseUrl="http://gpu-box.local:11434"))
        mode = mode_for(ID, "openai-responses", personal=True)
        resolve = rotating(*self.ORDERS)
        with patch.object(endpoint_pin, "_resolve", resolve), patch.object(endpoint_pin, "_answers", lambda a, p: True):
            for number in range(1, 7):   # Two rounds of every order: each launch looks up again, once.
                url, env = self.codex_launch(mode)
                host = urllib.parse.urlsplit(url).hostname
                self.assertEqual(env["NO_PROXY"], host)
                self.assertEqual(host, self.ORDERS[(number - 1) % len(self.ORDERS)][0])
                self.assertEqual(len(resolve.calls), number)

    def test_a_claude_code_launch_is_sent_to_the_address_its_fence_admits(self):
        self.personal(entry(baseUrl="http://gpu-box.local:11434", formats={"anthropic-messages": {"path": ""}},
                            models=[{"id": "family-a:7b", "format": "anthropic-messages"}]))
        mode = mode_for(ID, "anthropic-messages", personal=True)
        resolve = rotating(*self.ORDERS)
        with patch.object(endpoint_pin, "_resolve", resolve), patch.object(endpoint_pin, "_answers", lambda a, p: True):
            for number in range(1, 4):
                env = team_runtime.apply_endpoint_environment({}, mode, "")
                self.assertEqual(env["NO_PROXY"], urllib.parse.urlsplit(env["ANTHROPIC_BASE_URL"]).hostname)
                self.assertEqual(len(resolve.calls), number)

    def test_the_first_address_that_answers_is_kept_for_the_whole_launch(self):
        # IPv6 listed first but only IPv4 accepting: the probe's choice is the launch's, whatever later calls see.
        resolve = rotating(["fd12::7", "192.168.1.20"], ["192.168.1.21", "fd12::7"])
        answers = {"fd12::7": False, "192.168.1.20": True, "192.168.1.21": True}
        with endpoint_pin.one_launch():
            first = endpoint_pin.launch("http://gpu-box.local:11434/v1", resolve, lambda a, p: answers[a])
            with endpoint_pin.one_launch():   # A nested scope shares the outer launch's lookup.
                again = endpoint_pin.launch("http://gpu-box.local:11434/v1", resolve, lambda a, p: answers[a])
        self.assertEqual(first, again)
        self.assertEqual(first, ("http://192.168.1.20:11434/v1", ["192.168.1.20"]))
        self.assertEqual(len(resolve.calls), 1)
        self.assertFalse(endpoint_pin.in_launch())
        # The next launch looks the name up again.
        self.assertEqual(endpoint_pin.launch("http://gpu-box.local:11434/v1", resolve, lambda a, p: answers[a])[1],
                         ["192.168.1.21"])

    def test_a_refusal_pins_nothing(self):
        resolve = lookup(["93.184.216.34"], ["192.168.1.20"])
        with endpoint_pin.one_launch():
            with self.assertRaises(endpoint_pin.Refused):
                endpoint_pin.launch("http://gpu-box.local/v1", resolve, lambda a, p: True)
            self.assertEqual(endpoint_pin.launch("http://gpu-box.local/v1", resolve, lambda a, p: True)[1],
                             ["192.168.1.20"])

    def test_a_provider_entry_built_outside_a_launch_is_refused(self):
        self.personal(entry(baseUrl="http://gpu-box.local:11434"))
        with patch.object(endpoint_pin, "_resolve", lookup(["192.168.1.20"])), \
                patch.object(endpoint_pin, "_answers", lambda a, p: True):
            with self.assertRaises(RuntimeError):
                team_runtime.model_provider_entry(mode_for(ID, "openai-responses", personal=True))
        team_runtime.model_provider_entry("grok_api")   # Not a personal server: nothing to look up.


class _Models(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    hits = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        _Models.hits.append(self.headers.get("host"))
        data = json.dumps({"data": [{"id": "m-1"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ConnectionPinTests(unittest.TestCase):
    """Angelo's own requests: each connection looks the name up again and dials the address it checked."""

    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Models)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        _Models.hits = []

    def opener(self, resolve):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                           *endpoint_pin.handlers(ssl.create_default_context(), resolve))

    def test_the_name_is_sent_and_the_checked_address_dialled(self):
        root = "http://gpu-box.local:%d" % self.port
        self.assertEqual(endpoint_discovery.models(root, opener=self.opener(lookup(["127.0.0.1"]))), ("done", ["m-1"]))
        self.assertEqual(_Models.hits, ["gpu-box.local:%d" % self.port])

    def test_a_lookup_that_turns_public_stops_the_next_connection(self):
        root = "http://gpu-box.local:%d" % self.port
        resolve = lookup(["127.0.0.1"], ["93.184.216.34"])
        opener = self.opener(resolve)
        self.assertEqual(endpoint_discovery.models(root, opener=opener)[0], "done")
        state, text = endpoint_discovery.models(root, opener=opener)
        self.assertEqual((state, text.template), ("failed", endpoint_pin.NOT_OWN))
        self.assertEqual(len(_Models.hits), 1)    # The second request reached no server.
        self.assertEqual(resolve.calls, ["gpu-box.local", "gpu-box.local"])

    def test_test_connection_says_why(self):
        endpoint = parsed(baseUrl="http://gpu-box.local:%d" % self.port)
        report = endpoint_check.run(endpoint, "", opener=self.opener(lookup(["93.184.216.34"])))
        self.assertIn(endpoint_pin.NOT_OWN, [finding.text.template for finding in report.findings])
        self.assertEqual(_Models.hits, [])

    def test_personal_openers_pin_and_others_do_not(self):
        pinned = endpoint_check._opener(personal=True)
        self.assertTrue(any(type(h).__name__ == "_HTTPHandler" for h in pinned.handlers))
        self.assertFalse(any(type(h).__name__ == "_HTTPHandler" for h in endpoint_check._opener().handlers))


if __name__ == "__main__":
    unittest.main()
