import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from reactor.agents import AgentLine, record, LEGACY_PLUGIN_ID, OWNER


class AgentsTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.line=AgentLine(Path(tmp.name))
        self.snapshot=dict(mode='auto',active=[],total=1,models=[
            dict(tools=True,policy={'description':'private-description'})],
            tokens=['private-token'],generation='private-generation')

    def test_lifecycle(self):
        self.assertTrue(self.line.publish(self.snapshot))
        path=self.line.path
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        raw=path.read_text()
        self.assertNotIn('private-',raw)
        data=json.loads(raw)
        self.assertTrue(data['ready'])
        self.assertEqual(data['id'],'reactor')
        self.assertEqual(data['tierLabel'],'AUTO')
        self.assertFalse(data['hasPromptStats'])
        self.line.publish(self.snapshot)
        self.assertEqual(path.read_text(),raw)
        self.snapshot['active']=[dict(model='mistral',id='private-request')]
        self.line.publish(self.snapshot)
        self.assertIn('mistral',json.loads(path.read_text())['tierLabel'])
        self.assertNotIn('private-',path.read_text())
        self.assertTrue(self.line.publish(None))
        self.assertFalse(json.loads(path.read_text())['ready'])
        self.assertEqual(json.loads(path.read_text())['tierLabel'],'')

    def test_upgrade_previous_owner(self):
        self.line.path.parent.mkdir(parents=True)
        self.line.path.write_text(json.dumps(dict(id='reactor',source=LEGACY_PLUGIN_ID)))
        self.assertTrue(self.line.publish(self.snapshot))
        record=json.loads(self.line.path.read_text())
        self.assertEqual(record['source'],OWNER)
        self.assertEqual(record['id'],'reactor')

    def test_fallback(self):
        self.snapshot.update(mode='auto',jevEnabled=True,jev='balance')
        self.assertEqual(record(self.snapshot)['tierLabel'],'AUTO · JEV → Local')

    def test_unrelated_file_survives(self):
        path=self.line.path
        path.parent.mkdir(parents=True)
        path.write_text('{"id":"another"}')
        self.assertFalse(self.line.publish(self.snapshot))
        self.assertFalse(self.line.publish(None))
        self.assertEqual(path.read_text(),'{"id":"another"}')
