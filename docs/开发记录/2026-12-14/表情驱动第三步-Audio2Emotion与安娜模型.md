# 表情驱动第三步：接入 Audio2Emotion 与本地安娜模型预览（分支 `test/audio2face`）

> 2026-12-14。用户在 Hugging Face 同意 `nvidia/Audio2Emotion-v2.2` 许可并提供本地 MMD 模型目录 `sidecars/安娜`，要求继续下载接入 Audio2Emotion、把安娜模型加上，保证嘴型与面部表情搭配自然、延迟低、音画同步、实时交互自然，并分析 TTS 延迟以便后续优化。本轮只改实验分支的 Windows 表情旁路与工作台“表情预览”，主脑、TTS 主链、`tts_viseme` 均保持不动。

## 结论

- **Audio2Emotion v2.2 已在 Windows RTX 4060 实装并上线**：下载 1.27 GB 权重并在本机生成 TensorRT 引擎（FP32，`network.trt` 1208 MiB，启动加载总计约 2.2 秒，整卡显存约 4.26 GB / 8 GB）。已部署到 `D:\python\zhc\annie-face` 并重启桌面窗口，实测 `roomv2`（`annie-a`）与 `roomv3`（`annie-b`）均回报 `status=ready`、`a2e=true`、`tts_connected=true`。
- **自然度与延迟调优**：
  - 将 A2E 窗口从 `1.0 s / skip=2` 调为 `0.7 s / skip=5`（每 6 帧约每秒 5 次情绪推理，保持 30 fps 口型）、块上限从 `0.5 s` 调为 `0.4 s`；推理耗时 P50 由 66～85 ms 降至 **65～66 ms**（P95 66～68 ms，最大 70 ms），出帧延迟 P50 **78 ms**（P95 129.5 ms）。
  - 减弱自动皱眉（`browDown` ×0.45、`noseSneer` ×0.55、`mouthSmile` ×0.8，且微笑时进一步压低自动皱眉），缓解声学情绪偶发将轻快语气判成生气的问题；手动按钮皱眉保留全幅。
  - 修复四处会破坏观感与同步的缺陷：
    1. `face_service.py` 中 `emotion` 局部配置名与方法命名及逐帧变化传递整理，新增块内 `emotion_changes`，面板按**当前播放帧**切换语气估计，不再提前显示未来包情绪；
    2. 音频开头数字静音段（开口前 2 帧之前）表情帧保持中性，不把长静音误判成难过，同时绝不裁剪或挪动 PCM 时间轴；
    3. `face-rig.ts` 说话期间禁止惊讶、大笑等叠加动作改写下巴/闭唇/圆唇通道，避免把本该闭合的 b/p/m 重新撑开；
    4. `face-frames.ts` 在 `face_stop` / `tts.playback.stop` 时立即退役该流，确保打断后预先算好的缓冲帧不会继续播放；新增 `audition-cursor.ts`，同页网页试听直接复用 AudioWorklet 真实消耗游标（含重缓冲暂停）。
- **本地安娜 MMD 模型预览已接入（合乎版权声明）**：
  - 依据 `sidecars/安娜/Readme.txt`（要求署名“模型：鸣潮/白泽”，禁止二次配布、商用及非 MMD 视频分发），将 `/sidecars/安娜/` 加入 `.gitignore`，工作台采用浏览器本地目录选择器读取（仅停留在当前标签页内存，不打包、不上传、不分发），并在画面右下角保留 `模型 鸣潮 / 白泽` 署名。
  - 支持 `安娜` 与 `安娜 · 二阶段` 实时切换及回切白模；PMX 解析放入 Web Worker（`face-mmd-worker.ts`），映射 47 个日文表情形态（`face-mmd-rig.ts`），共用同一条播放游标、动作层和渲染循环。
  - 预览从右下角浮窗改为工作台左栏（宽屏不遮挡发送与立即打断按钮），窄屏头部保留“立即打断”与可见关闭按钮；右上角新增**特写 / 半身 / 全身**平滑切换按钮，并在画布内支持**滚轮 3D 无缝缩放**（随缩放自动沿头→胸→全身平滑跟焦）、**左键拖拽 3D 旋转**、**右键/Shift 拖拽平移**与**双击复位**（白模同样支持滚轮缩放、拖拽旋转与复位）。
  - 按钮区扩展为 **28 个通用表情/头颈动作 + 47 个模型专属可执行形态**（自动检测已加载 PMX，分`模型眉眼 (24)` / `模型嘴颊 (10)` / `模型特效 (13)`，特效类如脸红、星星眼、爱心眼、含泪、问号等支持常驻切换叠加且眨眼时自动防穿模）。
  - 新增**脖子与眼神待机丝滑巡视 ↔ 说话/云端动作自动接管**（三优先级 + 二阶临界阻尼弹簧与角速度限幅，眼动先导、脖子跟随），由 `config/runtime_defaults.toml` 的 `[face_preview].idle_patrol`（`.env` `ANNIE_FACE_IDLE_PATROL_ENABLED=0/1` 覆盖）提供配置开关并在 `/health` 透出，面板也支持当页临时切换。
  - 新增折叠式**虚拟舵机曲线面板（30 Hz）**，用 12 通道（脖子 3 轴角度 + 眉眼 6 通道 + 口型 3 通道）实时滚屏展示 4 秒波形和当前控制权来源，便于提前检验阻尼丝滑度及后续对接嵌入式连续通道。

