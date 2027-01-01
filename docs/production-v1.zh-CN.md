# 制作流程 v1

[English](production-v1.md) | 简体中文

第一版用一章验证，不要求整本书。保留现有 CLI，增加模型无关的制作计划、
有调用上限且主标与复核分别保存的标注流程、明确配音、短样确认，以及可撤销的
局部音频修订。已有终端 Agent 使用随包 Skill，不新增聊天应用。

原文保持不变。分析上下文窗口独立于语音片段。Ollama 与 JSON 标准输入输出的
外部命令共用标注契约，模型不写项目状态。导入自动标注不会将疑难变成已确认。
无模型的单人朗读模式仍然可用。

迁移采用兼容扩展：已有 schema-1 项目保留命令和默认行为。启用新制作流程后，
SQLite 增加计划、任务、朗读覆盖、版本、候选和导出映射表。版本引用已有的内容
寻址音频，不复制整本书。保护当前、上一版和固定版本；未采用候选音频默认预算
为可配置的 1GB。清理先预览，再显式执行。

修订通过某次导出的章节时间或原文定位源范围。候选独立生成，可带前后片段试听；
采用时拒绝过期输入。明确修正可直接采用，试验效果等待选择。重新导出复用有效
片段音频并计算新时间。发音修订使用独立朗读文本，不修改 source.txt。

配音使用已认可的预设池与逐角色覆盖。参考录音必须有效，错误路径不能静默降级。
避免剧透模式展示中性配音代号，并要求分析器区分叙事阶段的身份；这不能保证模型
正确理解剧情。完整信息需显式选择。一章验证不能证明长篇归属、性能或语音质量。

## CLI 流程

准备 TXT 章节和 JSON 声音池。诊断池可用 `{"reader":{"backend":"tone"}}`；
真实语音可参考 [cast.mixed.json](../examples/cast.mixed.json) 的声音配置，填写有效模型和录音。
声音池只包含 `voices` 内的对象。跳过模型分析的最小计划为
`{"mode":"single-voice","spoilers":"hide"}`。自动人物分析可用：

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

`cast` 保持中性读法，`expressive` 保留情绪。复核可关闭。
抽样间隔确定性地选择约每 N 批中的一批，再加上新人物和不确定归属；这不保证语义质量。

```sh
sh run.sh init chapter.txt --work work/chapter
sh run.sh plan work/chapter --file plan.json
sh run.sh annotate work/chapter --max-calls 20
sh run.sh casting work/chapter --pool pool.json > work/chapter/casting.edit.json
# 检查默认分配，按需填写某个角色的完整声音 override。
sh run.sh casting work/chapter --file work/chapter/casting.edit.json
sh run.sh preflight work/chapter
sh run.sh demo work/chapter
# 试听返回的文件，然后明确确认。
sh run.sh approve-demo work/chapter
sh run.sh advance work/chapter --max-calls 20
sh run.sh export work/chapter --output output/chapter
```

重复运行 `annotate` / `advance` 会续跑。主标和复核共用本次调用预算，完成的标注不重复。
`annotate` 仍有标注任务时返回 2，与音频是否完成无关。`advance` 在预算、配音、能力、demo 或复核
检查点返回 2。执行失败返回 1，中断为 130。更改计划使待完成任务失效，不自动重做已完成的
人工或自动标注。旧的 `analyze --reanalyze` 可显式重做自动标注。

当 `advance --limit N` 达到上限且仍有可生成片段时，返回 `phase: generation`，退出码为 2。再次运行即可继续。进入 `review` 阶段时，剩余片段需要处理。

避免剧透模式隐藏配音提案里的姓名与别名。底层原文、segments、cast 和导出映射仍包含完整
信息，Agent 不应整份展示给避免剧透的听众。提示词要求保留匿名的表演身份，但不能保证
模型正确理解剧情。

## TTS 能力检查与明确降级

`preflight WORK` 检查所有已分配的声音及保存的局部语气覆盖。`run`（含 `build`）、
`demo`、`advance` 和 `repair` 会在生成音频前执行检查。即使 `run --limit 1` 也会检查
整份已分配的声音表，避免队列后方的不兼容声音消耗重试或留下半成品。
修订会检查拟用的声音和表达设置，然后才创建候选音频。

能力取决于 Qwen 模型元数据，不根据目录名或仓库名猜测：

| 模型 | 声音选择 | 情绪／语气指令 |
| --- | --- | --- |
| CustomVoice 1.7B | 预设说话人 | 支持 |
| CustomVoice 0.6B | 预设说话人 | 不支持 |
| Base 0.6B／1.7B | 参考音频 | 不支持 |

此适配器尚不支持 VoiceDesign 和未知大小。检查仅读取 `config.json`，不加载权重或
初始化 MLX。本地目录或已缓存的 Hub main 版本可离线使用；否则公开 Hub ID 只获取
该 JSON，超时为 10 秒。`HF_HUB_OFFLINE=1` 禁止联网获取。元数据检查用于确认模型能力，
硬件和试听质量需另行验证。生成固定使用检查过的不可变版本。

后端或模型 revision 的变更未经验证时，`run`、`demo` 和 `export` 会暂停，
保留 WAV 校验仍匹配的已完成录音。可以恢复原环境，或用 `repair` 与 `adopt`，
或用 `retry` 明确替换受影响的录音。尚未采用的修订候选仍需用原后端采用。

