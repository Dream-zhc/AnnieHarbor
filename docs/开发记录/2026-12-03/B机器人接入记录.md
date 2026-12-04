# B 机器人接入大脑（2026-12-03）

用户要求：启动 annie-b 的机器人头（板子 192.168.1.181），板子代码已复制过去，用 roomv3；加上大头、小头一共三台机器人，逻辑照旧，按第二台（小头）的方式新增；视觉也只有一路 LiveKit 画面。随后确认：B 和小头一样关掉唤醒词和嘴型；麦克风用大头那只（从大头上拔下来插到 B 上）。

```text
本次问题与范围：robots.toml 早有 annie-b（roomv3），但一直没有板子，开关全取默认；181 上复制过去的是大头的板端配置（roomv2、big_head），原样启动会把大头挤下线，复制的 .venv 也不能用。
目标与用户可见效果：B 和大头、小头同时在线、各自对话。B 的板子在 roomv3 报到为“B机器人（192.168.1.181）”；和小头一样不要唤醒词、不要嘴型、开云端 AEC、摄像头借大头的 LiveKit 房间（只有这一路画面）；动作和大头一样。
输入 → 处理 → 输出：181 板 room-audio.env（roomv3、CD002 扬声器、USB 麦克风）→ 开机自启服务 annie-room-audio → roomv3 的 reb_voice/reb_tts/reb_mic；config/robots.toml 的 annie-b → load_robots → HarborRuntime（不挂唤醒词、AEC、不订阅嘴型、订阅 roomv3 视觉描述、共享动作表、共用的 LiveKitFrames）→ /health 与工作台。
改动文件：config/robots.toml（annie-b 加 wake_enabled、aec_enabled、mouth_enabled、camera_enabled、livekit_room_of）、.env.example（LiveKit 借用说明）、sidecars/room-speaker 与 sidecars/annie-room-audio 的 head.py、speaker.py（开机时还没联网也能补上板子地址）、tests/test_b_robot.py（新）、tests/test_room_head.py、tests/test_small_head_robot.py、本记录与 docs/README.md 索引；板端改 181 的 ~/annie-room-audio/room-audio.env、部署上面两个文件并装服务。
保留项：一机器人一独立 Room；大头 roomv2、小头 roomv4 的配置不动；B 用共享的 action_scripts.json 和全局白名单（12-03 晚按用户给的清单改为 B 自己的动作表，见第 6 节）；用户的 .env 不动。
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
| `action_catalog` | `"action_scripts_b.json"` | 12-03 晚改为 B 自己的动作表（原来不写，用大头的表和全局白名单），见第 6 节；`actions` 不写，表里 8 个全部放行 |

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

## 6. B 自己的动作表（12-03 晚）

```text
本次问题与范围：用户给定 B 只能做这些动作：快速双眨、左/右 wink；点头、摇头、往右歪头、往左歪头、思考歪、缩脖子、好奇思考（第二张表给的是端侧 tag）。原来 B 用大头的 action_scripts.json（39 个）和全局白名单，大脑给 B 发 listen_tilt、agree_micro_nod、sigh_droop、look_up 等（12-03 21:01～21:11 的动作记录里就有），B 板一律当未知 script_id 丢掉。
目标与用户可见效果：B 只做自己表里的动作；“点个头”“歪个头”“往左歪一下”“缩一下脖子”能直接做；提示词里“你能做的动作”、工作台动作页、/health 只列 B 的 8 个。
输入 → 处理 → 输出：config/action_scripts_b.json → robots.toml annie-b 的 action_catalog → ActionCoordinator.catalog_for/allowed（只放行这 8 个，不回退全局白名单）→ roomv3 reb_main 的 action_trigger.script_id。
改动文件：config/action_scripts_b.json（新）、config/robots.toml、config/action_scripts_small.json（_doc 说明）、packages/annie-brain/src/annie_brain/decision_policy.py（点名动作）、web/src/workbench.tsx 与 decision-log.ts（动作中文名）、tests/test_b_robot.py、tests/test_small_head_robot.py、tests/test_decision_model.py、web/tests 两个文件、web/dist、本记录、docs/README.md、项目结构与配置规范。
保留项：大头、小头的动作表和放行列表不变；同名 id 各按各的表；B 板嵌入式程序不改（只读查看）。
不做事项：think_tilt、think_curious（嵌入式没给云端 script_id）；倾听、说话、内心反应三组互动动作不加 B 的动作；真机动作验收（B 板嵌入式程序没在跑）。
结果：B 只放行这 8 个；点名动作按 B 的 id 发；pytest 1512 passed，网页 149/149，ruff、uv lock --check 通过；隔离根 sh start.sh 空闲端口拉起，B 的动作页和 /health 只有这 8 个。
```

### 6.1 发什么 script_id 以板子为准

181 上两份嵌入式（`~/2026.1021girl/anni`、`~/2026.1203/anni`）收云端动作的代码相同，在 `modules/motion/action_trigger_handler.py`：`action_trigger.data.script_id` 先查 `SCRIPT_ID_TO_TAG` 换成端侧 tag，查不到就记“未知 script_id”丢掉；时长查端侧 `CATALOG_DURATION_MS`，不看大脑发的值。所以 B 表的 id 和时长照这两张表，不照用户第二张表的 tag 名：

| 用户给的动作 | 端侧 tag | 大脑发的 script_id | 时长 ms | B 表 |
| --- | --- | --- | --- | --- |
| 点头同意 | `nod` | `nod` | 2200 | 有 |
| 摇头否定 | `shake` | `shake_head` | 3700 | 有 |
| 往右歪头 | `tilt` | `tilt_head_right` | 1800 | 有 |
| 往左歪头 | `tilt_left` | `tilt_head_left` | 1800 | 有 |
| 缩脖子 | `retract` | `tuck_neck` | 750 | 有 |
| 快速双眨 | `fast_double_blink` | `fast_double_blink` | 550 | 有 |
| 左 / 右 wink | `wink_left` / `wink_right` | `wink_left` / `wink_right` | 520 | 有 |
| 思考歪 | `think_tilt` | 无 | — | 暂不放 |
| 好奇思考 | `think_curious` | 无 | — | 暂不放 |

- 时长：用户表里的约 0.84 秒、1.1 秒、0.9 秒是端侧关键帧走一遍的时间。云端触发时板子按 `CATALOG_DURATION_MS` 在这段时间内循环主段再回中，所以大脑表写板子的时长，冷却和等回执都用它。
- 名称按用户的表；说明取自嵌入式 `docs/2026-08-26-云端触发对接-预设动作-reb_main.md` 的动作表。
- think_tilt、think_curious：端侧 `preset_player.py` 有这两个预设，但云端映射表里没有，嵌入式文档 `2026-08-26-预设动作能力锚定-给大模型.md` 也写着“云端 catalog 暂无”。大脑发了也会被丢掉，所以先不放进 B 的表。嵌入式在 `SCRIPT_ID_TO_TAG`、`CATALOG_DURATION_MS` 各加一行后，B 表补两条就能用。
- 两份嵌入式里都没有 `action.started` / `action.finished` 回执，工作台 B 的动作状态会一直停在“云端下发完成 · 等待设备回执”。

### 6.2 大脑这边

- `robots.toml` 的 annie-b 加 `action_catalog = "action_scripts_b.json"`，不写 `actions`：表里 8 个全部放行，不回退全局白名单；大头、小头的表里没有的 `tuck_neck` 只有 B 有。
- 点名动作（`decision_policy._MOTION_NAMES`）：原来“点头”只认大头的 `agree_micro_nod`，“歪头”“缩脖子”没有规则，B 被叫“点个头”时嘴上答应、身子不动。现在 `agree_micro_nod` 后面加 `nod`，另加往左歪头、歪头（默认往右）、缩脖子三条，短语照 B 板本地口令（`text_normalizer.py`）。按顺序取这台机器人能做的第一个；大头的放行列表里没有这几个 id，大头不变。小头表里也有 `nod`、`tilt_head_right`、`tilt_head_left`，小头被叫“点个头”“歪个头”现在也会做。
- 看左边：B 没有 `look_left` / `look_right` / `look_up`，“你看看左边有什么”不转头，直接按面前的画面回答。原来会先发 `look_left`，板子丢掉，大脑还要等满回执超时。
- 互动动作：倾听组（`listen_tilt` 等）和内心反应组里没有 B 的动作，B 不做；说话时配动作只用得上摇头（否定句）和左眼 Wink（玩笑）。要 B 在对话里多动，得把点头、歪头、缩脖子加进这几组的判断条件，没做，等用户确认。
- 工作台：动作徽标、决策记录给 `nod`、`tilt_head_right`、`tilt_head_left`、`tuck_neck`、wink 补上中文名，不再显示英文 id；动作页本来就按 B 的表显示名称。

### 6.3 测试与验证

- `tests/test_b_robot.py`：B 的开关和 /health 改成断言 B 自己的表；新增 5 条：B 表和板子的云端表一致（id、顺序、时长、名称，不含端侧 tag 名和 think_tilt/think_curious）、B 只放行自己的 8 个（大头、小头其它动作都拒绝，`tuck_neck` 不出现在另外两台）、动作页与 /health、提示词和 `perform_action` 工具只列 B 的动作、点名“点个头/摇摇头/歪个头/往左歪一下头/缩一下脖子/眨两下眼睛”按 B 的 id 发且不调模型（6 例）。
- `tests/test_decision_model.py` 补点名短语：B 的各种说法、否定句不做、大头仍取 `agree_micro_nod`、大头放行列表没有这几个 id 时不做。改规则前点头、歪头、缩脖子这几例都失败。
- `tests/test_small_head_robot.py`：原来断言 B 用大头的表，改成只断言大头；网页测试补 B 的动作中文名。
- `uv run --locked pytest -q`：1512 passed；`npm --prefix web test` 149/149；ruff、`uv lock --check` 通过；`web/dist` 已重新打包。
- 21:16:46 用户重启的大脑已经读到 B 的新表（`/health` 和 `/api/robots/annie-b/actions` 只有这 8 个），但点名动作的规则改在这之后，要再重启一次才生效。
- 隔离根（Room 改到 `127.0.0.1:9`，无密钥）`sh start.sh` 空闲端口拉起：工作台 200、/health 503（Room 故意不可达），B 的动作页和 /health 只有这 8 个；TERM 后三台 stopped，端口释放。

### 6.4 上线与待确认

- 大脑再重启一次，点名动作才生效。
- 真机：181 上现在只有 annie-room-audio 的 `speaker.py` 在跑，嵌入式程序没起来。起来后在 B 旁边说“点个头”“歪个头”“缩一下脖子”看 B 动没动；嵌入式日志里应有 `[action_trigger] 已解析 script_id=nod tag=nod`，没有“未知 script_id”。
- think_tilt、think_curious 要嵌入式先给云端 script_id。

