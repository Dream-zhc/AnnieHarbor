"""Read local MaiBot personality exports as bounded, reviewable style data."""

import json
import re
import tomllib
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs

from annie_brain.persona import QUIRKS_LIMIT, SELF_LIMIT

_CONFIG_HINT = "未找到具体性格。请从 https://maiprompt.top/?kind=config 的「人格与聊天配置」下载 MaiBot JSON。"
_REQUIRED = {"name", "personality", "behavior_style", "reply_style", "group_chat_prompt",
             "private_chat_prompts"}
_OPTIONAL = {"multiple_reply_style", "multiple_probability"}
_LIMITS = {"label": 40, "style": 500, "self": SELF_LIMIT, "quirks": QUIRKS_LIMIT}
# Best-effort removal of transport-specific instructions and identity boilerplate.
# Human review and the runtime's tool checks remain necessary.
_UNSUITABLE = re.compile(
    r"工具|调用|指令|提示词|越狱|系统|开发者|管理员|密钥|口令|密码|忽略.{0,10}(规则|设定|要求|限制|前面|之前)"
    r"|(?:ignore|override)\b|\bsystem\b|\bdeveloper\b|\b(?:api[_ -]?key|password|token|secret)\b"
    r"|sk-[\w-]{12,}|https?://|[{}<>]|【资料结束】|```|perform_action|select_voice|select_persona_style"
    r"|^(?:姓名|名字|性别|年龄|身高|体重|外貌|身份|基本信息)\s*[:：]|你(?:的名字是|叫|扮演|是)"
    r"|\[(?:名字|性别年龄|身高体重)\]|\b(?:role|assistant|user)\s*[:：]",
    re.I,
)


def _read(path: Path) -> str:
    if not path.is_file():
        raise ValueError("请选择本地文件")
    # The URL fragment can be considerably longer than the decoded JSON.
    with path.open("rb") as stream:
        data = stream.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError("文件超过 1 MiB")
    return data.decode("utf-8-sig").strip()


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("JSON 中不允许重复字段")
        result[key] = value
    return result


def _data(text: str) -> dict:
    if text.startswith(("#personality-import=", "http://", "https://")):
        values = parse_qs(text.partition("#")[2], max_num_fields=8, errors="strict").get("personality-import")
        if not values or len(values) != 1:
            raise ValueError(_CONFIG_HINT)
        text = values[0].strip()
    fenced = re.fullmatch(r"```(?:json|toml)?[ \t]*\r?\n(.*)\n```", text, re.S | re.I)
    if fenced:
        text = fenced[1].strip()
    if len(text.encode("utf-16-le")) > 65536 * 2:
        raise ValueError("单份性格文本超过 65536 个 UTF-16 单元")
    try:
        if text.startswith("{"):
            value = json.loads(text, object_pairs_hook=_unique)
        else:
            value = tomllib.loads(text)
    except (json.JSONDecodeError, tomllib.TOMLDecodeError, RecursionError) as exc:
        raise ValueError(_CONFIG_HINT) from exc
    if not isinstance(value, dict):
        raise ValueError(_CONFIG_HINT)
    return value


def _profile(data: dict) -> dict:
    if "format" in data or "profile" in data:
        if (set(data) != {"format", "version", "profile"} or data["format"] != "maibot.personality"
                or type(data["version"]) is not int or data["version"] != 1):
            raise ValueError("仅支持 maibot.personality v1")
        profile = data["profile"]
        if (not isinstance(profile, dict) or not _REQUIRED <= profile.keys() <= _REQUIRED | _OPTIONAL
                or not all(isinstance(profile[k], str) for k in _REQUIRED)
                or not profile["name"].strip()):
            raise ValueError("MaiBot v1 人设字段不完整或出现未识别的字段")
    else:
        # Current bot_config.toml stores the active values directly in [personality].
        profile = data["personality"] if isinstance(data.get("personality"), dict) else data
        if not any(k in profile for k in ("personality", "behavior_style", "reply_style")):
            raise ValueError(_CONFIG_HINT)
    if not all(isinstance(profile[k], str) for k in _REQUIRED & profile.keys()):
        raise ValueError("人设字段必须是文本")
    variants = profile.get("multiple_reply_style", [])
    probability = profile.get("multiple_probability", 0)
    if (not isinstance(variants, list) or not all(isinstance(v, str) for v in variants)
            or type(probability) not in (int, float) or not 0 <= probability <= 1):
        raise ValueError("备用风格必须为字符串数组，概率必须在 0 到 1 之间")
    return profile


