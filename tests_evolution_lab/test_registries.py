import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from evolution_lab.api import create_app
from evolution_lab.capabilities import CapabilityGraph, CapabilityKey, CapabilityKind, CapabilityManifest
from evolution_lab.control import ControlLedger
from evolution_lab.registries import load_capability_graph, load_profile_catalog


ORIGIN = 'http://127.0.0.1:8765'
TOKEN = 'configured-local-registry-operator-token'
AUTH = {'Authorization': f'Bearer {TOKEN}'}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        self.ledger = ControlLedger(directory / 'control.db')
        self.export = directory / 'lib.json'
        self.profile = directory / 'profile.json'
        policy = 'a' * 64
        dependency = CapabilityKey('fixture-lib', 1)
        review = 'f' * 64
        self.graph = CapabilityGraph(policy, (
            CapabilityManifest(dependency, CapabilityKind.LIBRARY, 'b' * 64,
                               'c' * 64, review, 'd' * 64, policy),
            CapabilityManifest(CapabilityKey('fixture-skill', 2), CapabilityKind.SKILL, 'e' * 64,
                               'c' * 64, review, 'd' * 64, policy, dependencies=(dependency,), tags=('fixture',)),
        ))
        self.export.write_text(self.graph.export(), encoding='utf-8')
        self.profile.write_text(json.dumps({
            'schema_version': 1, 'engine': 'llama.cpp', 'engine_build': 'b1234', 'model_sha256': '1' * 64,
            'template_sha256': '2' * 64, 'quantization': 'Q4_K_M', 'kv_cache': 'q8_0', 'mtp_depth': 0,
        }), encoding='utf-8')

    def test_graph_import_reconstructs_dependencies_and_rejects_tampering(self):
        self.assertEqual(load_capability_graph(self.export, self.graph.sha256), self.graph)
        data = json.loads(self.graph.export())
        data['manifests'][0]['reviewed_sha256'] = '0' * 64
        self.export.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(ValueError):
            load_capability_graph(self.export, self.graph.sha256)

    def test_profiles_are_declarations_and_expose_no_unrecognized_data(self):
        profile = load_profile_catalog([self.profile])[0]
        self.assertEqual(profile.engine, 'llama.cpp')
        data = json.loads(self.profile.read_text(encoding='utf-8'))
        data['unapproved_field'] = 'private-file-marker'
        self.profile.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'missing or unknown') as error:
            load_profile_catalog([self.profile])
        self.assertNotIn('private-file-marker', str(error.exception))

    def test_authorized_registry_projections_show_pinned_dependencies_and_declarations(self):
        profiles = load_profile_catalog([self.profile])
        client = TestClient(create_app(self.ledger, token=TOKEN, capability_graph=self.graph,
                                       profiles=profiles), base_url=ORIGIN)
        query = '/api/v1/capabilities?kind=skill&tag=fixture'
        self.assertEqual(client.get(query).status_code, 401)
        response = client.get(query, headers=AUTH)
        item = response.json()['items'][0]
        self.assertEqual(item['id'], 'fixture-skill@2')
        self.assertEqual(item['status'], 'reviewed')
        self.assertIn('fixture-lib@1', item['detail'])
        self.assertNotIn('f' * 64, response.text)
        hardware = client.get('/api/v1/profiles', headers=AUTH).json()['items'][0]
        self.assertEqual(hardware['status'], 'declared')
        self.assertEqual(hardware['id'], profiles[0].sha256)
        self.assertIn('Q4_K_M', hardware['detail'])


if __name__ == '__main__':
    unittest.main()
