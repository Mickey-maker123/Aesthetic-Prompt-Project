import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from store import Store, LabError, write_json, digest
import portability
import preferences
from validation import validate
from interactive import make_server
from fixtures import populated_questionnaire, answer_rows, activate
import questionnaires


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'work').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'work')
        self.base = Path(self.temp.name)
        self.root = self.base / 'instance'
        portability.clean_into(ROOT, self.root)
        self.store = Store(self.root)

    def tearDown(self): self.temp.cleanup()

    def prepare(self):
        doc = populated_questionnaire(self.store, 3)
        with self.store.lock(): questionnaires.answer(self.store, doc['id'], answer_rows(doc), doc['revision'])
        return doc

    def test_module_update_receipt_and_private_clean_export(self):
        self.prepare()
        module = preferences.read(self.store, ['composition_space'])[0]
        event = next(e for e in self.store.events() if e['kind'] == 'questionnaire_answer')
        spec = {'id': 'update-test', 'module': 'composition_space', 'base_sha256': module['sha256'],
                'reason': '合成测试', 'evidence_ids': [event['id']], 'content': '# 构图\n\n测试规则：主体右侧留白，仅适用测试图。\n'}
        with self.store.lock():
            result = preferences.propose(self.store, spec)
            with self.assertRaises(LabError): preferences.apply(self.store, spec['id'], '0'*64, '确认', '合成测试')
            preferences.apply(self.store, spec['id'], result['proposal_sha256'], '同意此测试内容', '合成测试')
        module = preferences.read(self.store, ['composition_space'])[0]
        receipt = {'id': 'test-prompt-v1', 'brief': '测试图', 'prompt': 'subject on left, empty space on right',
                   'uses': [{'module': module['module'], 'sha256': module['sha256'], 'rule_quote': '主体右侧留白',
                             'visual_decision': '左侧主体，右侧留白', 'prompt_fragment': 'empty space on right'}]}
        with self.store.lock():
            preferences.receipt(self.store, receipt)
            bad = dict(receipt, id='bad-prompt', prompt='centered figure')
            with self.assertRaises(LabError): preferences.receipt(self.store, bad)
        validate(self.store)
        backup = self.base / 'private.zip'
        portability.backup(self.store, backup)
        portability.restore(backup, self.base / 'restored')
        self.assertEqual(preferences.read(Store(self.base / 'restored'), ['composition_space']), [module])
        portability.export_clean(self.store, self.base / 'clean')
        portability.assert_clean(Store(self.base / 'clean'))

    def test_v011_migration_preserves_answers_profiles_source_and_is_idempotent(self):
        self.prepare()
        activate(self.store)
        info = self.store.read('project.json'); info['version'] = '0.1.1'
        write_json(self.store.path('project.json'), info)
        before = {p.relative_to(self.root).as_posix(): digest(p.read_bytes()) for p in self.root.rglob('*') if p.is_file()}
        portability.clean_into(ROOT, self.base / 'tool')
        tool = Store(self.base / 'tool')
        self.assertEqual(portability.migrate(tool, self.root, dry_run=True)['writes'], 0)
        dest = self.base / 'upgraded'
        portability.migrate(tool, self.root, dest)
        upgraded = Store(dest)
        self.assertEqual(upgraded.knowledge(), self.store.knowledge())
        self.assertEqual(upgraded.events(), self.store.events())
        self.assertEqual(upgraded.read('state/questionnaires/questionnaire-test.json'), self.store.read('state/questionnaires/questionnaire-test.json'))
        self.assertEqual(before, {p.relative_to(self.root).as_posix(): digest(p.read_bytes()) for p in self.root.rglob('*') if p.is_file()})
        self.assertTrue(portability.migrate(tool, self.root, dest)['already_migrated'])
        validate(upgraded)

    def test_crlf_module_hash_and_stale_update_are_safe(self):
        self.prepare()
        self.store.path('preferences/custom.md').write_bytes('# 自定义\r\n\r\n空模块\r\n'.encode())
        module = preferences.read(self.store, ['custom'])[0]
        event = next(e for e in self.store.events() if e['kind'] == 'questionnaire_answer')
        spec = {'id': 'update-crlf', 'module': 'custom', 'base_sha256': module['sha256'],
                'reason': '测试 Windows 换行', 'evidence_ids': [event['id']], 'content': '# 新模块\n测试\n'}
        with self.store.lock(): result = preferences.propose(self.store, spec)
        self.store.path('preferences/custom.md').write_bytes('# 用户手动调整\r\n'.encode())
        with self.store.lock():
            with self.assertRaises(LabError):
                preferences.apply(self.store, spec['id'], result['proposal_sha256'], '同意旧提案', '合成测试')
        self.assertEqual(self.store.path('preferences/custom.md').read_bytes(), '# 用户手动调整\r\n'.encode())

    def test_interactive_save_revision_origin_and_restart(self):
        doc = populated_questionnaire(self.store, 3)
        server, url = make_server(self.store, doc['id'])
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        base, query = url.split('/?')
        def request(route, payload=None, origin=True):
            headers = {'Content-Type': 'application/json'}
            if origin: headers['Origin'] = base
            req = urllib.request.Request(base + route + '?' + query,
                   data=json.dumps(payload).encode() if payload is not None else None, headers=headers)
            with urllib.request.urlopen(req) as r: return json.load(r)
        try:
            result = request('/api/state')
            self.assertEqual(result['questionnaire']['counts']['answered'], 0)
            request('/api/onboard', {'mode': 'deep', 'revision': 0})
            payload = {'revision': 1, 'answers': answer_rows(doc, (0,))['answers']}
            with self.assertRaises(urllib.error.HTTPError): request('/api/answer', payload, False)
            request('/api/answer', payload)
            with self.assertRaises(urllib.error.HTTPError): request('/api/answer', payload)
            self.assertEqual(request('/api/state')['questionnaire']['counts']['answered'], 1)
        finally:
            server.shutdown(); server.server_close(); thread.join()
        self.assertEqual(Store(self.root).read('config/user-settings.json')['interaction']['mode'], 'deep')
        self.assertEqual(questionnaires.view(Store(self.root), doc['id'])['counts']['answered'], 1)
        validate(Store(self.root))


if __name__ == '__main__': unittest.main()
