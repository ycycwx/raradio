"""Model-free contracts for the optimized IndexTTS production adapter."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import wave
from unittest.mock import patch

from raradio.models import VoiceProfile
from raradio.project import BookProject
from raradio.production import Production


def model_fixture(root):
    root.mkdir()
    files = ['gpt.safetensors', 'codec.safetensors', 's2mel.safetensors', 'bigvgan.safetensors',
             'config.yaml', 'feat1.pt', 'feat2.pt', 'wav2vec2bert_stats.pt', 'multilingual_zh_ja_yue_char_del.tiktoken']
    for name in files:
        (root/name).write_bytes(b'fixture')
    (root/'campplus_cn_common.bin').write_bytes(b'fixture')
    encoder = root.parent/'w2v-bert-2.0'
    encoder.mkdir(exist_ok=True)
    for name in ('config.json','preprocessor_config.json','model.safetensors'):
        (encoder/name).write_bytes(b'fixture')
    (root/'model_manifest.json').write_text(json.dumps({
        'format_version': 1, 'model_family': 'IndexTTS', 'model_version': '2.5',
        'source_revision': 'a'*40, 'supported_languages': ['zh','en','ja','es','ar'],
        'source_repository':'IndexTeam/IndexTTS-2.5', 'source_files':[{'name':'gpt.pth','size':1}],
        'converter_revision':'b'*40,'converted_at':'2026-10-30T00:00:00Z','dtype':'float16',
        'quantization':None,'semantic_codec_frame_rate':25,
        'required_auxiliary_resources':['facebook/w2v-bert-2.0','funasr/campplus'],
        'speaker_cache_schema_version':1,
        'tokenizer': {'filename': 'multilingual_zh_ja_yue_char_del.tiktoken'},
        'components': {n: {'file': n+'.safetensors','source_tensors':1,'mapped_tensors':1,'ignored':[],'missing':[]}
                       for n in ['gpt','codec','s2mel','bigvgan']}}))
    return root


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.model = model_fixture(self.root/'model')
        source = self.root/'book.txt'
        source.write_text('第一章 雨夜\n窗外下着雨。\n灯还亮着。')
        self.project = BookProject.create(source, self.root/'book')
        from raradio.backends import ToneBackend
        self.ref = self.root/'ref.wav'
        ToneBackend().synthesize('这是一段长度足够的参考录音。', VoiceProfile('reference'), 'neutral', self.ref)

    def configure(self, **overrides):
        voice = dict(backend='indextts-mlx', model=str(self.model), reference_audio=str(self.ref),
                     clone_mode='reference', seed=42, temperature=.8,
                     options={'optimization':'compiled', 'diffusion_steps':25,
                              'emotion_map': {'neutral': {'calm': .55}}})
        voice.update(overrides)
        self.project.configure({'characters': {'narrator': {'name':'Narrator','voice':'reader','confirmed':True}},
                                'voices': {'reader': voice}})
        for row in self.project.segments():
            self.project.resolve(row['id'], 'narrator', 'neutral')

    def test_clone_and_explicit_emotion_preflight_without_model_imports(self):
        self.configure()
        from raradio.capabilities import preflight
        with patch('raradio.indextts.runtime_status', return_value={'ready':True}):
            report = preflight(self.project)
        self.assertTrue(report['ready'], report)
        self.assertTrue(report['voices'][0]['voice_cloning'])
        self.assertTrue(report['voices'][0]['emotion_control'])
        self.assertEqual(report['voices'][0]['output_sample_rate'],24000)

    def test_unknown_emotion_or_instruction_blocks_before_any_audio(self):
        self.configure()
        from raradio.capabilities import preflight, CapabilityDecisionRequired
        self.project.resolve(self.project.segments()[0]['id'],'narrator','sarcastic')
        with patch('raradio.indextts.runtime_status', return_value={'ready':True}):
            report=preflight(self.project)
            self.assertFalse(report['ready'])
            self.assertIn('emotion_mapping', {i['code'] for i in report['voices'][0]['issues']})
            with self.assertRaises(CapabilityDecisionRequired): self.project.run(limit=1)
        self.assertEqual(list((self.project.root/'audio').iterdir()),[])
        self.configure(instruct='Speak quietly')
        with patch('raradio.indextts.runtime_status', return_value={'ready':True}):
            self.assertFalse(preflight(self.project)['ready'])

    def test_explicit_map_is_resolved_without_altering_saved_annotation(self):
        from raradio.indextts import delivery
        profile = VoiceProfile('reader',backend='indextts-mlx',options={'emotion_map': {'restrained': {'calm':.55,'sad':.05}}})
        self.assertEqual(delivery(profile,'restrained'), {'calm':.55,'sad':.05})
        self.assertIsNone(delivery(replace(profile,emotion_mode='skip'), 'restrained'))
        with self.assertRaisesRegex(ValueError,'emotion'): delivery(profile,'unknown')
        with self.assertRaises(ValueError): delivery(replace(profile,options={'emotion_map':{'neutral':{'calm':float('nan')}}}), 'neutral')

    def test_model_and_optimization_changes_invalidate_audio_identity(self):
        from raradio.backends import ToneBackend

        self.configure()
        with patch('raradio.indextts.runtime_status', return_value={'ready': True}):
            backends = {'indextts-mlx': ToneBackend()}
            def generate():
                self.assertEqual(self.project.run(backends=backends)['remaining'], 0)
                return [r['audio_path'] for r in self.project.segments()]

            original = generate()
            self.assertEqual(generate(), original)
            (self.model / 'gpt.safetensors').write_bytes(b'new weights')
            revised = generate()
            self.assertNotEqual(revised, original)
            self.configure(options={'optimization': 'baseline'})
            self.assertNotEqual(generate(), revised)

    def test_missing_auxiliary_file_is_rejected_before_generation(self):
        self.configure()
        from raradio.capabilities import preflight
        (self.model/'feat2.pt').unlink()
        with patch('raradio.indextts.runtime_status', return_value={'ready':True}):
            self.assertFalse(preflight(self.project)['ready'])

    def test_missing_reference_encoder_fails_before_any_audio(self):
        self.configure()
        (self.model.parent/'w2v-bert-2.0'/'model.safetensors').unlink()
        from raradio.capabilities import preflight
        with patch('raradio.indextts.runtime_status', return_value={'ready':True}):
            self.assertFalse(preflight(self.project)['ready'])

    def test_native_reference_assets_work_without_legacy_checkpoints(self):
        from raradio.indextts import model_info
        for name in ('feat1.pt', 'feat2.pt', 'wav2vec2bert_stats.pt', 'campplus_cn_common.bin'):
            (self.model/name).unlink()
        for name in ('reference-stats.safetensors', 'campplus.safetensors'):
            (self.model/name).write_bytes(b'native fixture')
        self.configure()
        from raradio.capabilities import preflight
        with patch('raradio.indextts.runtime_status', return_value={'ready': True}):
            report = preflight(self.project)
        self.assertTrue(report['ready'], report)
        first = model_info(self.model)['fingerprint']
        (self.model/'reference-stats.safetensors').write_bytes(b'updated native stats')
        self.assertNotEqual(first, model_info(self.model)['fingerprint'])

    def test_doctor_repair_keeps_the_experimental_profile(self):
        from raradio.cli import _doctor

        with patch('platform.system', return_value='Darwin'), patch('platform.machine', return_value='arm64'), \
             patch('platform.mac_ver', return_value=('14.0', (), 'arm64')), \
             patch('raradio.cli._pinned_mlx_audio_version', return_value='test-pin'), \
             patch('raradio.indextts.runtime_status', return_value={'ready': True, 'hint': ''}):
            result = _doctor('indextts')
        check = next(item for item in result['checks'] if item['name'] == 'mlx_audio')
        self.assertFalse(check['ok'])
        self.assertIn('sh setup.sh indextts', check['hint'])

    def test_doctor_rejects_same_version_with_different_git_revision(self):
        from raradio import indextts
        source = self.root/'engine'
        source.mkdir()
        (source/'generate_v25.py').write_bytes(b'engine')
        files = {'generate_v25.py': hashlib.sha256(b'engine').hexdigest()}
        pin = '78e83f12e1a3fb41a008d4f00918565eae96ef48'
        origin = {'url':'https://github.com/blossomstack/mlx-indextts.git',
                  'vcs_info':{'vcs':'git','commit_id':pin}}
        package = SimpleNamespace(read_text=lambda name: json.dumps(origin))
        versions = {'mlx-indextts':'0.2.0','mlx':'0.32.4','torch':'2.10.0','torchaudio':'2.10.0','soxr':'1.1.0'}
        with patch.object(indextts, 'ENGINE_FILES', files), \
             patch.object(indextts.util, 'find_spec', return_value=SimpleNamespace(origin=str(source/'__init__.py'))), \
             patch.object(indextts.metadata, 'version', side_effect=versions.__getitem__), \
             patch.object(indextts.metadata, 'distribution', return_value=package):
            self.assertTrue(indextts.runtime_status()['ready'])
            origin['vcs_info']['commit_id'] = 'a7666367b8551656a2029ad75f259cb5e4936b3b'
            self.assertFalse(indextts.runtime_status()['ready'])

    def test_cleanup_previews_only_rebuildable_speaker_cache(self):
        cache = self.project.root/'speaker-cache'/'indextts-v1'
        cache.mkdir(parents=True)
        (cache/'one.npz').write_bytes(b'cache')
        (cache/'notes.txt').write_text('keep')
        prod = Production(self.project)
        report = prod.clean(speaker_cache=True)
        self.assertEqual(report['files'],[str(cache/'one.npz')])
        self.assertTrue((cache/'one.npz').exists())
        prod.clean(speaker_cache=True,apply=True)
        self.assertTrue(self.ref.exists())
        self.assertTrue((cache/'notes.txt').exists())

    def test_incomplete_conversion_manifest_blocks_preflight(self):
        from raradio.indextts import model_info
        path=self.model/'model_manifest.json'
        original=json.loads(path.read_text())
        for field in ('source_files','converter_revision','quantization','speaker_cache_schema_version'):
            bad=dict(original);bad.pop(field)
            path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError): model_info(str(self.model))
        original['components']['gpt']['missing']=['weight']
        path.write_text(json.dumps(original))
        with self.assertRaises(ValueError): model_info(str(self.model))

    def test_component_manifest_must_identify_runtime_weight_files(self):
        from raradio.indextts import model_info
        path=self.model/'model_manifest.json'
        manifest=json.loads(path.read_text())
        manifest['components']['gpt']['file']='other.safetensors'
        (self.model/'other.safetensors').write_bytes(b'other weights')
        path.write_text(json.dumps(manifest))
        with self.assertRaises(ValueError): model_info(str(self.model))

    def test_failed_model_switch_does_not_poison_previous_identity(self):
        from raradio.indextts import IndexTTSBackend
        runtime={'ready':True,'versions':{}}
        core=SimpleNamespace(clear_cache=lambda:None,set_cache_limit=lambda _:None)
        loaded=[]
        def constructor(path,**kw):
            if (Path(path)/'model_manifest.json').resolve().parent.name == 'B':
                raise ValueError('failed model B')
            model=SimpleNamespace(model_revision='a'*40)
            loaded.append(model)
            return model
        def imports(name):
            return core if name=='mlx.core' else SimpleNamespace(IndexTTSv25=constructor)
        with patch('raradio.indextts.runtime_status',return_value=runtime),patch('raradio.indextts.import_module',side_effect=imports):
            backend=IndexTTSBackend()
            other = model_fixture(self.root/'B')
            for root in (self.model, other):
                for name in ('reference-stats.safetensors', 'campplus.safetensors'):
                    (root/name).write_bytes(b'native fixture')
            a=VoiceProfile('r',model=str(self.model),options={'optimization':'baseline'})
            info={'fingerprint':'test','revision':'a'*40}
            first=backend._load(a,info)[1]
            with self.assertRaises(ValueError): backend._load(replace(a,model=str(other)),info)
            second=backend._load(a,info)[1]
        self.assertEqual(len(loaded),2)
        self.assertIsNotNone(second)
        self.assertIsNot(first,second)

    def test_load_uses_native_reference_with_metal_vocoder(self):
        from raradio.indextts import IndexTTSBackend, model_info
        for name in ('campplus.safetensors', 'reference-stats.safetensors'):
            (self.model/name).write_bytes(b'native fixture')
        def constructor(path, **kwargs):
            self.assertEqual(kwargs.get('reference_backend'), 'mlx')
            self.assertEqual(kwargs.get('vocoder_backend'), 'metal')
            view = Path(path)
            self.assertTrue((view/'gpt.safetensors').samefile(self.model/'gpt.safetensors'))
            self.assertTrue((view/'campplus.safetensors').samefile(self.model/'campplus.safetensors'))
            return SimpleNamespace(model_revision='a'*40)
        core = SimpleNamespace(clear_cache=lambda: None, set_cache_limit=lambda limit: None)
        modules = {'mlx.core': core, 'mlx_indextts.generate_v25': SimpleNamespace(IndexTTSv25=constructor)}
        voice = VoiceProfile('reader', model=str(self.model), options={'optimization':'baseline'})
        with patch.dict('os.environ', {}, clear=True), \
             patch('raradio.indextts.runtime_status', return_value={'ready':True,'versions':{}}), \
             patch('raradio.indextts.import_module', side_effect=modules.__getitem__):
            backend = IndexTTSBackend()
            backend._load(voice, model_info(self.model))

    def test_reference_encoder_receives_preflighted_path_for_existing_voices(self):
        from raradio import indextts
        model = SimpleNamespace(model_dir=self.model, _init_campplus=lambda: None)
        # Explicit tilde paths were accepted before the engine migration. The
        # fork reads its process environment literally if it opens W2V itself.
        encoder = self.model.parent/'w2v-bert-2.0'
        opened = []
        def open_encoder(directory):
            opened.append(Path(directory))
            return object()
        modules = {'mlx_indextts.models.w2v_bert': SimpleNamespace(W2VBert=open_encoder),
                   'mlx.core': SimpleNamespace(load=lambda path: {'mean': 0, 'std': 1})}
        with patch.dict('os.environ', {'HOME': str(self.root), 'INDEXTTS_W2V_BERT_DIR':'~/w2v-bert-2.0'}), \
             patch.object(indextts, 'import_module', side_effect=modules.__getitem__):
            indextts._prepare_reference_encoders(model, self.model)
            self.assertEqual(opened, [encoder])
            self.assertTrue(model._preprocessing_initialized)

    def test_backend_keeps_text_reference_and_emotion_and_emits_common_pcm(self):
        from raradio.indextts import IndexTTSBackend
        class Audio(list):
            ndim=1
            def tolist(self): return list(self)
        calls=[]
        def generate(**request):
            calls.append(request)
            return Audio([0.,.2,-.2]*100)
        model=SimpleNamespace(generate=generate,sample_rate=22050,
                              last_generation_info={'emotion_source':'explicit'})
        runtime={'ready':True,'versions':{'mlx-indextts':'0.2.0','mlx':'0.31.1','soxr':'1.1.0'}}
        profile=VoiceProfile('r',backend='indextts-mlx',model=str(self.model),reference_audio=str(self.ref),
            clone_mode='reference',temperature=.8,seed=42,options={'emotion_map':{'neutral':{'calm':.55}}})
        output=self.root/'output.wav'
        with patch('raradio.indextts.runtime_status',return_value=runtime), \
             patch.object(IndexTTSBackend,'_load',return_value=(SimpleNamespace(synchronize=lambda:None),model)), \
             patch.object(IndexTTSBackend,'_reference',return_value='prepared.npz'), \
             patch('raradio.indextts.import_module',return_value=SimpleNamespace(resample=lambda a,*args,**kw:a)):
            IndexTTSBackend().synthesize('正文不变。',profile,'neutral',output)
        self.assertEqual(calls[0]['text'],'正文不变。')
        self.assertEqual(calls[0]['reference_audio'],'prepared.npz')
        self.assertEqual(calls[0]['emotion'],{'calm':.55})
        self.assertEqual(calls[0]['seed'],42)
        self.assertEqual(calls[0]['diffusion_steps'],25)
        with wave.open(str(output),'rb') as wav:
            self.assertEqual((wav.getframerate(),wav.getnchannels(),wav.getsampwidth()),(24000,1,2))

    def test_model_edit_invalidates_demo_approval(self):
        self.configure()
        from raradio.backends import ToneBackend
        from raradio.production import check_demo
        runtime={'ready':True,'versions':{}}
        with patch('raradio.indextts.runtime_status',return_value=runtime), \
             patch('raradio.backends.get_backend',return_value=ToneBackend()):
            prod=Production(self.project)
            prod.plan({'mode':'expressive'})
            prod.demo()
            prod.approve_demo()
            check_demo(self.project)
            (self.model/'gpt.safetensors').write_bytes(b'new model')
            with self.assertRaisesRegex(ValueError,'demo'):
                check_demo(self.project)

    def test_model_edit_rejects_repair_candidate_adoption(self):
        self.configure()
        from raradio.backends import ToneBackend
        with patch('raradio.indextts.runtime_status',return_value={'ready':True,'versions':{}}), \
             patch('raradio.backends.get_backend',return_value=ToneBackend()):
            prod=Production(self.project)
            candidate=prod.repair(self.project.segments()[1]['id'],emotion='calm')
            (self.model/'gpt.safetensors').write_bytes(b'new model')
            with self.assertRaisesRegex(ValueError,'Candidate'):
                prod.adopt(candidate['id'])


if __name__ == '__main__': unittest.main()
