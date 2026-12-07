"""Pinned IndexTTS 2.5 metadata, delivery policy and lazy MLX adapter."""
from __future__ import annotations

import gc
from contextlib import ExitStack, contextmanager, redirect_stdout
import hashlib
from importlib import metadata, util, import_module
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import warnings
import wave
import weakref

from .models import ModelInspection

ENGINE_REVISION = '78e83f12e1a3fb41a008d4f00918565eae96ef48'
ENGINE_REPOSITORY = 'https://github.com/blossomstack/mlx-indextts'
OPTIMIZATION_VERSION = 'blossom-native-metal-compiled-v1'
EMOTIONS = ('happy','angry','sad','afraid','disgusted','melancholic','surprised','calm')
LANGUAGES = {'chinese':'zh','english':'en','japanese':'ja','spanish':'es','arabic':'ar'}
OPTIONS = {'optimization','diffusion_steps','emotion_map'}
ENGINE_FILES = {
    'generate_v25.py': '7430282cacf5dd62778bd096b0c14ac1c13c4019e9c37f2ee55361fb698e7c13',
    'models/s2mel/length_regulator.py': '9fe6b79985606732e9c0c336c113847b8fb40f8df12767cb1fa5da6cdaf0d697',
    'models/s2mel/dit.py': '27a517aa0dd7f665c8117d763d87f83266b2972ab8f2c3b1456eba6164369a9a',
    'models/s2mel/wavenet.py': '7cbe9023b4465797c26561e9f22a80345e71bbbdb37b625c07ccc324936116a2',
}


def encoder_paths(root):
    w2v = root.parent/'w2v-bert-2.0'
    if not w2v.is_dir():
        w2v = root.parent/'facebook-w2v-bert-2.0'
    w2v = Path(os.environ.get('INDEXTTS_W2V_BERT_DIR', w2v)).expanduser().resolve()
    camp = root/'campplus.safetensors'
    if not camp.is_file():
        camp = root/'campplus_cn_common.bin'
    if not camp.is_file():
        hub = Path(os.environ.get('HF_HUB_CACHE', Path(os.environ.get('HF_HOME', Path.home()/'.cache'/'huggingface'))/'hub'))
        camp = hub/'models--funasr--campplus'/'snapshots'/'e4b6ede7ce16997aff4ae69fbca1f0175e2afede'/'campplus_cn_common.bin'
    camp = Path(os.environ.get('INDEXTTS_CAMPPLUS_PATH', camp)).expanduser().absolute()
    return w2v, camp