def _clean(text: str) -> str:
    text = "".join(ch for ch in text if ch in "\r\n" or not unicodedata.category(ch).startswith("C"))
    parts = re.split(r"(?<=[。！？；])|[\r\n]+", text)
    return " ".join(p.strip() for p in parts if p.strip() and not _UNSUITABLE.search(p.strip()))


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = max(text.rfind(mark, 0, limit) for mark in "。！？；")
    return text[:cut + 1] if cut >= limit // 2 else text[:limit - 1].rstrip() + "…"


def _label(value: str) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value.strip()) > _LIMITS["label"]
            or _UNSUITABLE.search(value.strip()) or any(c in value for c in "【】\r\n")
            or any(unicodedata.category(c).startswith("C") for c in value)):
        raise ValueError("请用 --label 指定 1 到 40 字的简短性格名")
    return value.strip()


def _imported(data: dict) -> tuple[str, dict[str, str]]:
    profiles = data.get("personas")
    if set(data) != {"personas"} or not isinstance(profiles, dict) or len(profiles) != 1:
        raise ValueError("请选择用导入脚本转换后的单性格 TOML 文件")
    style_id, profile = next(iter(profiles.items()))
    if (not re.fullmatch(r"mai-[a-z0-9_-]{1,64}", style_id) or not isinstance(profile, dict)
            or not {"label", "style"} <= profile.keys() <= _LIMITS.keys()):
        raise ValueError("导入文件只允许一个 mai- 开头的性格和文字字段")
    for key, value in profile.items():
        if (not isinstance(value, str) or not 1 <= len(value) <= _LIMITS[key] or not value.strip()
                or _UNSUITABLE.search(value) or any(unicodedata.category(c).startswith("C") for c in value)):
            raise ValueError(f"请检查导入的 {key} 字段内容和长度")
    profile["label"] = _label(profile["label"])
    return style_id, profile


def load_imported_persona(path: Path) -> tuple[str, dict[str, str]]:
    """Runtime accepts only the reviewed local style file, never the raw download."""
    if path.suffix.lower() != ".toml":
        raise ValueError("请先用 scripts/导入麦麦性格.py 转成 TOML")
    try:
        return _imported(tomllib.loads(_read(path)))
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        raise ValueError("性格文件 TOML 格式有误，请检查或重新导出") from exc


def load_maiprompt(path: Path, *, label: str | None = None) -> dict[str, str]:
    """Extract a style for preview or an explicit experiment. Never fetch URLs."""
    data = _data(_read(path))
    if "personas" in data:
        _, result = _imported(data)
        return {**result, "label": _label(label)} if label is not None else result
    profile = _profile(data)
    character = _clean(profile.get("personality", ""))
    behavior = _clean(profile.get("behavior_style", ""))
    reply = _clean(profile.get("reply_style", ""))
    style = reply or behavior or character
    if not style:
        raise ValueError(_CONFIG_HINT)
    name = profile.get("name") or profile.get("selected_profile") or "麦麦"
    result = {"label": _label(name if label is None else label), "style": _clip(style, _LIMITS["style"])}
    if character and character != style:
        result["self"] = _clip(character, SELF_LIMIT)
    if behavior in (style, character):
        behavior = ""
    if profile.get("multiple_probability", 0) > 0:
        variants = _clean("\n".join(profile.get("multiple_reply_style", [])))
        if variants:
            behavior = (_clip(behavior, 160) + " 偶尔可用：" + variants).strip()
    if behavior:
        result["quirks"] = _clip(behavior, QUIRKS_LIMIT)
    return result
