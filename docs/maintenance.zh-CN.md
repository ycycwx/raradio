# 依赖、版本与源码更新

[English](maintenance.md) | 简体中文

raradio 目前通过 GitHub 源码仓库分发，包含一个精简的标准库核心和可选语音栈。用户支持路径见[安装指南](installation.zh-CN.md)。

## 给熟悉 JavaScript 的开发者

| 文件或工具 | 在 raradio 中的作用 | 大致对应 JavaScript |
| --- | --- | --- |
| `pyproject.toml` | 项目元数据、Python 版本、直接依赖、CLI 入口和本地构建配置 | `package.json` |
| `uv.lock` | 精确解析的 Python 包、平台条件与产物哈希 | `pnpm-lock.yaml` |
| `.python-version` | 源码仓库默认 Python 小版本：3.11 | `.nvmrc` |
| `uv sync --locked` | 按锁文件创建或更新 `.venv`，锁文件需要变化时失败 | 冻结锁文件安装 |
| `.venv` | 独立的 Python 与依赖环境，永不提交 | 项目级运行环境 |
| `uv` | 源码仓库使用的项目、Python、环境和依赖管理器 | pnpm 加 Python/版本管理器 |

只从源码使用时，`pyproject.toml` 仍然需要保留：uv 通过它安装当前项目、在 `.venv` 中提供 `raradio` 命令，并选择可选的 `mlx` 依赖。uv 会从公共包索引下载 Python 依赖，但 raradio 本身来自 GitHub。

## 安装约定

- 核心没有第三方 Python 运行依赖，需要 Python 3.11+ 与 POSIX 文件锁（`fcntl`）；原生 Windows 暂不支持。
- 真实语音在原生 Apple Silicon macOS 上使用 `pyproject.toml` 中固定、由 `uv.lock` 锁定的 `mlx-audio[tts]` 版本。锁定环境要求 macOS 15 或更高，推荐 Python 3.11。
- `sh setup.sh mlx` 会先检查平台，再解析包并安装锁定环境；`sh setup.sh core` 只准备无模型流程。
- 模型权重单独下载，不存入仓库或锁文件。依赖安装后仍需可用的 GPU/Metal 与足够内存。
- Ollama 只有选择其分析器时才需要。当前 PCM16 单声道 WAV 流程不强制依赖 FFmpeg。

锁文件包含公开依赖地址与可选依赖解析。不要提交个人软件源、凭据、本机路径或整台机器的 `pip freeze`。书籍项目（`work/`）应与 `.venv` 分离；重建环境不能重建书籍。

## 更新依赖

尽量每次只更新一个直接依赖：

```sh
uv lock --upgrade-package PACKAGE --index-url https://pypi.org/simple
uv lock --check
sh setup.sh core
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
```

修改锁定的 `mlx-audio` 版本时，更新 `pyproject.toml`，再重新生成锁文件。`doctor` 从该声明读取预期版本并生成诊断提示；没有源码检出的已安装包使用构建生成的包依赖元数据。无需再修改 Python 代码中的版本号。无模型 CLI 测试覆盖后续版本升级、已安装版本过旧，以及源码和已安装包两种运行方式。还需复核适配器、上游兼容性和许可证。涉及语音的改动还需运行 `sh setup.sh mlx`、`uv pip check`，并按[测试与验证](verification.zh-CN.md)完成真实短样。

Dependabot 每月提出 GitHub Actions 与 uv 生态更新，不会自动合并或发布任何内容。

## CI 覆盖与手动检查

拉取请求与推送到 `main` 的提交都会在 Linux 和 macOS 上检查 Python 3.11–3.14。Linux 的四个任务并行运行。macOS 在一台 runner 上依次检查四个版本，减少对托管 ARM64 机器的需求。每个版本都会检查锁文件、安装核心环境、校验解释器版本与依赖、运行全部无模型测试，并检查 Shell 语法。某个版本失败时，日志会标明版本号，其余版本继续执行，最后将任务标为失败。

在指定分支上手动运行完整核心矩阵：

```sh
gh workflow run checks.yml --ref BRANCH
```

更新 MLX 依赖时，在 PR 分支上单独运行安装检查：

```sh
gh workflow run checks.yml --ref BRANCH -f check_mlx=true
```

将 `BRANCH` 替换为分支名。勾选 `check_mlx` 后，只运行 Apple Silicon 上的 MLX 安装与依赖一致性检查，跳过核心矩阵。此检查不下载模型，也不能证明语音质量。手动运行使用所选分支上的工作流定义，因此该分支必须包含这些触发规则改动，才能只运行 MLX 检查。

## 版本与项目格式规则

`raradio/__init__.py::__version__` 是唯一手写的应用版本，CLI 会报告它，uv 缓存键也包含该文件。Alpha 阶段使用 `0.MINOR.PATCH`：兼容修复增加 patch；有意破坏 CLI、JSON、cast 或项目格式时增加 minor，并明确记录。

书籍项目另有 `schema_version`。raradio 会拒绝不支持的 schema，目前没有自动迁移。修改 schema 前应提供明确迁移方式，或说明用户需要新建工作目录。使用更新的 Alpha 版本处理已有项目前先备份。

## 兼容性与迁移说明

MLX 和 MLX Metal 从 0.32.4 升至 0.33.0 后，真实语音要求 macOS 15 或更高版本。使用 macOS 14 的用户可以先升级系统再运行 `sh setup.sh mlx`，也可以继续用升级前的源码和环境合成语音。核心流程不受影响。

更新源码后，运行 `sh setup.sh mlx` 安装 MLX-Audio 0.6.13。在原工作目录即可继续制作，无需转换项目格式。同一本书可以同时复用 0.6.9 和 0.6.10 的录音，前提是合成输入和不可变的 Hub revision 一致，且 WAV 校验通过。配音配置、试听样本的输入和不可变模型 revision 均匹配时，原有试听确认继续有效。

如果使用没有记录 revision 的本地模型路径，或有尚未采用的修订候选，请保留原环境。即使用相同的随机种子，重新合成的声音或时长也可能变化。正在制作的书建议先生成短样，与已有录音对比试听后再续录，也可以在原环境中完成整本书。

源码更新无需正式发版，也不单独维护更新日志。常规依赖升级、修复和内部重构通过 Git 历史记录。

更新需要用户调整命令、配置、模型或运行环境，或会影响已有书籍项目时，在此添加简短的双语说明。注明受影响的版本或提交、具体影响，以及必要的更新或迁移步骤；安装与使用文档同步反映新的行为。

更新已有书籍项目前，先备份工作目录和本地配置，再根据此处适用的说明运行新版 CLI。目前不支持的项目 schema 需要明确的迁移流程或新建工作目录。

## 源码更新检查清单

1. 同步更新相关双语文档。需要用户采取行动或影响已有项目时，在上方添加兼容性或迁移说明；常规改动只需清晰的 Git 提交说明。
2. 运行 `uv lock --check`、全部无模型测试、Shell 语法检查和 `git diff --check`。
3. 在干净源码仓库运行公开无模型示例；语音代码有变化时，另在受支持硬件上验证真实短样。
4. 检查跟踪文件，不得包含凭据、个人路径、书籍、录音、模型权重、生成音频、数据库或环境目录。

计划中的 CI 覆盖与实际记录的本地或托管验证应分别说明。源码更新流程不要求创建 Git 标签、GitHub Release 或向包仓库发布。
