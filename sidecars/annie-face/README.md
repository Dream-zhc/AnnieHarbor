# 表情旁路（Windows 外挂，分支 test/audio2face）

和 `tts_viseme` 嘴型服务、语种旁路一样，独立跑在那台 Windows（RTX 4060）上：只读订阅各机器人 Room 的 `reb_tts`（主脑发给扬声器的同一份 24 kHz TTS 声音），实时算成 52 个 ARKit 表情权重（每秒 30 帧），按 `reb_tts` 的采样游标打好时间，发回同一个 Room 的 `reb_sam`。工作台“表情预览”按扬声器报到 `reb_voice` 的播放进度（或本页网页试听的 AudioWorklet 真实消耗游标）取帧，驱动 3D 白模和本机加载的 MMD、GLB、VRM 角色。

只观察：不改声音、不碰嘴型服务、不往 `reb_tts` 写任何东西，主脑不依赖它（关掉它，对话照常）。真机嘴巴本期仍是 `tts_viseme` 的 6 个口型。

## 两个引擎（`config.json` 的 `engine`）

| 引擎 | 来源 | 动的地方 | 部署 |
| --- | --- | --- | --- |
| `a2f`（默认） | NVIDIA Audio2Face-3D：SDK（MIT）+ Claire v2.3.1 模型（NVIDIA Open Model License，可商用，训练数据含普通话）；可选 Audio2Emotion v2.2 从声音里听情绪 | 整张脸：下巴、嘴唇（圆唇、闭唇、咧嘴）、脸颊、眉眼都有；本身不眨眼，眨眼由网页预览补 | `install_a2f_win.ps1` 编译 SDK、下模型，十几分钟一次 |
| `lam` | 阿里 LAM-A2E（Apache-2.0，`vendor/lam_a2e`） | 主要是嘴，眉眼几乎不动；自带随机眨眼 | `install_win.ps1` 自带 |

## 用法

1. 整个 `annie-face` 文件夹放在 Windows 上（这台已放在 `D:\python\zhc\annie-face`），路径里最好没有空格。
2. 需要 Python 3.11、NVIDIA 显卡驱动。`a2f` 另外需要：
   - Visual Studio 2022（勾选“使用 C++ 的桌面开发”），git；
   - TensorRT 10.13 以上的 CUDA 12 版，解压到 `C:\TensorRT-10.*` 会自动找到，别的位置用 `install_a2f_win.ps1 -TensorRT <目录>`；这台已有 `C:\TensorRT-10.16.1.11`。
3. 双击 `start_win.bat`。第一次会自动：
   - 在本文件夹建 `.venv`，装 PyTorch 和几个小依赖（先走阿里云镜像）；
   - `engine` 是 `a2f` 时运行 `install_a2f_win.ps1`：CUDA 12.9 编译器和库（NVIDIA 官方的 redist 压缩包，约 1 GB，只解压在 `a2f\cuda`，不装到系统）、`a2f\sdk`（固定提交）、编译出 `a2f\bin\a2f-bridge.exe`、下载模型到 `models\audio2face-3d-v2.3.1-claire`（约 310 MB）、为这块显卡生成 TensorRT 引擎；
   - `engine` 是 `lam` 时下载 LAM-A2E 模型（约 400 MB）。
   - 这台电脑从 NVIDIA 下载很慢：可以先在别的电脑下好 CUDA 压缩包放进 `a2f\downloads`、模型文件放进 `models\audio2face-3d-v2.3.1-claire`，脚本会直接用。
   - SDK 自己的 `fetch_deps.bat` 会把 cmake、ninja 等编译工具缓存到 `D:\packman-repo`，并设置用户环境变量 `PM_PACKAGES_ROOT` 指向它（NVIDIA packman 的做法）。
4. 之后再双击就直接启动。窗口里每说完一段回复打一行，日志也写在 `logs/face.log`。
5. 同一台电脑只允许一个实例（占本机端口 37662，自测时可用 `FACE_SINGLETON_PORT` 换一个）。
6. **更新**：覆盖 `face_service.py`、`diction.py`、`config.json`、`*.ps1`、`a2f_bridge\`、`vendor\`；`.venv`、`models`、`a2f` 不用动。改了 `a2f_bridge\main.cpp` 要再运行一次 `install_a2f_win.ps1`（只重编那一个文件）。

## Sora 05 中文咬字辅助（可选）

先装好 Audio2Face，在本目录用 PowerShell 执行以下两步。首次下载需要访问 [lipsync-2d 的模型仓库](https://huggingface.co/Lumonopolis/lipsync-2d)。`diction.py` 只使用固定版本，校验文件并试载后才安装到 `models`。日常启动只读本地文件。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-diction.txt
.\.venv\Scripts\python.exe diction.py
```

