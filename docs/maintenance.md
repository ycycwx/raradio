# Dependencies, Versions, and Source Updates

English | [简体中文](maintenance.zh-CN.md)

raradio is currently distributed as a GitHub source checkout. It has a small standard-library core and an optional speech stack. See the [installation guide](installation.md) for the supported user path.

## For developers coming from JavaScript

| File or tool | Role in raradio | Rough JavaScript analogy |
| --- | --- | --- |
| `pyproject.toml` | Project metadata, supported Python, direct dependencies, CLI entry point, and local build configuration | `package.json` |
| `uv.lock` | Exact resolved Python packages, platform markers, and artifact hashes | `pnpm-lock.yaml` |
| `.python-version` | Default Python minor version for a source checkout: 3.11 | `.nvmrc` |
| `uv sync --locked` | Create/update `.venv` using the committed resolution; fail if the lock needs changing | Frozen-lockfile install |
| `.venv` | Isolated Python interpreter and installed packages; never commit it | Per-project runtime environment |
| `uv` | Project, Python, environment, and dependency manager used by the checkout | pnpm plus a Python/version manager |

`pyproject.toml` remains necessary for source-only use: uv reads it to install the project, expose the `raradio` command in `.venv`, and select the optional `mlx` dependencies. uv downloads Python dependencies from public indexes, but raradio itself is obtained from GitHub.

## Installation contract

- Core has no third-party Python runtime dependencies. It needs Python 3.11+ and POSIX locking (`fcntl`); native Windows is not supported.
- Real speech uses the `mlx-audio[tts]` version pinned in `pyproject.toml` and resolved in `uv.lock` on native Apple Silicon macOS. The locked environment requires macOS 15 or newer and recommends Python 3.11.
- `sh setup.sh mlx` checks the platform before resolving packages and installs the locked environment. `sh setup.sh core` prepares only the model-free workflow.
- Model weights are separate downloads and are not stored in the repository or lockfile. GPU/Metal access and sufficient memory still matter after dependency installation.
- Ollama is optional and only used when selected for analysis. FFmpeg is optional for the existing PCM16 mono WAV workflow.

The lockfile contains public dependency URLs and optional resolutions. Do not commit personal registry URLs, credentials, local paths, or a machine's complete `pip freeze` output. Keep project data (`work/`) separate from `.venv`; rebuilding the environment must not rebuild a book.

## Updating dependencies

Update one direct dependency at a time when possible:

```sh
uv lock --upgrade-package PACKAGE --index-url https://pypi.org/simple
uv lock --check
sh setup.sh core
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
```

To change the pinned `mlx-audio` version, update `pyproject.toml`, then regenerate the lock. `doctor` reads the expected version and diagnostic hint from that declaration; installed packages without the source checkout use the generated package dependency metadata. No version number needs updating in Python code. The model-free CLI tests cover future pin changes, stale installed versions, and both source and installed-package use. Review the adapter, upstream compatibility, and licenses. For speech changes, also run `sh setup.sh mlx`, `uv pip check`, and the short real-model checks in [verification](verification.md).

Dependabot proposes monthly updates for GitHub Actions and the uv ecosystem; it does not merge changes or publish anything automatically.

## CI coverage and manual checks

Pull requests and pushes to `main` check Python 3.11–3.14 on both Linux and macOS. The four Linux jobs run in parallel. One macOS runner checks all four versions in sequence to reduce demand for hosted ARM64 machines. For each version, CI checks the lockfile, installs the core environment, verifies the interpreter and dependencies, runs all model-free tests, and checks shell syntax. A failed version is reported in the log and fails the job after the remaining versions have run.

To run the full core matrix manually on a branch:

```sh
gh workflow run checks.yml --ref BRANCH
```

For an MLX dependency update, run the installation check on the PR branch separately:

```sh
gh workflow run checks.yml --ref BRANCH -f check_mlx=true
```

Replace `BRANCH` with the branch name. Selecting `check_mlx` runs only the Apple Silicon MLX installation and dependency consistency check; it skips the core matrix. This check downloads no models and does not establish speech quality. Manual runs use the workflow definition on the selected branch, so the branch must contain these trigger changes for MLX-only behavior.

## Version and project-format policy

`raradio/__init__.py::__version__` is the single authored application version. The CLI reports it, and the uv cache key includes the file. Use `0.MINOR.PATCH` during Alpha: compatible fixes increment patch; intentional CLI, JSON, cast, or project-format breaks increment minor and require explicit notes.

Book projects have their own `schema_version`. raradio rejects unsupported schemas and has no automatic migration yet. Before changing the schema, provide an explicit migration path or state that users need a new work directory. Back up an existing project before trying a newer Alpha revision.

## Compatibility and migration notes

The move from MLX and MLX Metal 0.32.4 to 0.33.0 raises the minimum macOS version for speech to 15. On macOS 14, upgrade macOS before running `sh setup.sh mlx`, or keep using the previous checkout for speech. The core workflow is unchanged.

After updating the source, run `sh setup.sh mlx` to install MLX-Audio 0.6.13. You can resume the same work directory with recordings from 0.6.9, 0.6.10 or both. Reuse requires matching synthesis inputs, an unchanged immutable Hub revision and a valid WAV checksum. Approved demos carry over when the cast, sampled inputs and immutable model revisions still match. No project conversion is needed.

For local model paths without a recorded revision or pending repair candidates, keep the original environment available. Fresh renders can sound different or change duration even with the same seed. Compare a short sample with existing audio before continuing a book, or finish it in the original environment.

Source updates do not require a formal release or a separate changelog. Git history records routine dependency updates, fixes, and internal refactoring.

When an update requires users to change commands, configuration, models, or their environment, or affects existing book projects, add a concise note here in both languages. Identify the affected versions or commits, explain the impact, and give the required update or migration steps. Keep installation and usage instructions aligned with the new behavior.

Before updating an existing book project, back up its work directory and local configuration. Check any applicable notes here before running the updated CLI; unsupported project schemas currently require an explicit migration procedure or a new work directory.

## Source update checklist

1. Update relevant documentation in both languages. Add compatibility or migration notes above when users need to take action or existing projects are affected; routine changes need only a clear Git commit description.
2. Run `uv lock --check`, all model-free tests, shell syntax checks, and `git diff --check`.
3. Run the public model-free example from a clean checkout. If speech code changed, separately verify a short real sample on supported hardware.
4. Inspect tracked files for credentials, personal paths, books, recordings, model weights, generated audio, databases, and environments.

Keep planned CI coverage separate from recorded local or hosted evidence. No Git tag, GitHub Release, or package registry publication is required for this source-update workflow.
