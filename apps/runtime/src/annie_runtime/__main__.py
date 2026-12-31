"""Unified CLI bootstrap: uv run --locked python -m annie_runtime."""

import argparse
import asyncio
import errno
import json
import logging
import os
import re
import signal
import socket
import sys
import time
import tomllib
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

import uvicorn
from annie_adapters import load_robots, load_room_server, resolve_database
from annie_adapters.vision_v3 import VisionV3Client
from annie_brain.dialogue_voice import imported_voice
from annie_brain.persona import load_personas
from annie_web import create_app

from annie_runtime import HarborRuntime

# Physical scripts runnable without .env. Every motion users can name in
# dialogue (decision_policy._MOTION_NAMES) is here: 摇头/往上看 were missing.
DEFAULT_ACTION_ALLOWLIST = (
    "agree_micro_nod", "shake_head", "look_left", "look_right", "look_up",
    "fast_double_blink", "surprise", "smirk", "proud", "skeptical", "shy",
)
# 2026-10-26: the listening, speaking and reaction groups the runtime picks while
# she is awake (decision_policy.LISTEN_MOTIONS / SPEECH_MOTIONS / INNER_MOTIONS).
# Added to the default allowlist only when [motions] is enabled.
INTERACTION_MOTION_SCRIPTS = (
    "listen_tilt", "listen_turn", "micro_tilt", "think_tilt", "confused_tilt",
    "micro_pitch", "eye_glance_up", "eye_glance_down", "sigh_droop", "shy_retract",
    "wink_left",
)


def motion_options(motions: dict, environ) -> dict | None:
    """HarborRuntime motion_options from runtime_defaults [motions] and .env.

    ANNIE_INTERACTION_MOTIONS_ENABLED=0/1 overrides the file; each part can be
    turned off on its own in the file. Real motions still need ANNIE_ACTIONS_ENABLED=1.
    """
    enabled = environ.get("ANNIE_INTERACTION_MOTIONS_ENABLED",
                          "1" if motions.get("enabled", False) else "0") == "1"
    if not enabled:
        return None
    per_reply = int(motions.get("per_reply", 3))
    if not 0 <= per_reply <= 6:
        raise ValueError("[motions].per_reply must be between 0 and 6")
    return {"listening": bool(motions.get("listening", True)),
            "pauses": bool(motions.get("pauses", True)),
            "waiting": bool(motions.get("waiting", True)),
            "keep_listening": bool(motions.get("keep_listening", True)),
            "speaking": bool(motions.get("speaking", True)),
            "reactions": bool(motions.get("reactions", True)),
            "per_reply": per_reply}