重启表情服务，工作台打开「表情预览」，选择「Sora 05 · 写实」。出现「咬字辅助就绪」表示 Windows 已加载辅助模型。「基础口型」表示仍在使用原来的驱动。用户的 Sora 文件保存在主机的 `sidecars/ARKit模型/Sora05.glb`，不会随 Git 下载。

- 每轮独立使用 A2F 的 16 kHz 输入，CPU 输出 50 Hz 的张口、收圆、闭唇曲线。按 A2F 的帧序号取样，沿用原来的播放游标，不单独等待音频。
- `face_health.lip_cues` 是可选布尔值。`face_frames.lip_jrc_u8` 是可选 Base64 字符串，按帧交错存放 jawOpen、lipRound、lipClose，每项为 0～255 的一个字节。帧数和起点与同包 `weights` 相同。旧页面忽略该字段，新页面在缺失或解码失败时继续用原帧。
- 只在 Sora 的预览与监控页渲染阶段校正。原始 52 路权重、舵机目标与真机嘴型不变。将 `config.json` 的 `a2f.lip_cues` 设为 `false` 并重启，即可关闭辅助。没有安装或模型出错时会退回 A2F。

## 配置 `config.json`

| 字段 | 说明 |
| --- | --- |
| `room_root` | Room 服务器，默认 `ws://192.168.1.47:8090/robot`；可用环境变量 `FACE_ROOM_ROOT` 覆盖。整个配置文件可用 `FACE_CONFIG` 指向别的文件 |
| `robots` | 机器人和 Room 一一对应：annie-a→roomv2、annie-b→roomv3；`annie-test`→`facetest` 是自测用的私有房间，默认关着 |
| `engine` | `a2f` 或 `lam` |
| `a2f.emotion` | 每段回复的情绪底色（装了 Audio2Emotion 时是它的起点），名字取自 amazement、anger、cheekiness、disgust、fear、grief、joy、outofbreath、pain、sadness，取值 0～1；默认 `{}`（中性） |
| `a2f.a2e` | Audio2Emotion + 云端语义融合：`enabled`（默认开，没装就自动不用）、`window_s` 听多长一段判断情绪（`config.json` 设 0.7 秒，代码兜底 1.0 秒）、`skip` 每几帧推理一次（`config.json` 设 5，即每 6 帧约每秒 5 次；代码兜底 2）、`semantic_blend` 云端语义权重（默认 `0.78`，取值 `0～1`；当 `reb_tts` 带非中性 `emotion`/`sound_tags` 或明确中文语气词时，按 `blend × 语义 + (1 - blend) × 声学` 融合并对反向声学通道做互抑制） |
| `a2f.jaw` | 下巴：`gain` 放大倍数（默认 1.6）、`max` 上限（默认 0.85，留一点不顶满） |
| `a2f.seal` | 闭唇：Claire 发 b/p/m 时下巴还开着一点（约 0.1），靠抿唇（`mouthPress`）和卷唇（`mouthRoll*`）合上嘴，标准 ARKit 头要 `mouthClose` 跟上 `jawOpen` 才合得上。抿/卷唇超过 `from`（0.25）、下巴低于 `jaw_below`（0.4）时把嘴唇合上，`span`（0.15）是过渡宽度 |
| `a2f.retarget` | 其余表情基的倍数（`mouthStretch` 同时管左右）。默认 `mouthStretch`、`mouthShrugUpper`、`mouthRoll*` ×0.4（Claire 咧嘴、翻唇很多，放到标准头上像龇牙），`mouthLowerDown` ×1.6、`mouthUpperUp` ×1.3，`eyeWide` ×0.5（说话时别一直瞪眼）；`browDown` ×0.45、`noseSneer` ×0.55、`mouthSmile` ×0.8（微笑时还会进一步减弱自动皱眉，避免轻快语气被声学情绪判成生气；手动按钮皱眉保留全幅） |
| `a2f.chunk` | `config.json` 默认 `min_s` 0.1、`max_s` 0.4、`lookahead_s` 0（代码兜底 `max_s` 0.5）：模型自己等每帧后面 0.26 秒的声音 |
| `lam.*` | `model_path`、`device`（`auto`/`cuda`/`cpu`）、`identity`（说话风格 0～11）、`blinks`、`chunk`（0.3 / 1.0 / 0.2 秒）、`retarget`（把 LAM 张嘴用的 `mouthLowerDown`/`mouthShrugUpper` 挪一部分到 `jawOpen`） |

