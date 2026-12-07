"""Metadata-only TTS preflight and explicit, reversible delivery degradation."""

from contextlib import closing
from dataclasses import replace
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.request import urlopen

from .models import Segment


class CapabilityDecisionRequired(ValueError):
    def __init__(self, report):
        super().__init__('TTS preflight needs a decision; skip emotion for the listed voices or change their model/configuration')
        self.report = report


def read_model_config(model):
    """Read config.json only: local directory, cached main revision, or public Hub.

    No model imports, weights, or GPU initialization. Unknown metadata fails closed.
    Local directory names and repository names are never capability evidence.
    """
    path = Path(model).expanduser()
    revision = None
    if path.is_dir():
        raw = (path / 'config.json').read_bytes()
    else:
        if not re.fullmatch(r'[\w.-]+/[\w.-]+', model) or '..' in model.split('/'):
            raise ValueError('Provide an existing model directory or a public owner/repository ID')
        hf_home = Path(os.environ.get('HF_HOME', Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'huggingface'))
        hub = Path(os.environ.get('HF_HUB_CACHE', os.environ.get('HUGGINGFACE_HUB_CACHE', hf_home / 'hub')))
        repo = hub / ('models--' + model.replace('/', '--'))
        ref = repo / 'refs/main'
        revision = ref.read_text().strip() if ref.is_file() else ''
        config = repo / 'snapshots' / revision / 'config.json'
        if re.fullmatch(r'[a-fA-F0-9]{40,64}', revision) and config.is_file():
            raw = config.read_bytes()
        else:
            if os.environ.get('HF_HUB_OFFLINE', '').upper() in ('1', 'ON', 'YES', 'TRUE'):
                raise ValueError('Model config is not cached and HF_HUB_OFFLINE is set; provide a local snapshot')
            with urlopen(f'https://huggingface.co/{model}/resolve/main/config.json', timeout=10) as response:
                raw = response.read(1_048_577)
                revision = response.headers.get('X-Repo-Commit', '')
        if not re.fullmatch(r'[a-fA-F0-9]{40,64}', revision):
            raise ValueError('Cannot verify immutable Hub revision; provide an existing local snapshot')
    if len(raw) > 1_048_576:
        raise ValueError('Model config exceeds 1 MiB')
    config = json.loads(raw)
    if not isinstance(config, dict):
        raise ValueError('Model config must be an object')
    # Transport metadata is authoritative; never accept this from the JSON body.
    config['_raradio_revision'] = revision
    return config


def qwen_capabilities(config):
    if config.get('model_type') != 'qwen3_tts':
        raise ValueError('MLX adapter supports Qwen3-TTS models only')
    kind, size = config.get('tts_model_type'), config.get('tts_model_size')
    if kind not in ('base', 'custom_voice'):
        raise ValueError('MLX adapter supports Base and CustomVoice models only')
    if size not in ('0b6', '1b7'):
        raise ValueError('Unknown Qwen3-TTS model size; expected tts_model_size 0b6 or 1b7')
    control = kind == 'custom_voice' and size == '1b7'
    return {'variant': kind, 'size': {'0b6': '0.6B', '1b7': '1.7B'}[size],
            'emotion_control': control, 'instruction_control': control}


def delivery_inputs(voice, emotion):
    """Suppress only at synthesis time; the saved annotation and instruction survive."""
    if voice.emotion_mode == 'skip':
        return replace(voice, instruct=''), 'neutral'
    return voice, emotion


