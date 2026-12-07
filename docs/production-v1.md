# Production workflow v1

English | [简体中文](production-v1.zh-CN.md)

The first release validates one chapter, not a whole book. It retains the existing
CLI and adds a model-independent production plan, bounded annotation with separate
review checkpoints, explicit casting, a sample approval gate, and reversible local
audio repairs. An existing terminal agent uses the bundled Skill; there is no new
chat application.

Source text stays immutable. Analysis windows are independent of synthesis slices.
Ollama and a JSON stdin/stdout command adapter share the annotation contract. Models
never write project state. Pending or uncertain work does not become confirmed by
being imported. Model-free single-voice mode remains available.

Migration is additive: existing schema-1 projects keep their commands and defaults.
Opting into production adds SQLite tables for plans, jobs, render overrides,
revisions, candidates and export maps. Audio is content-addressed; revisions refer
to existing audio rather than copying whole books. Current, previous and pinned
revisions are protected. Unadopted candidate audio has a configurable 1 GB budget.
Cleanup previews what will be removed before explicit application.

Repairs locate a source span using a specific export map and chapter timestamp,
or source text. A candidate is rendered in isolation and auditioned with neighbors.
Adoption refuses stale inputs. Explicit corrections may adopt immediately; trials
wait for selection. Re-export recalculates timing and reuses valid segment audio.
Pronunciation overrides are separate reading text, never edits to source.txt.

Casting starts with an approved preset pool and optional per-character overrides.
Reference recordings must be valid; missing recordings do not fall back silently.
Hidden-information mode exposes neutral casting labels and asks analyzers to keep
narrative identities separate. It is not a guarantee that a model understands a
plot correctly. Full details are opt-in. A one-chapter run cannot prove long-book
attribution, performance or speech quality.

This experimental branch provides IndexTTS 2.5 as `indextts-mlx`, combining reference cloning and explicit emotion vectors with optimized inference. See [setup, profile fields and cache cleanup](indextts.md). Changes to sampled inputs, model files or backend versions invalidate demo approval. Repair candidates retain their input identity and reject changed models.

## CLI walkthrough

Prepare a TXT chapter and a JSON voice pool. A diagnostic pool is
`{"reader":{"backend":"tone"}}`; for real speech, use voice profiles from
[cast.mixed.json](../examples/cast.mixed.json), with valid model paths and recordings.
The pool contains the `voices` object only. A minimal plan that skips model analysis
is `{"mode":"single-voice","spoilers":"hide"}`. For automatic casting, use:

```json
{
  "mode": "cast",
  "spoilers": "hide",
  "primary": {"type": "ollama", "model": "qwen3:14b", "timeout": 180},
  "reviewer": {"type": "ollama", "model": "qwen3:14b", "timeout": 180},
  "sample_every": 10,
  "batch_chars": 3000,
  "context_chars": 6000,
  "require_demo": true
}
```

`cast` retains neutral delivery; `expressive` keeps emotions. Review is optional.
The sample interval deterministically selects approximately one batch in N, plus
new characters and uncertain attribution. This is not a guarantee of semantic quality.

```sh
sh run.sh init chapter.txt --work work/chapter
sh run.sh plan work/chapter --file plan.json
sh run.sh annotate work/chapter --max-calls 20
sh run.sh casting work/chapter --pool pool.json > work/chapter/casting.edit.json
# Review default assignments; optionally fill a role's complete voice override.
sh run.sh casting work/chapter --file work/chapter/casting.edit.json
sh run.sh preflight work/chapter
sh run.sh demo work/chapter
# Listen to the returned sample paths, then explicitly approve.
sh run.sh approve-demo work/chapter
sh run.sh advance work/chapter --max-calls 20
sh run.sh export work/chapter --output output/chapter
```