def load_local_env(path: Path) -> None:
    """Load a tiny .env subset without adding a dependency.

    Existing process environment always wins. Supported syntax is intentionally
    small: KEY=VALUE, optional `export ` prefix, blank lines and # comments.
    """
    if not path.is_file():
        return
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key or not (key[0].isalpha() or key[0] == "_") or not all(
            char.isalnum() or char == "_" for char in key
        ):
            raise ValueError(f"invalid .env line {line_number}: expected KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ.setdefault(key, value)


def port_available(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return False
            raise
        return True


def probe_existing_runtime(host: str, port: int) -> dict | None:
    if host in {"0.0.0.0", "::"}:
        host = "127.0.0.1"
    if ":" in host:
        return None
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(f"http://{host}:{port}/health", timeout=0.4) as response:
            return json.loads(response.read())
    except HTTPError as exc:
        try:
            return json.loads(exc.read())
        except (ValueError, json.JSONDecodeError):
            return None
    except (OSError, URLError, ValueError, json.JSONDecodeError):
        return None


def wait_for_port_free(host: str, port: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if port_available(host, port):
            return True
        time.sleep(0.05)
    return port_available(host, port)


def wait_for_process_exit(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def replace_existing_runtime(host: str, port: int, project_name: str) -> bool:
    """Stop an existing Annie Harbor on the requested port.

    Safety rule: never kill a process only because it owns the port. The
    existing HTTP endpoint must identify itself as this project and provide a
    valid PID first.
    """
    existing = probe_existing_runtime(host, port)
    if not existing or existing.get("project") != project_name:
        return False
    pid = existing.get("pid")
    if not isinstance(pid, int) or pid <= 1 or pid == os.getpid():
        raise RuntimeError(f"invalid existing runtime pid: {pid!r}")

    print(f"[INFO] stopping existing Annie Harbor pid={pid} on {host}:{port} ...")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except PermissionError as exc:
        raise RuntimeError(f"cannot stop existing Annie Harbor pid={pid}: permission denied") from exc

    # The port frees as soon as uvicorn stops listening; the old runtime keeps its
    # robot sessions until the process itself is gone.
    if wait_for_process_exit(pid, timeout=10.0) and wait_for_port_free(host, port, timeout=3.0):
        print(f"[INFO] old Annie Harbor pid={pid} stopped; starting replacement.")
        return True

    if hasattr(signal, "SIGKILL"):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        wait_for_process_exit(pid, timeout=2.0)
        if wait_for_port_free(host, port, timeout=1.5):
            print(f"[WARN] old Annie Harbor pid={pid} required forced termination; starting replacement.")
            return True
    raise RuntimeError(f"existing Annie Harbor pid={pid} did not release {host}:{port}")


def resolve_log_level(value: str) -> int:
    level = getattr(logging, value.upper(), None)
    if not isinstance(level, int):
        raise ValueError(f"invalid log level: {value}")
    return level


def require_dashboard_build(root: Path) -> Path:
    """Fail before replacing an old Runtime if the React build is missing."""
    dashboard = root / "web/dist"
    index = dashboard / "index.html"
    if not index.is_file():
        raise ValueError("React build missing: run npm --prefix web ci && npm --prefix web run build")
    html = index.read_text(encoding="utf-8")
    assets = re.findall(r'(?:src|href)="(/assets/[^\"]+)"', html)
    if not assets or any(not (dashboard / asset.lstrip("/")).is_file() for asset in assets):
        raise ValueError("React build incomplete: run npm --prefix web run build")
    return dashboard


def d3_options(decision: dict, environ) -> dict:
    """HarborRuntime d3 kwargs from providers.toml [decision] and .env.

    prefer = "d3" uses d3 while it answers and DashScope otherwise; "dashscope"
    never contacts d3. Without ANNIE_D3_URL nothing changes either way.
    """
    prefer = decision.get("prefer", "dashscope")
    if prefer not in {"d3", "dashscope"}:
        raise ValueError('[decision].prefer must be "d3" or "dashscope"')
    d3 = decision.get("d3", {})
    return {
        "d3_url": (environ.get("ANNIE_D3_URL") or None) if prefer == "d3" else None,
        "d3_key": environ.get("ANNIE_D3_TOKEN") or None,
        "d3_model": d3.get("model", "d3-NVFP4"),
        "d3_timeout_ms": int(d3.get("timeout_ms", 1500)),
        "d3_expression_threshold": float(d3.get("expression_threshold", .7)),
    }


def director_mode(environ):
    mode = environ.get("ANNIE_REALTIME_DIRECTOR", "off")
    if mode not in ("off", "solo", "quick", "deep"):
        raise ValueError("ANNIE_REALTIME_DIRECTOR 只支持 off、solo、quick 或 deep")
    return mode


def director_factory(llm, environ):
    mode = director_mode(environ)
    if mode == "off":
        return None
    from annie_adapters.mind_background import MindBackground

    from annie_runtime.voice_director import PROMPTS, VoiceDirector

    style = environ.get("ANNIE_DIRECTOR_STYLE", "classic")
    if style not in PROMPTS:
        raise ValueError("ANNIE_DIRECTOR_STYLE 只支持 " + "、".join(PROMPTS))
    if mode == "solo":
        return lambda client: VoiceDirector(client, mode, style=style)
    key = environ.get("DASHSCOPE_API_KEY")
    if not key:
        raise ValueError("ANNIE_REALTIME_DIRECTOR quick/deep 需要 DASHSCOPE_API_KEY")
    models = llm["dialogue_lab"]
    timeout = models["reflect_seconds" if mode == "deep" else "quick_seconds"]

    def build(client):
        worker = MindBackground(llm["chat_completions_url"], key, models["challenger"])
        return VoiceDirector(client, mode, worker, timeout=timeout, style=style)

    return build


def dialogue_profiles(root: Path, environ) -> dict:
    profiles = load_personas(root / "config/personas.toml")
    experiment = director_mode(environ) != "off" or environ.get("ANNIE_ASYNC_MIND") == "1"
    mode = "1" if experiment else environ.get("ANNIE_DIALOGUE_LAB", "0")
    keyboard = environ.get("ANNIE_TEXT_CHAT") == "qwen4"
    if mode in ("0", "") and not keyboard:
        return profiles
    if mode == "mai":
        for profile in profiles.values():
            profile["mai_context"] = True
    elif mode not in ("0", "", "1"):
        raise ValueError("ANNIE_DIALOGUE_LAB 只支持 0、mai 或 1")
    if mode == "1":
        with (root / "config/dialogue_lab.toml").open("rb") as file:
            voices = tomllib.load(file)["voices"]
        for style_id, profile in profiles.items():
            profile["dialogue_voice"] = voices.get(style_id) or imported_voice(profile)
    if path := environ.get("ANNIE_MAIPROMPT_FILE", "").strip():
        from annie_brain.maiprompt import load_imported_persona

        style_id, profile = load_imported_persona(root / Path(path).expanduser())
        label = profile["label"]
        if style_id in profiles or any(
            label in p["label"] or p["label"] in label for p in profiles.values()
        ):
            raise ValueError("导入性格与现有性格重名，请用 --label 另取名字")
        profiles[style_id] = dict(profile, dialogue_voice=imported_voice(profile))
    return profiles


def text_writer_factory(llm, environ):
    """Optional writer for the workbench. Shares active persona, memory and public chat."""
    mode = environ.get("ANNIE_TEXT_CHAT", "realtime")
    if mode == "realtime":
        return None
    if mode != "qwen4":
        raise ValueError("ANNIE_TEXT_CHAT 只支持 realtime 或 qwen4")
    key = environ.get("DASHSCOPE_API_KEY")
    if not key:
        raise ValueError("ANNIE_TEXT_CHAT=qwen4 需要 DASHSCOPE_API_KEY")
    model = (environ.get("ANNIE_TEXT_MODEL") or "").strip() or llm["dialogue_lab"]["challenger"]
    from annie_adapters.mind_reply import MindReply

    return lambda: MindReply(llm["chat_completions_url"], key, model)


def mind_factory(llm, environ):
    """Explicit lab only. No foreground HTTP work for Room audio or external events."""
    if environ.get("ANNIE_ASYNC_MIND") != "1":
        return None
    from annie_adapters.mind_background import MindBackground
    from annie_adapters.mind_reply import MindReply

    from annie_runtime.async_mind import AsyncMind

    key = environ.get("DASHSCOPE_API_KEY")
    if not key:
        raise ValueError("ANNIE_ASYNC_MIND 需要 DASHSCOPE_API_KEY")
    models = llm["dialogue_lab"]
    choice = environ.get("ANNIE_MIND_TEXT", "deepseek")
    if choice not in ("deepseek", "qwen4"):
        raise ValueError("ANNIE_MIND_TEXT 只支持 deepseek 或 qwen4")
    evidence = choice == "qwen4"
    writer_model = models["challenger" if evidence else "baseline"]
    url = llm["chat_completions_url"]
    background = environ.get("ANNIE_MIND_BACKGROUND", "both")
    if background not in ("off", "quick", "both"):
        raise ValueError("ANNIE_MIND_BACKGROUND 只支持 off、quick 或 both")

    def build(client):
        worker = None if background == "off" else MindBackground(url, key, models["challenger"])
        return AsyncMind(client, MindReply(url, key, writer_model), worker, evidence=evidence,
                         idle_seconds=models["reflect_idle_seconds"] if background == "both" else 0,
                         quick_timeout=models["quick_seconds"], deep_timeout=models["reflect_seconds"],
                         recall_ms=models["recall_budget_ms"], cue_ttl=models["cue_ttl_seconds"])

    return build


def inner_life_options(inner_life: dict, llm: dict, environ) -> dict:
    """HarborRuntime kwargs for her mood and day: runtime_defaults [inner_life] and .env.

    ANNIE_INNER_LIFE_ENABLED=0/1 overrides the file. Without an API key the day
    still records events; finished conversations become “聊了N轮” lines only.
    """
    enabled = environ.get("ANNIE_INNER_LIFE_ENABLED",
                          "1" if inner_life.get("enabled", False) else "0") == "1"
    summarizer = None
    alice_chat = None
    if enabled and environ.get("DASHSCOPE_API_KEY"):
        from annie_adapters.diary_summary import DiarySummarizer

        diary = llm.get("diary", {})
        main_llm = llm.get("main", {})
        summarizer = DiarySummarizer(
            environ["DASHSCOPE_API_KEY"], model=diary.get("model", "qwen3.8-flash"),
            base_url=llm["base_url"], timeout_ms=int(diary.get("timeout_ms", 8000)))
        model = main_llm.get("model", "qwen3.8-flash")
        if (environ.get("ANNIE_DIALOGUE_LAB") in ("mai", "1")
                and environ.get("ANNIE_LAB_QWEN4") == "1"):
            model = llm["dialogue_lab"]["challenger"]
        alice_chat = DiarySummarizer(
            environ["DASHSCOPE_API_KEY"], model=model,
            base_url=llm["base_url"], timeout_ms=5000)
    return {
        "inner_life_enabled": enabled,
        "inner_life_summarizer": summarizer,
        "inner_life_alice_chat": alice_chat,
        "inner_life_close_seconds": float(inner_life.get("conversation_close_seconds", 120)),
        "inner_life_keep_days": int(inner_life.get("keep_days", 7)),
    }


def speaking_options(speaking: dict, llm: dict, environ) -> dict:
    """HarborRuntime kwargs for the text model that writes what she says ([speaking], [llm.speaking]).

    ANNIE_SPEAKING_MODEL_ENABLED=0/1 overrides the file; without a key the realtime model speaks.
    [llm.speaking.smart] names the slower model for heavy talk and what she says of her own accord."""
    enabled = environ.get("ANNIE_SPEAKING_MODEL_ENABLED",
                          "1" if speaking.get("enabled", False) else "0") == "1"
    config = llm.get("speaking") or {}
    model = environ.get("ANNIE_SPEAKING_MODEL", "").strip() or config.get("model")
    if not (enabled and model and environ.get("DASHSCOPE_API_KEY")):
        return {}
    # Older experiments that write or steer the same words. Each would quietly do nothing, or split
    # her in two, next to this one: say so instead of starting half a configuration.
    for name, off, why in (
            ("ANNIE_TEXT_CHAT", ("", "realtime"), "打字现在也由说话模型来写"),
            ("ANNIE_REALTIME_DIRECTOR", ("", "off"), "它只提示实时模型，说出口的话已不是实时模型写的"),
            ("ANNIE_ASYNC_MIND", ("", "0"), "它会把长期记忆换成按人隔离的实验版，说话模型就读不到记忆")):
        if environ.get(name, "") not in off:
            raise ValueError(f"{name} 和说话模型不能同时开：{why}。"
                             f"去掉 {name}，或设 ANNIE_SPEAKING_MODEL_ENABLED=0 继续做旧实验")
    from annie_adapters.chat_stream import ChatStream

    def writer(name, more, **rest):
        return ChatStream(
            environ["DASHSCOPE_API_KEY"], model=name, base_url=llm["base_url"],
            temperature=float(more.get("temperature", config.get("temperature", 0.7))),
            max_tokens=int(more.get("max_tokens", config.get("max_tokens", 400))),
            timeout_s=int(more.get("timeout_ms", config.get("timeout_ms", 8000))) / 1000, **rest)

    options = {"speaking_model": writer(model, config)}
    smart = config.get("smart") or {}
    name = environ.get("ANNIE_SPEAKING_SMART_MODEL", smart.get("model") or "").strip()
    if name and name != "off":
        budget, heavy = int(smart.get("thinking_budget", 160)), int(smart.get("heavy_thinking_budget", 20))
        wait = int(smart.get("heavy_wait_ms", 2000))
        if not (0 <= heavy <= 2000 and 0 <= budget <= 2000 and 0 <= wait <= 5000):
            raise ValueError("[llm.speaking.smart] 的思考预算要在 0～2000，heavy_wait_ms 要在 0～5000")
        options["smart_model"] = writer(name, smart, thinking_budget=budget)
        when = environ.get("ANNIE_SPEAKING_SMART_WHEN", "").strip() or smart.get("when", "heavy")
        if when not in {"heavy", "always"}:
            raise ValueError("[llm.speaking.smart].when 只支持 heavy 或 always")
        options["heavy_talk"] = {"heavy_budget": heavy, "heavy_wait": wait / 1000,
                                 "smart_always": when == "always"}
    return options


def lookup_options(lookup_cfg: dict, llm: dict, root: Path, environ) -> dict:
    """HarborRuntime kwargs for exhibition knowledge cards and bounded dual-speed web search."""
    enabled = environ.get(
        "ANNIE_LOOKUP_ENABLED", "1" if lookup_cfg.get("enabled", True) else "0",
    ) == "1"
    web_enabled = enabled and environ.get(
        "ANNIE_WEB_SEARCH_ENABLED", "1" if lookup_cfg.get("web_search_enabled", True) else "0",
    ) == "1"
    web_search = None
    if web_enabled and environ.get("DASHSCOPE_API_KEY"):
        from annie_adapters.web_search import DashScopeWebSearch

        search_cfg = llm.get("search", {})
        model = environ.get("ANNIE_SEARCH_MODEL", "").strip() or search_cfg.get("model", "qwen-flash")
        fallback = search_cfg.get("fallback_model", "qwen-plus")
        web_search = DashScopeWebSearch(
            environ["DASHSCOPE_API_KEY"],
            model=model,
            fallback_model=fallback,
            base_url=llm["base_url"],
            timeout_ms=int(search_cfg.get("timeout_ms", 12000)),
        )
    return {
        "lookup_enabled": enabled,
        "lookup_cards_path": root / "config" / "knowledge_cards.toml",
        "lookup_web_search": web_search,
        "lookup_web_search_enabled": web_search is not None,
        "lookup_fast_window_ms": int(lookup_cfg.get("fast_window_ms", 1200)),
        "lookup_max_steps": int(lookup_cfg.get("max_steps", 2)),
        "lookup_max_seconds": float(lookup_cfg.get("max_seconds", 18.0)),
        "lookup_max_running": int(lookup_cfg.get("max_running", 2)),
        "lookup_result_ttl_ms": int(lookup_cfg.get("result_ttl_ms", 60000)),
    }


def memory_options(memory: dict, provider: dict, llm: dict, environ) -> dict:
    """HarborRuntime kwargs for long-term memory: runtime_defaults [memory] and .env.

    ANNIE_MEMORY_ENABLED=0 turns it off. Recall is local; the model only
    consolidates conversations that went quiet and folds the recap.
    """
    enabled = environ.get("ANNIE_MEMORY_ENABLED", "1") != "0"
    return {
        "memory_key": (environ.get("DASHSCOPE_API_KEY") or None) if enabled else None,
        "memory_base_url": environ.get("ANNIE_MEMORY_BASE_URL", llm["base_url"]),
        "memory_chat_model": provider.get("model", "qwen3.8-flash"),
        "memory_idle_seconds": float(memory.get("consolidate_idle_seconds", 120)),
        "memory_max_turns": int(memory.get("consolidate_max_turns", 24)),
    }


def livekit_room_env(robot_id):
    """The .env key naming a robot's LiveKit room."""
    return "ANNIE_EXHIBIT_LIVEKIT_ROOM_" + "".join(
        char if char.isalnum() else "_" for char in robot_id.upper())


def vision_intent_options(vision: dict, environ, robot_ids=()) -> dict:
    """HarborRuntime kwargs for looking before answering: runtime_defaults [vision.intent]
    and .env. ANNIE_VISION_INTENT_ENABLED=0/1 overrides the file; keep it off until the
    robot's vision service answers vision.intent (docs/规范/视觉意图协议.md).

    [vision.intent.decision] has the decision model judge looks the phrase rules miss
    (ANNIE_VISION_LOOK_DECISION_ENABLED=0/1 overrides). Its picture comes from the
    robot's LiveKit camera, configured by ANNIE_EXHIBIT_LIVEKIT_* (deployed .env
    files use these names, so they keep the old prefix)."""
    intent = vision.get("intent", {})
    decision = intent.get("decision", {})
    url = environ.get("ANNIE_EXHIBIT_LIVEKIT_URL", "").strip()
    key = environ.get("ANNIE_EXHIBIT_LIVEKIT_API_KEY", "").strip()
    secret = environ.get("ANNIE_EXHIBIT_LIVEKIT_API_SECRET", "").strip()
    rooms = {robot_id: environ.get(livekit_room_env(robot_id), "").strip()
             for robot_id in robot_ids}
    rooms = {robot_id: room for robot_id, room in rooms.items() if room}
    return {
        "vision_intent_enabled": environ.get(
            "ANNIE_VISION_INTENT_ENABLED", "1" if intent.get("enabled", False) else "0") == "1",
        "vision_intent_route": str(intent.get("route", "cloud")),
        "vision_intent_deadline_ms": int(intent.get("deadline_ms", 3500)),
        "vision_intent_action_extra_ms": int(intent.get("action_receipt_extra_ms", 1200)),
        "vision_intent_ack": environ.get(
            "ANNIE_VISION_ACK_ENABLED", "1" if intent.get("ack", False) else "0") == "1",
        "vision_look_decision": {
            "enabled": environ.get("ANNIE_VISION_LOOK_DECISION_ENABLED",
                                   "1" if decision.get("enabled", False) else "0") == "1",
            "scope": decision.get("scope", "cue"),
            "timeout_ms": int(decision.get("timeout_ms", 700)),
            "image": decision.get("image", True),
            "d3_min_confidence": float(decision.get("d3_min_confidence", 0.6)),
        },
        "livekit": ({"url": url, "api_key": key, "api_secret": secret, "rooms": rooms,
                     "source": environ.get("ANNIE_EXHIBIT_LIVEKIT_SOURCE", "").strip() or "camera-a"}
                    if url and key and secret and rooms else None),
    }


def vision_v3_clients(vision: dict, environ, robot_ids) -> dict:
    """robot_id -> connection to Vision V3 (robot_vision_v3), the service behind the robots' cameras:
    runtime_defaults [vision.v3] and .env (docs/规范/视觉端V3接入.md).

    Without an address it stays off. ANNIE_VISION_V3_ENABLED=0/1 overrides the file, and
    ANNIE_VISION_V3_ROBOTS names the robots whose cameras V3 has, if not all of them. _TOKEN and _CERT are
    what V3's `make-cert` prints when it is reached over the internet."""
    url = environ.get("ANNIE_VISION_V3_URL", "").strip()
    enabled = environ.get("ANNIE_VISION_V3_ENABLED",
                          "1" if vision.get("v3", {}).get("enabled", False) else "0") == "1"
    if not url or not enabled:
        return {}
    named = [item.strip() for item in environ.get("ANNIE_VISION_V3_ROBOTS", "").split(",") if item.strip()]
    unknown = [robot_id for robot_id in named if robot_id not in robot_ids]
    if unknown:
        raise ValueError(f"ANNIE_VISION_V3_ROBOTS 里没有这个机器人：{'、'.join(unknown)}")
    token, certificate = (environ.get(f"ANNIE_VISION_V3_{name}", "").strip() or None for name in ("TOKEN", "CERT"))
    return {robot_id: VisionV3Client(url, robot_id, token=token, certificate=certificate)
            for robot_id in named or robot_ids}


def main():
    root = Path(__file__).resolve().parents[4]
    parser = argparse.ArgumentParser(description="Annie Harbor — Phase 4 workbench and Runtime")
    parser.add_argument("--root", type=Path, default=root)
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--database")
    parser.add_argument("--check", action="store_true", help="start Fake runtime, print health, close")
    parser.add_argument(
        "--replace-existing",
        action="store_true",
        help="replace an existing Annie Harbor bound to the requested address",
    )
    args = parser.parse_args()
    root = args.root.resolve()
    load_local_env(root / ".env")
    with (root / "config/app.toml").open("rb") as file:
        config = tomllib.load(file)
    with (root / "config/runtime_defaults.toml").open("rb") as file:
        runtime_defaults = tomllib.load(file)
    with (root / "config/providers.toml").open("rb") as file:
        provider_defaults = tomllib.load(file)
    wake_detector = None
    if os.environ.get("ANNIE_WAKEWORD_ENABLED") == "1":
        if not os.environ.get("DASHSCOPE_API_KEY"):
            raise ValueError("wakeword requires an active Realtime provider")
        from annie_adapters.kws import SherpaWakeModel

        def asset_path(env_name, default):
            asset = Path(os.environ.get(env_name, default)).expanduser()
            return (asset if asset.is_absolute() else root / asset).resolve()

        wake_detector = SherpaWakeModel(
            asset_path("ANNIE_WAKEWORD_MODEL",
                       "var/models/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"),
            keywords=asset_path("ANNIE_WAKEWORD_KEYWORDS",
                                "config/小安妮唤醒词.tokens.txt"),
            threshold=float(os.environ.get("ANNIE_WAKEWORD_THRESHOLD", "0.35")),
        )
    idle_enabled = os.environ.get("ANNIE_IDLE_ENABLED") == "1"
    continuation_enabled = os.environ.get("ANNIE_CONTINUATION_ENABLED") == "1"
    if continuation_enabled and not idle_enabled:
        raise ValueError("short continuation requires ANNIE_IDLE_ENABLED=1")
    if continuation_enabled and os.environ.get("ANNIE_IDLE_TRUSTED_ROOM") != "1":
        raise ValueError("short continuation requires explicit private-room consent")
    if idle_enabled and (not os.environ.get("DASHSCOPE_API_KEY")
                         or os.environ.get("ANNIE_TTS_ENABLED") != "1"
                         or os.environ.get("ANNIE_IDLE_TRUSTED_ROOM") != "1"):
        raise ValueError("8C requires API key, TTS, and explicit trusted-room consent")
    idle_model = None
    if idle_enabled:
        from annie_adapters.idle import QwenIdleModel

        inquiry = provider_defaults["llm"]["inquiry"]
        idle_model = QwenIdleModel(
            os.environ["DASHSCOPE_API_KEY"], inquiry["base_url"],
            model=os.environ.get("ANNIE_IDLE_MODEL", inquiry["model"]),
            timeout=float(inquiry["timeout_sec"]),
            enable_thinking=inquiry.get("enable_thinking", False),
            reasoning_effort=inquiry.get("reasoning_effort", "low"),
        )
    logging.basicConfig(
        level=resolve_log_level(os.environ.get("ANNIE_LOG_LEVEL", config["app"].get("log_level", "INFO"))),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    speaker_embedder = None
    if os.environ.get("ANNIE_SPEAKER_ENABLED", "1") != "0":
        from annie_adapters.speakers import MODEL_FILE, SpeakerEmbedder

        speaker_path = Path(os.environ.get(
            "ANNIE_SPEAKER_MODEL", f"var/models/{MODEL_FILE}",
        )).expanduser()
        if not speaker_path.is_absolute():
            speaker_path = (root / speaker_path).resolve()
        if speaker_path.is_file():
            speaker_embedder = SpeakerEmbedder(speaker_path)
        else:
            logging.getLogger("annie.speakers").warning(
                "声纹模型未找到，注册与识别暂不可用: %s", speaker_path)
    speaker_threshold = float(os.environ.get("ANNIE_SPEAKER_THRESHOLD", "0.5"))
    speaker_margin = float(os.environ.get("ANNIE_SPEAKER_MARGIN", "0.08"))
    database = resolve_database(
        root,
        args.database or os.environ.get("ANNIE_DATABASE") or config["storage"]["database"],
    )
    motions = motion_options(runtime_defaults.get("motions", {}), os.environ)
    robots = load_robots(root / "config/robots.toml")
    recording = runtime_defaults.get("recording", {})
    runtime = HarborRuntime(
        robots,
        database,
        load_room_server(root / "config/rooms.toml"),
        conversation_history_turns=runtime_defaults["conversation"]["history_turns"],
        realtime_history_turns=int(os.environ.get(
            "ANNIE_REALTIME_HISTORY_TURNS",
            runtime_defaults["conversation"].get("realtime_history_turns", 8),
        )),
        realtime_restore_char_budget=int(os.environ.get(
            "ANNIE_REALTIME_RESTORE_CHAR_BUDGET",
            runtime_defaults["conversation"].get("realtime_restore_char_budget", 3000),
        )),
        persona_profiles=dialogue_profiles(root, os.environ),
        director_factory=director_factory(provider_defaults["llm"], os.environ),
        text_writer_factory=text_writer_factory(provider_defaults["llm"], os.environ),
        mind_factory=mind_factory(provider_defaults["llm"], os.environ),
        realtime_key=os.environ.get("DASHSCOPE_API_KEY") or None,
        wake_detector=wake_detector,
        wake_wait_ms=int(runtime_defaults["duplex"]["wake_wait_ms"]),
        wake_followup_ms=int(runtime_defaults["duplex"]["followup_ms"]),
        side_talk_listen_ms=int(runtime_defaults["duplex"].get("side_talk_listen_ms", 120000)),
        greet_known_cooldown_minutes=float(
            runtime_defaults["vision"].get("greet_known_cooldown_minutes", 30)),
        event_habituation=dict(runtime_defaults.get("events", {}).get("habituation", {})),
        face_api_urls=dict(runtime_defaults["vision"].get("face", {}).get("api_urls", {})),
        face_samples=int(runtime_defaults["vision"].get("face", {}).get("samples", 18)),
        cloud_aec_robots=(tuple(item.strip() for item in os.environ.get(
            "ANNIE_CLOUD_AEC_ROBOTS", "annie-a").split(",") if item.strip())
            if os.environ.get("ANNIE_CLOUD_AEC_ENABLED") == "1" else ()),
        cloud_aec_sync_offset_ms=int(os.environ.get("ANNIE_CLOUD_AEC_SYNC_OFFSET_MS", "80")),
        cloud_aec_delay_ms=int(os.environ.get("ANNIE_CLOUD_AEC_DELAY_MS", "0")),
        realtime_url=os.environ.get("ANNIE_REALTIME_URL") or None,
        realtime_model=(os.environ.get("ANNIE_REALTIME_MODEL")
                        or provider_defaults.get("realtime", {}).get("model") or None),
        realtime_hotwords=dict(provider_defaults.get("realtime", {}).get("hotwords", {})),
        self_notes=runtime_defaults.get("self_notes"),
        acoustic_enabled=os.environ.get("ANNIE_ACOUSTIC_SIDECAR_ENABLED", "0") == "1",
        acoustic_url=os.environ.get("ANNIE_ACOUSTIC_SIDECAR_URL") or None,
        tts_expression_enabled=os.environ.get("ANNIE_TTS_EXPRESSION_ENABLED", "0") == "1",
        tts_sounds_enabled=os.environ.get("ANNIE_TTS_SOUNDS_ENABLED", "1") == "1",
        recording_dir=(root / "var/recordings" if os.environ.get(
            "ANNIE_RECORDING_ENABLED", "1" if recording.get("enabled", False) else "0") == "1"
            else None),
        recording_keep_days=int(recording.get("keep_days", 7)),
        dialect_follow_enabled=os.environ.get(
            "ANNIE_DIALECT_FOLLOW_ENABLED",
            "1" if runtime_defaults.get("dialect_follow", {}).get("enabled", False) else "0") == "1",
        voice_mimic_enabled=os.environ.get(
            "ANNIE_VOICE_MIMIC_ENABLED",
            "1" if runtime_defaults.get("voice_mimic", {}).get("enabled", False) else "0") == "1",
        tts_mixed_mode_enabled=os.environ.get("ANNIE_TTS_MIXED_MODE_ENABLED", "0") == "1",
        tts_voice=(
            os.environ.get("ANNIE_TTS_VOICE") or provider_defaults["tts"]["qwen_audio"]["voice"]
            if os.environ.get("ANNIE_TTS_ENABLED") == "1" else None
        ),
        tts_model=(
            os.environ.get("ANNIE_TTS_MODEL") or provider_defaults["tts"]["qwen_audio"].get("model")
            if os.environ.get("ANNIE_TTS_ENABLED") == "1" else None
        ),
        tts_url=os.environ.get("ANNIE_TTS_URL") or None,
        tts_first_chars=provider_defaults["tts"]["first_min_chars"],
        tts_min_chars=provider_defaults["tts"]["sentence_min_chars"],
        tts_max_chars=provider_defaults["tts"]["sentence_max_chars"],
        **memory_options(runtime_defaults.get("memory", {}), provider_defaults.get("memory", {}),
                         provider_defaults["llm"], os.environ),
        action_catalog=root / "config/action_scripts.json",
        idle_model=idle_model,
        continuation_enabled=continuation_enabled,
        continuation_seconds=float(os.environ.get("ANNIE_CONTINUATION_SECONDS", "15")),
        actions_enabled=os.environ.get("ANNIE_ACTIONS_ENABLED") == "1",
        action_allowlist=tuple(
            item.strip() for item in os.environ.get(
                "ANNIE_ACTION_ALLOWLIST", ",".join(
                    DEFAULT_ACTION_ALLOWLIST + (INTERACTION_MOTION_SCRIPTS if motions else ())),
            ).split(",") if item.strip()
        ),
        weather_key=os.environ.get("AMAP_WEATHER_API_KEY") or None,
        weather_timeout_ms=int(provider_defaults["weather"]["amap"]["timeout_ms"]),
        weather_cache_sec=int(provider_defaults["weather"]["amap"]["live_cache_sec"]),
        weather_default_city=provider_defaults["weather"]["amap"].get("default_city"),
        speaker_embedder=speaker_embedder,
        speaker_threshold=speaker_threshold,
        speaker_margin=speaker_margin,
        decision_url=os.environ.get("ANNIE_DECISION_URL") or None,
        addressee_model=provider_defaults["llm"].get("addressee", {}).get("model"),
        addressee_base_url=provider_defaults["llm"]["base_url"],
        addressee_timeout_ms=int(provider_defaults["llm"].get("addressee", {}).get("timeout_ms", 1200)),
        decision_timeout_ms=int(provider_defaults.get("decision", {}).get("timeout_ms", 1500)),
        **d3_options(provider_defaults.get("decision", {}), os.environ),
        addressee_enabled=os.environ.get("ANNIE_ADDRESSEE_ENABLED", "1") == "1",
        auto_expression_enabled=os.environ.get("ANNIE_AUTO_EXPRESSION_ENABLED", "1") == "1",
        expression_threshold=float(provider_defaults.get("decision", {}).get("expression_threshold", .55)),
        ambient_enabled=os.environ.get("ANNIE_AMBIENT_LISTEN_ENABLED", "0") == "1",
        motion_options=motions,
        **inner_life_options(runtime_defaults.get("inner_life", {}),
                             provider_defaults["llm"], os.environ),
        **speaking_options(runtime_defaults.get("speaking", {}),
                           provider_defaults["llm"], os.environ),
        **lookup_options(runtime_defaults.get("lookup", {}),
                         provider_defaults["llm"], root, os.environ),
        **vision_intent_options(runtime_defaults["vision"], os.environ,
                                [robot.robot_id for robot in robots]),
        vision_v3=vision_v3_clients(runtime_defaults["vision"], os.environ,
                                    [robot.robot_id for robot in robots if robot.enabled]),
    )
    try:
        runtime.preflight()
    except ValueError as exc:
        print(f"[ERROR] preflight failed: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.check:

        async def check():
            await runtime.start()
            try:
                if runtime.room_server is not None:
                    await runtime.wait_room_gateway(runtime.room_server.connect_timeout_sec + 0.5)
                await runtime.recorder.flush()
                health = runtime.health()
                print(json.dumps(health, ensure_ascii=False, sort_keys=True))
                return 0 if health["ready"] else 1
            finally:
                await runtime.close()

        raise SystemExit(asyncio.run(check()))
    try:
        dashboard = require_dashboard_build(root)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    host = args.host or os.environ.get("ANNIE_HOST", config["app"]["host"])
    port = args.port if args.port is not None else int(os.environ.get("ANNIE_PORT", config["app"]["port"]))
    if not 1 <= port <= 65535:
        raise SystemExit(f"[ERROR] invalid port: {port}")
    if not port_available(host, port):
        existing = probe_existing_runtime(host, port)
        display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
        if existing and existing.get("project") == config["app"]["name"]:
            if args.replace_existing:
                try:
                    replace_existing_runtime(host, port, config["app"]["name"])
                except RuntimeError as exc:
                    print(f"[ERROR] {exc}", file=sys.stderr)
                    raise SystemExit(2) from exc
            else:
                print(
                    f"[INFO] Annie Harbor already running at http://{display_host}:{port} "
                    f"(pid={existing.get('pid', 'unknown')}); no second process started."
                )
                raise SystemExit(0)
        else:
            print(
                f"[ERROR] {host}:{port} is already in use by another process. "
                f"Refusing to kill an unidentified service; use --port <free-port> or set ANNIE_PORT in .env.",
                file=sys.stderr,
            )
            raise SystemExit(2)
    uvicorn.run(
        create_app(runtime, dashboard),
        host=host,
        port=port,
        # Open SSE streams would otherwise hold a stopping runtime forever.
        timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    main()
