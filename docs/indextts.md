# IndexTTS cloning with emotion control

English | [简体中文](indextts.zh-CN.md)

The experimental `indextts-mlx` backend preserves reference voice cloning and explicit
emotion vectors. It uses the pinned [blossomstack MLX engine](https://github.com/blossomstack/mlx-indextts/tree/78e83f12e1a3fb41a008d4f00918565eae96ef48)
with native MLX reference encoding, fused attention and a Metal vocoder. The default
`compiled` profile adds device padding and compiled CFM on the loaded instance.
It shares the existing casting, demo approval, resume, repair and export commands.
There is no additional chat model or provider account.

On this branch the shared render cache uses the local model fingerprint as its revision. The original prototype at `7f6d5a6` included it in the voice input key. Existing cast files and reference recordings still work. On the first run from the new branch, generate a fresh demo, approve it after listening, rerender affected IndexTTS segments and recreate any pending IndexTTS repair candidates. Use a copy of an existing work directory when comparing the two versions.

## Prepare the runtime and local weights

```sh
sh setup.sh indextts
sh run.sh doctor --profile indextts
```

This installs both IndexTTS and Qwen support in `.venv`. The lockfile fixes the
engine revision and a compatible shared MLX runtime. `setup.sh mlx` removes the
IndexTTS extra; rerun `setup.sh indextts` to keep both. Doctor checks dependency
versions, the installed Git revision and critical engine source hashes without importing MLX or starting Metal.
It does not download models or establish GPU/audio quality.

Prepare a local converted IndexTTS **2.5** model using the pinned upstream's
conversion instructions. Required files include `model_manifest.json`,
`config.yaml`, the four component safetensors, the manifest's tokenizer,
`feat1.pt`, `feat2.pt`, and `wav2vec2bert_stats.pt`.
Also prepare `w2v-bert-2.0/{config.json,preprocessor_config.json,model.safetensors}`
beside the model directory, and `campplus_cn_common.bin` inside it. Alternatively,
set `INDEXTTS_W2V_BERT_DIR` and `INDEXTTS_CAMPPLUS_PATH` to existing local files.
The known CAMPPlus snapshot `e4b6ede7ce16997aff4ae69fbca1f0175e2afede` in the Hugging
Face cache is accepted when no explicit file is supplied. No random encoder or
different voice is substituted when weights are missing or incompatible.

Existing cast and model paths continue to work. For older conversions the adapter
prepares native reference weights in a private temporary directory at model load.
If available, it reads `reference-stats.safetensors` and `campplus.safetensors`
directly in place of the three reference `.pt` files and CAMPPlus checkpoint.
An explicit `INDEXTTS_CAMPPLUS_PATH` takes precedence. After the engine switch,
speaker caches and synthesized audio use the new revision; projects with a demo
approval gate require a new audition.

Use the [W2V-BERT](https://huggingface.co/facebook/w2v-bert-2.0) and
[CAMPPlus](https://huggingface.co/funasr/campplus) sources and retain their licenses.
Model and audio inputs remain local; check their provenance separately from the
engine license. See [third-party scope](../THIRD_PARTY.md).

## Configure a voice

This is one entry in a cast's `voices` object or a casting pool:

```json
{
  "backend": "indextts-mlx",
  "model": "/absolute/path/to/converted-IndexTTS-2.5",
  "reference_audio": "reference.wav",
  "clone_mode": "reference",
  "emotion_mode": "strict",
  "language": "Chinese",
  "seed": 42,
  "temperature": 0.8,
  "options": {
    "optimization": "compiled",
    "diffusion_steps": 25,
    "emotion_map": {"neutral": {"calm": 0.55}}
  }
}
```

References must be PCM16 mono/stereo WAV, at least one second; prefer a clean
single speaker. The engine uses up to the first 15 seconds. No transcript,
preset `speaker`, free-text `instruct`, or speed other than 1.0 is supported.
Model and reference paths resolve relative to the imported JSON; references are
copied into the project. Keep model files outside the project audio cache.

The eight vector keys are `happy`, `angry`, `sad`, `afraid`, `disgusted`,
`melancholic`, `surprised`, `calm`. Weights must be finite numbers in [0,1],
summing to at most 1. An unmapped `neutral` uses `calm:0.3`; an unmapped supported
emotion uses weight 0.3. Other annotation labels require an explicit `emotion_map`.
For example, `"restrained":{"calm":0.55,"sad":0.05}` is a deliberate translation
of a model-independent annotation, not a guarantee of a particular performance.
Chinese, English, Japanese, Spanish, Arabic and automatic language detection are
supported by the checked manifest. `emotion_mode:reference` or an explicitly
chosen `skip` uses the reference delivery and preserves saved annotations.

## Confirm, generate and repair

Use the [production workflow](production-v1.md). Confirm casting before applying
the proposal; run `preflight WORK`, generate `demo WORK`, listen, and only then
record `approve-demo WORK`. Batch generation pauses until approval. A changed
cast, sampled input, model stamp or backend version requires a fresh demo.
`preflight` checks the whole assigned cast before a limited run, including
reference encoders, language, emotion labels and runtime. It never silently drops
unsupported emotion controls. IndexTTS emotion repairs use `repair --emotion LABEL`;
free-text `--instruct` is for compatible Qwen voices.

Cloned IndexTTS voices can coexist with Qwen presets. The adapter resamples native
22.05 kHz output with SoXR HQ to the project's mono PCM16 24 kHz format before QA,
preview and export. Source text is unchanged. Local file stamps (size, nanosecond
times and inode), model manifest, reference content, voice options and backend
version participate in cache identity. This is cache invalidation, not a
cryptographic verification of every model weight. Freeze weights during a run.
Repair candidates also retain their original input identity and reject changed models.

Speaker features are cached in `WORK/speaker-cache/indextts-v1/`. They are derived
from reference content and model/encoder identity; they do not depend on emotion.
`clean WORK --speaker-cache` previews cleanup; add `--apply` to delete the listed
caches. Reference recordings, current audio and protected history remain intact.
The next synthesis rebuilds needed features.

`options.optimization:baseline` uses blossomstack’s own inference path without raradio’s extra padding and CFM compilation for controlled
comparisons and invalidates affected audio. Keep references, annotations, seed,
temperature and diffusion steps identical when comparing. Device parity tests
are opt-in: `RARADIO_METAL_TESTS=1 .venv/bin/python -m unittest tests.test_indextts_device -v`.
Ordinary core tests require neither weights nor Metal. Short-sample equivalence
and speed measurements do not establish whole-book quality or speed.
