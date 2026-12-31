"""Vision V3 behind her camera: she tells it every sentence, and what the picture answers she knows
before it is her turn (12-31). Messages are shaped as in docs/PROTOCOL_V3.md of robot_vision_v3,
branch claude/practical-allen-7sw22h (0f83d5f). A scripted V3 and writer, no network."""

import asyncio
import base64
import contextlib
import json
import shutil
import ssl
import subprocess
import time

import annie_adapters.vision_v3 as v3_module
import annie_runtime.eyes as eyes_module
import annie_runtime.mouth as mouth_module
import pytest
import tomllib
from annie_adapters.vision_v3 import V3Faces, VisionV3Client
from annie_runtime.__main__ import vision_v3_clients
from annie_runtime.eyes import Eyes, answer_in, feeling, view_people, where
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response

from tests.test_mouth import answer, created, draft, final, started, stopped
from tests.test_speaking_model import CONFIG_ROOT, events, live, until

CANNED = "很高兴为您服务，请问有什么可以帮您的吗？"
PERSON = {"person_id": "person_1", "name": None, "label": "中间的人", "identity_state": "unknown",
          "face_box": {"x1": 579, "y1": 146, "x2": 701, "y2": 280}, "body_box": None, "distance_m": 1.25,
          "facing_robot": True, "lip_speaking": False, "is_waving": False, "held_objects": ["cup"],
          "liveness_ok": True}
SCENE = "中间穿黑衣服的人坐在桌前，右手举着一个浅蓝色陶瓷杯。背景是书架。"


def gaze(*people, target="person_1"):
    return {"type": "vision.gaze_target", "robot_id": "a", "frame_id": 7, "target_person_id": target,
            "frame_width": 1280, "frame_height": 720, "people": list(people) or [PERSON]}


def look(utterance_id=None, says="", **more):
    return {"type": "vision.feedback", "robot_id": "a", "trigger": "asr" if utterance_id else "heartbeat",
            "status": "ok", "utterance_id": utterance_id, "semantic_answer": says, "scene_summary": SCENE,
            "active_speaker": PERSON, "emotion": "neutral", "person_emotions": {"person_1": "neutral"}, **more}


class FakeV3:
    """The client as Eyes and the runtime use it."""

    def __init__(self):
        self.on_people = self.on_look = None
        self.there, self.connected = True, True
        self.told, self.asked, self.result = [], [], {"ok": False, "error": "timeout"}

    def start(self):
        pass

    async def close(self):
        self.connected = False

    def visible(self):
        return self.there

    def snapshot(self):
        return {"connected": self.connected, "visible": self.there, "messages": 0, "error": None}

    async def tell(self, text, utterance_id, **fields):
        self.told.append((text, utterance_id, fields))
        return True

    async def direct(self, action, *, seconds, **fields):
        self.asked.append((action, fields))
        return self.result


def seeing(tmp_path, body, **options):
    v3 = FakeV3()

    async def run(client, provider, writer):
        await body(client, provider, writer, v3)
    live(tmp_path, run, vision_v3={"a": v3}, **options)


# ---- she looks while they speak ------------------------------------------------------------------
def test_what_the_picture_answers_is_known_before_it_is_her_turn(tmp_path):
    async def body(client, provider, writer, v3):
        writer.answers["手里拿的什么"] = "【好奇：啥东西】你拿的啥呀？"
        put = provider.inbound.put_nowait
        put(started("i1"))
        put(draft("i1", "你看我手里拿的什么"))
        put(stopped("i1"))
        await until(lambda: v3.told)
        assert not set(client.eyes.run) & set("#-")
        text, utterance, fields = v3.told[0]
        assert text == "你看我手里拿的什么" and fields["started_ago_ms"] >= 0 and fields["ended_ago_ms"] == 0
        assert "浅蓝色" not in writer.asked[-1][0]["content"]
        writer.answers["手里拿的什么"] = "【得意：看清了】浅蓝色的杯子呀，挺好看。"
        v3.on_look(look(utterance, "杯子是浅蓝色的，杯身有白色条纹。"))
        for event in (created("r1"), *answer("r1", CANNED), final("i1", "你看我手里拿的什么？")):
            put(event)
        await until(lambda: events(client, "turn.done"))
        assert events(client, "turn.done")[-1]["text"] == "浅蓝色的杯子呀，挺好看。"
        assert "【刚看清的】" in writer.asked[-1][0]["content"] and "白色条纹" in writer.asked[-1][0]["content"]
        assert len(v3.told) == 1, "the final transcript says the same: one look"
        assert events(client, "vision.answer")[-1]["in_time"] is True
        assert client.snapshot()["speaking_model"]["looked"] == 1
    seeing(tmp_path, body)


