"""Pre-generation decisions preserve casting and never start partial audio work."""

from contextlib import contextmanager, redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from raradio.cli import _pinned_mlx_audio_version, main
from raradio.project import BookProject
from raradio.production import Production
from tests.test_backends import generation_result


def model_config(kind="custom_voice", size="0b6"):
    return {"model_type": "qwen3_tts", "tts_model_type": kind, "tts_model_size": size,
            "talker_config": {"spk_id": {"vivian": 3065},
                              "codec_language_id": {"chinese": 2055}}}


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        source = self.root / "book.txt"
        source.write_text("第一章 雨夜\n窗外下着雨。\n灯还亮着。", encoding="utf-8")
        self.project = BookProject.create(source, self.root / "work")
        self.model = self.root / "arbitrary-name-1.7B"  # Metadata must beat misleading names.
        self.model.mkdir()
        (self.model / "config.json").write_text(json.dumps(model_config()))
        self.project.configure({"characters": {
            "narrator": {"name": "Narrator", "voice": "tones", "confirmed": True},
            "alice": {"name": "Alice", "voice": "reader", "confirmed": True}},
            "voices": {"tones": {"backend": "tone"}, "reader": {
                "backend": "mlx", "model": str(self.model), "speaker": "Vivian"}}})
        for index, row in enumerate(self.project.segments()):
            self.project.resolve(row["id"], "narrator" if index == 0 else "alice", "happy")

    def cli(self, *args):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                code = main([str(a) for a in args])
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(output.getvalue()) if output.getvalue() else {}, errors.getvalue()

    @contextmanager
    def runtime(self, *, silent_text=None):
        requests = []

        def generate(**request):
            requests.append(request)
            samples = [0, 0, 0] if request['text'] == silent_text else [0, .25, -.25]
            return iter([generation_result(samples * 8000)])

        config = json.loads((self.model / 'config.json').read_text())
        model = SimpleNamespace(model_type='qwen3_tts', sample_rate=24000,
            config=SimpleNamespace(**config), get_supported_languages=lambda: ['auto', 'chinese'],
            get_supported_speakers=lambda: ['vivian'],
            generate_custom_voice=generate, generate=generate,
            speaker_encoder=object(), speech_tokenizer=SimpleNamespace(has_encoder=True))
        core = SimpleNamespace(random=SimpleNamespace(seed=lambda value: None))
        with patch('raradio.backends.MlxBackend._load', return_value=(core, model)):
            yield requests

    def test_run_blocks_whole_batch_without_attempts_or_audio_even_with_limit(self):
        before = self.project.segments()
        code, result, error = self.cli("run", self.project.root, "--limit", 1)
        self.assertEqual(code, 2, error)
        self.assertEqual(result.get("phase"), "capabilities")
        self.assertFalse(result["ready"])
        self.assertEqual(self.project.segments(), before)
        self.assertEqual(list((self.project.root / "audio").iterdir()), [])
        problem = next(v for v in result["voices"] if v["voice_id"] == "reader")
        self.assertEqual(problem["size"], "0.6B")
        self.assertEqual(problem["issues"][0]["code"], "emotion_unsupported")
        self.assertEqual({a["choice"] for a in problem["actions"]}, {"skip_emotion", "change_model"})

    def test_preflight_and_skip_are_explicit_persistent_and_preserve_assignments(self):
        before_cast, before_rows = self.project.casting(), self.project.segments()
        code, result, error = self.cli("preflight", self.project.root)
        self.assertEqual(code, 2, error)
        self.assertEqual(self.project.casting(), before_cast)
        self.assertEqual(self.project.segments(), before_rows)
        code, result, error = self.cli("preflight", self.project.root, "--skip-emotion", "--voice", "reader")
        self.assertEqual(code, 0, error)
        self.assertTrue(result["ready"])
        self.assertEqual(self.project.casting()["characters"], before_cast["characters"])
        self.assertEqual(self.project.casting()["voices"]["reader"]["emotion_mode"], "skip")
        for old, new in zip(before_rows, self.project.segments()):
            for field in ("text", "speaker_id", "emotion", "confidence", "reason"):
                self.assertEqual(old[field], new[field])
        self.assertEqual(self.cli("preflight", self.project.root)[0], 0)

    def test_changing_to_capable_model_resumes_without_losing_annotations(self):
        code, _, _ = self.cli("run", self.project.root)
        self.assertEqual(code, 2)
        before = self.project.segments()
        (self.model / "config.json").write_text(json.dumps(model_config(size="1b7")))
        code, result, error = self.cli("preflight", self.project.root)
        self.assertEqual(code, 0, error)
        self.assertTrue(result["ready"])
        self.assertEqual(self.project.segments(), before)

    def test_expressive_plan_blocks_neutral_demo_and_advance_before_inference(self):
        prod = Production(self.project)
        prod.plan({"mode": "expressive"})
        for row in self.project.segments():
            self.project.resolve(row["id"], row["speaker_id"], "neutral")
        before = self.project.segments()
        for command in ("demo", "advance"):
            code, result, error = self.cli(command, self.project.root)
            self.assertEqual(code, 2, error)
            self.assertEqual(result.get("phase"), "capabilities")
        self.assertEqual(self.project.segments(), before)
        self.assertEqual(prod._read("demo", {}), {})

    def test_repair_override_is_checked_before_candidate_creation(self):
        for row in self.project.segments():
            self.project.resolve(row["id"], row["speaker_id"], "neutral")
        row = self.project.segments()[1]
        code, result, error = self.cli("repair", self.project.root, row["id"], "--instruct", "轻声说")
        self.assertEqual(code, 2, error)
        self.assertEqual(result.get("phase"), "capabilities")
        self.assertFalse((self.project.root / "candidates").exists())

    def test_unknown_metadata_cannot_be_bypassed_by_skip(self):
        (self.model / "config.json").write_text(json.dumps(model_config(size="unknown")))
        code, result, error = self.cli("preflight", self.project.root, "--skip-emotion", "--voice", "reader")
        self.assertEqual(code, 2, error)
        self.assertFalse(result["ready"])
        self.assertNotEqual(self.project.casting()["voices"]["reader"].get("emotion_mode"), "skip")

    def test_skip_runs_and_reuses_cache_without_losing_emotion_or_local_instruction(self):
        cast = self.project.casting()
        cast['voices']['reader']['instruct'] = '轻声说'
        self.project.configure(cast)
        self.assertEqual(self.cli('preflight', self.project.root, '--skip-emotion', '--voice', 'reader')[0], 0)
        with self.runtime() as requests:
            self.assertEqual(self.project.run()['remaining'], 0)
            self.assertTrue(requests)
            self.assertTrue(all(r['speaker'] == 'Vivian' and r['instruct'] is None for r in requests))
            self.assertEqual([r['text'] for r in requests], [r['text'] for r in self.project.segments()[1:]])
            count = len(requests)
            self.assertEqual(self.project.run()['remaining'], 0)
            self.assertEqual(len(requests), count)
        self.assertEqual(self.project.casting()['voices']['reader']['instruct'], '轻声说')
        self.assertTrue(all(r['emotion'] == 'happy' for r in self.project.segments()))
        self.project.export(self.root / 'out')

    def test_skip_invalidates_demo_and_only_affected_audio(self):
        (self.model / 'config.json').write_text(json.dumps(model_config(size='1b7')))
        prod = Production(self.project)
        prod.plan({'mode': 'expressive'})
        with self.runtime():
            prod.demo()
            prod.approve_demo()
            self.project.run()
        before = self.project.segments()
        self.assertEqual(self.cli('preflight', self.project.root, '--skip-emotion', '--voice', 'reader')[0], 0)
        after = self.project.segments()
        self.assertEqual(before[0], after[0])
        self.assertTrue(all(r['status'] == 'READY' for r in after[1:]))
        code, _, error = self.cli('run', self.project.root)
        self.assertEqual(code, 1)
        self.assertIn('demo', error)

    def test_base_strict_requires_choice_but_reference_and_skip_keep_clone(self):
        (self.model / 'config.json').write_text(json.dumps(model_config('base')))
        from raradio.backends import ToneBackend
        from raradio.models import VoiceProfile
        reference = self.root / 'ref.wav'
        ToneBackend().synthesize('参考。', VoiceProfile('test'), 'neutral', reference)
        cast = self.project.casting()
        cast['voices']['reader'].update(speaker=None, reference_audio=str(reference), reference_text='参考。')
        self.project.configure(cast)
        self.assertEqual(self.cli('preflight', self.project.root)[0], 2)
        before = self.project.casting()
        self.assertEqual(self.cli('preflight', self.project.root, '--skip-emotion', '--voice', 'reader')[0], 0)
        with self.runtime() as requests:
            self.assertEqual(self.project.run()['remaining'], 0)
            self.assertTrue(all(r['ref_text'] == '参考。' and 'instruct' not in r for r in requests))
        self.assertEqual(self.project.casting()['voices']['reader']['reference_audio'], before['voices']['reader']['reference_audio'])
        cast = self.project.casting()
        cast['voices']['reader']['emotion_mode'] = 'reference'
        self.project.configure(cast)
        self.assertEqual(self.cli('preflight', self.project.root)[0], 0)

    def test_missing_or_malformed_config_is_actionable_without_generating(self):
        for content in ('[]', '{bad', '{}'):
            (self.model / 'config.json').write_text(content)
            code, result, error = self.cli('run', self.project.root)
            self.assertEqual(code, 2, error)
            self.assertFalse(result['ready'])
            self.assertEqual(list((self.project.root / 'audio').iterdir()), [])
        (self.model / 'config.json').unlink()
        self.assertEqual(self.cli('preflight', self.project.root)[0], 2)

    def test_local_repair_instruction_is_included_in_later_batch_preflight(self):
        prod = Production(self.project)
        (self.model / 'config.json').write_text(json.dumps(model_config(size='1b7')))
        for row in self.project.segments():
            self.project.resolve(row['id'], row['speaker_id'], 'neutral')
        with self.runtime():
            self.project.run()
            prod.repair(self.project.segments()[1]['id'], instruct='轻声说', adopt=True)
        (self.model / 'config.json').write_text(json.dumps(model_config()))
        code, result, error = self.cli('run', self.project.root)
        self.assertEqual(code, 2, error)
        self.assertTrue(any(i['code'] == 'emotion_unsupported' for v in result['voices'] for i in v['issues']))

    def test_unknown_model_before_analysis_does_not_spend_annotation_budget(self):
        Production(self.project).plan({'mode': 'expressive'})
        (self.model / 'config.json').write_text('{}')
        with patch('raradio.production.Production.annotate', side_effect=AssertionError('Analysis must wait for capabilities')):
            code, result, error = self.cli('advance', self.project.root)
        self.assertEqual(code, 2, error)
        self.assertEqual(result['phase'], 'capabilities')

    def test_remote_generation_is_bound_to_the_revision_inspected_before_batch(self):
        import sys
        revision = 'a' * 40
        repo = self.root / 'hub/models--example--mutable-model'
        (repo / 'refs').mkdir(parents=True)
        (repo / 'refs/main').write_text(revision)
        snapshot = repo / 'snapshots' / revision
        snapshot.mkdir(parents=True)
        (snapshot / 'config.json').write_text(json.dumps(model_config(size='1b7')))
        cast = self.project.casting()
        cast['voices']['reader']['model'] = 'example/mutable-model'
        self.project.configure(cast)
        requested_revisions = []

        def load_model(path, **kwargs):
            requested_revisions.append(kwargs.get('revision'))
            # Remote main now holds 0.6B; only the inspected immutable revision is 1.7B.
            size = '1b7' if kwargs.get('revision') == revision else '0b6'
            return SimpleNamespace(model_type='qwen3_tts', sample_rate=24000,
                config=SimpleNamespace(tts_model_type='custom_voice', tts_model_size=size),
                get_supported_languages=lambda: ['auto', 'chinese'],
                get_supported_speakers=lambda: ['vivian'],
                generate_custom_voice=lambda **kw: iter([generation_result([0, .25, -.25] * 8000)]))

        modules = {'mlx.core': SimpleNamespace(random=SimpleNamespace(seed=lambda seed: None)),
                   'mlx_audio.tts.utils': SimpleNamespace(load_model=load_model)}
        with patch.dict(sys.modules, modules), patch.dict('os.environ', {'HF_HUB_CACHE': str(self.root / 'hub'), 'HF_HUB_OFFLINE': '1'}):
            code, report, error = self.cli('preflight', self.project.root)
            self.assertEqual(code, 0, error)
            self.assertEqual(self.project.run()['remaining'], 0)
        self.assertEqual(requested_revisions, [revision])

    @contextmanager
    def changing_hub_revision(self, *, silent_text=None):
        hub = self.root / 'hub'
        repo = hub / 'models--example--mutable-model'
        ref = repo / 'refs/main'
        ref.parent.mkdir(parents=True)
        config = json.dumps(model_config(size='1b7'))
        for revision in ('a' * 40, 'b' * 40):
            snapshot = repo / 'snapshots' / revision
            snapshot.mkdir(parents=True)
            (snapshot / 'config.json').write_text(config)
        ref.write_text('a' * 40)
        (self.model / 'config.json').write_text(config)
        cast = self.project.casting()
        cast['voices']['reader']['model'] = 'example/mutable-model'
        self.project.configure(cast)
        with patch.dict('os.environ', {'HF_HUB_CACHE': str(hub), 'HF_HUB_OFFLINE': '1'}), self.runtime(silent_text=silent_text) as requests:
            yield ref, requests

    def test_injected_renderer_receives_inspected_model_before_synthesis(self):
        from raradio.backends import ToneBackend

        project_root = self.project.root

        class PinnedRenderer(ToneBackend):
            def prepare_model(self, model, revision, project_root):
                self.selection = (model, revision, project_root)

            def synthesize(self, text, voice, emotion, output):
                if getattr(self, 'selection', None) != (voice.model, 'a' * 40, project_root):
                    raise ValueError('Renderer needs the preflighted revision')
                super().synthesize(text, voice, emotion, output)

        with self.changing_hub_revision():
            result = self.project.run(backends={'mlx': PinnedRenderer()})
        self.assertEqual(result['remaining'], 0)

    def test_hub_revision_change_requires_explicit_replacement_of_affected_audio(self):
        with self.changing_hub_revision() as (ref, requests):
            self.assertEqual(self.project.run()['remaining'], 0)
            before = self.project.segments()
            self.project.export(self.root / 'out')
            ref.write_text('b' * 40)
            with self.subTest('export rejects old audio'):
                with self.assertRaisesRegex(ValueError, 'model or backend changed'):
                    self.project.export(self.root / 'out')

            requests.clear()
            with self.assertRaisesRegex(ValueError, 'model or backend changed'):
                self.project.run()
            self.assertEqual(self.project.segments(), before)
            self.assertFalse(requests)
            for row in before[1:]:
                self.project.retry(row['id'])
            self.assertEqual(self.project.run()['remaining'], 0)
            after = self.project.segments()
            self.assertEqual(after[0], before[0])
            self.assertEqual([r['text'] for r in requests], [r['text'] for r in before[1:]])
            self.assertTrue(all(a['audio_path'] != b['audio_path'] for a, b in zip(after[1:], before[1:])))
            self.project.export(self.root / 'out')
            requests.clear()
            self.assertEqual(self.project.run()['remaining'], 0)
            self.assertEqual(self.project.segments(), after)
            self.assertFalse(requests)

    def test_hub_revision_change_requires_a_new_demo_and_approval(self):
        with self.changing_hub_revision() as (ref, requests):
            prod = Production(self.project)
            prod.plan({'mode': 'expressive'})
            prod.demo()
            prod.approve_demo()
            ref.write_text('b' * 40)
            requests.clear()
            with self.subTest('stale demo cannot be approved'):
                with self.assertRaisesRegex(ValueError, 'demo.*stale'):
                    prod.approve_demo()
            with self.subTest('old approval cannot unlock batch generation'):
                with self.assertRaisesRegex(ValueError, 'approve a demo'):
                    self.project.run()
            self.assertFalse(requests)
            for row in self.project.segments()[1:]:
                if row['status'] == 'DONE':
                    self.project.retry(row['id'])
            self.assertFalse(prod.demo()['approved'])
            self.assertTrue(requests)
            prod.approve_demo()
            self.assertEqual(self.project.run()['remaining'], 0)

    def test_approved_demo_and_adopted_audio_survive_a_compatible_mlx_upgrade(self):
        prod = Production(self.project)
        prod.plan({'mode': 'expressive', 'demo_segments': 2})
        with self.changing_hub_revision() as (ref, requests):
            with patch('raradio.backends.metadata.version', return_value='0.6.9'):
                prod.demo()
                prod.approve_demo()
                self.project.run()
                segment = self.project.segments()[-1]['id']
                candidate = prod.repair(segment, reading_text='灯还亮着呢。', seed=17, adopt=True)
            before = self.project.segments()
            self.assertEqual(before[-1]['audio_sha'], candidate['sha256'])
            requests.clear()

            with patch('raradio.backends.metadata.version', return_value='0.6.10'):
                self.assertEqual(self.project.run(limit=1)['remaining'], 0)
                self.assertEqual(self.project.segments(), before)
                self.assertEqual(requests, [])
                self.project.export(self.root / 'upgraded-export')
                ref.write_text('b' * 40)
                with self.assertRaisesRegex(ValueError, 'approve a demo'):
                    self.project.run(limit=1)
                self.assertEqual(self.project.segments(), before)

    def test_pinned_mlx_resumes_a_book_with_two_recording_versions_and_an_older_demo(self):
        prod = Production(self.project)
        prod.plan({'mode': 'expressive', 'demo_segments': 2})
        with self.changing_hub_revision() as (ref, requests):
            with patch('raradio.backends.metadata.version', return_value='0.6.9'):
                prod.demo()
                prod.approve_demo()
            with patch('raradio.backends.metadata.version', return_value='0.6.10'):
                self.assertEqual(self.project.run()['remaining'], 0)
                self.project.export(self.root / 'before')
            before = self.project.segments()
            requests.clear()
            with patch('raradio.backends.metadata.version', return_value=_pinned_mlx_audio_version()):
                self.assertEqual(self.project.run(limit=1)['remaining'], 0)
                self.project.export(self.root / 'after')
                self.assertEqual(self.project.segments(), before)
                self.assertEqual(requests, [])
                for name in ('chapter-0001.wav', 'chapter-0001.srt'):
                    self.assertEqual((self.root / 'before' / name).read_bytes(),
                                     (self.root / 'after' / name).read_bytes())
                manifest = json.loads((self.root / 'after/manifest.json').read_text())
                sources = [row['source'] for row in manifest['chapters'][0]['segments']]
                self.assertNotIn('cache_reuse', sources[0])
                self.assertEqual([s['cache_reuse'] for s in sources[1:]], [
                    {'backend_version': 'mlx-qwen3-pcm16-v3/mlx-audio-0.6.9', 'model_revision': 'a' * 40},
                    {'backend_version': 'mlx-qwen3-pcm16-v3/mlx-audio-0.6.10', 'model_revision': 'a' * 40},
                ])
                ref.write_text('b' * 40)
                with self.assertRaisesRegex(ValueError, 'approve a demo'):
                    self.project.run()
                with self.assertRaisesRegex(ValueError, 'model or backend changed'):
                    self.project.export(self.root / 'changed')

    def test_pinned_mlx_keeps_previous_demo_approval_but_rejects_pending_repairs(self):
        prod = Production(self.project)
        prod.plan({'mode': 'expressive', 'demo_segments': 2})
        with self.changing_hub_revision() as (_, requests):
            with patch('raradio.backends.metadata.version', return_value='0.6.10'):
                prod.demo()
                prod.approve_demo()
                candidate = prod.repair(self.project.segments()[1]['id'], seed=17)
            before = self.project.segments()
            requests.clear()
            pinned = _pinned_mlx_audio_version()
            with patch('raradio.backends.metadata.version', return_value=pinned):
                with self.assertRaisesRegex(ValueError, 'Candidate backend changed'):
                    prod.adopt(candidate['id'])
                self.assertEqual(self.project.run(limit=1)['remaining'], 0)
                after = self.project.segments()
                self.assertEqual(after[:-1], before[:-1])
                self.assertEqual([r['text'] for r in requests], [before[-1]['text']])
                self.assertEqual(after[-1]['qa']['generation']['backend_version'],
                                 f'mlx-qwen3-pcm16-v3/mlx-audio-{pinned}')

    def test_pinned_mlx_rejects_unverified_intermediate_release(self):
        prod = Production(self.project)
        prod.plan({'mode': 'expressive'})
        with self.changing_hub_revision() as (_, requests):
            with patch('raradio.backends.metadata.version', return_value='0.6.12'):
                prod.demo()
                prod.approve_demo()
            before = self.project.segments()
            requests.clear()
            with patch('raradio.backends.metadata.version', return_value=_pinned_mlx_audio_version()):
                with self.assertRaisesRegex(ValueError, 'approve a demo'):
                    self.project.run()
                with self.assertRaisesRegex(ValueError, 'model or backend changed'):
                    self.project.export(self.root / 'out')
            self.assertEqual(self.project.segments(), before)
            self.assertEqual(requests, [])

    def test_mlx_upgrade_reuses_verified_hub_audio_for_export_and_limited_run(self):
        with self.changing_hub_revision(silent_text='窗外下着雨。') as (ref, requests):
            with patch('raradio.backends.metadata.version', return_value='0.6.9'):
                self.project.run(max_attempts=1)
                accepted = self.project.review()[0]
                self.assertIn('silence', accepted['issue'])
                self.project.accept_audio(accepted['id'])
                before = self.project.segments()
                old_export = self.root / 'old'
                self.project.export(old_export)
            requests.clear()
            with patch('raradio.backends.metadata.version', return_value='0.6.10'):
                new_export = self.root / 'new'
                self.project.export(new_export)
                self.assertEqual(self.project.segments(), before)
                for name in ('chapter-0001.wav', 'chapter-0001.srt', 'playlist.m3u'):
                    self.assertEqual((new_export / name).read_bytes(), (old_export / name).read_bytes())
                manifest = json.loads((new_export / 'manifest.json').read_text())
                exported = manifest['chapters'][0]['segments']
                self.assertNotIn('cache_reuse', exported[0]['source'])
                self.assertEqual(exported[1]['source']['cache_reuse']['backend_version'],
                                 'mlx-qwen3-pcm16-v3/mlx-audio-0.6.9')
                self.project.retry(before[-1]['id'])
                self.assertEqual(self.project.run(limit=1)['remaining'], 0)
                self.assertEqual(self.project.segments()[:-1], before[:-1])
                self.assertEqual([request['text'] for request in requests], [before[-1]['text']])
                self.assertTrue(self.project.segments()[-1]['qa']['generation']['backend_version'].endswith('0.6.10'))
                ref.write_text('b' * 40)
                with self.assertRaisesRegex(ValueError, 'model or backend changed'):
                    self.project.run(limit=1)
            with patch('raradio.backends.metadata.version', return_value='0.6.9'):
                ref.write_text('a' * 40)
                with self.assertRaisesRegex(ValueError, 'model or backend changed'):
                    self.project.run(limit=1)

    def test_mlx_upgrade_rejects_wav_modified_before_or_during_export(self):
        from raradio.audio import export_chapters

        with self.changing_hub_revision():
            with patch('raradio.backends.metadata.version', return_value='0.6.9'):
                self.project.run()
            before = self.project.segments()
            path = self.project.root / before[-1]['audio_path']
            original = path.read_bytes()

            def replace_wav(*args, **kwargs):
                path.write_bytes((self.project.root / before[0]['audio_path']).read_bytes())
                return export_chapters(*args, **kwargs)

            with patch('raradio.backends.metadata.version', return_value=_pinned_mlx_audio_version()):
                path.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'audio changed'):
                    self.project.export(self.root / 'out')
                path.write_bytes(original)
                with patch('raradio.audio.export_chapters', side_effect=replace_wav):
                    with self.assertRaisesRegex(ValueError, 'audio changed'):
                        self.project.export(self.root / 'out')
            self.assertFalse((self.root / 'out').exists())

    def test_mlx_upgrade_does_not_reuse_audio_from_unverified_local_weights(self):
        config = self.project.casting()
        config['voices']['reader']['emotion_mode'] = 'skip'
        self.project.configure(config)
        with self.runtime() as requests:
            with patch('raradio.backends.metadata.version', return_value='0.6.9'):
                self.project.run()
            before = self.project.segments()
            requests.clear()
            with patch('raradio.backends.metadata.version', return_value=_pinned_mlx_audio_version()):
                for action in (lambda: self.project.run(limit=1), lambda: self.project.export(self.root / 'out')):
                    with self.assertRaisesRegex(ValueError, 'model or backend changed'):
                        action()
            self.assertEqual(self.project.segments(), before)
            self.assertEqual(requests, [])

    def test_hub_revision_change_rejects_old_repair_candidates(self):
        with self.changing_hub_revision() as (ref, _):
            prod = Production(self.project)
            self.assertEqual(self.project.run()['remaining'], 0)
            before = self.project.segments()
            segment_id = before[1]['id']
            old_candidate = prod.repair(segment_id, reading_text='雨点轻轻落下。')
            ref.write_text('b' * 40)
            with self.assertRaisesRegex(ValueError, 'model changed'):
                prod.adopt(old_candidate['id'])
            self.assertEqual(self.project.segments(), before)

            candidate = prod.repair(segment_id, reading_text='雨点轻轻落下。')
            prod.adopt(candidate['id'])
            adopted = self.project.segments()
            self.assertEqual(adopted[1]['audio_sha'], candidate['sha256'])
            self.assertNotEqual(adopted[1]['audio_path'], before[1]['audio_path'])
            for row in before[2:]:
                self.project.retry(row['id'])
            self.assertEqual(self.project.run()['remaining'], 0)
            self.assertEqual(self.project.segments()[1], adopted[1])


class ModelMetadataTests(unittest.TestCase):
    def test_remote_config_uses_cache_in_offline_mode_and_does_not_guess_name(self):
        from raradio.qwen import read_model_config, qwen_capabilities
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'models--example--Qwen-1.7B'
            revision = 'a' * 40
            (repo / 'refs').mkdir(parents=True)
            (repo / 'refs/main').write_text(revision)
            folder = repo / 'snapshots' / revision
            folder.mkdir(parents=True)
            (folder / 'config.json').write_text(json.dumps(model_config()))
            with patch.dict('os.environ', {'HF_HUB_CACHE': tmp, 'HF_HUB_OFFLINE': '1'}):
                self.assertEqual(qwen_capabilities(read_model_config('example/Qwen-1.7B'))['size'], '0.6B')
                with self.assertRaisesRegex(ValueError, 'offline|OFFLINE'):
                    read_model_config('example/not-cached')


if __name__ == "__main__":
    unittest.main()
