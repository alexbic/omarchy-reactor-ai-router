import json
from pathlib import Path
import shlex
import tempfile
from unittest import TestCase, mock

from reactor import native, storage, routing


def gguf(arch=b'llama'):
    return (b'GGUF\x03\0\0\0'+b'\0'*16 + b'general.architecture\x08\0\0\0'
            + len(arch).to_bytes(8,'little') + arch)


class LibraryTests(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        for patch in [mock.patch('pathlib.Path.home',return_value=self.home),
                      mock.patch.dict('os.environ',{'HOME':str(self.home)},clear=True)]:
            patch.start()
            self.addCleanup(patch.stop)
        self.base=self.home/'weights'
        self.base.mkdir()
        self.cfg=dict(weights=str(self.base),models=[],server='/bin/true')
        self.lib=storage.Library(self.home/'library.json',self.cfg)

    def test_source_label_preserves_author_and_skips_private_dirs(self):
        name='model-Q4_K_M.gguf'
        repo='Blackfrost-AI/Qwen-GGUF'
        for path in [self.home/'.lmstudio/models'/repo/('a'*40)/name,
                     self.home/'.cache/huggingface/hub/models--Blackfrost-AI--Qwen-GGUF/snapshots'/('a'*40)/name]:
            self.assertEqual(storage.source_label(path),repo+'/'+name)
        self.assertEqual(storage.source_label(self.home/'private'/name),name)
        self.assertEqual(storage.source_label(None),'')

    def scan(self):
        doc,self.lib.candidates=self.lib.scan()
        return doc

    def test_swap_discovery_ignores_retired_reactor_archives(self):
        archive=self.home/'.reactor/reviews/old/private/native-control/config.yaml'
        archive.parent.mkdir(parents=True)
        archive.write_text("models: {old: {cmd: 'server -m /models/old/model.gguf'}}")
        active=self.home/'current.yaml'
        active.write_text("models: {new: {cmd: 'server --model=/data/current/model.gguf'}}")
        with mock.patch.dict('os.environ',{'LLAMA_SWAP_CONFIG':str(active)}), \
             mock.patch.object(storage,'read',wraps=storage.read) as read:
            paths=list(storage.swap_paths(self.home))
        self.assertIn('/data/current',paths)
        self.assertNotIn(archive,[call.args[0] for call in read.call_args_list])

    def test_stores_and_aliases(self):
        (self.home/'.lmstudio').mkdir()
        (self.home/'.lmstudio/settings.json').write_text(json.dumps(dict(downloadsFolder=str(self.base))))
        swap=self.home/'.config/llama-swap'
        swap.mkdir(parents=True)
        (swap/'config.yaml').write_text("models:\n  a:\n    cmd: 'false -m "+str(self.base)+"/x.gguf'\n")
        file=self.base/'x.gguf'
        file.write_bytes(gguf())
        (self.base/'same.gguf').hardlink_to(file)
        (self.base/'alias.gguf').symlink_to(file)
        self.cfg['models']=[dict(id='custom',file='x.gguf')]
        doc=self.scan()
        self.assertEqual(doc['directories'][0]['owners'],['LM Studio','llama-swap'])
        self.assertEqual(len(doc['offers']),1)
        self.assertTrue(doc['offers'][0]['fixed'])
        self.assertEqual(doc['directories'][0]['size'],len(gguf()))
        self.assertEqual(self.lib.candidates,{})

    def test_ignore_unsuitable(self):
        for label,data in [('flux.gguf',gguf(b'flux')),('mmproj.gguf',gguf()),
                           ('fake.gguf',b'fake'),('a-00001-of-00002.gguf',gguf()),
                           ('$'+'{PORT}.gguf',gguf()),('clip.gguf',gguf(b'clip'))]:
            (self.base/label).write_bytes(data)
        (self.home/'outside.gguf').write_bytes(gguf())
        (self.base/'out.gguf').symlink_to(self.home/'outside.gguf')
        (self.base/'loop').symlink_to(self.home)
        self.assertEqual(self.scan()['offers'],[])

    def test_ollama_manifest_and_omarchy_hardlinks(self):
        root=self.home/'.ollama/models'
        tag=root/'manifests/registry.ollama.ai/library/foo/latest'
        tag.parent.mkdir(parents=True)
        (root/'blobs').mkdir()
        digest='a'*64
        model=root/'blobs'/('sha256-'+digest)
        model.write_bytes(gguf())
        tag.write_text(json.dumps(dict(layers=[
            dict(mediaType='application/vnd.ollama.image.model',digest='sha256:'+digest),
            dict(mediaType='application/vnd.ollama.image.model',digest='../../bad'),
            dict(mediaType='application/vnd.ollama.image.projector',digest='sha256:'+'b'*64)])))
        om=self.home/'.local/share/omarchy/agent-local/models/foo'
        om.mkdir(parents=True)
        (om/'native.gguf').write_bytes(gguf())
        (self.base/'om.gguf').hardlink_to(om/'native.gguf')
        rows=self.scan()['offers']
        self.assertEqual([(r['provider'],r['model']) for r in rows],[('Ollama','foo:latest')])
        models=self.lib.changed('source-link',rows[0]['id'])
        _,_,doc=native.build(self.cfg,dict(cpu='none'),'secret',models)
        self.assertIn(str(model),doc['models'][rows[0]['id']]['cmd'])

    def test_folder_and_zero_copy(self):
        for invalid in ('/', '/does-not-exist', str(self.home)):
            with self.assertRaises(routing.Rejected):
                self.lib.folder(invalid)
        folder=self.home/'Shared models'
        folder.mkdir()
        model=folder/'New Model.gguf'
        model.write_bytes(gguf())
        before=model.stat()
        self.lib.folder('~/Shared models')
        name=self.scan()['offers'][0]['id']
        models=self.lib.changed('source-link',name)
        self.lib.save(self.lib.workdir,models)
        lib=storage.Library(self.lib.path,self.cfg)
        lib.load()
        self.assertEqual(lib.workdir,str(folder))
        rows,_,doc=native.build(self.cfg,dict(cpu='none'),'secret',lib.saved)
        self.assertTrue(rows[name]['manual'])
        self.assertIn(str(model),shlex.split(doc['models'][name]['cmd']))
        lib.folder('')
        self.assertTrue(lib.scan()[0]['offers'][0]['added'])
        self.assertEqual(lib.changed('source-unlink',name),{})
        self.assertEqual(model.stat().st_ino,before.st_ino)
        self.assertEqual(model.stat().st_nlink,1)

    def test_replaced_and_missing(self):
        file=self.base/'test.gguf'
        file.write_bytes(gguf())
        name=self.scan()['offers'][0]['id']
        models=self.lib.changed('source-link',name)
        file.write_bytes(gguf()+b'changed')
        with self.assertRaisesRegex(routing.Rejected,'refresh_sources'):
            self.lib.changed('source-link',name)
        self.lib.save('',models)
        self.assertEqual(len(self.scan()['offers']),1)
        self.assertEqual(native.build(self.cfg,dict(cpu='none'),'secret',models)[1][name],'changed')
        file.unlink()
        self.assertEqual(native.build(self.cfg,dict(cpu='none'),'secret',models)[1][name],'weights')
        self.assertEqual(self.lib.changed('source-unlink',name),{})

    def test_managed_link_lifecycle(self):
        self.lib.load()
        target=self.base/'Demo.gguf'
        target.write_bytes(gguf())
        name=self.scan()['offers'][0]['id']
        item=self.lib.changed('source-link',name)[name]
        self.lib.stage(item)
        alias=self.lib.root/(name+'.gguf')
        self.assertEqual(alias.readlink(),target)
        self.assertEqual(native.checked_link(item),str(alias))
        self.lib.save('',{name:item})
        doc=self.scan()
        self.assertEqual(len(doc['offers']),1)
        self.assertEqual(doc['directories'][0]['links'],1)
        self.assertEqual(doc['directories'][0]['size'],0)
        self.lib.release(item)
        self.assertFalse(alias.is_symlink())
        self.assertEqual(target.read_bytes(),gguf())

    def test_never_replace_or_remove_user_files(self):
        self.lib.load()
        target=self.base/'Demo.gguf'
        target.write_bytes(gguf())
        name=self.scan()['offers'][0]['id']
        item=self.lib.changed('source-link',name)[name]
        alias=self.lib.root/(name+'.gguf')
        alias.write_bytes(b'existing')
        with self.assertRaisesRegex(routing.Rejected,'name_in_use'):
            self.lib.stage(item)
        self.assertEqual(alias.read_bytes(),b'existing')
        alias.unlink()
        self.lib.stage(item)
        alias.unlink()
        alias.write_bytes(b'new')
        self.lib.release(item)
        self.assertEqual(alias.read_bytes(),b'new')

    def test_direct_file(self):
        self.lib.load()
        file=self.lib.root/'own.gguf'
        file.write_bytes(gguf())
        row=self.scan()['offers'][0]
        self.assertTrue(row['own'])
        item=self.lib.changed('source-link',row['id'])[row['id']]
        self.lib.stage(item)
        self.assertNotIn('alias',item)
        self.lib.release(item)
        self.assertEqual(list(self.lib.root.iterdir()),[file])

    def test_toggle_shared_profiles_without_deleting_weights(self):
        file=self.base/'demo.gguf'
        file.write_bytes(gguf())
        self.cfg['models']=[dict(id=name,role='cpu',file=file.name,ctx=8192) for name in ('one','two')]
        self.lib.load()
        self.lib.set_enabled('one',False)
        self.lib.folder('')
        restored=storage.Library(self.lib.path,self.cfg)
        restored.load()
        doc,_=restored.scan()
        self.assertEqual(sum(d['count'] for d in doc['directories']),1)
        self.assertEqual({r['id']:r['added'] for r in doc['offers']},{'one':False,'two':True})
        self.assertTrue(all(r['fixed'] for r in doc['offers']))
        self.assertEqual((restored.root/'one.gguf').readlink(),file)
        with self.assertRaisesRegex(routing.Rejected,'refresh_sources'):
            restored.set_enabled('one',False)
        restored.set_enabled('one',True)
        self.assertTrue(all(r['added'] for r in restored.scan()[0]['offers']))
        self.assertEqual(file.read_bytes(),gguf())

    def test_native_profiles_share_one_link(self):
        file=self.base/'demo.gguf'
        file.write_bytes(gguf())
        self.cfg['models']=[dict(id=name,role='cpu',file='demo.gguf',ctx=8192)
                            for name in ('one','two')]
        self.lib.load()
        self.lib.load()
        alias=self.lib.root/'one.gguf'
        self.assertEqual(list(self.lib.root.iterdir()),[alias])
        _,_,doc=native.build(self.cfg,dict(cpu='none'),'secret')
        self.assertIn(str(alias),doc['models']['two']['cmd'])
        file.unlink()
        self.assertEqual(self.scan()['directories'][0]['broken'],1)

    def test_working_directory_switch_and_reset(self):
        self.lib.load()
        folder=self.home/'Testing'
        folder.mkdir()
        file=folder/'solo.gguf'
        file.write_bytes(gguf())
        target=self.base/'another.gguf'
        target.write_bytes(gguf())
        self.lib.folder(str(folder))
        doc=self.scan()
        self.assertEqual(doc['workdir'],str(folder))
        self.assertEqual([m['model'] for m in doc['offers'] if m['own']],['solo'])
        name=next(m['id'] for m in doc['offers'] if not m['own'])
        item=self.lib.changed('source-link',name)[name]
        self.lib.stage(item)
        alias=folder/(name+'.gguf')
        self.assertTrue(alias.is_symlink())
        self.lib.save(self.lib.workdir,{name:item})
        self.lib.folder('')
        self.assertEqual(self.lib.workdir,str(self.home/'.models'))
        self.assertEqual(native.checked_link(item),str(alias))
        self.lib.release(item)
        self.assertFalse(alias.is_symlink())
        self.assertTrue(file.exists() and target.exists())

    def test_user_link_kept(self):
        self.lib.load()
        file=self.home/'my.gguf'
        file.write_bytes(gguf())
        alias=self.lib.root/'my link.gguf'
        alias.symlink_to(file)
        row=self.scan()['offers'][0]
        self.assertTrue(row['own'])
        self.assertFalse(row['managed'])
        item=self.lib.changed('source-link',row['id'])[row['id']]
        self.lib.stage(item)
        self.lib.release(item)
        self.assertEqual(alias.readlink(),file)
