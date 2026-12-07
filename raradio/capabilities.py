"""Metadata-only TTS preflight and explicit, reversible delivery degradation."""

from contextlib import closing
from dataclasses import replace
from http.client import HTTPException
import json
import sqlite3

from .backends import get_backend_type
from .models import Segment


class CapabilityDecisionRequired(ValueError):
    def __init__(self, report):
        super().__init__('TTS preflight needs a decision; skip emotion for the listed voices or change their model/configuration')
        self.report = report


def preflight(project, db=None, *, request=None):
    """Check all assigned voices and local overrides before a batch, or one repair.

    Capability reports contain voice IDs and counts, never prose or character names.
    Read-only callers do not opt a legacy project into production history.
    """
    from .production import exists, get
    if db is None:
        with closing(sqlite3.connect(project.root / 'state.sqlite3')) as connection:
            connection.row_factory = sqlite3.Row
            return preflight(project, connection, request=request)
    cast = project.casting()
    expressive = exists(db) and get(db, 'plan', {}).get('mode') == 'expressive'
    requests = []
    if request is not None:
        requests.append(request)
    else:
        # Inspect configured roles even before annotation has assigned their lines.
        for key, char in cast['characters'].items():
            if char.get('confirmed') and char.get('voice') in cast['voices']:
                segment = Segment('', 0, '', 0, 0, 0, '', 'narration', speaker_id=key)
                requests.append((project._voice(segment, cast, settings={}), 'neutral'))
        for row in db.execute('SELECT payload FROM segments ORDER BY position'):
            segment = Segment(**json.loads(row[0]))
            char = cast['characters'].get(segment.speaker_id, {})
            if char.get('confirmed') and char.get('voice') in cast['voices']:
                requests.append((project._voice(segment, cast), segment.emotion))
    voices, configs = {}, {}
    for voice, emotion in requests:
        report = voices.setdefault(voice.id, {'voice_id': voice.id, 'backend': voice.backend,
                                  'model': voice.model, 'emotion_mode': voice.emotion_mode,
                                  'issues': [], 'actions': []})
        if voice.emotion_mode in ('skip', 'reference'):
            report['delivery_note'] = ('Emotion annotations and delivery instructions are suppressed by explicit choice'
                                       if voice.emotion_mode == 'skip' else
                                       'Reference delivery is used; saved emotion annotations do not control synthesis')
        if voice.reference_audio:
            voice = replace(voice, reference_audio=str(project.root / voice.reference_audio))
        try:
            adapter = get_backend_type(voice.backend)
            key = (voice.backend, voice.model)
            if key not in configs:
                try:
                    configs[key] = adapter.inspect_model(voice.model)
                except (ValueError, OSError, HTTPException) as exc:
                    configs[key] = str(exc)
            model = configs[key]
            if isinstance(model, str):
                raise ValueError(model)
            detail, issues = adapter.inspect_voice(voice, emotion, expressive, model)
            report.update(detail, revision=model.revision)
        except (ValueError, TypeError, AttributeError) as exc:
            issues = [{'code': 'metadata', 'message': f'Cannot verify model capabilities: {exc}'}]
        for issue in issues:
            if issue not in report['issues']:
                report['issues'].append(issue)
    for voice in voices.values():
        if any(i['code'] == 'emotion_unsupported' for i in voice['issues']):
            voice['actions'].append({'choice': 'skip_emotion',
                'argv': ['raradio', 'preflight', str(project.root), '--skip-emotion', '--voice', voice['voice_id']],
                'effect': 'Keep characters, voices, source and saved annotations; suppress emotion and delivery instructions for this voice'})
        if voice['issues']:
            voice['actions'].append({'choice': 'change_model',
                'effect': 'Edit this voice in the cast, choose a compatible model/configuration, then run preflight again',
                'inspect_argv': ['raradio', 'cast', str(project.root)]})
    return {'phase': 'capabilities', 'ready': all(not v['issues'] for v in voices.values()),
            'voices': list(voices.values()),
            'scope': 'Assigned voices and delivery controls only; metadata is read without loading weights. Hardware, inference and listening quality are not verified.'}


def require_preflight(project, db=None, *, request=None):
    report = preflight(project, db, request=request)
    if not report['ready']:
        raise CapabilityDecisionRequired(report)
    return report


def inspected_revisions(report):
    revisions = {}
    for voice in report['voices']:
        revisions.setdefault(voice['backend'], {})[voice['model']] = voice['revision']
    return revisions


def resolve_revision(voice, revisions):
    """Reuse one metadata decision per backend and model for the entire operation."""
    models = revisions.setdefault(voice.backend, {})
    if voice.model not in models:
        try:
            models[voice.model] = get_backend_type(voice.backend).inspect_model(voice.model).revision
        except HTTPException as exc:
            raise ValueError(f'Cannot verify model revision: {exc}') from exc
    return models[voice.model]


def prepare_model(backend, voice, revisions, project_root):
    revision = resolve_revision(voice, revisions)
    prepare = getattr(backend, 'prepare_model', None)
    if prepare is not None:
        prepare(voice.model, revision, project_root)
    return revision


def skip_emotion(project, voice_ids):
    """Persist an explicit per-voice choice using normal optimistic cast updates."""
    from .production import _hash
    cast = project.casting()
    token = _hash(cast)
    report = preflight(project)
    voices = {v['voice_id']: v for v in report['voices']}
    if not voice_ids or any(v not in voices or v not in cast['voices'] for v in voice_ids):
        raise ValueError('--skip-emotion requires --voice with an assigned voice ID (repeat for multiple voices)')
    for key in voice_ids:
        if any(i['code'] == 'metadata' for i in voices[key]['issues']):
            raise CapabilityDecisionRequired(report)
        cast['voices'][key]['emotion_mode'] = 'skip'
    project.configure(cast, expected_cast_hash=token)
    return preflight(project)