def _hash_file(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _json_file(path):
    data = Path(path).read_bytes()
    if len(data) > 1_048_576:
        raise ValueError('IndexTTS metadata exceeds 1 MiB')
    return json.loads(data)


def model_info(model):
    root = Path(model).expanduser().resolve()
    if not root.is_dir():
        raise ValueError('IndexTTS requires a local converted model directory')
    manifest = _json_file(root/'model_manifest.json')
    if (not isinstance(manifest, dict) or manifest.get('model_family') != 'IndexTTS'
            or str(manifest.get('model_version')) != '2.5' or manifest.get('format_version') != 1):
        raise ValueError('IndexTTS requires a converted 2.5 model manifest, format 1')
    required = {'source_repository','source_revision','source_files','converter_revision',
                'converted_at','dtype','quantization','components','tokenizer','supported_languages',
                'semantic_codec_frame_rate','required_auxiliary_resources','speaker_cache_schema_version'}
    if required - manifest.keys():
        raise ValueError('Incomplete IndexTTS manifest: ' + ', '.join(sorted(required - manifest.keys())))
    if not isinstance(manifest['source_files'],list) or not manifest['source_files']:
        raise ValueError('IndexTTS manifest requires source file records')
    components = manifest['components']
    if not isinstance(components,dict) or not components:
        raise ValueError('IndexTTS manifest requires component records')
    for component in components.values():
        fields = {'source_tensors','mapped_tensors','ignored','missing'}
        if not isinstance(component,dict) or fields - component.keys():
            raise ValueError('Incomplete IndexTTS component record')
        if any(type(component[k]) is not int or component[k] < 0 for k in ('source_tensors','mapped_tensors')):
            raise ValueError('Invalid IndexTTS component tensor counts')
        if component['missing']:
            raise ValueError('IndexTTS conversion has unmapped required tensors')
    revision = manifest.get('source_revision')
    if not isinstance(revision,str) or len(revision) != 40 or any(c not in '0123456789abcdef' for c in revision):
        raise ValueError('IndexTTS manifest requires an immutable source revision')
    languages = manifest.get('supported_languages')
    if not isinstance(languages,list) or not languages or any(x not in LANGUAGES.values() for x in languages):
        raise ValueError('Invalid IndexTTS language metadata')
    names = ['model_manifest.json','config.yaml']
    if (root/'reference-stats.safetensors').is_file():
        names.append('reference-stats.safetensors')
    else:
        names.extend(['feat1.pt','feat2.pt','wav2vec2bert_stats.pt'])
    try:
        names += [manifest['components'][key]['file'] for key in ('gpt','codec','s2mel','bigvgan')]
        names += [manifest['tokenizer']['filename']]
    except (KeyError, TypeError):
        raise ValueError('IndexTTS manifest is missing component or tokenizer filenames') from None
    if any(components[key]['file'] != key + '.safetensors' for key in ('gpt','codec','s2mel','bigvgan')):
        raise ValueError('IndexTTS manifest must identify the runtime component filenames')
    if manifest['tokenizer']['filename'] != 'multilingual_zh_ja_yue_char_del.tiktoken':
        raise ValueError('IndexTTS manifest must identify the runtime 2.5 tokenizer filename')
    if (root/'glossary.yaml').exists(): names.append('glossary.yaml')
    stamps = []
    for name in names:
        if not isinstance(name,str) or Path(name).name != name:
            raise ValueError('IndexTTS resource names must be local filenames')
        path = root/name
        stat = path.stat()
        if not path.is_file() or not stat.st_size:
            raise ValueError(f'Missing IndexTTS resource: {name}')
        stamps.append((name,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino))
    w2v, camp = encoder_paths(root)
    for path in [w2v/name for name in ('config.json','preprocessor_config.json','model.safetensors')] + [camp]:
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f'Missing local reference encoder: {path}; prepare W2V-BERT and CAMPPlus before synthesis')
        stat = path.stat()
        stamps.append((str(path),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino))
    fingerprint = hashlib.sha256(json.dumps([manifest,stamps],sort_keys=True).encode()).hexdigest()
    return {'fingerprint':fingerprint,'revision':revision,'languages':languages,
            'variant':'IndexTTS-2.5','voice_cloning':True,'emotion_control':True,
            'instruction_control':False,'native_sample_rate':22050,'output_sample_rate':24000}


def runtime_status():
    """Dependency metadata only; never initialize Metal or download weights."""
    expected = {'mlx-indextts':'0.2.0','mlx':'0.32.4','soxr':'1.1.0','torch':'2.10.0','torchaudio':'2.10.0'}
    versions = {}
    for name in expected:
        try: versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError: versions[name] = None
    verified = False
    try:
        origin = json.loads(metadata.distribution('mlx-indextts').read_text('direct_url.json') or '{}')
        vcs = origin.get('vcs_info', {})
        pinned = (origin.get('url', '').removesuffix('.git') == ENGINE_REPOSITORY
                  and vcs.get('vcs') == 'git' and vcs.get('commit_id') == ENGINE_REVISION)
        spec = util.find_spec('mlx_indextts')
        root = Path(spec.origin).parent if spec and spec.origin else None
        verified = pinned and bool(root) and all(_hash_file(root/name) == digest for name,digest in ENGINE_FILES.items())
    except (OSError, ValueError, AttributeError, ImportError):
        pass
    return {'ready':versions == expected and verified, 'versions':versions, 'expected':expected,
            'engine_verified':verified,
            'engine_revision':ENGINE_REVISION,
            'hint':'Install the pinned IndexTTS environment with sh setup.sh indextts.'}


