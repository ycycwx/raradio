# Testing and Verification

English | [简体中文](verification.zh-CN.md)

Tests are divided into model-free workflow checks and real-model validation. Passing workflow tests establishes only the corresponding contracts; it does not establish adequate novel character recognition, word-for-word pronunciation, or cloning similarity.

## Model-free tests

Run from the source root with Python 3.11+ on a POSIX system that provides `fcntl`:

```sh
python3 -W error::ResourceWarning -m unittest discover -s tests -v
sh -n setup.sh run.sh
```

Tests cover source offsets and splitting, structured annotations, character confirmation, single-voice narration, cache invalidation, bounded retries, interruption recovery, a single writer, reference audio import, CLI JSON output, WAV checks, and atomic export. MLX contract tests replace model loading and inference results; installing MLX or downloading weights is unnecessary.

Public examples are also included in regression coverage: the original five TXT files and seven cast templates are exercised through actual workflow checks, alongside the new production chapter. The offline walkthrough uses the real CLI to demonstrate manual attribution of five quoted segments across two chapters, limited runs and resume, individual segment regeneration, and selective regeneration of Xiaoyu's voice only. Tests check audio content, modification times, and output manifests to avoid mistaking regeneration for cache reuse.

```sh
python3 examples/offline_workflow.py
```

By default, the script creates a unique new directory under `work/` and keeps `book/`, `export/`, and `verification.json`. Attribution uses known answers for the original sample story; it cannot automatically identify characters in arbitrary novels, and its output is diagnostic tones only. See [Review and Voice Changes](../examples/workflow.md) for the manual steps.

The public examples can also reproduce a complete diagnostic workflow:

```sh
python3 -m raradio build examples/demo.txt --work work/verify-core \
  --analyzer rules --cast examples/cast.tone.json --output output/verify-core
python3 -m raradio build examples/story.txt --work work/verify-single \
  --analyzer single-voice --cast examples/cast.tone.json --output output/verify-single
```

The second command checks single-voice mode with dialogue in the input. Both outputs are diagnostic tones. After confirming that all export files are present, repeat the commands and verify that valid segments are not synthesized again.

## Real-model validation

Prepare the environment, models, and reference recordings using the [Handbook](handbook.md), then use short texts and templates from the [Examples Directory](../examples/README.md). Use a separate work directory for each analysis method. Validate preset voices first, followed separately by xvector, ICL, and mixed voice configurations.

When submitting reproducible validation results, record:

- raradio version or commit, Python and operating system versions, hardware model, and available memory.
- Inference library version, model repository and pinned revision, or local model file hashes; do not publish personal absolute paths.
- Original short input text, the complete configuration with personal details removed, actual commands, exit codes, and segment states.
- Generation time, audio duration, automatic check results, and specific problems heard during manual listening.
- Whether resumed runs reuse audio, whether changing a single voice regenerates only affected segments, and whether interrupted work can recover.

Do not upload reference recordings without permission to publish them; choose shareable material for a reproduction instead. Reference audio, model caches, work databases, and generated results are not distributed with the repository. All examples should be regenerated from public inputs.

## Recorded validation scope

### Limited runs and export recovery

A CLI exercise using only the bundled Skill and help generated five original segments with diagnostic tones. After approving a one-segment audition, four limited advances reported three, two, one and zero segments remaining. A blocked export returned a pending adoption receipt. Retrying the same candidate after restoring the destination refreshed the export. A further retry preserved the chapter WAV, SRT, manifest and playlist byte for byte.

### Capability decisions — 2026-10-29

All 215 model-free tests passed with `ResourceWarning` treated as an error.
Coverage includes 0.6B/1.7B metadata, whole-batch blocking before attempts/audio,
Base reference policies, explicit per-voice skip, preservation of annotations and
casting, demo invalidation, local repair controls, malformed/offline metadata,
and immutable Hub revision binding. An independent Skill-only exercise stopped
for a choice, then applied the explicitly selected skip without producing audio.

Two original sentences were also synthesized offline using the cached
`mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit`, revision
`41d3337e8b7f2843a75841595fc14e4b9a7a4b96`, on the same macOS/MLX environment
recorded below. One voice used strict emotion control and the other explicit skip.
Both completed on the first attempt and exported 4.18 seconds of WAV with no
waveform QA findings; saved `happy` annotations remained intact. No listening was
performed. Actual 0.6B inference and uncached remote metadata retrieval were not
tested; their contracts were checked without models/network.

