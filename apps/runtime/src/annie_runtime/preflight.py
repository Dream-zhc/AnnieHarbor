"""One-page demo preflight check aggregating real runtime readiness (no mocks)."""

from __future__ import annotations

import time


def _check(key: str, label: str, status: str, summary: str, detail: dict | None = None) -> dict:
    return {
        "key": key,
        "label": label,
        "status": status,  # ok | warn | fail | off
        "summary": summary,
        "detail": detail or {},
    }


def _d3_check(runtime) -> dict:
    d3 = next((client.d3 for client in runtime.realtime.values() if getattr(client, "d3", None)), None)
    if d3 is None:
        return _check("d3", "决策模型 d3", "off", "未配置（自动走阿里回退或规则）")
    snap = d3.snapshot()
    state = snap.get("state") or ("online" if snap.get("available") else "offline")
    detail = {
        "model": snap.get("model"),
        "state": state,
        "errors": snap.get("errors"),
        "latency_ms": snap.get("last_latency_ms"),
    }
    if state in {"online", "ready", "ok"} or snap.get("available") is True:
        ms = snap.get("last_latency_ms")
        suffix = f"，最近 {round(ms)}ms" if isinstance(ms, (int, float)) else ""
        return _check("d3", "决策模型 d3", "ok", f"在线（{snap.get('model') or 'd3'}{suffix}）", detail)
    if state in {"warming", "idle", "unknown"}:
        return _check("d3", "决策模型 d3", "warn", f"待预热/未探测（{state}），失败时回退阿里", detail)
    return _check("d3", "决策模型 d3", "warn", f"离线/降级（{state}），当前回退阿里", detail)