def _vector(value):
    if not isinstance(value,dict) or not value or set(value)-set(EMOTIONS):
        raise ValueError('An emotion vector must use the eight supported emotion names')
    if any(type(v) not in (int,float) or not math.isfinite(v) or not 0 <= v <= 1 for v in value.values()):
        raise ValueError('Emotion weights must be finite values from 0 to 1')
    if sum(value.values()) > 1.000001:
        raise ValueError('Emotion vector weights must sum to at most 1')
    return dict(value)


def validate_options(voice):
    options = voice.options
    if not isinstance(options,dict) or set(options)-OPTIONS:
        raise ValueError('Unknown IndexTTS voice options')
    if options.get('optimization','compiled') not in ('compiled','baseline'):
        raise ValueError('optimization must be compiled or baseline')
    steps = options.get('diffusion_steps',25)
    if type(steps) is not int or not 1 <= steps <= 100:
        raise ValueError('diffusion_steps must be an integer from 1 to 100')
    mapping = options.get('emotion_map',{})
    if not isinstance(mapping,dict) or any(not isinstance(k,str) or not k.strip() for k in mapping):
        raise ValueError('emotion_map must map annotation labels to vectors')
    for value in mapping.values(): _vector(value)


def delivery(voice, emotion):
    validate_options(voice)
    if voice.emotion_mode in ('skip','reference'): return None
    label = emotion.strip().lower()
    mapping = {k.lower():v for k,v in voice.options.get('emotion_map',{}).items()}
    if label in mapping: return _vector(mapping[label])
    if label in ('','neutral'): return {'calm':.3}
    if label in EMOTIONS: return {label:.3}
    raise ValueError(f'Unknown emotion annotation {emotion!r}; add an explicit emotion_map entry')


def voice_issues(voice, emotion, info):
    issues = []
    def add(code,message): issues.append({'code':code,'message':message})
    if voice.speed != 1: add('configuration','IndexTTS production requires speed 1.0')
    if voice.clone_mode != 'reference': add('configuration','IndexTTS clone_mode must be reference')
    if voice.speaker or voice.reference_text: add('configuration','IndexTTS uses reference audio, not preset speakers or transcripts')
    if not voice.reference_audio or not Path(voice.reference_audio).is_file(): add('configuration','IndexTTS requires existing reference audio')
    else:
        try:
            with wave.open(str(voice.reference_audio), 'rb') as recording:
                if recording.getnframes() < recording.getframerate() or recording.getsampwidth() != 2 or recording.getnchannels() not in (1,2):
                    raise ValueError('Use a PCM16 mono/stereo WAV reference of at least one second')
        except (OSError,ValueError,wave.Error,EOFError) as error:
            add('configuration',f'Invalid reference recording: {error}')
    if voice.emotion_mode not in ('strict','reference','skip'): add('configuration','Invalid emotion_mode')
    if voice.instruct.strip() and voice.emotion_mode != 'skip': add('instruction_unsupported','IndexTTS uses explicit emotion vectors; free-text instructions are unsupported')
    language = LANGUAGES.get(voice.language.lower(),voice.language.lower())
    if language not in {'auto', *info['languages']}: add('configuration',f'Unsupported IndexTTS language: {voice.language}')
    try: delivery(voice,emotion)
    except (ValueError,TypeError,AttributeError) as error: add('emotion_mapping',str(error))
    return issues


@contextmanager
def _native_model_view(root):
    """Expose the preflighted weights to blossomstack without modifying the originals."""
    _, camp = encoder_paths(root)
    if (root/'reference-stats.safetensors').is_file() and camp == root/'campplus.safetensors':
        yield root
        return
    with tempfile.TemporaryDirectory(prefix='raradio-indextts-') as directory:
        view = Path(directory)
        _stage_native_model(root, camp, view)
        yield view


