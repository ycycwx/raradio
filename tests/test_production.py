"""Public production workflow contracts, without models or network access."""

import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import subprocess
from types import SimpleNamespace
from contextlib import contextmanager

from raradio.project import BookProject
from raradio.analysis import SingleVoiceAnalyzer
from unittest.mock import patch


class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('raradio.production'),
                             'Production workflow is not implemented')
        self.Production = importlib.import_module('raradio.production').Production
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.source = self.base / 'chapter.txt'
        self.source.write_text('第一章 雨夜\n窗外下着雨。\n灯还亮着。\n明天就会放晴。', encoding='utf-8')
        self.project = BookProject.create(self.source, self.base / 'book')
        self.prod = self.Production(self.project)

    def prepare(self):
        self.prod.plan({'mode': 'single-voice', 'spoilers': 'hide'})
        self.prod.annotate(max_calls=1)
        choices = self.prod.casting(pool={'reader': {'backend': 'tone'}})
        self.prod.cast_apply(choices)
        return choices

    def finish(self):
        self.prepare()
        self.prod.demo()
        self.prod.approve_demo()
        self.project.run()
        self.project.export(self.base / 'out')

    def test_demo_gate_and_explicit_casting(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, 'demo'):
            self.project.run()
        demo = self.prod.demo()
        self.assertTrue(demo['samples'])
        self.assertFalse(demo['approved'])
        self.prod.approve_demo()
        self.assertEqual(self.project.run()['remaining'], 0)

    def test_advance_reports_progress_after_generating_demo(self):
        self.prepare()
        result = self.prod.advance()
        self.assertEqual(result['phase'], 'demo')
        self.assertTrue(result['demo']['samples'])
        self.assertEqual(result['counts'], self.project.status()['counts'])
        self.assertEqual(result['remaining'], self.project.status()['remaining'])

    def test_advance_limit_returns_generation_with_no_review_needed(self):
        self.prepare()
        self.prod.plan({'mode': 'single-voice', 'require_demo': False})
        run = subprocess.run([sys.executable, '-m', 'raradio', 'advance', str(self.project.root),
                              '--limit', '1'], capture_output=True, text=True)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertEqual(self.project.review(), [])
        self.assertEqual(json.loads(run.stdout)['phase'], 'generation')
        self.assertEqual(self.prod.advance()['phase'], 'complete')

    def test_adoption_can_retry_only_the_failed_export_after_cleanup(self):
        self.finish()
        target = self.project.segments()[0]['id']
        manifest = self.base / 'out' / 'manifest.json'
        original = manifest.read_bytes()
        note = self.base / 'out' / 'notes.txt'
        note.write_text('Keep my notes')
        def cli(*args):
            result = subprocess.run([sys.executable, '-m', 'raradio', args[0],
                                     str(self.project.root), *args[1:]], capture_output=True, text=True)
            self.assertTrue(result.stdout, result.stderr)
            return result.returncode, json.loads(result.stdout)

        code, candidate = cli('repair', target, '--reading-text', '门前下着小雨。', '--adopt')
        self.assertEqual(code, 2)
        self.assertTrue(candidate['adopted'])
        self.assertEqual(candidate['export']['status'], 'pending')
        self.assertEqual(manifest.read_bytes(), original)
        segments = self.project.segments()
        self.assertEqual(segments[0]['audio_sha'], candidate['sha256'])
        self.prod.clean(candidate_bytes=0, apply=True)
        note.rename(self.base / 'notes.txt')
        code, receipt = cli('adopt', candidate['id'])
        self.assertEqual(code, 0)
        self.assertEqual(receipt['export']['status'], 'refreshed')
        published = manifest.read_bytes()
        self.assertEqual(json.loads(published)['chapters'][0]['segments'][0]['sha256'], candidate['sha256'])
        self.assertEqual(cli('adopt', candidate['id'])[0], 0)
        self.assertEqual(manifest.read_bytes(), published)
        self.assertEqual(self.project.segments(), segments)

    def test_timestamp_repair_adoption_restore_preserves_other_audio(self):
        self.finish()
        before = self.project.segments()
        manifest = json.loads((self.base / 'out/manifest.json').read_text())
        entry = manifest['chapters'][0]['segments'][1]
        found = self.prod.locate(manifest=self.base / 'out/manifest.json', chapter=1, at=entry['start'])
        self.assertEqual(found['matches'][0]['id'], entry['id'])
        revision = self.prod.history()['current']
        candidate = self.prod.repair(entry['id'], reading_text='窗外，雨声很轻。')
        self.assertEqual(self.project.segments(), before)
        self.assertTrue(Path(candidate['preview']).is_file())
        self.prod.adopt(candidate['id'])
        after = self.project.segments()
        self.assertNotEqual(after[1]['audio_sha'], before[1]['audio_sha'])
        self.assertEqual(after[0]['audio_sha'], before[0]['audio_sha'])
        self.assertEqual(after[2]['audio_sha'], before[2]['audio_sha'])
        self.project.export(self.base / 'out')
        self.assertEqual((self.project.root / 'source.txt').read_text(), self.source.read_text())
        self.prod.restore(revision, segment=entry['id'])
        self.assertEqual(self.project.segments()[1]['audio_sha'], before[1]['audio_sha'])

    def test_stale_candidate_cannot_overwrite_new_decision(self):
        self.finish()
        identifier = self.project.segments()[1]['id']
        candidate = self.prod.repair(identifier, reading_text='雨还在下。')
        self.project.resolve(identifier, 'narrator', 'calm')
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.prod.adopt(candidate['id'])

    def test_cleanup_protects_current_previous_and_pinned_audio(self):
        self.finish()
        revision = self.prod.history()['current']
        self.prod.pin(revision)
        identifier = self.project.segments()[1]['id']
        candidate = self.prod.repair(identifier, reading_text='细雨落了下来。')
        preview = self.prod.clean(candidate_bytes=0)
        self.assertGreater(preview['bytes'], 0)
        self.assertTrue(Path(candidate['audio']).exists())
        self.prod.clean(candidate_bytes=0, apply=True)
        self.assertFalse(Path(candidate['audio']).exists())
        self.prod.restore(revision)
        self.assertEqual(self.project.run()['remaining'], 0)

    def test_command_analysis_checkpoints_primary_before_review(self):
        adapter = self.base / 'adapter.py'
        adapter.write_text('''import json, sys
r=json.load(sys.stdin)
json.dump({"annotations":[{"id":s["id"],"kind":"narration","speaker_id":"narrator","confidence":0.9,"emotion":"neutral","reason":"Fixture"} for s in r["segments"]],"characters":[]},sys.stdout)
''')
        provider = {'type': 'command', 'argv': [sys.executable, str(adapter)], 'version': 'fixture-1'}
        self.prod.plan({'primary': provider, 'reviewer': provider, 'sample_every': 1})
        first = self.prod.annotate(max_calls=1)
        self.assertEqual(first['calls'], 1)
        self.assertGreater(first['pending_review'], 0)
        second = self.prod.annotate(max_calls=1)
        self.assertEqual(second['calls'], 1)
        self.assertEqual(second['pending_review'], 0)
        self.assertTrue(all(row['speaker_id'] == 'narrator' for row in self.project.segments()))
        self.assertEqual(self.prod.annotate(max_calls=1)['calls'], 0)

    def test_command_output_limits_terminate_review_and_preserve_primary_checkpoint(self):
        adapter = self.base / 'adapter.py'
        adapter.write_text('''import json, os, sys, time
from pathlib import Path

log, retry, pid_file, stage, stream = sys.argv[1:]
with Path(log).open('a') as events:
    events.write(stage + '\\n')
if stage == 'review' and not Path(retry).exists():
    Path(pid_file).write_text(str(os.getpid()))
    out = getattr(sys, stream).buffer
    out.write(b'x' * 10_000_001)
    out.flush()
    time.sleep(3)

request = json.load(sys.stdin)
json.dump({
    'annotations': [
        {'id': segment['id'], 'kind': 'narration', 'speaker_id': 'narrator',
         'confidence': .9, 'emotion': 'neutral', 'reason': 'Fixture'}
        for segment in request['segments']
    ],
    'characters': [],
}, sys.stdout)
''')
        for stream in ('stdout', 'stderr'):
            with self.subTest(stream=stream):
                work = self.base / stream
                project = BookProject.create(self.source, work)
                production = self.Production(project)
                log, retry, pid_file = (self.base / f'{stream}-{name}' for name in ('calls', 'retry', 'pid'))
                argv = [sys.executable, str(adapter), str(log), str(retry), str(pid_file)]
                provider = {'type': 'command', 'timeout': 5, 'version': 'output-limit-test'}
                production.plan({
                    'primary': dict(provider, argv=[*argv, 'primary', stream]),
                    'reviewer': dict(provider, argv=[*argv, 'review', stream]),
                    'sample_every': 1,
                })
                first = production.annotate(max_calls=1)
                self.assertEqual(first['pending_review'], 1)
                before_review = project.segments()

                started = time.monotonic()
                with self.assertRaisesRegex(RuntimeError, rf'{stream}.*exceeded.*bytes'):
                    production.annotate(max_calls=1)
                self.assertLess(time.monotonic() - started, 2.5)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(pid_file.read_text()), 0)
                self.assertEqual(project.segments(), before_review)

                retry.touch()
                resumed = self.Production(BookProject(work)).annotate(max_calls=1)
                self.assertEqual(resumed['calls'], 1)
                self.assertEqual(resumed['pending_review'], 0)
                self.assertEqual(resumed['pending_analysis'], 0)
                self.assertEqual(log.read_text().splitlines(), ['primary', 'review', 'review'])

    def test_casting_overrides_do_not_delete_existing_characters(self):
        self.prepare()
        before = self.project.casting()
        choices = self.prod.casting()
        self.assertNotIn('Narrator', json.dumps(choices))
        self.prod.cast_apply(choices)
        self.assertEqual(self.project.casting(), before)

    def test_cli_one_chapter_production_and_timestamp_repair(self):
        def cli(*args, codes=(0,)):
            result = subprocess.run([sys.executable, '-m', 'raradio', *map(str, args)], capture_output=True, text=True)
            self.assertIn(result.returncode, codes, result.stderr)
            return json.loads(result.stdout)
        config = self.base / 'plan.json'
        config.write_text(json.dumps({'mode': 'single-voice'}))
        pool = self.base / 'pool.json'
        pool.write_text(json.dumps({'reader': {'backend': 'tone'}}))
        work = self.project.root
        cli('plan', work, '--file', config)
        cli('annotate', work)
        casting = cli('casting', work, '--pool', pool)
        edit = self.base / 'cast.json'
        edit.write_text(json.dumps(casting))
        cli('casting', work, '--file', edit)
        cli('demo', work)
        cli('approve-demo', work)
        cli('run', work)
        cli('export', work, '--output', self.base / 'out')
        manifest = self.base / 'out/manifest.json'
        old = json.loads(manifest.read_text())
        found = cli('locate', work, '--manifest', manifest, '--chapter', 1, '--at', '00:01')
        candidate = cli('repair', work, found['matches'][0]['id'], '--reading-text', '雨轻轻落下。', '--adopt')
        self.assertIn('preview', candidate)
        self.assertNotEqual(json.loads(manifest.read_text())['revision'], old['revision'])
        located = cli('locate', work, '--revision', old['revision'], '--chapter', 1, '--at', '00:01')
        self.assertEqual(located['export_revision'], old['revision'])

    def test_history_cleanup_preserves_unrelated_audio_files(self):
        self.finish()
        unrelated = self.project.root / 'audio/user-recording.wav'
        unrelated.write_bytes(b'private recording')
        self.prod.clean(history=True, apply=True)
        self.assertTrue(unrelated.exists())
        self.assertEqual(unrelated.read_bytes(), b'private recording')

    def test_reference_failure_does_not_change_cast(self):
        self.prepare()
        before = self.project.casting()
        choices = self.prod.casting()
        choices['roles'][0]['override'] = {'backend': 'mlx', 'model': 'test-base', 'reference_audio': 'missing.wav'}
        with self.assertRaisesRegex(ValueError, 'Reference audio'):
            self.prod.cast_apply(choices)
        self.assertEqual(self.project.casting(), before)

    def test_analysis_failed_command_does_not_commit_annotations(self):
        self.prod.plan({'primary': {'type': 'command', 'argv': [sys.executable, '-c', 'raise SystemExit(3)'], 'version': '1'}})
        before = self.project.segments()
        with self.assertRaisesRegex(RuntimeError, 'status 3'):
            self.prod.annotate()
        self.assertEqual(self.project.segments(), before)

    def test_candidate_change_with_unknown_speaker_is_rejected(self):
        self.finish()
        with self.assertRaisesRegex(ValueError, 'speaker'):
            self.prod.repair(self.project.segments()[0]['id'], speaker='unknown')

    def test_partial_restore_after_earlier_split_preserves_other_source_ranges(self):
        self.finish()
        revision = self.prod.history()['current']
        target = self.project.segments()[2]['id']
        document = self.project.structure()
        # The structure document is a public editable list of source ranges.
        entry = document['segments'][0]
        first = dict(entry, end=entry['start'] + 3, text=entry['text'][:3])
        second = dict(entry, start=entry['start'] + 3, text=entry['text'][3:])
        document['segments'][:1] = [first, second]
        self.project.restructure(document)
        before = [(r['id'], r['start'], r['end'], r['text'], r['index']) for r in self.project.segments()]
        self.prod.restore(revision, segment=target)
        after = [(r['id'], r['start'], r['end'], r['text'], r['index']) for r in self.project.segments()]
        self.assertEqual(after, before)

    def test_candidate_is_stale_after_reference_recording_changes(self):
        self.finish()
        reference = self.base / 'reference.wav'
        reference.write_bytes(b'original reference')
        cast = self.project.casting()
        cast['voices']['reader']['reference_audio'] = str(reference)
        self.project.configure(cast, base_dir=self.base)
        identifier = self.project.segments()[1]['id']
        candidate = self.prod.repair(identifier, reading_text='雨又下了。')
        saved = self.project.root / self.project.casting()['voices']['reader']['reference_audio']
        saved.write_bytes(b'replaced reference')
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.prod.adopt(candidate['id'])

    def test_manual_correction_does_not_leave_orphaned_pending_review(self):
        def response(config, request):
            return {'characters': [], 'annotations': [dict(id=s['id'], kind=s['kind'], speaker_id='narrator',
                    confidence=.9, emotion='neutral', reason='Fixture') for s in request['segments']]}
        provider = {'type': 'command', 'argv': [sys.executable], 'version': 'fixture'}
        self.prod.plan({'primary': provider, 'reviewer': provider, 'sample_every': 1})
        with patch('raradio.providers.request_annotations', side_effect=response):
            self.prod.annotate(max_calls=1)
            self.prod.cast_apply(self.prod.casting(pool={'reader': {'backend': 'tone'}}))
            self.project.resolve(self.project.segments()[0]['id'], 'narrator')
            self.prod.annotate(max_calls=2)
            result = self.prod.annotate(max_calls=1)
        self.assertEqual(result['pending_review'], 0)
        self.assertEqual(result['pending_analysis'], 0)

    def test_casting_rechecks_revision_under_write_lock(self):
        self.prepare()
        document = self.prod.casting()
        original = self.project.configure
        def intervening_writer(cast, **kwargs):
            updated = self.project.casting()
            updated['voices']['reader']['seed'] = 77
            original(updated)
            return original(cast, **kwargs)
        with patch.object(self.project, 'configure', side_effect=intervening_writer):
            with self.assertRaisesRegex(ValueError, 'stale'):
                self.prod.cast_apply(document)
        self.assertEqual(self.project.casting()['voices']['reader']['seed'], 77)

    def test_restore_rejects_changed_reference_before_altering_state(self):
        self.prepare()
        reference = self.base / 'reference.wav'
        reference.write_bytes(b'original')
        cast = self.project.casting()
        cast['voices']['reader']['reference_audio'] = str(reference)
        self.project.configure(cast)
        revision = self.prod.history()['current']
        saved = self.project.root / self.project.casting()['voices']['reader']['reference_audio']
        saved.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'reference'):
            self.prod.restore(revision)

    def test_command_timeout_has_actionable_failure(self):
        self.prod.plan({'primary': {'type': 'command', 'argv': [sys.executable, '-c', 'import time; time.sleep(5)'],
                                    'version': '1', 'timeout': .05}})
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            self.prod.annotate()

    def test_public_original_chapter_example(self):
        script = Path(__file__).resolve().parents[1] / 'examples/production_chapter.py'
        result = subprocess.run([sys.executable, str(script), '--work', str(self.base / 'example')], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads((self.base / 'example/report.json').read_text())
        self.assertTrue(report['passed'])
        self.assertFalse(report['real_speech'])

    def test_advance_returns_to_demo_after_recasting(self):
        from raradio.production_cli import dispatch
        self.finish()
        cast = self.project.casting()
        cast['voices']['reader']['speed'] = 1.2
        self.project.configure(cast)
        args = SimpleNamespace(command='advance', max_calls=1, chapter=None, limit=None)
        result, code = dispatch(self.project, args)
        self.assertEqual(code, 2)
        self.assertEqual(result['phase'], 'demo')
        self.assertFalse(result['demo']['approved'])

    def test_malformed_casting_and_manifest_are_actionable(self):
        self.prepare()
        for document in ([], {}, {'source': self.project.metadata['source_sha256'], 'base': 'x', 'voices': {}}):
            with self.subTest(document=document), self.assertRaises(ValueError):
                self.prod.cast_apply(document)
        manifest = self.base / 'invalid.json'
        manifest.write_text('[]')
        with self.assertRaises(ValueError):
            self.prod.locate(manifest=manifest, chapter=1, at=0)

    def test_explicit_emotion_repair_survives_reanalysis(self):
        self.finish()
        identifier = self.project.segments()[1]['id']
        self.prod.repair(identifier, emotion='calm', adopt=True)
        self.project.analyze(SingleVoiceAnalyzer(), reanalyze=True)
        self.assertEqual(self.project.segments()[1]['emotion'], 'calm')

    def test_audio_repair_does_not_confirm_uncertain_attribution(self):
        from dataclasses import replace
        from raradio.models import AnalysisResult
        self.prepare()
        class Unsure:
            def analyze(self, segments, characters):
                return AnalysisResult([replace(s, confidence=.2) for s in segments], characters)
        self.project.analyze(Unsure(), reanalyze=True)
        with self.assertRaisesRegex(ValueError, 'attribution'):
            self.prod.repair(self.project.segments()[1]['id'], reading_text='雨声。', adopt=True)

    def test_zero_option_regeneration_chooses_another_seed(self):
        self.finish()
        identifier = self.project.segments()[1]['id']
        self.prod.repair(identifier, adopt=True)
        from raradio.production import read_settings
        first = read_settings(self.project, identifier)['seed']
        self.prod.repair(identifier, adopt=True)
        self.assertNotEqual(read_settings(self.project, identifier)['seed'], first)

    def test_demo_gate_is_checked_under_the_generation_lock(self):
        self.finish()
        original = self.project._write
        intervened = False
        @contextmanager
        def racing_write():
            nonlocal intervened
            if not intervened:
                intervened = True
                cast = self.project.casting()
                cast['voices']['reader']['speed'] = 1.3
                self.project.configure(cast)
            with original() as db:
                yield db
        with patch.object(self.project, '_write', racing_write):
            with self.assertRaisesRegex(ValueError, 'demo'):
                self.project.run()

    def test_casting_role_ids_stay_stable_when_a_new_character_is_added(self):
        self.prepare()
        self.prod.plan({'mode': 'single-voice', 'spoilers': 'full'})
        cast = self.project.casting()
        cast['characters']['zed'] = {'name': 'Zed', 'voice': None, 'confirmed': False}
        self.project.configure(cast)
        before = {r['label']: r['id'] for r in self.prod.casting()['roles']}
        cast['characters']['aardvark'] = {'name': 'Aardvark', 'voice': None, 'confirmed': False}
        self.project.configure(cast)
        after = {r['label']: r['id'] for r in self.prod.casting()['roles']}
        self.assertEqual(after['Zed'], before['Zed'])


if __name__ == '__main__':
    unittest.main()
