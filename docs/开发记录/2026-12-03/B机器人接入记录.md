# B 机器人接入大脑（2026-12-03）

用户要求：启动 annie-b 的机器人头（板子 192.168.1.181），板子代码已复制过去，用 roomv3；加上大头、小头一共三台机器人，逻辑照旧，按第二台（小头）的方式新增；视觉也只有一路 LiveKit 画面。随后确认：B 和小头一样关掉唤醒词和嘴型；麦克风用大头那只（从大头上拔下来插到 B 上）。

```text
本次问题与范围：robots.toml 早有 annie-b（roomv3），但一直没有板子，开关全取默认；181 上复制过去的是大头的板端配置（roomv2、big_head），原样启动会把大头挤下线，复制的 .venv 也不能用。
目标与用户可见效果：B 和大头、小头同时在线、各自对话。B 的板子在 roomv3 报到为“B机器人（192.168.1.181）”；和小头一样不要唤醒词、不要嘴型、开云端 AEC、摄像头借大头的 LiveKit 房间（只有这一路画面）；动作和大头一样。
输入 → 处理 → 输出：181 板 room-audio.env（roomv3、CD002 扬声器、USB 麦克风）→ 开机自启服务 annie-room-audio → roomv3 的 reb_voice/reb_tts/reb_mic；config/robots.toml 的 annie-b → load_robots → HarborRuntime（不挂唤醒词、AEC、不订阅嘴型、订阅 roomv3 视觉描述、共享动作表、共用的 LiveKitFrames）→ /health 与工作台。
改动文件：config/robots.toml（annie-b 加 wake_enabled、aec_enabled、mouth_enabled、camera_enabled、livekit_room_of）、.env.example（LiveKit 借用说明）、sidecars/room-speaker 与 sidecars/annie-room-audio 的 head.py、speaker.py（开机时还没联网也能补上板子地址）、tests/test_b_robot.py（新）、tests/test_room_head.py、tests/test_small_head_robot.py、本记录与 docs/README.md 索引；板端改 181 的 ~/annie-room-audio/room-audio.env、部署上面两个文件并装服务。
保留项：一机器人一独立 Room；大头 roomv2、小头 roomv4 的配置不动；B 用共享的 action_scripts.json 和全局白名单；用户的 .env 不动。
不做事项：嵌入式主程序（~/2026.1203/anni、~/2026.1021girl/anni）不改；按机器人分别标定 AEC；B 的人脸库接口（[vision.face] 仍只有 annie-a）；Windows tts_viseme；其它板子的板端程序不重新部署。
结果：B 板在真实 roomv3 报到，扬声器播放测试音并回执，麦克风（大头那只）已接上、每秒 50 帧送到 reb_mic，但麦克风还没打开，帧内容全是零；pytest、web、ruff、uv lock --check 通过；隔离根 sh start.sh 空闲端口真实拉起。正在跑的大脑要重启才会按新配置接 B。
```

## 1. 181 板子

RDK X5（Ubuntu 22.04，Python 3.10，Wi-Fi）。

| 设备 | 说明 |
| --- | --- |
| Jieli CD002-AUDIO（USB，只能放音） | 扬声器。硬件 `PCM` 44/147（30%，-20.16 dB），范围 -28.37～-0.94 dB |
| Jieli USB Composite Device（USB，录音） | 麦克风，19:29 前从大头上挪过来。`Mic` 140、`Auto Gain Control` on，和大头上要求的一样 |
| 板载 ES8326 | 录音口没接麦克风：录到的是数字静音（-88 dBFS），扬声器放测试音也录不到 |

### 板端配置与服务