def _stage_native_model(root, camp, view):
    for name in ('model_manifest.json', 'config.yaml', 'gpt.safetensors', 'codec.safetensors',
                 's2mel.safetensors', 'bigvgan.safetensors', 'multilingual_zh_ja_yue_char_del.tiktoken'):
        (view/name).symlink_to(root/name)
    if (root/'glossary.yaml').is_file():
        (view/'glossary.yaml').symlink_to(root/'glossary.yaml')

    stats_name = 'reference-stats.safetensors'
    if (root/stats_name).is_file():
        (view/stats_name).symlink_to(root/stats_name)
    else:
        torch = import_module('torch')
        mx = import_module('mlx.core')
        def load_tensor(name):
            return torch.load(root/name, map_location='cpu', weights_only=True)
        stats = load_tensor('wav2vec2bert_stats.pt')
        tensors = {'mean': stats['mean'], 'std': torch.sqrt(stats['var']),
                   'emotion': load_tensor('feat2.pt'), 'speaker': load_tensor('feat1.pt')}
        mx.save_safetensors(str(view/stats_name),
                            {name: mx.array(value.detach().numpy()) for name, value in tensors.items()})

    native_camp = view/'campplus.safetensors'
    if camp.suffix == '.safetensors':
        native_camp.symlink_to(camp)
    else:
        torch = import_module('torch')
        state = torch.load(camp, map_location='cpu', weights_only=True)
        weights = import_module('mlx_indextts.models.campplus').convert_state_dict(state)
        import_module('mlx.core').save_safetensors(str(native_camp), weights)


def _prepare_reference_encoders(model, root):
    """Use the same local W2V weights as preflight, without changing process-wide paths."""
    w2v, _ = encoder_paths(root)
    model.semantic_model = import_module('mlx_indextts.models.w2v_bert').W2VBert(w2v)
    stats = import_module('mlx.core').load(str(model.model_dir/'reference-stats.safetensors'))
    model.semantic_mean, model.semantic_std = stats['mean'], stats['std']
    model._init_campplus()
    model._preprocessing_initialized = True