def test_small_talk_costs_neither_a_second_thought_nor_a_wait(tmp_path):
    async def body(client, provider, writer, v3):
        writer.answers["三碗饭"] = "【惊讶：真能吃】三碗？你也不怕撑着。"
        put = provider.inbound.put_nowait
        for event in (started("i1"), draft("i1", "我中午吃了三碗饭"), stopped("i1"), created("r1"),
                      *answer("r1", CANNED), final("i1", "我中午吃了三碗饭。")):
            put(event)
        began = time.monotonic()
        await until(lambda: events(client, "turn.done"))  # the look is still under way
        assert time.monotonic() - began < mouth_module.LOOK_WAIT_S / 2
        asked = len(writer.asked)
        v3.on_look(look(v3.told[0][1]))
        await asyncio.sleep(.02)
        assert len(writer.asked) == asked and not events(client, "vision.answer")
    seeing(tmp_path, body)


@pytest.mark.parametrize("comes", [True, False])
def test_asked_about_something_in_front_of_her_she_waits_a_moment_for_the_look(tmp_path, monkeypatch, comes):
    monkeypatch.setattr(mouth_module, "LOOK_WAIT_S", .15)

    async def body(client, provider, writer, v3):
        writer.answers["这个好看吗"] = "【好奇：哪个】哪个呀？"
        put = provider.inbound.put_nowait
        for event in (started("i1"), draft("i1", "那这个好看吗"), stopped("i1"), created("r1"),
                      *answer("r1", CANNED), final("i1", "那这个好看吗？")):
            put(event)
        await asyncio.sleep(.06)
        assert not client.text, "ready, but the camera is still looking"
        if comes:
            writer.answers["这个好看吗"] = "【开心：好看】好看，红的衬你。"
            v3.on_look(look(v3.told[0][1], "手里是一条红围巾。"))
        await until(lambda: events(client, "turn.done"))
        assert events(client, "turn.done")[-1]["text"] == ("好看，红的衬你。" if comes else "哪个呀？")
    seeing(tmp_path, body)


def test_other_words_after_all_are_looked_at_again_and_only_the_last_answer_counts(tmp_path):
    async def body(client, provider, writer, v3):
        put = provider.inbound.put_nowait
        client.eyes.hear("你看我", "i1")
        client.eyes.hear("你看我", "i1")
        client.eyes.hear("你看我呀", "i1")  # nothing new in that
        client.eyes.hear("你看我这双鞋", "i1")
        await asyncio.sleep(.01)
        assert [text for text, *_ in v3.told] == ["你看我", "你看我这双鞋"]
        v3.on_look({"status": "skipped", "utterance_id": v3.told[0][1]})
        assert client.eyes.looking("i1") and not events(client, "vision.answer")
        v3.on_look(look(v3.told[1][1], "白色运动鞋。"))
        assert not client.eyes.looking("i1") and "白色运动鞋" in client._fresh_view_fact()
        # They go on to something the picture has no part in: what she saw is no longer the topic.
        client.eyes.hear("我昨天没睡好", "i2")
        await asyncio.sleep(.01)
        v3.on_look(look(v3.told[2][1]))
        assert client._fresh_view_fact() == ""
        assert put is not None
    seeing(tmp_path, body)


