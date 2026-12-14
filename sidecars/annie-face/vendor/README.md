# 第三方代码：LAM-A2E 推理代码

- 来源：https://github.com/aigc3d/LAM_Audio2Expression （提交 02a703c，2026-12-11 取），阿里巴巴 3DAIGC 团队。
- 许可：Apache License 2.0，原文见 `LICENSE-LAM_Audio2Expression`。
- 权重：`download_model.py` 从 Hugging Face `3DAIGC/LAM_audio2exp` 下载 `LAM_audio2exp_streaming.tar`，不随代码保存。
- 放在这里是为了在 Windows 上不必访问 GitHub，也不装原项目训练用的依赖（gradio、spleeter、opencv 等）。

## 取了哪些、改了什么

| 文件 | 来自 | 改动 |
| --- | --- | --- |
| `lam_a2e/network.py` | `models/network.py` | 只留推理用的 `Audio2Expression` 及其层；音频编码器按随附的 `wav2vec2_config.json` 建（权重在模型包里），不再下载 `facebook/wav2vec2-base-960h`；去掉注册表 |
| `lam_a2e/wav2vec.py` | `models/encoder/wav2vec.py` | 只留推理；不再计算没用到的注意力图 |
| `lam_a2e/postprocess.py` | `models/utils.py` | 流式后处理原样保留：静音时闭嘴、块与块之间过渡、平滑、左右对称、随机眨眼 |
| `lam_a2e/streaming.py` | `engines/infer.py` 的 `infer_streaming_audio` | 能在 CUDA 或 CPU 上跑；上一块的声音真正作为下一块的左侧上下文（原代码 `is_initial_input` 一直为真，每块都从静音开始）；可带 0～0.5 秒“后面的声音”作右侧上下文；整个窗口一次重采样，块的接缝处没有滤波边缘；音量用 numpy 算 |
| `lam_a2e/wav2vec2_config.json` | `configs/wav2vec2_config.json` | 未改动 |

模型包是用旧版 `weight_norm` 存的（`weight_g` / `weight_v`），新版 transformers 用 `parametrizations.weight.original0/1`；`streaming.py` 载入时自动对应，两种都能读。