Repeated `annotate`/`advance` resumes saved work. Primary and reviewer calls share
the per-invocation budget; completed annotation is not repeated. `annotate` exits 2
when annotation remains, even if no audio has been requested. `advance` exits 2
at a budget, casting, capabilities, demo or review gate. Failed commands exit 1, interruption 130.
Changing a plan invalidates pending jobs, not completed human or automatic work.
Legacy `analyze --reanalyze` explicitly redoes automatic annotations.

When `advance --limit N` leaves ready segments, it returns `phase: generation` and exits 2. Run it again to continue. The `review` phase means the remaining segments need attention.

Hidden mode redacts the casting proposal. Low-level source, segments, cast and
export maps still contain full book details. Reviewers and agents must not expose
those wholesale to a spoiler-sensitive listener. Model instructions preserve
separate anonymous performance identities; they cannot certify plot correctness.

## TTS capabilities and an explicit fallback

`preflight WORK` checks every assigned voice and saved local delivery override.
`run` (including `build`), `demo`, `advance` and `repair` enforce this check before
audio generation. Even `run --limit 1` checks the full cast: an unsupported voice
later in the queue cannot consume retries or leave a half-generated batch.
Repairs check their proposed voice and delivery settings before creating a candidate.

Qwen model metadata, not directory/repository names, determines support:

| Model | Voice selection | Emotion / delivery instructions |
| --- | --- | --- |
| CustomVoice 1.7B | Preset speaker | Supported |
| CustomVoice 0.6B | Preset speaker | Unsupported |
| Base 0.6B / 1.7B | Reference audio | Unsupported |

VoiceDesign and unknown sizes are not supported by this adapter. The check reads
`config.json` without loading weights or initializing MLX. A local directory or
cached Hub main revision works offline; otherwise a public Hub ID fetches only
that JSON (10-second timeout). Generation is pinned to the inspected immutable
revision. When a later check resolves a different revision for the same Hub ID,
generate the affected audio again, regenerate and approve the demo if it sampled
that model, and regenerate any repair candidates made with the previous revision.
`HF_HUB_OFFLINE=1` forbids that request. Unavailable,
malformed or unknown metadata blocks with a reason, never a capability guess.
This is not a hardware, model-weight or perceptual-quality check.

If an expressive plan, an existing emotion, or a saved instruction requires an
unsupported control, the CLI returns `phase:capabilities`, `ready:false`, affected
`voices[].issues` and `actions`, with exit 2. No retry budget is spent. These reports
use `ready`/`voices` instead of the usual segment counts. Choose one of:

```sh
# User explicitly accepts plain/reference delivery for this voice.
sh run.sh preflight work/chapter --skip-emotion --voice reader
# Or export casting, change only the selected voice/model, and reimport it.
sh run.sh cast work/chapter > work/chapter/cast.edit.json
# Edit cast.edit.json, retaining all other characters and voices.
sh run.sh cast work/chapter --file work/chapter/cast.edit.json
sh run.sh preflight work/chapter
```

The alternatives are separate user choices. Repeat `--voice` to skip multiple
voices. Skip saves `emotion_mode:skip`: original text, characters, voice mappings,
references and emotion/instruction annotations survive; synthesis receives neutral
emotion and no delivery instruction. Other voices retain their controls. Analysis
may still save emotion annotations for future use. To re-enable controls after a
model change, set `emotion_mode:strict`. Base's existing explicit `reference` mode
remains valid: it ignores emotion labels but still rejects delivery instructions.
An unknown model cannot be made compatible by selecting skip.

Switching Base to CustomVoice also needs a preset speaker and removal of reference
fields. Changes invalidate affected audio and demo approval; a new demo must be
approved when the plan requires it. Existing projects need no schema migration.
Previously valid explicit policies are retained. The MLX adapter version changes,
so older MLX audio is regenerated on the next run; history keeps its original files.

## Command adapter contract

