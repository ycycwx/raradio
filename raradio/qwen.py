"""Qwen model metadata and delivery constraints, readable without MLX or weights."""

from dataclasses import replace
import json
import os
from pathlib import Path
import re
from urllib.request import urlopen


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


def voice_issues(voice, config, caps, requires_emotion):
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
