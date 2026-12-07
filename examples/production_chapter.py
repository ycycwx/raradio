"""Exercise the public CLI through one original chapter and a reversible repair.

Default: deterministic annotations and diagnostic tones. --ollama uses the local
qwen3:14b service. --model PATH uses an existing MLX CustomVoice model. The explicit
--approve-test-demo flag records automated test approval, never a listening claim.
"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--ollama', action='store_true')
    parser.add_argument('--model', type=Path)
    parser.add_argument('--approve-test-demo', action='store_true')
    args = parser.parse_args()
    root = args.work.resolve()
    root.mkdir(parents=True, exist_ok=False)
    book, out = root / 'book', root / 'export'

    def cli(*arguments, codes=(0,)):
        command = [sys.executable, '-m', 'raradio', *map(str, arguments)]
        result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
        with (root / 'commands.log').open('a', encoding='utf-8') as log:
            log.write(json.dumps(command, ensure_ascii=False) + '\n' + result.stdout + result.stderr + '\n')
        if result.returncode not in codes:
            raise RuntimeError(f'{arguments[0]} exited {result.returncode}: {result.stderr}')
        print(json.dumps({'step': arguments[0], 'exit': result.returncode}), flush=True)
        return json.loads(result.stdout)

    def save(name, data):
        path = root / name
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return path

    primary = ({'type': 'ollama', 'model': 'qwen3:14b', 'timeout': 300} if args.ollama else
               {'type': 'command', 'argv': [sys.executable, str(ROOT / 'examples/fixture_annotator.py')], 'version': 'chapter-fixture-v1'})
    config = save('plan.json', {'primary': primary, 'reviewer': primary, 'sample_every': 1,
                              'spoilers': 'hide', 'mode': 'cast', 'demo_segments': 3})
    pool = {}
    for index, speaker in enumerate(('Serena', 'Vivian', 'Ryan')):
        pool[f'voice-{index + 1}'] = ({'backend': 'mlx', 'model': str(args.model.resolve()),
            'speaker': speaker, 'language': 'Chinese', 'seed': 42 + index} if args.model else {'backend': 'tone'})
    pool_file = save('pool.json', pool)
    cli('init', ROOT / 'examples/production-chapter.txt', '--work', book)
    cli('plan', book, '--file', config)
    cli('annotate', book, '--max-calls', 1, codes=(0, 2))
    cli('annotate', book, '--max-calls', 1, codes=(0, 2))
    cast = cli('casting', book, '--pool', pool_file)
    cli('casting', book, '--file', save('casting.json', cast))
    demo = cli('demo', book)
    if args.model and not args.approve_test_demo:
        print(json.dumps({'phase': 'demo', 'work': str(book), 'samples': demo['samples']}, ensure_ascii=False))
        return
    cli('approve-demo', book)
    cli('run', book)
    cli('export', book, '--output', out)
    original = cli('segments', book)
    revision = cli('history', book)['current']
    cli('history', book, '--pin', revision)
    manifest = json.loads((out / 'manifest.json').read_text())
    target = manifest['chapters'][0]['segments'][1]
    located = cli('locate', book, '--manifest', out / 'manifest.json', '--chapter', 1, '--at', target['start'])
    if located['matches'][0]['id'] != target['id']:
        raise AssertionError('Playback time did not identify the original source segment')
    candidate = cli('repair', book, target['id'], '--reading-text', '小雨，把伞放在门边。')
    if cli('segments', book) != original:
        raise AssertionError('Candidate changed adopted project state')
    cli('adopt', book, candidate['id'])
    revised = cli('segments', book)
    if any(a['audio_sha'] != b['audio_sha'] for a, b in zip(original, revised) if a['id'] != target['id']):
        raise AssertionError('Unrelated audio was regenerated')
    cli('locate', book, '--revision', manifest['revision'], '--chapter', 1, '--at', target['start'])
    cli('restore', book, revision, '--segment', target['id'])
    restored = cli('segments', book)
    if [s['audio_sha'] for s in restored] != [s['audio_sha'] for s in original]:
        raise AssertionError('Restoration did not preserve exact original audio')
    cleanup = cli('clean', book, '--candidate-bytes', 0)
    cli('clean', book, '--candidate-bytes', 0, '--apply')
    if (book / 'source.txt').read_bytes() != (ROOT / 'examples/production-chapter.txt').read_bytes():
        raise AssertionError('Source changed')
    report = {'passed': True, 'segments': len(original), 'real_annotation': args.ollama,
              'real_speech': bool(args.model), 'listening_verified': False,
              'demo_approval': 'automated integration test', 'work': str(book), 'export': str(out),
              'restored_revision': revision, 'source_sha256': hashlib.sha256((book / 'source.txt').read_bytes()).hexdigest(),
              'cleanup_bytes': cleanup['bytes'], 'scope': 'One original chapter; no whole-book or perceptual quality claim'}
    save('report.json', report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