# ---- what is in front of her ---------------------------------------------------------------------
def test_who_is_there_what_it_looks_like_and_how_they_seem(tmp_path):
    async def body(client, provider, writer, v3):
        for second in range(5):
            client.eyes.viewed_at = -1e9
            v3.on_look(look(emotion="tired", emotion_intensity="subtle"))
            v3.on_people(gaze(PERSON, {**PERSON, "person_id": "person_2", "name": "小明", "label": "小明",
                                       "identity_state": "identified", "facing_robot": False, "is_waving": True,
                                       "distance_m": 2.4, "face_box": {"x1": 1000, "y1": 90, "x2": 1100, "y2": 200}},
                              {**PERSON, "person_id": "person_3", "liveness_ok": False}))
        seen = client.saying_prompt(False, "你好")
        assert "你正看着一位客人（正前方，就在面前）：看着你，看着有点累" in seen  # “朋友” made her greet strangers as friends
        assert "小明（右边，隔着几步）：在朝你挥手，没看着你" in seen
        assert "画面：中间穿黑衣服的人坐在桌前" in seen and "2人" not in seen and "cup" not in seen
        assert client.robot_runtime.room_monitors["a"].people_view()["names"] == ["小明"]
        row = client.robot_runtime.idle.rows["a"]
        assert row["presence_at"] is None  # two of them: whom she would be talking to is not clear
        client.eyes.viewed_at = -1e9
        v3.on_people(gaze(PERSON, {**PERSON, "person_id": "person_4", "distance_m": 5}))
        assert row["presence_subject_id"] == "person_1"  # one is with her, the other only passes: she may speak up
        v3.there = False  # V3 went away: she does not go on seeing them
        assert "黑衣服" not in client.saying_prompt(False, "你好")
        assert client.robot_runtime.health()["vision_v3"]["a"]["visible"] is False
    seeing(tmp_path, body)


def test_what_a_look_showed_is_in_front_of_her_at_once_and_not_called_unclear(tmp_path):
    unclear = "没写到的颜色、样子就是没看清"

    async def body(client, provider, writer, v3):
        v3.on_people(gaze())
        asks = "你看我手里拿的什么颜色的杯子"
        before = client.saying_prompt(False, asks)
        assert "黑衣服" not in before and unclear in before
        client.on_words(asks, "i1")
        await until(lambda: v3.told)
        v3.on_look(look(v3.told[0][1], "你手里拿的是一个浅蓝色陶瓷杯。"))  # no second to wait for the next view
        after = client.saying_prompt(False, asks)
        assert "【刚看清的】" in after and "黑衣服" in after and unclear not in after
        # Whoever is asked about has left: that the picture does not show him is no answer.
        assert "【刚看清的】" not in client.saying_prompt(False, "刚才那个穿西装的跟你说啥了")
    seeing(tmp_path, body)


def test_what_just_happened_is_mentioned_for_a_while_and_an_old_scene_is_not():
    now, views = [100.0], []
    v3 = FakeV3()
    eyes = Eyes("a", v3, on_view=views.append, on_looked=lambda *_: None, clock=lambda: now[0])
    v3.on_look(look(says="中间的人举起一个蓝色杯子。", trigger="scene_change"))
    v3.on_people(gaze())
    v3.on_people(gaze())  # ten a second arrive, one is passed on
    assert len(views) == 1 and views[0]["scene"] == SCENE and views[0]["change"].startswith("中间的人举起")
    now[0] += eyes_module.CHANGE_SECONDS
    v3.on_people(gaze())
    assert views[-1]["change"] == "" and views[-1]["scene"] == SCENE
    now[0] += eyes_module.SCENE_SECONDS
    v3.on_people(gaze())
    assert views[-1]["scene"] == ""
    v3.on_look(look(people=[PERSON]))
    now[0] += 1
    v3.on_people(gaze({**PERSON, "person_id": "person_9"}))
    assert views[-1]["scene"] == ""  # somebody else stands there: those words were about the last one
    now[0] += 1
    v3.on_people(gaze())
    assert views[-1]["scene"] == SCENE
    now[0] += 1
    v3.on_people({**gaze(), "people": []})
    assert views[-1]["scene"] == "" and views[-1]["observations"]["people"] == []  # they have left


def test_the_words_for_places_and_feelings():
    assert where({"face_box": {"x1": 0, "x2": 200}, "distance_m": .4}, 1280) == "左边，凑得很近"
    assert where({"body_box": {"x1": 1100, "x2": 1280}, "distance_m": 6}, 1280) == "右边，离得远"
    assert where({}, 1280) is None and where({"face_box": {"x1": 0, "x2": 9}}, 0) is None
    assert feeling("happy", "strong") == "看着很开心" and feeling("happy") == "看着开心"
    assert feeling("focused", "strong") == "正专心忙自己的"
    assert feeling("neutral") is feeling(None) is feeling("angry") is None
    assert view_people({"people": [None, "x"]}, {}) == []


