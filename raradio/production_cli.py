"""CLI surface for opt-in, model-independent chapter production."""

import json
from pathlib import Path

from .production import Production, demo_current


COMMANDS = ('plan', 'annotate', 'casting', 'demo', 'approve-demo', 'locate',
            'repair', 'adopt', 'history', 'restore', 'clean', 'advance')


def register(commands):
    for name in COMMANDS:
        parser = commands.add_parser(name, help={
            'plan': 'Show or save an explicit production plan',
            'annotate': 'Resume bounded primary and optional review annotation',
            'casting': 'Prepare a voice-pool proposal or apply selected role overrides',
            'demo': 'Generate representative samples without approving them',
            'approve-demo': 'Record explicit approval of the current demo',
            'locate': 'Find source segments by export timestamp or source text',
            'repair': 'Render an isolated local correction, optionally adopting it',
            'adopt': 'Adopt an unchanged candidate and refresh the last export',
            'history': 'List or pin recoverable production revisions',
            'restore': 'Restore a revision, optionally for one segment',
            'clean': 'Preview cleanup; --apply removes listed candidates or old history',
            'advance': 'Advance until casting, demo approval, a budget or review needs attention',
        }[name])
        parser.add_argument('work', type=Path)
        if name in ('plan', 'casting'):
            parser.add_argument('--file', type=Path)
        if name == 'casting':
            parser.add_argument('--pool', type=Path)
        if name in ('annotate', 'advance'):
            parser.add_argument('--max-calls', type=int, default=20)
            parser.add_argument('--chapter', type=int)
        if name == 'advance':
            parser.add_argument('--limit', type=int)
        if name == 'locate':
            parser.add_argument('--manifest', type=Path)
            parser.add_argument('--revision')
            parser.add_argument('--chapter', type=int)
            parser.add_argument('--at')
            parser.add_argument('--text')
        if name == 'repair':
            parser.add_argument('segment')
            parser.add_argument('--speaker')
            parser.add_argument('--emotion')
            parser.add_argument('--reading-text', help='Explicit local pronunciation/reading override; source is preserved')
            parser.add_argument('--instruct', help='Local delivery instruction, only for supported voices')
            parser.add_argument('--seed', type=int)
            parser.add_argument('--adopt', action='store_true')
        if name == 'adopt':
            parser.add_argument('candidate')
        if name == 'history':
            parser.add_argument('--pin')
            parser.add_argument('--unpin')
        if name == 'restore':
            parser.add_argument('revision')
            parser.add_argument('--segment')
        if name == 'clean':
            parser.add_argument('--candidate-bytes', type=int)
            parser.add_argument('--speaker-cache', action='store_true', help='Also remove rebuildable IndexTTS speaker caches; keep reference recordings')
            parser.add_argument('--history', action='store_true', help='Also remove unprotected old revisions and their unreferenced audio')
            parser.add_argument('--apply', action='store_true')


def _load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def dispatch(project, args):
    prod = Production(project)
    name = args.command
    if name == 'plan':
        return prod.plan(_load(args.file) if args.file else None), 0
    if name == 'annotate':
        result = prod.annotate(args.max_calls, args.chapter)
        # Annotation completion is independent of voice selection and audio.
        pending = result['pending_analysis'] or result['pending_review']
        return result, 2 if pending else 0
    if name == 'casting':
        if args.file and args.pool:
            raise ValueError('Choose --file or --pool')
        if args.file:
            return prod.cast_apply(_load(args.file), args.file.resolve().parent), 0
        return prod.casting(_load(args.pool) if args.pool else None), 0
    if name in ('demo', 'approve-demo'):
        return getattr(prod, name.replace('-', '_'))(), 0
    if name == 'locate':
        return prod.locate(manifest=args.manifest, revision=args.revision, chapter=args.chapter, at=args.at, text=args.text), 0
    if name == 'repair':
        return prod.repair(args.segment, speaker=args.speaker, emotion=args.emotion,
                           reading_text=args.reading_text, instruct=args.instruct, seed=args.seed, adopt=args.adopt), 0
    if name == 'adopt':
        return prod.adopt(args.candidate), 0
    if name == 'history':
        if args.pin and args.unpin:
            raise ValueError('Choose --pin or --unpin')
        return (prod.pin(args.pin or args.unpin, bool(args.pin)) if args.pin or args.unpin else prod.history()), 0
    if name == 'restore':
        return prod.restore(args.revision, args.segment), 0
    if name == 'clean':
        return prod.clean(args.candidate_bytes, args.apply, history=args.history, speaker_cache=args.speaker_cache), 0
    from .capabilities import require_preflight
    require_preflight(project)
    result = prod.annotate(args.max_calls, args.chapter)
    rows = project.segments()
    if result['pending_review'] or any(r['status'] == 'PENDING_PARSE' for r in rows):
        return dict(result, phase='annotation'), 2
    cast = project.casting()
    if any(not c.get('confirmed') or not c.get('voice') for c in cast['characters'].values()):
        return dict(result, phase='casting'), 2
    plan = prod.plan()
    demo = prod._read('demo', {})
    stale = not demo_current(project, demo)
    if plan.get('require_demo', True) and (not demo.get('approved') or stale):
        if not demo or stale:
            demo = prod.demo()
        return dict(result, phase='demo', demo=demo), 2
    result = project.run(limit=args.limit)
    return dict(result, phase='review' if result['remaining'] else 'complete'), 2 if result['remaining'] else 0