- 复制过来的大头配置备份为 `~/annie-room-audio/room-audio.env.bak-20261203`（roomv2、`big_head`、DOV、USB Composite）。
- 新的 `room-audio.env`：`SPEAKER_ROOM=roomv3`、`SPEAKER_DEVICE=CD002`、`ROOM_MIC=1`、`MIC_DEVICE=USB`、`ROBOT_HEAD=annie_b`、`ROBOT_HEAD_NAME=B机器人`。`USB` 只匹配有录音声道的设备，CD002 没有录音，所以现在正好匹配那只 USB Composite 麦克风。
- 复制过来的 `.venv` 没有 python 链接，`annie-audio.sh` 按原逻辑重建并装了依赖；`sudo sh annie-audio.sh install` 补装 `libportaudio2`，装好开机自启服务 `annie-room-audio`（`Restart=always`，`SuccessExitStatus=10`、`RestartPreventExitStatus=10`）。19:29 板子重启后服务自动起来，接上了扬声器和麦克风。

### 开机时板子地址显示成 ubuntu（已修）

19:29 开机后，服务比 Wi-Fi 先起来（本机 `NetworkManager-wait-online` 是关的），`local_address` 只在启动时探一次，没探到，心跳里只有主机名，工作台会显示“B机器人（ubuntu）”。改成：探不到就在之后每次心跳里再探，探到后不再探。`sidecars/room-speaker` 和 `sidecars/annie-room-audio` 两份同步改，已部署到 181 并重启，心跳地址为 192.168.1.181。其它板子没有重新部署，照旧只在启动时探一次。

重启服务那一次，第一次扫描一个声卡都没扫到（旧进程刚释放 USB 声卡），按原逻辑 5 秒后重扫就全部接上。

### 实测（真实 Room 192.168.1.47:8090）

- 只开扬声器时：订阅 roomv3 的 `reb_voice` 9 秒，`robot.head.active` 4 条、`speaker.presence` 4 条；往 `reb_tts` 发 0.8 秒 660 Hz 提示音（19200 样本），`started` → 每约 100 ms 一条 `progress` → `drained`，`played_sample_count` 到 19200，`source=speaker`。
- 接上麦克风后：`reb_mic` 12 秒 598 帧（每秒约 50 帧，每帧 651 字节 = MIC_AUDIO 头 + 640 字节 PCM），`mic.capture.progress` 每秒一条、`room_connected=true`、没有溢出；放 2 秒提示音时扬声器回执 48000 样本播完，但麦克风帧一直全零（`peak_dbfs` 为空）。用户说麦克风插上了还没打开，和全零一致；打开后要再看一次电平。
- roomv2：B 只开扬声器时大头（192.168.1.188）照常报到，没有接管消息；麦克风挪走后 roomv2 已经没有板子报到。188 我没有登录权限，按设计大头的程序会等麦克风插回去再自动恢复，没有实际确认。

## 2. 大脑配置

`config/robots.toml` 的 annie-b：

| 开关 | 值 | 说明 |
| --- | --- | --- |
| `wake_enabled` | false | 和小头一样不等唤醒词，Room 音频直接进实时全双工 |
| `aec_enabled` | true | 和大头、小头一样走云端 AEC；本机 `.env` 的 `ANNIE_CLOUD_AEC_ENABLED=1` 已开，AEC 现在选中 annie-a、annie-b、annie-small。`.env` 里旧的 `ANNIE_CLOUD_AEC_ROBOTS=annie-a` 启动时照旧只打 warning |
| `mouth_enabled` | false | 和小头一样不订阅本房间 `reb_sam`，工作台嘴型显示“已关闭”。只管大脑这边；Windows tts_viseme 仍监听 roomv3，嵌入式要是订阅 roomv3 的 `reb_sam`，嘴还是会动 |
| `camera_enabled` | true | 订阅 roomv3 的视觉描述 |
| `livekit_room_of` | `"annie-a"` | 本机没配 `ANNIE_EXHIBIT_LIVEKIT_ROOM_ANNIE_B`，借大头的 `robot-test`；三台机器人共用一路 `LiveKitFrames` 订阅 |
| `actions` / `action_catalog` | 不写 | 共享的 action_scripts.json 和全局白名单，和大头一样 |

大脑代码不用改：每台机器人的开关、AEC 选择、LiveKit 借用和共用订阅都是 11-18 接小头时做好的。

## 3. 测试

