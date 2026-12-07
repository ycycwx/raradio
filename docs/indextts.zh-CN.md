# IndexTTS 克隆与情绪控制

[English](indextts.md) | 简体中文

实验后端 `indextts-mlx` 同时保留参考声音克隆与显式情绪向量，使用固定版本的
[blossomstack MLX 引擎](https://github.com/blossomstack/mlx-indextts/tree/78e83f12e1a3fb41a008d4f00918565eae96ef48)，
启用原生 MLX 参考编码、融合注意力和 Metal 声码器。默认的 `compiled` 模式还在当前模型实例上启用设备端补边和 CFM 编译。
沿用现有配音、demo 确认、续跑、修复与导出命令，不增加聊天模型或服务账户。

本分支将本地模型指纹用作合成缓存的模型版本。原始原型 `7f6d5a6` 将它写在声音输入标识中。已有配音文件和参考录音可继续使用。首次切换后，重新生成试听并在听过后确认，重新生成受影响的 IndexTTS 片段和待采纳的 IndexTTS 修订候选。对比两个版本时可使用原工作目录的副本。

## 准备环境与本地权重

```sh
sh setup.sh indextts
sh run.sh doctor --profile indextts
```

此命令在 `.venv` 同时安装 IndexTTS 和 Qwen 支持。锁文件固定引擎提交和兼容的
共享 MLX 版本。`setup.sh mlx` 会移除 IndexTTS 扩展；需要两者时继续使用
`setup.sh indextts`。Doctor 核对依赖版本、已安装的 Git 提交与关键引擎源码哈希，不导入 MLX 或启动
Metal，也不下载模型、不代表 GPU 或音质已验证。

按固定版本上游的转换说明准备本地 IndexTTS **2.5** 转换模型目录，包括
`model_manifest.json`、`config.yaml`、四个组件 safetensors、清单中的分词器、
`feat1.pt`、`feat2.pt` 和 `wav2vec2bert_stats.pt`。
在模型目录旁准备 `w2v-bert-2.0/{config.json,preprocessor_config.json,model.safetensors}`，
在模型目录内准备 `campplus_cn_common.bin`。也可通过 `INDEXTTS_W2V_BERT_DIR` 和
`INDEXTTS_CAMPPLUS_PATH` 指向已有本地文件。未显式指定 CAMPPlus 文件时，也接受
Hugging Face 缓存中已知快照 `e4b6ede7ce16997aff4ae69fbca1f0175e2afede`。
缺少或不兼容的编码器权重会报错，不会换成随机编码器或另一种声音。

现有配音配置和模型路径可继续使用。加载旧格式时，适配器在私有临时目录中准备原生参考权重。
模型目录内若已有 `reference-stats.safetensors` 和 `campplus.safetensors`，可分别直接用于替代
三个参考 `.pt` 文件和 CAMPPlus 检查点。显式设置的 `INDEXTTS_CAMPPLUS_PATH` 优先。
切换后，声音特征缓存与合成音频均按新引擎版本生成；开启 demo 确认的项目需要重新试听。

参考 [W2V-BERT](https://huggingface.co/facebook/w2v-bert-2.0) 与
[CAMPPlus](https://huggingface.co/funasr/campplus) 来源并保留其许可。
模型与音频输入保留在本地；其来源与许可独立于引擎许可，见[第三方范围](../THIRD_PARTY.zh-CN.md)。

## 配置声音

下面是 cast 的 `voices` 对象或声音池中的一个条目：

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

参考录音须为至少一秒的 PCM16 单／双声道 WAV，优先使用清晰的单人录音；引擎最多
使用前 15 秒。不支持转录文本、预设 `speaker`、自由文本 `instruct` 或非 1.0 语速。
模型和录音路径相对导入 JSON 解析，录音会复制到项目中；模型文件放在音频缓存外。

八种向量键为 `happy`、`angry`、`sad`、`afraid`、`disgusted`、`melancholic`、
`surprised`、`calm`。权重须为 [0,1] 的有限数值，总和不超过 1。未映射的 `neutral`
使用 `calm:0.3`，其余受支持情绪默认权重 0.3；其他标注须显式填写 `emotion_map`。
例如 `"restrained":{"calm":0.55,"sad":0.05}` 是模型无关标注到参数的明确转换，
并不保证具体演绎效果。已检查的模型清单支持中文、英文、日文、西班牙文、阿拉伯文
及自动检测。`emotion_mode:reference` 或明确选择的 `skip` 使用参考录音表达，保留已存标注。

## 确认、生成与修复

沿用[制作流程](production-v1.zh-CN.md)：先确认配音再导入提案，运行 `preflight WORK`，
生成 `demo WORK`，听过并同意后才运行 `approve-demo WORK`。批量生成会等待确认。
配音、试听样本输入、模型文件状态或后端版本变化，都需要重新试听确认。
即使只运行少量片段，`preflight` 也检查全部已分配声音，包括编码器、语言、情绪标签和依赖，
不会悄悄丢弃情绪控制。IndexTTS 用 `repair --emotion LABEL` 修正情绪；自由文本
`--instruct` 仅用于支持它的 Qwen 声音。

IndexTTS 克隆可与 Qwen 预设混用。适配器在 QA、试听和导出前，通过 SoXR HQ 把原生
22.05 kHz 转为项目统一的单声道 PCM16 24 kHz。原文不变。模型清单、本地文件状态
（大小、纳秒时间和 inode）、录音内容、声音选项与后端版本参与缓存标识；这是缓存失效
检查，并非逐个权重的密码学验证。运行期间应冻结模型文件。修复候选也保存原输入标识，
拒绝在模型变化后被误采纳。

声音特征缓存位于 `WORK/speaker-cache/indextts-v1/`，由录音内容和模型／编码器标识决定，
独立于情绪。`clean WORK --speaker-cache` 预览清理，加 `--apply` 删除列出的缓存，保留
参考录音、当前音频和受保护历史。下次合成会重建所需特征。

`options.optimization:baseline` 使用 blossomstack 自带的推理路径，关闭 raradio 的额外补边与 CFM 编译优化，供对照测试，并使受影响音频失效。
比较时保持录音、标注、随机种子、温度及扩散步数一致。设备测试需显式启用：
`RARADIO_METAL_TESTS=1 .venv/bin/python -m unittest tests.test_indextts_device -v`。
普通核心测试不需要权重或 Metal。短样本的等价性与速度测量不能代表整本书的质量或耗时。
