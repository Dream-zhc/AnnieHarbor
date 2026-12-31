"""Convert one locally downloaded personality to a separate, optional Annie style."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from annie_brain.maiprompt import load_maiprompt
from annie_brain.persona import load_personas

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description="本地预览 MaiPrompt 性格。只指定 --output 时新建文件。")
    parser.add_argument("source", type=Path, help="下载的 MaiBot JSON 或含性格值的配置文件")
    parser.add_argument("--label", help="工作台显示名，建议取容易用语音说出的短名")
    parser.add_argument("--output", type=Path, help="另存为项目 var/ 下的新 .toml 文件")
    args = parser.parse_args()
    try:
        profile = load_maiprompt(args.source, label=args.label)
        label = profile["label"]
        presets = load_personas(ROOT / "config/personas.toml")
        if any(label in p["label"] or p["label"] in label for p in presets.values()):
            parser.error("该名称与内置性格重叠，请通过 --label 另取一个名称")
        lines = "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in profile.items())
        style_id = "mai-" + hashlib.sha256(lines.encode()).hexdigest()[:12]
        text = f"[personas.{style_id}]\n{lines}"
        print("仅提取口吻、个性和行为，长文会删节。请检查内容并移除外来身份或命令。", file=sys.stderr)
        print(text, end="")
        if args.output:
            path = args.output.resolve()
            if path.suffix.lower() != ".toml" or not path.is_relative_to(ROOT / "var"):
                parser.error("请在项目 var/ 下指定新的 .toml 文件")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as stream:
                stream.write(text)
            print(f"已新建 {path}，不会自动启用。", file=sys.stderr)
    except FileExistsError:
        parser.error("已存在同名文件，请更换输出路径")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