### Production v1 — 2026-10-29

The original `examples/production-chapter.txt` was exercised through the public CLI
using local Ollama `qwen3:14b` for primary analysis and review, and cached
`mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit` revision
`41d3337e8b7f2843a75841595fc14e4b9a7a4b96`, MLX-Audio 0.6.1, Python 3.11.17 and
macOS 27.0.1 arm64. Eight segments produced 19.34 seconds of PCM16 mono audio.
The one-call budget checkpoint, resumed review, casting, demo, batch generation,
timestamp lookup, isolated repair, refreshed export, old-export lookup, exact
audio restoration and candidate cleanup completed. Demo approval was explicitly
automated test approval. No human listening, pronunciation accuracy, speaker
similarity or whole-book quality claim is made. Reproduction commands are in the
[production guide](production-v1.md#one-chapter-verification).

A separate agent reading only the bundled Skill and CLI help completed 22 diagnostic
commands on a new original short chapter. It observed the expected demo gate,
preserved source and subtitles, restored chapter WAV/SRT bytes exactly, and verified
cleanup. This second exercise used tone audio and zero model calls.

Regression coverage includes stale candidates/references, concurrent casting and
demo gating, partial restore after earlier splitting, protected cleanup, command
failure/timeouts, pending review after manual correction, and explicit emotion
repair surviving reanalysis.

### Earlier validation

The following summarizes development validation on 2026-09-12; it is not a release performance benchmark:

| Scope | Record |
| --- | --- |
| Automated workflow | 93 tests passed on macOS with Python 3.11 and 3.13, including public example regressions |
| Ollama + CustomVoice | Analysis of 5 segments from an original short story and synthesis with 3 preset voices; chapter WAV duration: 6.72 seconds |
| Base xvector | 1 cloned segment using synthesized narration as the reference; WAV duration: 2.96 seconds |
| Audio and resume | The samples above passed PCM16, mono, 24 kHz decoding checks; repeated runs kept valid audio unchanged |
| ICL | Parameter and adapter contract tests; no real-model quality evaluation yet |
| llama.cpp | Documentation and source research; no integration or runtime evaluation yet |

These short samples do not include a complete public evaluation dataset and cannot be used to compare performance or establish stability for long texts. Linux, whole-chapter/book quality, character attribution accuracy, ASR proofreading, voice similarity, and consistency across machines still need separate validation.

## Repository validation

The GitHub source checkout contains the CLI, documentation, tests, configuration examples, runner scripts, bundled Agent Skill, and licensing information. It excludes work databases, recordings, model weights, personal configurations, generated output, and virtual environments.

GitHub Actions is configured for model-free checks on macOS/Linux with Python 3.11–3.14 and locked core installation. A manually selected MLX job checks optional dependency installation and consistency without downloading models. These workflows were not run on GitHub's hosted infrastructure during this validation, so Linux remains unverified. Example regression tests caught mutations in temporary copies involving incorrect model types, bad reference paths, missing character mappings, and swapped voices.

## Open-source hardening checks (2026-09-12)

After the CLI and installation review, **112 tests passed on macOS with Python 3.11.15 and 3.13.14**, with `ResourceWarning` treated as an error. Shell syntax checks also passed. New regression coverage includes offline doctor profiles and failure exit codes, malformed service URLs, argument validation before project creation, corrupt project diagnostics, caller-relative runner paths with spaces, setup environment selection, and limited regeneration after cache loss or backend-version changes.

A fresh core checkout environment was created successfully; `uv lock --check --offline` succeeded with uv 0.6.5 and the CI-pinned uv 0.12.13. A separate fresh Python 3.11 environment installed the locked MLX dependencies from cached public artifacts: 56 installed packages passed `uv pip check`, and `doctor --profile mlx` passed. On this Apple Silicon Mac (macOS 26.6.2), a separate native import of `mlx.core` and `mlx_audio.tts.utils` succeeded and Metal reported available. This did not load weights, synthesize new speech, prove cold model downloads, or establish the same behavior on macOS 14 or a hosted VM.

The review also checked version consistency and diagnostic generation through the source runner. See [maintenance](maintenance.md) for the current source-update checks. The CI matrix remains configured coverage, not a claim of a hosted run; no Git release was performed in this review.

## Agent workflow checks (2026-09-12)

The Agent support update adds two CLI discovery tests. At this checkpoint the combined checkout passed **153 tests on Python 3.11.15 and 3.13.14**, including the concurrent text-workflow improvements. The bundled Skill passed its frontmatter validator and exposed identical content through Markdown, JSON, and `importlib.resources` from the source environment.

An independent agent was given only the source-prepared executable, its `agent-guide`, an original two-chapter Chinese story, and the requested outcome. Without an analyzer or model download, it configured separate narrator/character tone voices, confirmed attributions, handled a two-segment limit, completed all ten segments, and exported both chapters. Changing only Li He's tone speed to 1.2 regenerated her one dialogue segment; the other nine audio paths, hashes and modification times were retained. The input and saved source hashes remained identical. The evaluator reported no instruction blocker.

This exercise demonstrates the CLI/Skill interaction and selective repair for one small diagnostic job. It does not certify every agent client, automatic Skill discovery, long-book reasoning, actual speech or audio listening. The agent used its existing reasoning capability; raradio did not provide an Agent API or an external annotation importer. Repeat this kind of independent exercise when changing the instructions or workflow, using the [bundled Skill](../raradio/skills/raradio-audiobook/SKILL.md).

## Final initial-commit review (2026-09-12)

Independent review of project state, adapters, packaging, and bilingual documentation found three issues: HTTP protocol failures bypassed Ollama error handling, invalid voice field types could replace working casting, and interrupted reference reimports could damage an existing copy. Regression tests reproduced the failures before the fixes. The fixes normalize transport errors, validate casting before mutation, and reuse verified recordings or publish complete copies after hash verification. Follow-up review found no remaining blockers in those changes.

The resulting checkout passed **160 model-free tests on Python 3.11.15 and 3.13.14** on macOS, with `ResourceWarning` treated as an error. Shell syntax and the offline lockfile check passed. The handbook now matches the explicit encoding, structure-repair, and reanalysis commands in both languages. This review adds no real-model inference or listening-quality claim.

## IndexTTS production integration (2026-10-30)

On M1 Pro/32 GB with the locked engine a7666367b8551656a2029ad75f259cb5e4936b3b,
MLX 0.32.4 and local IndexTTS 2.5 8-bit weights, an original short fixture completed
reference cloning, explicit emotion, cached reuse, mixed Qwen/IndexTTS generation,
24 kHz export, timestamp lookup, repair, adoption and refreshed export. Approvals
in that fixture were automated and test-only. The core suite passed 229 tests and
skipped three optional Metal tests; those three separately passed padding, masked
FP32/FP16 attention and compiled CFM parity checks. An independent agent exercised
the updated Skill with original diagnostic tones; this does not verify voice quality.

A private chapter's named audition is awaiting explicit approval. Full-chapter
attribution, emotion review and export remain pending. Earlier 17.4% time savings
were measured with MLX 0.31.1, not this shared production runtime.

## IndexTTS engine switch (2026-11-21)

On an M1 Pro with 32 GiB of memory, the installed `raradio run` rendered the
previously failing third passage as one 123-character segment using the existing
8-bit model directory, reference voice and seed 42. The locked blossomstack
revision was `78e83f12e1a3fb41a008d4f00918565eae96ef48`. The first attempt
passed audio QA and produced 21.08 seconds of mono PCM16 at 24 kHz. The longest
consecutive near-silent run was 0.7 seconds (100 ms RMS windows at or below
0.003). Both offline ASR systems reached the final sentence. This check covers
the missing-audio regression on that passage.

## Experimental adapter integration

The branch passed 241 model-free tests under Python 3.11 and 3.14. All three optional Metal tests passed separately under Python 3.11. An offline CLI run inspected the local IndexTTS 2.5 model and synthesized one original sentence, exporting 49,598 frames of 24 kHz mono PCM16. The installed IndexTTS engine matched the pinned revision and critical file hashes. The shared environment still had MLX-Audio 0.6.8 against the 0.6.9 pin, and Qwen inference and perceptual quality were outside this check.
