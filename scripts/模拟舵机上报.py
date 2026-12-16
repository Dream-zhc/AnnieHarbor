"""模拟嵌入式设备在独立频道 reb_servo 上报自描述清单与实时舵机遥测（用于联调监控页）。

默认连接私有测试房间 facetest（避免干扰线上 roomv2/roomv3），显式传 --room/--robot 可联调任意 Room：
    uv run --locked python scripts/模拟舵机上报.py --room facetest --robot annie-test
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from typing import Any

from websockets.asyncio.client import connect

DEFAULT_ROOM_ROOT = "ws://192.168.1.47:8090/robot"


def build_manifest(robot_id: str) -> dict[str, Any]:
    return {
        "type": "robot.actuators.manifest",
        "ts": int(time.time() * 1000),
        "data": {
            "schema_version": 1,
            "robot_id": robot_id,
            "robot_model": "mock-head-rig-v1",
            "firmware_rev": "sim-py-1.0",
            "feedback_mode": "commanded_shadow",
            "accepted_streams": ["face_frames.arkit52", "head.pose.target", "action_trigger"],
            "joints": [
                {"id": "neck_yaw", "label": "颈左右", "group": "neck", "site": "neck_yaw", "unit": "deg", "min": -45, "max": 45, "neutral": 0},
                {"id": "neck_pitch", "label": "颈俯仰", "group": "neck", "site": "neck_pitch", "unit": "deg", "min": -20, "max": 25, "neutral": 0},
                {"id": "neck_roll", "label": "颈歪头", "group": "neck", "site": "neck_roll", "unit": "deg", "min": -18, "max": 18, "neutral": 0},
                {"id": "eye_x", "label": "眼左右", "group": "eye", "site": "eye_l", "unit": "norm", "min": -1, "max": 1, "neutral": 0},
                {"id": "eye_y", "label": "眼上下", "group": "eye", "site": "eye_l", "unit": "norm", "min": -1, "max": 1, "neutral": 0},
                {"id": "eyelid_l", "label": "左眼睑", "group": "eyelid", "site": "eyelid_lu", "unit": "norm", "min": 0, "max": 1, "neutral": 0.75},
                {"id": "eyelid_r", "label": "右眼睑", "group": "eyelid", "site": "eyelid_ru", "unit": "norm", "min": 0, "max": 1, "neutral": 0.75},
                {"id": "brow_l", "label": "左内眉", "group": "brow", "site": "brow_inner_l", "unit": "norm", "min": -1, "max": 1, "neutral": 0},
                {"id": "brow_r", "label": "右内眉", "group": "brow", "site": "brow_inner_r", "unit": "norm", "min": -1, "max": 1, "neutral": 0},
                {"id": "jaw_open", "label": "下巴开合", "group": "mouth", "site": "jaw_open", "unit": "norm", "min": 0, "max": 1, "neutral": 0},
                {"id": "mouth_smile", "label": "嘴角上扬", "group": "mouth", "site": "mouth_corner_l", "unit": "norm", "min": -1, "max": 1, "neutral": 0},
            ],
            "servos": [
                {"key": "neck_yaw_m", "label": "颈水平", "group": "neck", "site": "neck_yaw", "unit": "deg", "neutral": 90, "min": 45, "max": 135, "joint": "neck_yaw", "role": "primary"},
                {"key": "neck_pitch_l", "label": "颈俯仰左", "group": "neck", "site": "neck_pitch", "unit": "deg", "neutral": 90, "min": 65, "max": 110, "joint": "neck_pitch", "linkage_group": "neck_dual"},
                {"key": "neck_pitch_r", "label": "颈俯仰右", "group": "neck", "site": "neck_roll", "unit": "deg", "neutral": 90, "min": 70, "max": 115, "joint": "neck_roll", "linkage_group": "neck_dual"},
                {"key": "eye_l_h", "label": "左眼水平", "group": "eye", "site": "eye_l", "unit": "deg", "neutral": 90, "min": 70, "max": 110, "joint": "eye_x", "linkage_group": "eye_gaze_h"},
                {"key": "eye_r_h", "label": "右眼水平", "group": "eye", "site": "eye_r", "unit": "deg", "neutral": 90, "min": 70, "max": 110, "joint": "eye_x", "linkage_group": "eye_gaze_h"},
                {"key": "eyelid_lu", "label": "左上眼睑", "group": "eyelid", "site": "eyelid_lu", "unit": "deg", "neutral": 85, "min": 60, "max": 110, "joint": "eyelid_l"},
                {"key": "eyelid_ld", "label": "左下眼睑", "group": "eyelid", "site": "eyelid_ld", "unit": "deg", "neutral": 90, "min": 70, "max": 110, "joint": "eyelid_l"},
                {"key": "eyelid_ru", "label": "右上眼睑", "group": "eyelid", "site": "eyelid_ru", "unit": "deg", "neutral": 95, "min": 70, "max": 120, "joint": "eyelid_r"},
                {"key": "eyelid_rd", "label": "右下眼睑", "group": "eyelid", "site": "eyelid_rd", "unit": "deg", "neutral": 90, "min": 70, "max": 110, "joint": "eyelid_r"},
                {"key": "brow_inner_l", "label": "左内眉", "group": "brow", "site": "brow_inner_l", "unit": "deg", "neutral": 90, "min": 75, "max": 105, "joint": "brow_l"},
                {"key": "brow_inner_r", "label": "右内眉", "group": "brow", "site": "brow_inner_r", "unit": "deg", "neutral": 90, "min": 75, "max": 105, "joint": "brow_r"},
                {"key": "jaw_l", "label": "下巴左驱", "group": "mouth", "site": "jaw_open", "unit": "deg", "neutral": 90, "min": 76, "max": 90, "joint": "jaw_open", "linkage_group": "jaw_sync"},
                {"key": "jaw_r", "label": "下巴右驱", "group": "mouth", "site": "jaw_open", "unit": "deg", "neutral": 90, "min": 90, "max": 104, "joint": "jaw_open", "linkage_group": "jaw_sync"},
                {"key": "corner_l", "label": "左嘴角", "group": "mouth", "site": "mouth_corner_l", "unit": "deg", "neutral": 90, "min": 72, "max": 108, "joint": "mouth_smile"},
                {"key": "corner_r", "label": "右嘴角", "group": "mouth", "site": "mouth_corner_r", "unit": "deg", "neutral": 90, "min": 72, "max": 108, "joint": "mouth_smile"},
                {"key": "lip_um", "label": "上唇中", "group": "mouth", "site": "lip_um", "unit": "deg", "neutral": 90, "min": 72, "max": 108},
                {"key": "lip_lm", "label": "下唇中", "group": "mouth", "site": "lip_lm", "unit": "deg", "neutral": 90, "min": 78, "max": 104},
            ],
        },
    }


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


async def run_mock(room_root: str, room_id: str, robot_id: str, default_hz: float) -> None:
    url = f"{room_root.rstrip('/')}/{room_id}/reb_servo"
    manifest = build_manifest(robot_id)
    servos = manifest["data"]["servos"]
    lease_hz = default_hz
    lease_until = 0.0
    target_pose = {"yaw": 0.0, "pitch": 0.0, "roll": 0.0, "until": 0.0}
    angles = [float(s["neutral"]) for s in servos]
    seq = 0
    t0 = time.monotonic()

    print(f"[mock-servo] connecting {url} robot_id={robot_id}")
    async with connect(url, open_timeout=5) as ws:
        welcome = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if welcome.get("type") != "WELCOME" or welcome.get("ok") is not True:
            raise RuntimeError(f"unexpected WELCOME: {welcome}")
        await ws.send(json.dumps({"type": "SUBSCRIBE", "data": {"types": ["*"]}}))
        ack = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        print(f"[mock-servo] subscribed ack={ack.get('data')}")

        await ws.send(json.dumps(manifest))
        print(f"[mock-servo] sent manifest ({len(servos)} servos)")

        async def recv_loop() -> None:
            nonlocal lease_hz, lease_until
            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                kind = msg.get("type")
                data = msg.get("data") if isinstance(msg.get("data"), dict) else msg
                rid = data.get("robot_id")
                if rid and rid != robot_id:
                    continue
                if kind == "robot.actuators.query":
                    await ws.send(json.dumps(build_manifest(robot_id)))
                    print("[mock-servo] re-sent manifest on query")
                elif kind == "robot.actuators.telemetry_set":
                    hz = float(data.get("hz", default_hz))
                    ttl_s = float(data.get("ttl_s", 60))
                    lease_hz = _clamp(hz, 0.0, 20.0)
                    lease_until = time.monotonic() + _clamp(ttl_s, 5.0, 300.0)
                    print(f"[mock-servo] telemetry lease hz={lease_hz:.1f} ttl={ttl_s:.0f}s")
                elif kind == "head.pose.target":
                    head = data.get("head") if isinstance(data.get("head"), dict) else {}
                    if isinstance(head.get("yaw_deg"), (int, float)):
                        target_pose["yaw"] = float(head["yaw_deg"])
                    if isinstance(head.get("pitch_deg"), (int, float)):
                        target_pose["pitch"] = float(head["pitch_deg"])
                    if isinstance(head.get("roll_deg"), (int, float)):
                        target_pose["roll"] = float(head["roll_deg"])
                    ttl_ms = float(data.get("ttl_ms", 1500))
                    target_pose["until"] = time.monotonic() + ttl_ms / 1000.0

        async def send_loop() -> None:
            nonlocal seq
            last_step = time.monotonic()
            while True:
                now = time.monotonic()
                hz = lease_hz if now < lease_until else default_hz
                if hz <= 0:
                    await asyncio.sleep(0.25)
                    continue
                dt = max(0.01, min(0.2, now - last_step))
                last_step = now
                t = now - t0
                if now < target_pose["until"]:
                    yaw, pitch, roll = target_pose["yaw"], target_pose["pitch"], target_pose["roll"]
                    neck_owner = "head.pose.target"
                else:
                    yaw = 18.0 * math.sin(t * 0.55)
                    pitch = 9.0 * math.sin(t * 0.8 + 0.4)
                    roll = 6.0 * math.sin(t * 0.45)
                    neck_owner = "idle_patrol"
                jaw = max(0.0, 0.45 * math.sin(t * 3.2))
                blink = 1.0 if (t % 4.2) < 0.14 else 0.0
                smile = 0.35 + 0.25 * math.sin(t * 0.7)

                desired = {
                    "neck_yaw_m": 90.0 + yaw,
                    "neck_pitch_l": 90.0 + pitch - roll * 0.65,
                    "neck_pitch_r": 90.0 - pitch - roll * 0.65,
                    "eye_l_h": 90.0 + 10.0 * math.sin(t * 1.1),
                    "eye_r_h": 90.0 + 10.0 * math.sin(t * 1.1),
                    "eyelid_lu": 60.0 + (1.0 - blink) * 40.0,
                    "eyelid_ld": 90.0 - blink * 12.0,
                    "eyelid_ru": 120.0 - (1.0 - blink) * 40.0,
                    "eyelid_rd": 90.0 + blink * 12.0,
                    "brow_inner_l": 90.0 + 6.0 * math.sin(t * 0.9),
                    "brow_inner_r": 90.0 - 6.0 * math.sin(t * 0.9),
                    "jaw_l": 90.0 - jaw * 14.0,
                    "jaw_r": 90.0 + jaw * 14.0,
                    "corner_l": 90.0 + smile * 14.0,
                    "corner_r": 90.0 - smile * 14.0,
                    "lip_um": 90.0 - jaw * 10.0,
                    "lip_lm": 90.0 + jaw * 8.0,
                }
                clamped: list[str] = []
                alpha = 1.0 - math.exp(-dt * 10.0)
                for idx, spec in enumerate(servos):
                    raw_val = desired.get(spec["key"], float(spec["neutral"]))
                    lo, hi, neu = float(spec["min"]), float(spec["max"]), float(spec["neutral"])
                    bounded = _clamp(raw_val, lo, hi)
                    angles[idx] = _clamp(angles[idx] + (bounded - angles[idx]) * alpha, lo, hi)
                    low_active = (neu - lo) > 0.5
                    high_active = (hi - neu) > 0.5
                    hit_stop = (low_active and angles[idx] <= lo + 0.25) or (high_active and angles[idx] >= hi - 0.25)
                    if abs(raw_val - bounded) > 0.2 or hit_stop:
                        clamped.append(spec["key"])

                seq += 1
                state_msg = {
                    "type": "robot.actuators.state",
                    "ts": int(time.time() * 1000),
                    "data": {
                        "schema_version": 1,
                        "robot_id": robot_id,
                        "seq": seq,
                        "feedback_mode": "commanded_shadow",
                        "active_owner": {
                            "neck": neck_owner,
                            "eyes": "idle_patrol",
                            "eyelid": "local_blink",
                            "brow": "idle",
                            "mouth": "face_frames" if jaw > 0.08 else "idle",
                        },
                        "joints": {
                            "neck_yaw": round(angles[0] - 90.0, 1),
                            "neck_pitch": round(((angles[1] - 90.0) - (angles[2] - 90.0)) * 0.5, 1),
                            "neck_roll": round(-((angles[1] - 90.0) + (angles[2] - 90.0)) / 1.3, 1),
                            "eye_x": round((angles[3] - 90.0) / 20.0, 3),
                            "eye_y": 0.0,
                            "eyelid_l": round((angles[5] - 60.0) / 50.0, 3),
                            "eyelid_r": round((120.0 - angles[7]) / 50.0, 3),
                            "brow_l": round((angles[9] - 90.0) / 15.0, 3),
                            "brow_r": round((90.0 - angles[10]) / 15.0, 3),
                            "jaw_open": round((90.0 - angles[11]) / 14.0, 3),
                            "mouth_smile": round(((angles[13] - 90.0) + (90.0 - angles[14])) / 36.0, 3),
                        },
                        "servo_angles": [round(a, 1) for a in angles],
                        "clamped": clamped,
                    },
                }
                await ws.send(json.dumps(state_msg))
                await asyncio.sleep(1.0 / hz)

        await asyncio.gather(recv_loop(), send_loop())


def main() -> None:
    parser = argparse.ArgumentParser(description="模拟嵌入式在 reb_servo 上报舵机自描述清单与实时遥测")
    parser.add_argument("--room-root", default=DEFAULT_ROOM_ROOT, help="Room WebSocket 根地址")
    parser.add_argument("--room", default="facetest", help="目标 Room（默认私有测试房间 facetest）")
    parser.add_argument("--robot", default="annie-test", help="robot_id（如 annie-a / annie-b / annie-test）")
    parser.add_argument("--hz", type=float, default=15.0, help="默认上报频率 Hz（默认 15）")
    args = parser.parse_args()
    try:
        asyncio.run(run_mock(args.room_root, args.room, args.robot, args.hz))
    except KeyboardInterrupt:
        print("\n[mock-servo] stopped")


if __name__ == "__main__":
    main()