Either provider can be `{"type":"command","argv":["/absolute/python","/absolute/adapter.py"],"version":"adapter-v1","timeout":180}`.
One JSON request arrives on stdin. It includes `schema`, `segments`, neighboring
`context_before/context_after`, known `characters`, `instructions`, and a `draft`
for review. Return only `{"annotations":[...],"characters":[...]}` matching the
provided schema. No source text may be returned or changed. Each target ID appears
exactly once. Character identity, confidence, speaker references and coverage are
validated. Invalid output and nonzero exit do not commit partial annotations.
Stdout and stderr each have a 10,000,000-byte limit. Exceeding either limit stops
the command and its process group. After correcting the adapter output, rerun
`annotate` to resume from the last saved checkpoint.

The adapter runs without a shell in a temporary working directory. Executable and
script paths should be absolute; external tools may need wrappers to honor this
protocol. It is not a sandbox. Authentication stays in the user's chosen tool.
[fixture_annotator.py](../examples/fixture_annotator.py) demonstrates transport on
the original sample only; it is not a general novel analyzer.

## Local repairs and versions

```sh
sh run.sh locate work/chapter --manifest output/chapter/manifest.json --chapter 1 --at 10:00
sh run.sh locate work/chapter --text '原文中的一句话'
sh run.sh repair work/chapter SEGMENT_ID --reading-text '明确修订后的朗读文本'
sh run.sh adopt work/chapter CANDIDATE_ID
sh run.sh history work/chapter
sh run.sh history work/chapter --pin REVISION_ID
sh run.sh restore work/chapter REVISION_ID --segment SEGMENT_ID
sh run.sh clean work/chapter --history
sh run.sh clean work/chapter --history --apply
```

Use `--speaker`, `--emotion`, supported `--instruct`, or `--seed` for other local
repairs. Explicit corrections may include `--adopt`; experiments return an isolated
candidate and a preview with neighboring segments. Reading overrides leave original
text and subtitles unchanged. They are local, explicitly reviewed pronunciation
or reading corrections, not automatic rewrites. A repair without options increments
the current seed. Repeating an explicit seed need not change
audio. A changed cast, segment, reference recording or backend makes a candidate stale.

Adoption/restore refreshes the last export when the book is complete. It reuses
unchanged segment audio, but currently rebuilds all chapter files. `locate
--revision ID` uses a saved export map after current timing changes. Old pre-production
exports lack a source-bound map; re-export before using timestamp lookup. A split
source segment requires re-location instead of guessing a replacement ID.

Both `adopt` and `repair --adopt` return `adopted: true` after saving a correction. The `export.status` field is `not_requested` before the first export, `refreshed` after publishing, or `pending` with an error and exit 2 if publishing needs attention. Fix the reported issue and rerun `adopt WORK CANDIDATE_ID` to refresh the export from current project state. Retrying a completed adoption preserves the published export revision.

History stores metadata and references, not complete audio copies. Current, previous
complete and pinned revisions are protected. A partial restore preserves current
source ordering and refuses incompatible casting. A full restore includes casting
and segmentation. Exact restoration requires original audio and reference files.
Cleanup previews bytes, files and revisions before `--apply`. Reference recordings
and unrelated files are not removed. Automatic candidate cleanup defaults to 1 GB;
the newly generated candidate is retained even if it alone exceeds that budget.

## One-chapter verification

```sh
python3 examples/production_chapter.py --work work/production-demo
```

Expected: `report.json` with `passed:true`, eight source segments, preserved source,
unchanged neighboring audio and exact restoration. `commands.log` records all CLI
steps. The default uses fixture annotations and diagnostic tones; it tests no model quality.

For an existing local Ollama service and cached MLX CustomVoice model:

```sh
HF_HUB_OFFLINE=1 .venv/bin/python examples/production_chapter.py \
  --work work/production-speech --ollama --model /absolute/cached/model \
  --approve-test-demo
```

Without `--approve-test-demo`, real-speech execution stops at sample approval. The
flag labels approval as automated integration testing, never human listening.
No model is installed by the script. Real execution needs working Metal and the
existing local service. Results do not establish whole-book or perceptual quality.