`chunk` 的三个值都必须是 0.1 秒的整数倍。

## a2f 是怎么接的

`face_service.py` 起一个 `a2f-bridge.exe`（`a2f_bridge/main.cpp`，约 300 行，链接 SDK 的 `audio2x.dll`），通过管道交换二进制消息：Python 把 24 kHz 声音无缝转成 16 kHz 按块送进去，桥用 SDK 的流式 blendshape 执行器（每台机器人一条 track），模型一听够某帧后面 0.26 秒的声音就把那帧的 52 个权重送回来（带 16 kHz 时间戳）。所以一块声音的最后几帧跟着下一块出来，回复结束时（`stream_final`）再把剩下的帧一次送完。打断或换新回复时那条 track 清空重来。桥的 stdout 只走协议，SDK 和 TensorRT 的日志都在 stderr，进 `logs/face.log`。

装了 Audio2Emotion 时，同一条 track 的声音也送给它（`config.json` 默认窗口 0.7 秒、每 6 帧推理一次），它的情绪写进 Audio2Face 的情绪通道，驱动眉眼和嘴角。当主脑 `reb_tts` 附带可选的 `emotion` / `sound_tags`（如 `excited`、`warm`、`sad`、`laughing`、`gasp`）时，`face_service.py` 经 `M` 指令把语义目标向量送入桥接进程，`a2f-bridge.exe` 按 `a2e_semantic_blend`（默认 `0.68`）做“语义为主、声学为辅”融合，同时 `a2f_mapping` 针对正向/生气语义调节 `browDown` 增益，不改变说话口型。情绪窗口以时间点为中心，要等后面半段声音；桥把情绪往后挪到“不用等”的位置（窗口一半减 0.26 秒），所以 Audio2Face 不会因为情绪多等。如果 TTS 开头带数字静音，开口前两帧之前的静音段表情帧保持中性，不把静音误判成难过，同时绝不裁剪或挪动 PCM 时间轴。听到的情绪随 `face_frames` 带上（`"emotion"` 及块内变化 `"emotion_changes"`），语义情绪随 `face_frames` 透传（`"semantic_emotion"` / `"semantic_sound"`），工作台面板按当前播放帧显示并联动安娜眉眼/脸红形态。

Audio2Emotion 在 Hugging Face 上要用自己的账号点同意许可（许可只允许用来驱动 Audio2Face）。同意后设好环境变量 `HF_TOKEN`（Read 令牌）再运行一次 `install_a2f_win.ps1`，或者把下载好的 `audio2emotion-v2.2` 文件夹放进 `models\`；脚本会生成它的 TensorRT 引擎并写进 `a2f\paths.json`，重启服务即生效。

## 发到 `reb_sam` 的消息

每块一条（Room 会再加上 `from`、`ts`、`room`，并去掉值为 null 的字段）：

```json
{"type":"face_frames","robot_id":"annie-a","conversation_id":"<同 reb_tts>","stream_epoch":1,
 "seq":3,"start_sample":19200,"sample_rate":24000,"fps":30,"frame_count":6,
 "layout":"arkit52","encoding":"u8","weights":"<base64>","final":false,
 "latency_ms":31,"infer_ms":25,"engine":"a2f","emotion":{"joy":0.62}}