def test_only_what_was_seen_counts_as_an_answer():
    assert answer_in(look(says="杯子是浅蓝色的。"), "你看我手里拿的什么？") == "杯子是浅蓝色的。"
    assert answer_in(look(says="好喝，你要不要来一口？"), "好喝，你要不要来一口？") == ""
    assert answer_in(look(says="我是机器人，不是真人哦。"), "你是真人假人啊？") == ""
    assert answer_in(look(says="机器人不会唱歌，它正拉着一个红色气球。", scene_summary="女孩拿着红色气球。"), "你会唱歌吗？") == ""
    # Nothing in the picture bears it out: chat, not sight. Here she went on to invent a smell.
    assert answer_in(look(says="不是奶茶的味儿，是你本人比奶茶甜多了。"), "是不是我奶茶的味儿？") == ""
    assert answer_in(look(says="这位举着杯子的人头发都湿了。"), "外面下大雨了。") == "这位举着杯子的人头发都湿了。"
    assert answer_in(look(says="没有戴眼镜的人。"), "有戴眼镜的人吗？") == "没有戴眼镜的人。"  # asked, and not there
    assert answer_in(None, "你好") == answer_in({}, "") == ""


# ---- a question she has to look for --------------------------------------------------------------
def test_a_question_uses_the_look_at_that_sentence_and_asks_only_without_one():
    async def run():
        v3 = FakeV3()
        eyes = Eyes("a", v3, on_view=lambda _: None, on_looked=lambda *_: None)
        eyes.hear("你看到了什么", "i1")
        await asyncio.sleep(0)
        waiting = asyncio.ensure_future(eyes.ask("你看到了什么？", fresh_frame=False, seconds=1))
        await asyncio.sleep(.01)
        v3.on_look(look(v3.told[0][1], "一个人坐着。"))
        assert await waiting == {"status": "ok", "description": "一个人坐着。 " + SCENE,
                                 "route": "v3", "model": "vision-v3"}
        assert not v3.asked
        v3.result = {"ok": True, "feedback": look(says="左边是一面白墙。", trigger="directive")}
        before = eyes.scene
        got = await eyes.ask("你看看左边有什么", fresh_frame=True, seconds=1)  # her head has just turned
        assert got["description"].startswith("左边是一面白墙。") and eyes.scene is before
        assert v3.asked == [("ask_vision", {"question": "你看看左边有什么", "fresh_frame": True})]
        v3.result = {"ok": False, "error": "no_frame"}
        assert await eyes.ask("右边呢", fresh_frame=False, seconds=1) == {"status": "failed", "error": "no_frame"}
        eyes.hear("这是什么", "i2")
        assert await eyes.ask("这是什么", fresh_frame=False, seconds=.02) == {"status": "timeout"}
        await eyes.close()
    asyncio.run(run())


def test_without_a_picture_nothing_is_told_and_nobody_waits(tmp_path):
    async def body(client, provider, writer, v3):
        v3.there = False
        writer.answers["这是什么"] = "【无奈：看不见】我这会儿看不见。"
        for event in (started("i1"), draft("i1", "这是什么"), stopped("i1"), created("r1"),
                      *answer("r1", CANNED), final("i1", "这是什么？")):
            provider.inbound.put_nowait(event)
        await until(lambda: events(client, "turn.done"))
        assert not v3.told and events(client, "turn.done")[-1]["text"] == "我这会儿看不见。"
    seeing(tmp_path, body)