合成输入、不可变的 Hub revision 和 WAV 校验均匹配时，MLX-Audio 0.6.13
可以在同一本书中复用 `mlx-qwen3-pcm16-v3` 在 0.6.9 和 0.6.10 下生成的录音。
本地模型路径缺少已记录的 revision。配音配置、试听样本的输入和不可变模型 revision
均匹配时，原有试听确认继续有效。导出清单在每个复用片段的 `source.cache_reuse`
中记录原后端版本和模型 revision。

如果 expressive 计划、已有情绪或保存的指令需要不支持的控制，CLI 返回
`phase:capabilities`、`ready:false`、受影响的 `voices[].issues` 和 `actions`，退出码为 2，
不消耗重试次数。此报告使用 `ready`／`voices`，而不是通常的片段计数。可以选择：

```sh
# 用户明确接受该声音使用普通／参考音频的表达。
sh run.sh preflight work/chapter --skip-emotion --voice reader
# 或导出配音表，仅修改选中的声音／模型，再导入。
sh run.sh cast work/chapter > work/chapter/cast.edit.json
# 编辑 cast.edit.json，保留其他人物和声音。
sh run.sh cast work/chapter --file work/chapter/cast.edit.json
sh run.sh preflight work/chapter
```

以上是两条独立的用户选择。重复 `--voice` 可指定多个声音。跳过会保存
`emotion_mode:skip`：原文、人物、声音分配、参考音频及情绪／语气标注都保留；
合成时传入中性情绪并省略语气指令。其他声音的控制保持原样，分析仍可保存情绪
供以后使用。换模型后如需重新启用控制，设为 `emotion_mode:strict`。已有明确选择的
Base `reference` 模式仍然有效：忽略情绪标签，但仍拒绝语气指令。未知模型不能通过
选择跳过来绕过检查。

从 Base 换为 CustomVoice，还需要指定预设说话人并移除参考音频相关字段。
配置变化会使受影响音频及 demo 确认失效；计划要求试听时，需要重新生成并确认。
已有项目不需要迁移数据库，原先有效的明确策略保留。

## 外部命令契约

主标或复核可以配置为 `{"type":"command","argv":["/absolute/python","/absolute/adapter.py"],"version":"adapter-v1","timeout":180}`。
标准输入接收一个 JSON 请求，包含 `schema`、`segments`、相邻 `context_before/context_after`、
已知 `characters`、`instructions`；复核另有 `draft`。标准输出仅返回符合 schema 的
`{"annotations":[...],"characters":[...]}`。不能返回或修改原文，每个目标 ID 恰好出现一次。
程序校验人物身份、置信度、说话人引用和覆盖范围。非法输出或非零退出不会提交部分标注。
标准输出和标准错误各限 10,000,000 字节。任一路超限都会终止命令及其进程组。
修正适配器的输出后，重新运行 `annotate`，即可从上次保存的检查点继续。

命令在临时目录中运行，不经过 shell。执行文件和脚本宜使用绝对路径；已有 Agent CLI 可能
需要包装脚本适配该协议。这不是安全沙箱。认证由用户选择的工具管理。
[fixture_annotator.py](../examples/fixture_annotator.py) 只演示原创样例的传输流程，不是通用小说分析器。

## 局部修订与版本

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

其他局部修订可使用 `--speaker`、`--emotion`、后端支持的 `--instruct` 或 `--seed`。
明确修改可加 `--adopt`；试验性修改返回独立候选和带前后片段的试听文件。朗读覆盖不改变
原文和字幕，用于经过明确复核的局部发音或朗读修订，不自动改写小说。不带选项的修订会
增加当前 seed；显式使用同一 seed 不保证
得到不同音频。配音、片段、参考录音或后端发生变化后，旧候选不能直接采用。

采用或恢复时，若整本已完成，会更新最近一次导出。有效片段音频复用，但当前仍重建所有
章节文件。时间变化后，`locate --revision ID` 可使用已保存的旧导出映射。启用新流程前的
导出缺少绑定原文的映射，需要重新导出。片段切分变化会提示重新定位，不猜测替代 ID。

修订保存后，`adopt` 和 `repair --adopt` 都会返回 `adopted: true`。首次导出前，`export.status` 为 `not_requested`，刷新成功后为 `refreshed`。若导出受阻，则为 `pending`，同时返回原因和退出码 2。解决问题后，用同一候选 ID 再次执行 `adopt WORK CANDIDATE_ID` 即可按当前项目状态刷新导出。重试已完成的采纳会保留已发布的导出版本。

历史保存元数据与引用，不复制完整音频。保护当前、上一份完整版本及固定版本。局部恢复
保留当前原文顺序，配音不兼容时拒绝；完整恢复包含配音和切分。精确恢复要求原音频与
参考文件仍在。清理先显示字节数、文件与版本，再用 `--apply` 执行。参考录音和无关文件
不会被删除。候选自动清理默认预算 1GB；刚生成的候选即使单独超过预算，也保留供试听。

## 一章验证

```sh
python3 examples/production_chapter.py --work work/production-demo
```

预期 `report.json` 中 `passed:true`，共八个原文片段，原文保留、其他音频未变，旧版本精确恢复。
`commands.log` 记录全部 CLI 步骤。默认使用固定标注和诊断音，不验证模型质量。

已有本地 Ollama 服务和缓存 MLX CustomVoice 模型时：

```sh
HF_HUB_OFFLINE=1 .venv/bin/python examples/production_chapter.py \
  --work work/production-speech --ollama --model /absolute/cached/model \
  --approve-test-demo
```

未指定 `--approve-test-demo` 时，真实语音流程停在短样确认。该参数明确记录自动化测试
确认，不能当成人工听检。脚本不安装模型；真实运行需要可用的 Metal 和现有本地服务。
结果不代表整本书质量或主观听感已经验证。