def _issues(voice, config, caps, requires_emotion):
    issues = []

    def add(code, message):
        if not any(i['code'] == code and i['message'] == message for i in issues):
            issues.append({'code': code, 'message': message})

    if voice.emotion_mode not in ('strict', 'reference', 'skip'):
        add('configuration', 'emotion_mode must be strict, reference or skip')
    if voice.speed != 1.0:
        add('configuration', 'Qwen3-TTS requires speed 1.0')
    talker = config.get('talker_config', {})
    languages = talker.get('codec_language_id', {})
    if not isinstance(languages, dict) or not languages:
        add('metadata', 'Missing supported language metadata in talker_config.codec_language_id')
    elif voice.language.lower() not in {'auto', *languages}:
        add('configuration', f'Unsupported language: {voice.language}')
    effective, _ = delivery_inputs(voice, 'neutral')
    if not caps['instruction_control'] and effective.instruct.strip():
        add('emotion_unsupported', f"Qwen3-TTS {caps['size']} {caps['variant']} does not support delivery instructions")
    if caps['variant'] == 'base':
        if voice.speaker:
            add('configuration', 'Base requires reference audio, not a preset speaker')
        if not voice.reference_audio or not Path(voice.reference_audio).is_file():
            add('configuration', 'Base requires an existing reference audio file')
        if voice.clone_mode == 'icl':
            if not voice.reference_text or not voice.reference_text.strip():
                add('configuration', 'Base ICL requires the reference transcript')
        elif voice.clone_mode == 'xvector':
            if voice.reference_text:
                add('configuration', 'Base xvector does not accept a reference transcript')
        else:
            add('configuration', 'Base clone_mode must be icl or xvector')
    else:
        if voice.emotion_mode == 'reference':
            add('configuration', 'CustomVoice requires emotion_mode strict or skip')
        if voice.reference_audio or voice.reference_text:
            add('configuration', 'CustomVoice does not accept reference audio or transcripts')
        if voice.clone_mode != 'icl':
            add('configuration', 'CustomVoice requires the default clone_mode')
        speakers = talker.get('spk_id', {})
        if not isinstance(speakers, dict) or not speakers:
            add('metadata', 'Missing supported speaker metadata in talker_config.spk_id')
        elif not voice.speaker or voice.speaker.lower() not in speakers:
            add('configuration', f'Unsupported CustomVoice speaker: {voice.speaker!r}')
    ignored = voice.emotion_mode == 'skip' or (caps['variant'] == 'base' and voice.emotion_mode == 'reference')
    if requires_emotion and not caps['emotion_control'] and not ignored:
        add('emotion_unsupported', f"Qwen3-TTS {caps['size']} {caps['variant']} cannot apply emotion annotations")
    return issues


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
                                       'Base uses the reference delivery; emotion annotations do not control synthesis')
        if voice.backend == 'tone':
            report.update(variant='diagnostic', size=None, emotion_control=False, instruction_control=False,
                          note='Diagnostic tones only; no speech or emotion is produced')
            continue
        if voice.reference_audio:
            voice = replace(voice, reference_audio=str(project.root / voice.reference_audio))
        if voice.backend == 'indextts-mlx':
            from .indextts import model_info, runtime_status, voice_issues
            try:
                key = ('indextts-mlx', voice.model)
                if key not in configs:
                    configs[key] = (model_info(voice.model), runtime_status())
                info, runtime = configs[key]
                report.update(info)
                report['optimization'] = voice.options.get('optimization', 'compiled')
                report['runtime'] = runtime
                issues = voice_issues(voice, emotion, info)
                if not runtime['ready']:
                    issues.append({'code':'runtime','message':runtime['hint']})
                if voice.emotion_mode == 'reference':
                    report['delivery_note'] = 'Reference delivery is used; saved emotion annotations are not applied'
            except (ValueError,OSError,KeyError,TypeError,AttributeError) as exc:
                issues = [{'code':'metadata','message':f'Cannot verify IndexTTS capabilities: {exc}'}]
            for issue in issues:
                if issue not in report['issues']: report['issues'].append(issue)
            continue
        try:
            if voice.backend != 'mlx':
                raise ValueError(f'Unsupported backend: {voice.backend}')
            if voice.model not in configs:
                try:
                    configs[voice.model] = read_model_config(voice.model)
                except (ValueError, OSError, HTTPException) as exc:
                    configs[voice.model] = str(exc)
            config = configs[voice.model]
            if isinstance(config, str):
                raise ValueError(config)
            caps = qwen_capabilities(config)
            report.update(caps)
            report['revision'] = config.get('_raradio_revision')
            issues = _issues(voice, config, caps, expressive or emotion.strip().lower() not in ('', 'neutral'))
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


def qwen_revisions(report):
    return {voice['model']: voice['revision'] for voice in report['voices'] if voice['backend'] == 'mlx'}


def qwen_revision(voice, revisions):
    """Reuse the revision selected by preflight, or resolve it once per operation."""
    if voice.backend != 'mlx':
        return None
    if voice.model not in revisions:
        try:
            revisions[voice.model] = (None if Path(voice.model).expanduser().is_dir()
                                      else read_model_config(voice.model).get('_raradio_revision'))
        except HTTPException as exc:
            raise ValueError(f'Cannot verify Qwen model revision: {exc}') from exc
    return revisions[voice.model]


def bind_models(backend, report, project=None):
    """Bind only the built-in MLX loader; diagnostic/custom test adapters need none."""
    from .backends import MlxBackend
    from .indextts import IndexTTSBackend
    if isinstance(backend, IndexTTSBackend):
        if project is not None: backend.bind_project(project.root)
        for voice in report['voices']:
            if voice['backend'] == 'indextts-mlx':
                backend.bind_model(voice['model'], voice.get('fingerprint'))
    if isinstance(backend, MlxBackend):
        for voice in report['voices']:
            if voice['backend'] == 'mlx':
                backend.bind_model(voice['model'], voice.get('revision'))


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
