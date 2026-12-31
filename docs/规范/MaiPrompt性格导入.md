# 把 MaiPrompt 性格加到小安妮

在 [MaiPrompt 的人格与聊天配置](https://maiprompt.top/?kind=config) 选一份作品，打开详情，点「下载 .json」。也可以点「复制 MaiBot JSON」，再把剪贴板内容保存为 UTF-8 文本。

[Prompt 管理](https://maiprompt.top/?kind=template) 里的规划器、带 `{personality}` 占位符的模板和词库没有实际性格值。导入器会提示到人格配置页下载。扩展名为 `.prompt` 的文件只有在内部用 JSON 或 TOML 明确写了性格字段和值时才能读取。

## 先在本机预览

从仓库根目录运行。把路径改成刚下载的文件。名称建议短一点，和四种内置性格互不包含，方便语音切换。

```sh
uv run --locked python scripts/导入麦麦性格.py ~/Downloads/maibot-personality.json --label 小雨
```

默认只显示结果，全程不联网。检查生成内容是否保留了你想试的语气，有没有混入外来身份、经历、隐私或命令。确认后另存，已有文件不会被覆盖。

```sh
uv run --locked python scripts/导入麦麦性格.py ~/Downloads/maibot-personality.json --label 小雨 --output var/性格.toml
uv run --locked python scripts/对话大脑评测.py --template var/性格.toml --arms CEFG
```

第二条只做离线检查。评测脚本也能直接读取原始下载文件。额外指定 `--live` 会把选中的性格资料和问题发送给模型服务，并可能产生费用。模板只在 C、E、F、G 组生效。不同作者作品的许可可能不同，公开分享前应先核对，原件和转换结果留在本机。

## 在已有工作台里切换

在根 `.env` 中设置两项，重启 Runtime。

```dotenv
ANNIE_DIALOGUE_LAB=1
ANNIE_MAIPROMPT_FILE=var/性格.toml
```

原有四种性格保留，追加一个「小雨」。用现有性格选择入口，或者说「换成小雨性格」。仍由小安妮共享原有音色选择、工具权限和身体能力。要换另一份，重新导出至另一个文件，修改路径后重启。要恢复原设置，先选回机灵，再移除这两项并重启。

## 导入范围

- 支持 [MaiBot 人设导入协议 v1](https://github.com/Mai-with-u/MaiBot/blob/0ca3d70/docs/personality-import.md) 的 JSON、Markdown 的 JSON 代码块、保存到文件的 `#personality-import=` 链接、MaiBot TOML 的当前 `[personality]` 段。链接只在本机解码，导入器不会访问链接地址。输入文件最多 1 MiB，解码后单份资料最多 65,536 个 UTF-16 单元。
- `reply_style` 提供表达方式，最多 500 字。`personality` 提供性情，`behavior_style` 提供行为特点，各最多 240 字。缺少表达方式时依次尝试行为和性情。备用口吻只在其概率大于零时作为偶尔可用的参考，不复刻随机抽取。
- 群聊和私聊指令、模型、账号、工具、音色配置均不导入。转换器仅按字段和部分明显的指令特征筛选，长文会删节。筛选无法判断所有自然语言指令，仍需人工检查。Runtime 只接收转换后单份 `[personas.mai-…]` 文字配置。
- 2026-12-29 用公开页 10 份人格数据按网站导出格式分别转换，确认每份可单独注册为第 5 个性格。模板页 3 个包里的 18 个文件均提示没有可用性格。验证只覆盖本地转换、注册和评测脚本的离线加载，未用这些作品调用模型、验收语音效果或操作工作台。

- 2026-12-30 用“生瓜蛋子”和“茶茶”做了[真实模型输出对照](../开发记录/2026-12-30/小安妮文字活人感与异步接话实测.md)。打开 `ANNIE_REALTIME_DIRECTOR=solo`、`quick` 或 `deep` 时会自动加载实验画像，可搭配 `ANNIE_MAIPROMPT_FILE`。性格的加载与选择方式不变。传感器和画面由脚本模拟，未做硬件播放验收。

长期回归可执行 `uv run --locked pytest -q tests/test_maiprompt.py`。测试使用自编样本。
