# Annie V2开发入口

- 唯一开发根是本目录；原仓库及其brainv2副本只读冻结，不回写、不撤销已有修改。
- Git提交标题的说明部分和正文统一中文；`fix/feat`等类型、scope及技术标识可保留英文，推荐`fix(phase4b): 修复TTS播放节奏与嘴型同步`。提交前检查语言，只按用户安排提交本任务改动；不为改语言擅自重写历史。完整规则见PROJECT_RULES“Git提交语言”。
- 开始前只按`docs/README.md`给出的优先级读取当前真源；默认先读PROJECT_RULES.md、docs/规划/小安妮V2后端开发总计划.md、docs/规范/项目结构与配置规范.md。只有协议/兼容任务才继续读Phase 0。
- 根目录只保留必要入口/规则文件（README.md、AGENTS.md、PROJECT_RULES.md 等）；规划、进度、发现、交接和评审类 Markdown 必须归档到 docs/ 对应中文目录，文件名优先中文。
- 配置唯一规则：非敏感可提交配置进config/；机器本地覆盖/密钥进根.env（只提交.env.example）；Python/uv/pytest/ruff/SQLite/临时数据按PROJECT_RULES统一落位，禁止各模块自行发明目录。
- 启动器必须真实拉起进程和HTTP验收；`start.sh/start.bat`遇到同一Annie Harbor旧实例时先终止旧PID再拉起新实例，其他程序占用必须明确报错且禁止误杀，禁止静默换端口。
- **2026-10-08规划开发已收束，进入版本冻结与统一实测前状态**。Phase 1–9软件阶段的规划不再新增开发任务，Phase 10/11及后续阶段**全部暂缓**；用户稍后统一测试，仅对暴露的具体Bug做最小修复与回归，不将软件测试冒充真实设备验收。Phase 9诊断继续保留，双头嘴型不做；证据见`docs/phase9/2026-10-08/README.md`。
- V1外部配置资产已迁到config/与根.env：Provider/模型/Room/视觉/天气/动作等可直接作为后续接线输入；V1 `skills.json` 不迁入，能力在各阶段按最小契约重建；配置存在不代表能力已连接，禁止提前改health能力状态。
- 旧代码只证明已有外部协议和行为，不决定新模块结构；信息不足标待确认，不猜wire字段，不搬RobotBridge。
- apps/runtime负责统一bootstrap；annie-core无SDK/Graph依赖；LangGraph只进annie-brain；第三方SDK只通过annie-adapters接入。
- 前端只在web；Phase 4起原位升级正式React + TypeScript工作台，接入已有多会话/Persona/完整历史/20轮上下文/PCM与诊断，再接Realtime；后续阶段都在同一工作台增加功能。annie-web仍是后端Web接口边界；禁止新增第二份前端或Pipecat空壳。现行职责与待验项见总计划“正式网页与 WEB-01～08”和对应阶段证据，不把历史规划当实测。
- 嘴型只用独立Windows tts_viseme服务（原仓库`project/tts_viseme`，同时监听room/roomv2/roomv3）；本项目不再内置、不启动嘴型sidecar，只订阅各Room `reb_sam`的`viseme_health`/`mouth_script`，启动时探测在线并在工作台“嘴型”状态显示。
- 语种/方言识别用独立Windows旁路`sidecars/annie-dialect-lid`（FireRedLID，start_win.bat一键安装启动）：听各Room `reb_mic`，结果`language_id`/`language_id_health`发同Room `reb_sam`；主脑只订阅显示（工作台“语种”）和记日志，暂不驱动方言跟随。
- 表情预览（实验分支`test/audio2face`）用独立Windows旁路`sidecars/annie-face`（默认NVIDIA Audio2Face-3D Claire v2.3.1 + Audio2Emotion v2.2，经`a2f-bridge.exe`；LAM-A2E备选；start_win.bat一键安装启动，部署在`D:\python\zhc\annie-face`）：只读`reb_tts`，`face_frames`/`face_stop`/`face_health`发同Room `reb_sam`；工作台“表情预览”只读订阅`reb_sam`/`reb_voice`/`reb_main`驱动白模或本机选择文件夹读取的MMD模型（不入库不上传），真机嘴型仍归tts_viseme。
- 表情预览的活人感框架（12-24 第 1 期）：传感器和视觉只报事实（`web/src/face-perception.ts`），要不要做表情、做哪个由判断层定（`face-director.ts`），空档与问句收尾在`face-turns.ts`，动作曲线在`face-repertoire.ts`，合成在`face-rig.ts`。新增传感器只加一种时刻，不直接连动作；每个决定记`var/logs/face`。
- 她有多清醒（醒着、歇着、打瞌睡、睡着）由`web/src/face-vigilance.ts`统一管：主程序休眠不等于睡着，来由看`wakeword.asleep_by`；传感器先问吵不吵得醒她（`NOISE`），再交判断层。Vision V3（`[vision.v3]`，默认关）由`annie_adapters/vision_v3.py`只收、经主程序转网页，`face-vision-v3.ts`翻译；对话看图未接V3。设计见`docs/规划/睡醒待机与传感器动作绑定.md`。
- 对方表情旁路`sidecars/annie-user-face`（可选，MediaPipe Face Landmarker；`start.sh --robot <id>`）：只读同Room `reb_vision`画面，`face_user`（对方脸框、微笑/眉/头姿）发同Room `reb_sam`；工作台表情预览据此做共情回应与眼睛会聚，不存图不上传、不控硬件；视觉端在`vision.perception`人脸track里带同名字段时工作台直接用，旁路可停。
- 人脸坐标：嵌入式逐帧发到各Room `reb_anniefacecoord_v1`（`config/rooms.toml` 的 `facecoord`），只有网页表情预览订阅，`web/src/face-coord.ts`换算成朝向；坐标新鲜时方位只听它的，丢脸规则在`face-perception.ts`。协议与待确认项见`docs/规范/人脸坐标协议.md`；没有嵌入式时用`uv run scripts/模拟人脸坐标.py`拿本机摄像头顶替。
- 中文倾听旁路`sidecars/annie-maai`（MaAI，独立Torch环境）随主程序自动启动（`[maai]`，`.env` `ANNIE_MAAI_ENABLED=0/1`）：只读各Room麦克风，`face_backchannel`发同Room `reb_sam`，只驱动3D预览的点头与抬眉时机；起不来自动重试、不影响对话；日志与分数在`var/logs/maai*`，不自动删除。升级Torch前先真实启动一次。
- 用户已确认：一机器人一独立Room，一个Room只归属一个机器人；A→roomv2、B→roomv3；各Room完整保留`main/tts/mic/visualdata/vision/sam`六通道且只有一路连续PCM输入。本期不做同房间多机器人/多音源分流；Phase 2只启用mic也不得删除其它五通道。不猜from/conversation_id为设备目标。
- 旧`tests/html/`临时验收页、后端挂载和网页旧入口已按用户确认清理，不重建。用户后续统一测试只在现有`web/` React工作台进行，失败/待验状态如实记录；不新增独立验收前端。
- 当前回归：`uv run --locked pytest -q`、`npm --prefix web test`、`uv lock --check`、`uv run --locked ruff check apps packages tests`；启动验收必须额外真实执行`sh start.sh`/空闲端口HTTP。