def _robot_checks(runtime, health: dict, robot_item: dict) -> dict:
    robot_id = robot_item["robot_id"]
    room_id = robot_item["room_id"]
    switches = robot_item.get("switches") or {}
    rt_snap = robot_item.get("realtime") or {}
    client = runtime.realtime.get(robot_id)
    checks: list[dict] = []

    # 1. Realtime model & auto-failover
    rt_state = rt_snap.get("state")
    active_model = rt_snap.get("model")
    failover = rt_snap.get("model_failover") or {}
    if rt_state == "not_configured":
        checks.append(_check("realtime", "实时模型", "off", "未配置 Realtime（Fake 模式）"))
    elif rt_snap.get("ready"):
        if failover.get("degraded"):
            nxt = failover.get("next_probe_in_s")
            probe_hint = f"，约 {nxt}s 后空闲试回 {failover.get('primary_model')}" if nxt is not None else ""
            checks.append(_check(
                "realtime", "实时模型", "warn",
                f"已自动降级为 {active_model}（原因：{failover.get('reason')}{probe_hint}）",
                {"model": active_model, "failover": failover},
            ))
        else:
            checks.append(_check(
                "realtime", "实时模型", "ok",
                f"在线 · {active_model}",
                {"model": active_model, "failover": failover},
            ))
    else:
        err = rt_snap.get("error") or rt_state or "未就绪"
        checks.append(_check(
            "realtime", "实时模型", "fail",
            f"未连接（{active_model or '未知'}）：{str(err)[:80]}",
            {"model": active_model, "error": err, "failover": failover},
        ))

    speaking = rt_snap.get("speaking_model")
    if speaking:
        own, fallen_back = speaking["hers"], speaking["provider"]
        said = f"{speaking['model']} · 说了 {own} 句" + (
            f"，其中 {speaking['smart']} 句由 {speaking['smart_model']} 想过再说" if speaking.get("smart") else "") + (
            f"，实时模型顶上 {fallen_back} 句" if fallen_back else "")
        checks.append(_check(
            "speaking", "说话模型", "warn" if fallen_back > max(1, own // 4) else "ok",
            said + (f"（最近报错：{str(speaking['last_error'])[:60]}）" if speaking["last_error"] else ""),
            speaking))

    # 2. TTS & prewarm
    speech_snap = rt_snap.get("speech_output") or {}
    speech_state = speech_snap.get("state")
    if speech_state == "not_configured" or not speech_snap:
        checks.append(_check("tts", "独立 TTS", "off", "未配置 TTS"))
    elif speech_snap.get("error"):
        checks.append(_check(
            "tts", "独立 TTS", "warn",
            f"最近报错：{str(speech_snap['error'])[:80]}",
            {"connect_stats": speech_snap.get("connect_stats")},
        ))
    else:
        stats = speech_snap.get("connect_stats") or {}
        warm = bool(client and client.speech and getattr(client.speech, "_warm_socket", None) is not None)
        warm_text = "连接已预热" if warm else "按需建连"
        checks.append(_check(
            "tts", "独立 TTS", "ok",
            f"就绪（{warm_text}，预热命中 {stats.get('prewarmed', 0)} / 复用 {stats.get('reused', 0)}）",
            {"warm": warm, "connect_stats": stats},
        ))

    # 3. Room gateway & microphone frame rate
    room_conns = (health.get("room_gateway") or {}).get("connections") or {}
    room_conn = room_conns.get(robot_id)
    audio_dev = runtime.audio_devices[robot_id].snapshot() if robot_id in runtime.audio_devices else {}
    fps = audio_dev.get("mic_frames_per_second")
    mics = audio_dev.get("microphones") or []
    if room_conn is None:
        checks.append(_check("room_mic", "Room 与麦克风", "off", f"未连接 Room 网关（{room_id}）"))
    elif not room_conn.get("subscribed"):
        checks.append(_check(
            "room_mic", "Room 与麦克风", "fail",
            f"Room {room_id} 未订阅成功（{room_conn.get('error') or 'connecting'}）",
            {"room_id": room_id, "connection": room_conn},
        ))
    elif audio_dev.get("conflicts"):
        checks.append(_check(
            "room_mic", "Room 与麦克风", "warn",
            f"检测到音频设备冲突（{len(audio_dev['conflicts'])} 项），麦帧率 {fps if fps is not None else '—'} fps",
            {"fps": fps, "conflicts": audio_dev["conflicts"]},
        ))
    elif fps is not None and fps > 0:
        checks.append(_check(
            "room_mic", "Room 与麦克风", "ok",
            f"已订阅 {room_id} · 麦克风 {fps} 帧/秒（在线麦 {len(mics)}）",
            {"fps": fps, "microphones": len(mics)},
        ))
    else:
        checks.append(_check(
            "room_mic", "Room 与麦克风", "warn",
            f"已订阅 {room_id}，当前无实时麦帧（在线麦 {len(mics)}，可能未开板端麦或静音）",
            {"fps": fps, "microphones": len(mics)},
        ))

    # 4. Speaker & playback receipt
    speakers = audio_dev.get("speakers") or []
    head = (audio_dev.get("head") or {}).get("current")
    if room_conn is None:
        checks.append(_check("speaker", "扬声器回执", "off", "未连接 Room，仅本地/浏览器试听"))
    elif speakers or head:
        head_label = head.get("head_id") or head.get("name") if isinstance(head, dict) else None
        extra = f" · 活跃头 {head_label}" if head_label else ""
        checks.append(_check(
            "speaker", "扬声器回执", "ok",
            f"在线扬声器 {len(speakers)} 台{extra}",
            {"speakers": len(speakers), "head": head},
        ))
    else:
        checks.append(_check(
            "speaker", "扬声器回执", "warn",
            "未收到板端扬声器心跳（请确认板端 annie-audio.sh 已启动）",
            {"speakers": 0},
        ))

    # 5. Viseme (mouth alignment)
    viseme = (health.get("viseme") or {}).get(robot_id) or {}
    v_state = viseme.get("state")
    if not switches.get("mouth_enabled", True) or v_state == "disabled":
        checks.append(_check("viseme", "嘴型服务", "off", "该机器人已关闭嘴型"))
    elif v_state == "online":
        age_ms = viseme.get("heartbeat_age_ms")
        age_text = f"，心跳 {age_ms}ms 前" if age_ms is not None else ""
        checks.append(_check("viseme", "嘴型服务", "ok", f"在线{age_text}", viseme))
    elif v_state in {"waiting", "not_configured"}:
        checks.append(_check("viseme", "嘴型服务", "warn", f"未就绪（{v_state}）", viseme))
    else:
        checks.append(_check(
            "viseme", "嘴型服务", "warn",
            f"离线/异常（{v_state or 'unknown'}，Windows tts_viseme 未回报）",
            viseme,
        ))

    # 6. Vision & face registry
    if not switches.get("camera_enabled", True):
        checks.append(_check("vision", "视觉与人脸", "off", "该机器人已关闭摄像头"))
    else:
        obs = runtime.room_observations(robot_id) if hasattr(runtime, "room_observations") else {}
        vis_info = obs.get("visual") or {}
        visual_ok = bool(vis_info.get("connected") or vis_info.get("count", 0) > 0)
        intent_snap = rt_snap.get("vision_intent") or {}
        face_configured = bool(runtime.faces and runtime.faces.available(robot_id))
        cam_frames = ((health.get("vision_look_decision") or {}).get("camera_frames") or {}).get(robot_id) or {}
        parts = []
        if visual_ok:
            parts.append(f"视觉流在线（累计 {vis_info.get('count', 0)} 条）")
        else:
            parts.append("未收到视觉描述")
        if intent_snap.get("configured"):
            parts.append(f"先看再答={intent_snap.get('route')}")
        if face_configured:
            parts.append("人脸库已接")
        if cam_frames.get("has_frame"):
            parts.append("LiveKit 抽帧正常")
        status = "ok" if visual_ok else ("off" if room_conn is None else "warn")
        checks.append(_check(
            "vision", "视觉与人脸", status, " · ".join(parts),
            {"visual": vis_info, "vision_intent": intent_snap,
             "face_configured": face_configured, "camera_frames": cam_frames},
        ))

    counts = {name: sum(item["status"] == name for item in checks) for name in ("ok", "warn", "fail", "off")}
    overall = "blocked" if counts["fail"] else "degraded" if counts["warn"] else "ready"
    return {
        "robot_id": robot_id,
        "room_id": room_id,
        "overall": overall,
        "can_demo": overall != "blocked",
        "counts": counts,
        "checks": checks,
    }


def build_preflight_report(runtime) -> dict:
    """Build a complete Chinese-readable demo preflight report from live runtime state."""
    health = runtime.health()
    storage = health.get("storage") or {}
    global_checks: list[dict] = []

    if runtime.started and storage.get("error") is None and storage.get("ledger_error") is None:
        global_checks.append(_check(
            "runtime", "主进程与存储", "ok",
            f"运行中（PID {health.get('pid')} · SQLite v{storage.get('schema_version')}）",
            storage,
        ))
    else:
        global_checks.append(_check(
            "runtime", "主进程与存储", "fail",
            f"异常：{storage.get('error') or storage.get('ledger_error') or 'runtime未启动'}",
            storage,
        ))

    global_checks.append(_d3_check(runtime))

    mem = health.get("memory") or {}
    if not mem.get("configured"):
        global_checks.append(_check("memory", "长期记忆", "off", "未配置"))
    elif mem.get("running") and not mem.get("errors"):
        global_checks.append(_check("memory", "长期记忆", "ok", "后台整理与本地检索正常", mem))
    else:
        global_checks.append(_check(
            "memory", "长期记忆", "warn",
            f"存在报错或未启动：{mem.get('errors') or 'stopped'}", mem,
        ))

    inner = getattr(runtime, "inner_life", None)
    if inner is None:
        global_checks.append(_check("inner_life", "内心与活人感", "off", "未开启"))
    elif inner.started:
        global_checks.append(_check("inner_life", "内心与活人感", "ok", "已启动（Alice 活人感旁路运行中）"))
    else:
        global_checks.append(_check("inner_life", "内心与活人感", "warn", "已配置但尚未启动"))

    lookup = getattr(runtime, "lookup", None)
    if lookup is None:
        global_checks.append(_check("lookup", "知识卡与联网查证", "off", "未开启"))
    elif lookup.started:
        enabled_cards = len(lookup.index.cards)
        if lookup.web_search_enabled:
            model = getattr(lookup.web_search, "model", "qwen-flash")
            global_checks.append(_check(
                "lookup", "知识卡与联网查证", "ok",
                f"已加载 {enabled_cards} 张展厅卡 · 联网查证就绪（{model}，{lookup.fast_window_ms}ms 快窗）",
                {"cards_enabled": enabled_cards, "web_search": True, "model": model},
            ))
        else:
            global_checks.append(_check(
                "lookup", "知识卡与联网查证", "ok",
                f"已加载 {enabled_cards} 张展厅卡（仅本地检索，未开联网）",
                {"cards_enabled": enabled_cards, "web_search": False},
            ))
    else:
        global_checks.append(_check("lookup", "知识卡与联网查证", "warn", "已配置但尚未启动"))

    robots = [_robot_checks(runtime, health, item) for item in health.get("robots") or []]
    all_checks = [*global_checks, *(check for robot in robots for check in robot["checks"])]
    counts = {name: sum(item["status"] == name for item in all_checks) for name in ("ok", "warn", "fail", "off")}
    overall = "blocked" if counts["fail"] else "degraded" if counts["warn"] else "ready"

    blockers = [
        f"{robot['robot_id']} {item['label']}"
        for robot in robots for item in robot["checks"] if item["status"] == "fail"
    ] + [item["label"] for item in global_checks if item["status"] == "fail"]
    warnings = [
        f"{robot['robot_id']} {item['label']}"
        for robot in robots for item in robot["checks"] if item["status"] == "warn"
    ] + [item["label"] for item in global_checks if item["status"] == "warn"]

    if overall == "blocked":
        summary = f"暂不建议上台：{'、'.join(blockers[:3])} 存在阻断项"
    elif overall == "degraded":
        summary = f"可以上台演示（{counts['warn']} 项提醒：{'、'.join(warnings[:3])}）"
    else:
        summary = f"全部就绪，可以直接上台演示（{counts['ok']} 项正常）"

    return {
        "checked_at_ms": time.time_ns() // 1_000_000,
        "overall": overall,
        "can_demo": overall != "blocked",
        "summary": summary,
        "counts": counts,
        "global_checks": global_checks,
        "robots": robots,
    }