# ---- the wire ------------------------------------------------------------------------------------
def test_the_wire_as_v3_speaks_it():
    async def run():
        requests, received = [], []

        async def service(socket):
            requests.append((socket.request.path, socket.request.headers.get("Authorization")))
            for message in ("not json", json.dumps([1]), json.dumps({"type": "session_state", "robot_id": "a"}),
                            json.dumps({"type": "gaze_target", "robot_id": "other", "gaze_target": gaze()}),
                            json.dumps({"type": "gaze_target", "robot_id": "a", "gaze_target": gaze()})):
                await socket.send(message)
            async for raw in socket:
                message = json.loads(raw)
                received.append(message)
                payload = message["payload"]
                if message["type"] == "asr":
                    if payload["text"] == "嗯":
                        await socket.send(json.dumps({"type": "asr_ack", "robot_id": "a", "triggered": False,
                                                      "utterance_id": payload["utterance_id"]}))
                    else:
                        await socket.send(json.dumps({"type": "vision_feedback", "robot_id": "a", "source": "asr",
                                                      "feedback": look(payload["utterance_id"], "蓝色杯子。")}))
                elif payload["action"] == "ask_vision":
                    await socket.send(json.dumps({"type": "directive_result", "robot_id": "a", "result": {
                        "ok": True, "request_id": payload["request_id"], "feedback": look(says="白墙。")}}))
                elif payload["action"] == "look_at":
                    await socket.send(json.dumps({"type": "error", "code": "directive_error", "detail": "x",
                                                  "request_id": payload["request_id"]}))

        async with serve(service, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            people, looks = [], []
            v3 = VisionV3Client(f"http://127.0.0.1:{port}/", "a", token="t0ken", retry_seconds=(.01,))
            v3.on_people, v3.on_look = people.append, looks.append
            assert not await v3.tell("早", "u0") and (await v3.direct("ask_vision", seconds=1))["error"] == "unreachable"
            v3.start()
            await until(lambda: people)
            assert requests == [("/ws/v3/brain/a?gaze_hz=4", "Bearer t0ken")] and v3.visible()
            assert await v3.tell("这是什么", "u1", started_ago_ms=900, ended_ago_ms=0, speaker="小明")
            assert await v3.tell("嗯", "u2")
            await until(lambda: len(looks) == 2)
            assert looks[0]["semantic_answer"] == "蓝色杯子。" and looks[1] == {"status": "skipped", "utterance_id": "u2"}
            assert received[0] == {"type": "asr", "payload": {
                "robot_id": "a", "utterance_id": "u1", "text": "这是什么", "is_final": True,
                "speech_started_ago_ms": 900, "speech_ended_ago_ms": 0, "speaker_name": "小明"}}
            assert (await v3.direct("ask_vision", seconds=1, question="左边"))["feedback"]["semantic_answer"] == "白墙。"
            assert await v3.direct("look_at", seconds=1) == {"ok": False, "error": "directive_error"}
            assert (await v3.direct("release_gaze", seconds=.02))["error"] == "timeout" and not v3.waiting
            for socket in tuple(server.connections):
                await socket.close()
            await until(lambda: len(requests) == 2 and v3.connected)
            await v3.close()
            assert not v3.connected
    asyncio.run(run())


def test_a_robot_v3_does_not_know_is_not_asked_for_every_second():
    async def run():
        tries = []

        def refuse(connection, request):
            tries.append(request.path)
            return Response(404, "Not Found", Headers({"Content-Length": "0"}), b"")

        async with serve(lambda socket: socket.wait_closed(), "127.0.0.1", 0, process_request=refuse) as server:
            v3 = VisionV3Client(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", "nobody", retry_seconds=(.01,))
            v3.start()
            await until(lambda: v3.error)
            await asyncio.sleep(.1)
            assert v3.error == "http_404" and len(tries) == 1
            await v3.close()
    asyncio.run(run())


def test_a_line_that_died_without_a_word_is_noticed_and_made_anew(monkeypatch):
    """Over the internet a router forgets the connection: nobody closes it, and nothing arrives any more."""
    monkeypatch.setattr(v3_module, "PING_SECONDS", .05)
    monkeypatch.setattr(v3_module, "PONG_SECONDS", .1)

    async def run():
        lines = []

        async def behind_the_router(reader, writer):
            line = {"dead": False}
            lines.append(line)
            there = await asyncio.open_connection("127.0.0.1", port)

            async def pass_on(source, target):
                with contextlib.suppress(OSError):
                    while data := await source.read(4096):
                        if not line["dead"]:
                            target.write(data)
            await asyncio.gather(pass_on(reader, there[1]), pass_on(there[0], writer))

        async def service(socket):
            await socket.send(json.dumps({"type": "gaze_target", "robot_id": "a", "gaze_target": gaze()}))
            await socket.wait_closed()

        async with serve(service, "127.0.0.1", 0, close_timeout=.1) as server:
            port = server.sockets[0].getsockname()[1]
            router = await asyncio.start_server(behind_the_router, "127.0.0.1", 0)
            v3 = VisionV3Client(f"ws://127.0.0.1:{router.sockets[0].getsockname()[1]}", "a", retry_seconds=(.01,))
            assert v3.snapshot()["rtt_ms"] is None
            v3.start()
            await until(lambda: v3.snapshot()["rtt_ms"])  # what the way there and back costs
            lines[0]["dead"] = True
            await until(lambda: len(lines) == 2 and v3.messages == 2, 5)  # a second goes to saying goodbye
            await v3.close()
            router.close()
    asyncio.run(run())


@pytest.mark.skipif(shutil.which("openssl") is None, reason="makes its certificates with openssl")
def test_v3_at_a_bare_address_is_known_by_its_certificate(tmp_path):
    def made(name):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                        "-days", "2", "-subj", "/CN=v3", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", tmp_path / f"{name}.key", "-out", tmp_path / f"{name}.pem"],
                       check=True, capture_output=True)
        line = base64.b64encode(ssl.PEM_cert_to_DER_cert((tmp_path / f"{name}.pem").read_text())).decode()
        return line, tmp_path / f"{name}.pem", tmp_path / f"{name}.key"

    async def run():
        (hers, *files), (other, *_rest) = made("v3"), made("somebody")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*files)
        async with serve(lambda socket: socket.wait_closed(), "127.0.0.1", 0, ssl=context) as server:
            url = f"wss://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            for certificate, error in ((hers, None), (other, "SSLCertVerificationError"), (None, "SSLCertVerificationError")):
                v3 = VisionV3Client(url, "a", token="t0ken", certificate=certificate, retry_seconds=(5,))
                v3.start()
                await until(lambda v3=v3: v3.connected or v3.error)
                assert (v3.connected, v3.error) == (error is None, error)
                await v3.close()
        for wrong_url, wrong in ((url, hers[:-9]), (url, "不是证书"), (url.replace("wss", "ws"), hers)):
            with pytest.raises(ValueError, match="ANNIE_VISION_V3_CERT"):
                VisionV3Client(wrong_url, "a", certificate=wrong)
        client = vision_v3_clients({"v3": {"enabled": True}}, {
            "ANNIE_VISION_V3_URL": url, "ANNIE_VISION_V3_CERT": f" {hers} "}, ["a"])["a"]
        trusted = client.tls["ssl"]
        assert trusted.check_hostname and trusted.cert_store_stats()["x509"] == 1  # nobody else
    asyncio.run(run())