- 新架构：Room PCM → Audio Input Gate → Qwen-Audio 3.0 Realtime Flash（ASR/smart_turn/对话/Persona/Function Calling）→ 文本 → 独立Qwen-Audio-3.0-TTS-Flash → PCM；同一PCM+文本送ForcedAligner再映射嘴型。普通聊天禁止经过LangGraph；动作/表情/简单工具经Function Calling校验执行。
- 事件走Event Router + Speak Policy；需要发声才提交SpeakRequest，由TurnCoordinator协调，Realtime最终表达。LangGraph仅负责按需多步骤任务/状态/工具与结构化结果；Persona按Session/revision加载，不每轮重发。
- 后续以总计划为准：已有React/Realtime/独立TTS与单头ForcedAligner、上下文/记忆/动作/事件及按需LangGraph、Phase 9分轮诊断；不改造双头嘴型。Phase 10及之后暂停，统一实测后按Bug处理；实时打断仍须同步外置TTS、已有嘴型与Realtime未播上下文。

- 协同开发：运行日志、控制台日志与对话记录默认上传GitHub。**仅当前分支为`main`时**，提交推送前执行`uv run --locked python scripts/导出运行日志.py`，把增量导出到`docs/运行日志/<日期>/`并随提交推送；开发分支提交无需导出。细则见PROJECT_RULES第4条。

- 验证产物按PROJECT_RULES第8条收尾：长期回归保留在tests/与web/tests/，本期旧临时HTML、合成压力脚本和手工TTS探针已删除；未来Bug临时脚本用var/tmp/<任务唯一标识>/并在结束时清理。禁止删除整个tests/或扫空var/。

- 现有GSAP + @gsap/react动效沿用锁文件精确版本，并验减少动效、组件清理与实时并发；不影响语音链，不并装多套动画库，不用动画延迟业务或伪造波形。
- 网页Bug验收遵守总计划“正式网页与 WEB-01～08”及受影响既有用例，明确入口/操作/预期/证据；构建或后端测试通过不等于网页验收通过，缺实测/人工确认保留待验。
- Bug修复先读总计划当前边界和受影响阶段证据，按“Bug 开工与交付模板”复述目标、可见效果、输入输出、拟改文件、保留项、不做事项与验收；不把模块堆砌当目标，不自动跨阶段。
- 已确认业务事实不重复问；业务/协议/硬件语义仍不明、删除/迁移配置资产、换模型或扩大范围时必须先问用户具体问题，相关改动等答复。内部实现细节自行处理；未启用配置不等于可删除，KISS/YAGNI不得覆盖用户已确认能力。
- 测试PCM经过真实Room、物理麦克风、真实设备播放分别记证据，不代填人工验收；同Room测试麦克风与机器人音源避免同时发送。现有并行代码/配置改动保留，不为工作区干净清除或提交他人修改。
