"""Compare stateless 2026-07-28 calls against all legacy envelopes on an isolated stdio child."""
import argparse
from pathlib import Path
import unittest
import test_stdio as legacy

VERSION = '2026-07-28'
META = {'io.modelcontextprotocol/protocolVersion': VERSION,
        'io.modelcontextprotocol/clientCapabilities': {}}

class ModernProcess(legacy.MCPProcess):
    def rpc(self, method, params=None):
        return super().rpc(method, {**(params or {}), '_meta': META})

class EraComparison(unittest.TestCase):
    def sample(self, client):
        tools = client.discover()
        self.assertEqual(len(tools), 4)
        cases = [
            ('cidr_inspect', {'kind':'address_with_prefix', 'value':'192.0.2.129/24'}, None),
            ('cidr_inspect', {'kind':'network', 'value':'::/0'}, None),
            ('cidr_contains', {'container':'192.0.2.0/25','target':{'kind':'network','value':'192.0.2.0/24'}}, None),
            ('cidr_relation', {'left':'192.0.2.0/25','right':'192.0.2.128/26'}, None),
            ('cidr_summarize_range', {'start':'192.0.2.1','end':'192.0.2.6'}, None),
            ('cidr_inspect', {'kind':'address','value':'192.0.2.999'}, 'invalid_address'),
            ('cidr_contains', {'container':'192.0.2.0/25','target':{'kind':'address','value':'::1'}}, 'family_mismatch'),
            ('cidr_relation', {'left':'192.0.2.0/25','right':'::/0'}, 'family_mismatch'),
            ('cidr_summarize_range', {'start':'192.0.2.6','end':'192.0.2.1'}, 'reversed_range'),
        ]
        values = [client.domain(*case) for case in cases]
        self.assertEqual(values[1]['result']['network']['addressCount'], str(2**128))
        self.assertFalse(values[2]['result']['contains'])
        self.assertTrue(values[3]['result']['adjacent'])
        self.assertEqual(values[4]['result']['addressCount'], '6')
        resources = client.rpc('resources/list')['result']['resources']
        self.assertEqual([r['uri'] for r in resources], [legacy.GUIDE_URI])
        guide = client.rpc('resources/read', {'uri':legacy.GUIDE_URI})['result']['contents']
        self.assertIn('draft-munro-cips-00', guide[0]['text'])
        return tools, values, resources, guide

    def test_discovery_and_four_tools(self):
        with ModernProcess() as client:
            discover = client.rpc('server/discover')['result']
            self.assertIn(VERSION, discover['supportedVersions'])
            self.assertEqual(set(discover['capabilities']), {'resources', 'tools'})
            modern = self.sample(client)
            client.eof()
        for version in legacy.PROTOCOLS:
            with self.subTest(version=version), legacy.MCPProcess() as client:
                client.initialize(version)
                self.assertEqual(self.sample(client), modern)
                client.eof()

    def test_legacy_initialize_accepts_nested_experimental_capabilities(self):
        for version in ('2025-06-18', '2025-11-25'):
            with self.subTest(version=version), legacy.MCPProcess() as client:
                response = client.rpc('initialize', {
                    'protocolVersion':version, 'clientInfo':{'name':'capability-probe','version':'1'},
                    'capabilities':{'experimental':{'openai/visibility':{'enabled':True},
                        'probe':{'choices':[None,3.5,False,'text']}}, 'elicitation':{'form':{}}}})
                self.assertEqual(response['result']['protocolVersion'], version)
                client.send({'jsonrpc':'2.0','method':'notifications/initialized'})
                self.assertEqual(len(client.discover()), 4)
                client.eof()

    def test_modern_call_needs_no_handshake_or_discovery(self):
        with ModernProcess() as client:
            self.assertEqual(client.call('cidr_inspect', {'kind':'address','value':'192.0.2.9'})
                             ['result']['structuredContent']['input']['value'], '192.0.2.9')
            self.assertEqual(client.call('missing_tool', {})['error']['code'], -32602)
            self.assertEqual(len(client.discover()), 4)
            client.eof()

    def test_listen_rejections_keep_request_slots_available(self):
        with ModernProcess() as client:
            # An empty filter previously opened an SDK stream despite subscribe=false.
            # Read the very next frame so an acknowledgement cannot hide a missing reply.
            for identifier in range(1, 5):
                client.send(legacy.request(identifier, 'subscriptions/listen',
                                           {'notifications': {}, '_meta': META}))
                reply = client.receive()
                self.assertEqual(reply.get('id'), identifier, reply)
                self.assertEqual(reply['error']['code'], -32600)
                client.send({'jsonrpc': '2.0', 'method': 'notifications/cancelled',
                             'params': {'requestId': identifier, '_meta': META}})
            self.assertEqual(len(client.discover()), 4)
            client.domain('cidr_inspect', {'kind': 'address', 'value': '192.0.2.9'})
            client.eof()

    def test_missing_resource_uses_request_protocol(self):
        uri = legacy.GUIDE_URI + '-missing'
        with ModernProcess() as client:
            error = client.rpc('resources/read', {'uri': uri})['error']
            self.assertEqual(error['code'], -32602)
            self.assertEqual(error['data']['uri'], uri)
            self.assertNotIn(uri, error['message'])
            self.assertIn('result', client.rpc('resources/read', {'uri': legacy.GUIDE_URI}))
            client.eof()
            self.assertNotIn(uri.encode(), client.stderr)
        for version in legacy.PROTOCOLS:
            with self.subTest(version=version), legacy.MCPProcess() as client:
                client.initialize(version)
                error = client.rpc('resources/read', {'uri': uri})['error']
                self.assertEqual(error['code'], -32002)
                self.assertNotIn('data', error)
                client.eof()

    def test_single_page_catalog_rejects_unknown_cursors(self):
        for version in (*legacy.PROTOCOLS, VERSION):
            process = ModernProcess if version == VERSION else legacy.MCPProcess
            with self.subTest(version=version), process() as client:
                if version != VERSION:
                    client.initialize(version)
                for method in ('tools/list', 'resources/list', 'resources/templates/list'):
                    for cursor in ('never-issued', '', 42):
                        with self.subTest(method=method, cursor=cursor):
                            reply = client.rpc(method, {'cursor': cursor})
                            self.assertEqual(reply.get('error', {}).get('code'), -32602)
                    self.assertNotIn('nextCursor', client.rpc(method)['result'])
                self.assertEqual(len(client.discover()), 4)
                client.eof()

    def test_stateless_batch_rejected_even_after_legacy_handshake(self):
        for initialized in (False, True):
            with self.subTest(initialized=initialized), legacy.MCPProcess() as client:
                if initialized:
                    client.initialize('2025-03-26')
                client.send([legacy.request(17, 'tools/list', {'_meta': META})])
                self.assertEqual(client.receive()['error']['code'], -32600)
                if initialized:
                    client.send([legacy.request(18, 'ping')])
                    self.assertEqual(client.receive()[0]['id'], 18)
                else:
                    self.assertEqual(len(client.rpc('tools/list', {'_meta': META})['result']['tools']), 4)
                client.eof()

    def test_legacy_batch_accepts_only_matching_version_markers(self):
        key = 'io.modelcontextprotocol/protocolVersion'
        for version in ('2024-11-05', '2025-03-26'):
            with self.subTest(version=version), legacy.MCPProcess() as client:
                client.initialize(version)
                marked = legacy.tool_request(2)
                marked['params']['_meta'] = {key: version}
                client.send([marked, legacy.tool_request(3)])
                replies = client.receive()
                self.assertIsInstance(replies, list)
                self.assertCountEqual([reply['id'] for reply in replies], [2, 3])
                for reply in replies:
                    self.assertFalse(reply['result']['isError'])
                    self.assertEqual(reply['result']['structuredContent']['input']['value'], '192.0.2.1')

                for identifier, other in enumerate((*legacy.PROTOCOLS, VERSION, None, 42), start=4):
                    if other == version:
                        continue
                    with self.subTest(marker=other):
                        mismatch = legacy.request(identifier, 'tools/list', {'_meta': {key: other}})
                        client.send([legacy.tool_request(identifier + 10), mismatch])
                        self.assertEqual(client.receive()['error']['code'], -32600)
                client.send([legacy.request(30, 'ping', {'_meta': {key: version}})])
                self.assertEqual(client.receive()[0]['id'], 30)
                client.eof()

    def test_legacy_batch_keeps_exact_ids_and_rejects_duplicate(self):
        with legacy.MCPProcess() as client:
            client.initialize('2025-03-26')
            # Swift strings may compare equal under canonical equivalence. RPC IDs must stay distinct.
            identifiers = [0, '0', '\u00e9', 'e\u0301']
            batch = [legacy.request(i, 'ping') for i in identifiers]
            batch.append(legacy.request(0, 'ping'))
            batch.append({'jsonrpc': '2.0', 'method': 'notifications/cancelled',
                          'params': {'requestId': 0, 'reason': 123}})
            client.send(batch)
            responses = client.receive()
            self.assertCountEqual([r['id'] for r in responses if 'result' in r], identifiers)
            self.assertEqual([(r['id'], r['error']['code']) for r in responses if 'error' in r],
                             [(0, -32600)])
            client.eof()

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--binary', type=Path, required=True)
    args, extra = parser.parse_known_args()
    legacy.BINARY = args.binary.resolve(strict=True)
    unittest.main(argv=[__file__, *extra])