def test_faces_are_learnt_and_forgotten_by_v3():
    async def run():
        v3 = FakeV3()
        faces = V3Faces(v3)
        v3.result = {"ok": True, "people": [{"name": "小明", "views": 10}]}
        assert [person["name"] for person in (await faces.people())["people"]] == ["小明"]
        v3.result = {"ok": True, "name": "小红", "views": 9}
        started_ = await faces.register("小红", 18)
        assert (await faces.registration(started_["face_id"]))["state"] == "progress"
        await asyncio.sleep(0)
        done = await faces.registration(started_["face_id"])
        assert (done["state"], done["saved"]) == ("completed", 9)
        v3.result = {"ok": False, "error": "face_not_clear"}
        failed = await faces.register("小红", 18)
        await asyncio.sleep(0)
        assert (await faces.registration(failed["face_id"]))["state"] == "failed"
        assert (await faces.registration("nope"))["error"] == "registration_not_found"
        assert (await faces.delete("小明")) == {"ok": False, "error": "face_not_clear"}
        assert [action for action, _ in v3.asked] == ["list_faces", "remember_face", "remember_face", "forget_face"]
        v3.connected = False
        assert (await faces.register("小红", 18))["error"] == "unreachable"
        await faces.close()
    asyncio.run(run())


# ---- switches ------------------------------------------------------------------------------------
def test_an_address_switches_it_on():
    vision = tomllib.loads((CONFIG_ROOT / "runtime_defaults.toml").read_text(encoding="utf-8"))["vision"]
    url = {"ANNIE_VISION_V3_URL": "ws://v3:8780"}
    assert vision_v3_clients(vision, {}, ["a"]) == {}
    assert vision_v3_clients(vision, {**url, "ANNIE_VISION_V3_ENABLED": "0"}, ["a"]) == {}
    both = vision_v3_clients(vision, {**url, "ANNIE_VISION_V3_TOKEN": "t"}, ["a", "b"])
    assert both["b"].url == "ws://v3:8780/ws/v3/brain/b?gaze_hz=4" and both["b"].tls == {}
    assert both["b"].headers == {"Authorization": "Bearer t"}
    assert list(vision_v3_clients(vision, {**url, "ANNIE_VISION_V3_ROBOTS": "b"}, ["a", "b"])) == ["b"]
    for wrong in ({"ANNIE_VISION_V3_URL": "192.168.1.5:8780"}, {"ANNIE_VISION_V3_URL": "ws://v3:8780/ws/v3/brain/a"},
                  {**url, "ANNIE_VISION_V3_ROBOTS": "annie-z"}):
        with pytest.raises(ValueError, match="ANNIE_VISION_V3"):
            vision_v3_clients(vision, wrong, ["a", "b"])