class IndexTTSBackend:
    """One fixed-weight model with content-addressed reusable speaker caches."""
    def __init__(self):
        runtime = runtime_status()
        self.version = f'indextts25-pcm24k-v1/{ENGINE_REVISION}/{OPTIMIZATION_VERSION}/' + json.dumps(runtime['versions'],sort_keys=True)
        self._model = None
        self._identity = None
        self._bound = {}
        self._cache_dir = None
        self._temporary = None
        self._model_files = ExitStack()
        weakref.finalize(self, self._model_files.close)

    @staticmethod
    def inspect_model(model):
        info = model_info(model)
        return ModelInspection(info['fingerprint'], dict(info, runtime=runtime_status()))

    @staticmethod
    def inspect_voice(voice, emotion, expressive, model):
        info = model.metadata
        details = dict(info, source_revision=info['revision'],
                       optimization=voice.options.get('optimization', 'compiled'))
        issues = voice_issues(voice, emotion, info)
        runtime = info['runtime']
        if not runtime['ready']:
            issues.append({'code': 'runtime', 'message': runtime['hint']})
        return details, issues

    def prepare_model(self, model_path, revision, project_root):
        self._bound[model_path] = revision
        self._cache_dir = Path(project_root) / 'speaker-cache' / 'indextts-v1'

    def _load(self, voice, info):
        state = runtime_status()
        if not state['ready']: raise RuntimeError(state['hint'])
        identity = (voice.model,info['fingerprint'],voice.options.get('optimization','compiled'))
        if self._bound.get(voice.model,info['fingerprint']) != info['fingerprint']:
            raise ValueError('IndexTTS model changed after preflight; run preflight again')
        core = import_module('mlx.core')
        if identity != self._identity:
            self._model = None
            self._identity = None
            gc.collect()
            core.clear_cache()
            core.set_cache_limit(2*1024**3)
            cls = import_module('mlx_indextts.generate_v25').IndexTTSv25
            self._model_files.close()
            with ExitStack() as loading:
                root = Path(voice.model).expanduser().resolve()
                view = loading.enter_context(_native_model_view(root))
                model = cls(str(view), memory_limit_gb=14, reference_backend='mlx', vocoder_backend='metal')
                if model.model_revision != info['revision']:
                    raise ValueError('Loaded IndexTTS model revision mismatch')
                if voice.options.get('optimization','compiled') == 'compiled':
                    from .indextts_optimizations import optimize
                    optimize(model)
                self._model_files.enter_context(loading.pop_all())
            self._model, self._identity = model, identity
        return core,self._model

    def _reference(self, model, voice, info):
        if self._cache_dir is None:
            self._temporary = tempfile.TemporaryDirectory(prefix='raradio-speakers-')
            self._cache_dir = Path(self._temporary.name)
        self._cache_dir.mkdir(parents=True,exist_ok=True)
        digest = _hash_file(voice.reference_audio)
        key = hashlib.sha256((digest+info['fingerprint']+ENGINE_REVISION).encode()).hexdigest()
        path = self._cache_dir/(key+'.npz')
        loader = import_module('mlx_indextts.speaker_cache_v25').load_speaker_cache
        if path.exists():
            cached = loader(path,model_revision=info['revision'])
            if cached.metadata['source_audio_sha256'] != digest: raise ValueError('Speaker cache reference mismatch')
        else:
            try:
                with tempfile.TemporaryDirectory(dir=self._cache_dir) as tmp:
                    temporary = Path(tmp)/'speaker.npz'
                    _prepare_reference_encoders(model, Path(voice.model).expanduser().resolve())
                    model.save_speaker(str(voice.reference_audio),str(temporary))
                    cached = loader(temporary,model_revision=info['revision'])
                    if cached.metadata['source_audio_sha256'] != digest: raise ValueError('Speaker reference changed during preparation')
                    temporary.replace(path)
            finally:
                model._reference_cache.clear()
                model.cache = {}
                model.release_preprocessing_models()
        return str(path)

    def synthesize(self,text,voice,emotion,output):
        from .backends import _validate_input, _write_pcm
        _validate_input(text,voice)
        info = model_info(voice.model)
        issues = voice_issues(voice,emotion,info)
        if issues: raise ValueError('; '.join(i['message'] for i in issues))
        if not math.isfinite(voice.temperature) or voice.temperature < 0: raise ValueError('Invalid temperature')
        vector = delivery(voice,emotion)
        with warnings.catch_warnings(), redirect_stdout(sys.stderr):
            core,model = self._load(voice,info)
            reference = self._reference(model,voice,info)
            warnings.filterwarnings('error', message='generation reached max_mel_tokens=.*',category=RuntimeWarning)
            audio = model.generate(text=text,reference_audio=reference,emotion=vector,
                language=LANGUAGES.get(voice.language.lower(),voice.language.lower()),seed=voice.seed,
                diffusion_steps=voice.options.get('diffusion_steps',25),temperature=voice.temperature,
                max_mel_tokens=1500,emo_alpha=1.0,use_random=False,interval_silence=0,
                segment_overlap_ms=0,verbose=False)
        if vector is not None and model.last_generation_info.get('emotion_source') != 'explicit':
            raise ValueError('IndexTTS did not apply explicit emotion control')
        core.synchronize()
        if model.sample_rate != 22050: raise ValueError('Unexpected IndexTTS sample rate')
        soxr = import_module('soxr')
        samples = soxr.resample(audio,22050,24000,quality='HQ')
        if samples.ndim != 1: raise ValueError('IndexTTS must produce mono audio')
        _write_pcm(output,samples.tolist(),24000)
