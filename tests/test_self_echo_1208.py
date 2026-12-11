"""12-08 10:33: her own voice came back across two replies and was answered as a user turn."""

import pytest
from annie_runtime.self_echo import sounds_like_her

FOREHEAD = "哟，这一下碰得挺轻嘛，是想试试我额头硬不硬？"
GAS = "哎，这味儿来得突然，我鼻子都跟着动了动，可惜分不清是香是臭。"


@pytest.mark.parametrize("heard", ["额头印，哎，这。", "哎嘛只想试试我", "红马是想试试我。"])
def test_her_words_heard_back_across_two_replies(heard):
    assert sounds_like_her(heard, FOREHEAD + GAS)


@pytest.mark.parametrize("heard, said", [
    ("切换温柔。", "夸你？你配吗？不过看你这张脸，勉强算个能看的玩意儿，脑子嘛……估计也就比核桃仁大点儿，但好歹没全锈住。"),
    ("你能夸我两句吗？", "滚犊子，老子又不是你养的宠物，还“过来”？有本事你自己挪过来啊！"),
    ("切换毒蛇。", "眼前有个办公区域，左边有个人穿着棕色条纹上衣，正对着块显示蓝色界面的大屏幕。"),
    ("你能用英语做一下自我介绍吗？", "哎呀，你瞧这人，长得真俊，精神头也足，一看就是个实在人，办事肯定利索得很！"),
    ("你能用四川话介绍一下北京有什么好玩的地方吗？", "Hello! I'm Xiao Anni. Nice to meet you!"),
    ("你看看眼前有什么东西？", "北京好玩的地方多得很嘛！故宫、长城、颐和园，都是巴适得板的老景点。"),
    ("你能用陕西话夸一下眼前这个人吗？", "北京今天阴天，气温零下1度，北风不大，出门记得多穿点，别冻着啦！"),
])
def test_people_talking_over_her_are_not_her_echo(heard, said):
    assert not sounds_like_her(heard, said)


def test_echo_delta_resumes_held_playback_once_and_interrupted_lines_count(tmp_path):
    import time

    from tests.test_demo_issues_1021 import Playing, live

    class InterruptiblePlaying(Playing):
        def __init__(self):
            super().__init__()
            self.cancelled = []

        async def cancel(self, reason):
            self.cancelled.append(reason)
            self.turn_id = None

    async def body(client):
        client._create_turn("额头事件")
        client.text = FOREHEAD
        client._finish("cancelled", cancel_source="barge_in")
        client._create_turn("气味事件")
        client.text = GAS
        client._finish("completed")
        client.speech = InterruptiblePlaying()
        assert client._is_self_echo("额头印，哎，这。")
        g = client.robot.generation
        await client.handle({"type": "conversation.item.input_audio_transcription.delta",
                             "item_id": "echo-1", "text": "哎嘛只想试试我", "stash": ""}, g)
        await client.handle({"type": "conversation.item.input_audio_transcription.delta",
                             "item_id": "echo-1", "text": "哎嘛只想试试我", "stash": ""}, g)
        assert client.speech.controls == ["resume"] and client.speech.cancelled == []
        # Real speech over her voice does not resume playback; it confirms barge-in.
        client.speech = InterruptiblePlaying()
        client._candidate_confirmed = False
        await client.handle({"type": "conversation.item.input_audio_transcription.delta",
                             "item_id": "user-2", "text": "切换温柔", "stash": ""}, g)
        assert client.speech.controls == [] and client.speech.cancelled == ["stable_asr_prefix"]
        # Stale lines older than ECHO_LINES_SECONDS are ignored.
        client._her_lines.clear()
        client._last_reply_text = ""
        client._her_lines.append((time.monotonic() - 30, FOREHEAD))
        assert not client._is_self_echo("哎嘛只想试试我")

    live(tmp_path, body)