- `tests/test_b_robot.py`（新）3 条：robots.toml 里 B 的房间、开关与小头一致、用大头的动作表，三台三个房间，AEC 总开关下选中三台；按 robots.toml 起的运行时里 B 不挂唤醒词（大头挂）、不订阅 `reb_sam`、嘴型状态 disabled、订阅 roomv3 的 `reb_visualllm`，/health 的 switches 正确，B 板心跳显示为 B机器人（192.168.1.181）且不串到别的机器人；三台都映射到 `robot-test`，运行时只开一个 LiveKitFrames 给三台共用，单独配 `ANNIE_EXHIBIT_LIVEKIT_ROOM_ANNIE_B` 时优先。用改动前的 robots.toml 跑全部失败。
- `tests/test_room_head.py` 新增 1 条：前两次探不到地址时心跳只有主机名，探到后带上地址且不再探。
- `tests/test_small_head_robot.py`：12-03 17:46 的提交把小头的 `aec_enabled` 改成 true，测试还断言 false，改动前这条测试本来就失败；断言改成 true，原来 B 的 AEC 断言挪到新文件。

## 4. 回归与启动验收

- `uv run --locked pytest -q`：1497 passed、42 subtests passed。
- `npm --prefix web test` 147/147；`uv lock --check`、`uv run --locked ruff check apps packages tests`（另加两份 sidecar）通过。
- 启动验收：隔离配置根（Room 地址全改到 `127.0.0.1:9`，无密钥，`web/dist` 链接到本项目），`sh start.sh --root <隔离根> --host 127.0.0.1 --port <空闲端口>` 真实拉起：工作台 HTTP 200，`/health` 503（Room 故意不可达）；三台机器人都在，B 的 mouth 为 false、嘴型 disabled；隔离环境没有 Realtime，wake、aec 显示 false（和 11-18 一样）。TERM 后三台 stopped，端口释放。

## 5. 上线注意与待确认

- **打开麦克风后看电平**：`sh ~/annie-room-audio/annie-audio.sh status` 或工作台 B 的麦克风电平；对着说话时 `peak_dbfs` 应有数值。还是全零就检查麦克风开关、静音键和 `amixer -c Device` 的 Auto Gain Control。
- **大头现在没有麦克风**：要让大头恢复，把麦克风插回 188。
- **大脑要重启**：正在跑的大脑要重启才会按新配置接 B。B 免唤醒，大脑起来后 B 旁边说的话都会进实时模型。
- **扬声器音量**：CD002 硬件 `PCM` 现在 30%（-20.16 dB），可能偏小；调到 100% 也不超过 0 dB、不会削顶（和 143 那块一样）。软件音量 `.speaker-volume` 是 100，对话里只能往小调。要更响就 `amixer -c CD002AUDIO sset PCM 100%` 再 `sudo alsactl store`。
- **嵌入式主程序**：板上有两份，都不是本项目的代码，没改。`~/2026.1021girl/anni`（git 仓库，工作区有改动）的 `app/config.toml` 已指向 roomv3；今天复制的 `~/2026.1203/anni` 还是 roomv2，要是启动这一份，会收到大头的动作和嘴型，摄像头帧也会推到 roomv2。它还会订阅 `reb_tts` 用 aplay 自己放音，和 annie-room-audio 抢同一块 CD002。
- **AEC 标定**：`ANNIE_CLOUD_AEC_SYNC_OFFSET_MS=20` 是给大头的 DOV 标的，B 的 CD002 延迟可能不同；全局一个值，没有按机器人分开。B 说话时看 `/api/robots/annie-b/inputs` 的 `aec` 字段，播放时应为 `reference_aligned`。
- **画面**：B 借大头的摄像头画面，B 和大头不在一处时，d3 看到的是大头面前的画面。B 的视觉描述走 roomv3 的 `reb_visualllm`，视觉端有没有给 roomv3 出描述没核实；没有描述时，“你看看…”会等满 `deadline_ms`（3.5 秒）再按没有画面回答，和小头一样。