```

- 第 `i` 帧对应 `reb_tts` 采样游标 `start_sample + i × 800`（24 kHz 下 30 帧/秒）；同一回复的块首尾相接，`final:true` 是最后一块。
- `weights` 是 `frame_count × 52` 个字节，每个 = 权重 × 255；52 个名字按字母排序（`browDownLeft, browDownRight, browInnerUp, …, jawOpen(第 24 个), …, tongueOut`），也在 `face_health.names` 里。
- `latency_ms`：这一块需要的声音全部到齐后多久发出（含排队）；`infer_ms`：模型推理用时。
- `emotion` / `emotion_changes`（可选）：装了 Audio2Emotion 时，块开头和块内按帧索引变化的最强情绪（≥ 0.1），工作台按当前播放帧切换显示。
- `semantic_emotion` / `semantic_sound`（可选）：来自主脑 `reb_tts` 可选字段 `emotion` / `sound_tags` 的云端语义情绪与拟声标签，用于 A2F 语义融合与工作台安娜眉眼/脸红形态联动。

打断、清空或换成新回复时一条：

```json
{"type":"face_stop","robot_id":"annie-a","conversation_id":"...","stream_epoch":1,"reason":"stop","at_sample":12000}
```

`reason`：`stop`（`reb_tts` 的停止包）、`clear`（`tts.playback.clear`）、`replaced`（来了新回复）。

每 2 秒一条心跳（每个 Room 各一条）：

```json
{"type":"face_health","robot_id":"annie-a","status":"ready","tts_connected":true,"engine":"a2f",
 "device":"cuda","a2e":false,"fps":30,"layout":"arkit52","names":["browDownLeft","…"],"streams":12,"chunks":340,
 "backlog_s":0,"dropped_s":0,"errors":0,"last_latency_ms":31,"last_infer_ms":25}
```

`status`：`loading` 加载模型、`ready` 正常、`error` 出错（`reason` 写原因）。工作台 6 秒收不到心跳显示“表情服务未接入”。

## 日志怎么看

- `face robot=annie-a conv=… end=final audio_s=13.0 chunks=65 frames=390 first_latency_ms=… infer_ms_avg=25 infer_ms_max=50`：每段回复一行；`end` 是结束原因（`final` / `stop` / `clear` / `replaced`）。
- 每分钟一行 `stats …`：是否连上 `reb_tts`、累计块数、积压和出错次数。
- `a2f-bridge: …`：桥或 SDK 的报错；桥退出后下一块会自动重启它。

## 不碰真机的自测

`config.json` 里的 `annie-test`→`facetest` 是一个没有机器人、大脑和扬声器的私有房间。复制一份配置只启用它，用 `FACE_CONFIG` 指过去、`FACE_SINGLETON_PORT` 换个端口，就能和正式实例同时跑；从别的电脑往 `ws://192.168.1.47:8090/robot/facetest/reb_tts` 按主脑的格式发 TTS 包（带 `conversation_id`、`stream_epoch`、`start_sample`），在 `facetest/reb_sam` 收 `face_frames`。

## 速度、显存与并发（2026-12-11 实测，RTX 4060）

- a2f：加载 0.7～1.2 秒，显存约 1.2 GB（和 `tts_viseme` 一起整卡用到 2.9 GB / 8 GB）；她 13 秒的真实 TTS 录音按 0.2 秒一块送，389 帧一帧不少，每块 25 ms 左右（最多 50 ms，主要是 CPU 上的 blendshape 求解），首批帧在声音到达 0.4 秒后出来。
- a2f 在 roomv2 真实对话里（网页试听）：16.5 秒回复 498 帧、晚到 1 帧，每块平均 44 ms、最多 60 ms。
- 12-13 逐帧实测（见 [开发记录](../../docs/开发记录/2026-12-13/表情驱动第二步-口型与实时性.md)）：第一包 TTS 到扬声器开播 5 ms，第一批表情帧在开播后约 25 ms 到；嘴的开合和声音能量的相关在 0～1 帧（0～33 ms）处最高；点“立即打断”后 8 ms 收到 `face_stop`。
- 12-14 接入 Audio2Emotion v2.2 与本地 MMD 预览实测（见 [开发记录](../../docs/开发记录/2026-12-14/表情驱动第三步-Audio2Emotion与安娜模型.md)）：`window_s=0.7`、`skip=5`、`max_s=0.4` 下四轮在线对话共 809 帧，首批表情帧在网页开播后 26～30 ms 到达（P50 28.5 ms、P95 29.5 ms），仅 6 帧晚到（都在开头静音内）；块出帧延迟 P50 78 ms、P95 129.5 ms；打断后约 5 ms 收到 `face_stop`、约 7 ms 清空网页音频。
- lam：每块（0.3～1 秒声音）7～10 ms，显存约 0.5 GB。
- 推理只有一个工作线程，几台机器人轮流；两台同时说话也只多等几十毫秒。