![安娜与 A2F + A2E 预览](表情预览-安娜与A2E.png)

![安娜二阶段与 A2F + A2E 预览](表情预览-安娜二阶段与A2E.png)

## 实测数据（独立测试房间 `facetest` / `facetestb`）

### 1. 参数对比（四轮真实对话，网页试听，安娜模型渲染）

| 批次 | 配置 | 总帧数 | 晚到帧 | 首批表情距开播 (ms) | 单块推理 P50 / P95 / Max (ms) | 出帧延迟 P50 / P95 / Max (ms) | 渲染帧间隔 P50 / P95 (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 调参前 (`live0`～`live3`) | `window_s=1.0`, `skip=2`, `max_s=0.5` | 712 | 6（均在开头静音） | 29.0～31.5（P50 30.0） | 66～85 / 105～106 / 123 | 94～109 / 158～249 / 297 | 6.9 / 7.8 |
| 调参后 (`final0`～`final3`) | `window_s=0.7`, `skip=5`, `max_s=0.4` | 809 | 6（均在开头静音，最大晚到 34.1 ms） | 26.4～29.6（P50 28.5，P95 29.5） | **65～66 / 66～68 / 70** | **70.5～78 / 125～150 / 172** | 6.9 / 8.1 |

- 四轮播放全程 `underflow=0`，无断帧、无掉帧。
- 打断实测（`final3`）：点击“立即打断”后 **5.3 ms** 收到 `face_stop` 与 `tts.playback.stop`，**6.6 ms** 网页音频清空，**8.5 ms** 收到 `tts.playback.stopped`，预缓冲帧不再继续播放。
- 窄屏（390×844）与中屏（1100×740）核对：顶栏不遮挡关闭与打断按钮；关闭重开、切换房间（`facetest` ↔ `facetestb`）、无 PMX 目录提示、损坏 PMX 报错提示及回切白模均验证通过。

### 2. TTS 延迟拆解（只观测，未改主链）

同批四轮真实对话（`final0`～`final3`）的 `launch.log` 与抓包记录：

| 轮次 | `text → 首包 PCM` (`first_text_to_room_ms`) | 云端合成 (`tts_submit_to_pcm_ms`) | `首包 PCM → 网页开播` | `开播 → 首批表情帧` | PCM 开头数字静音时长 |
| --- | --- | --- | --- | --- | --- |
| `final0` | 899.0 ms | 792.1 ms | 4.8 ms | 26.4 ms | 227 ms |
| `final1` | 664.9 ms | 580.3 ms | 2.8 ms | 28.3 ms | 681 ms |
| `final2` | 647.3 ms | 550.9 ms | 3.5 ms | 28.7 ms | **1362 ms** |
| `final3` | 629.2 ms | 542.4 ms | 1.5 ms | 29.6 ms | 195 ms |

**延迟来源定位**：
1. 表情链路本身只增加 **约 26～30 ms**；
2. 体感“文字出来了很久才开口”主要由两段构成：一是云端 Qwen TTS 首包合成约 **542～792 ms**（加建连/排队共 **629～899 ms**），二是云端返回的首包 PCM 开头经常自带 **0.2～1.5 秒近零数字静音**（前四轮 `live1`～`live3` 甚至达到 1.31～1.55 秒）；
3. **后续若解冻主链可优先优化**：
   - 在 `apps/runtime/src/annie_runtime/speech.py` 发布到 `reb_tts` 之前裁掉过长的前导数字静音（例如超过 60～80 ms 的近零样本），扬声器、`tts_viseme`、`annie-face` 仍共享同一套裁剪后的采样游标，不破坏音画同步，可立省最高 1.0～1.4 秒空白等待；
   - 复核首段提交门槛（`first_chars=10`、`first_wait_ms=360` 与 mixed 分句触发时机）并保持 TTS WebSocket 预热（节省约 60 ms 建连）；
   - 进一步压低 550～800 ms 的云端 TTFA 则需要更低延迟的 TTS 模型或更小首块流式返回。

## 改动清单

| 文件 | 改了什么 |
| --- | --- |
| `sidecars/annie-face/face_service.py` | 调整 `A2F_RETARGET`（减弱自动 `browDown`/`noseSneer`/`mouthSmile`，微笑时抑制自动皱眉）；记录 `Stream.first_signal` 保持开头数字静音中性；新增 `emotion_changes` 按帧变化上报 |
| `sidecars/annie-face/config.json` | 默认启用 `a2e`（`window_s: 0.7`, `skip: 5`），`a2f.chunk.max_s: 0.4` |
| `sidecars/annie-face/README.md` | 更新 A2E 默认参数、开头静音处理、`emotion_changes` 及 12-14 实测数据 |
| `config/runtime_defaults.toml`、`apps/runtime/src/annie_runtime/__main__.py`、`__init__.py` | 新增 `[face_preview].idle_patrol` 配置开关（`.env` `ANNIE_FACE_IDLE_PATROL_ENABLED` 覆盖）并在 `/health` 只读透出 |
| `web/src/face-camera.ts`、`face-servos.ts`、`face-scene.ts`、`face-mmd.ts`、`face-mmd-data.ts`、`face-mmd-rig.ts`、`face-mmd-worker.ts` | 本地目录选择器的 MMD/PMX 加载、Web Worker 解析、96 个形态打包（47 ARKit 映射 + 47 模型专属动作按钮）、双骨骼头颈旋转、3D 镜头预设与无缝缩放旋转、12 通道 30 Hz 虚拟舵机映射与环形缓存 |
| `web/src/audition-cursor.ts`、`room-debug-speaker.tsx` | 网页试听与表情预览共享 AudioWorklet 实际消耗采样游标（含重缓冲） |
| `web/src/face-frames.ts`、`face-rig.ts`、`face-preview.tsx`、`face-preview.css`、`workbench.tsx`、`api.ts`、`styles.css` | 表情预览移至工作台左栏、白模/本地 MMD 切换与署名、三优先级阻尼脖子混合器与待机巡视开关、30 Hz 虚拟舵机曲线面板、分类动作按钮区、打断立即退役流与说话嘴型保护 |
| `.gitignore`、`web/package.json`、`web/package-lock.json`、`web/public/vendor/mmd-parser-LICENSE.md` | 忽略 `/sidecars/安娜/`，引入 `mmd-parser` 并附许可证，重新构建 `web/dist/` |
| `tests/test_face_sidecar.py`、`web/tests/face-frames.test.mjs`、`face-camera.test.mjs`、`face-servos.test.mjs`、`face-mmd-data.test.mjs`、`face-mmd-rig.test.mjs`、`face-rig.test.mjs` | 补充 A2E 静音中性/帧级情绪、`face_preview.idle_patrol` 配置与 `/health` 透出、打断退役、本地试听游标、3D 镜头预设/缩放、阻尼待机巡视与云端接管、12 通道 30 Hz 虚拟舵机、PMX 专属动作与眨眼防穿模回归 |

## 待人工确认项

- 真机扬声器（`reb_voice` `source=speaker` 回执）下的音画同步效果。
- 用户肉眼评估安娜两版模型与白模在开启 Audio2Emotion 后的口型、眉眼自然度与实时交互体验。
- 是否需要针对云端 TTS 前导静音裁剪或首包延迟单独解冻主链做专项修复。
