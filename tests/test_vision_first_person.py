"""12-08: what she looked at is said as her own eyes saw it; a blur is her sight blocked."""

from annie_runtime import realtime


def test_a_fresh_view_is_her_own_eyes_and_a_blur_is_her_sight_blocked():
    record = "画面前景有一个模糊的白色物体挡住了一部分视线，后面是办公区，右侧站着两个人。"
    hint = realtime.fresh_view_hint(record)
    assert record in hint
    assert "你自己的眼睛" in hint and "我看到" in hint
    assert "“画面、前景、镜头、图像”这类词不出口" in hint
    assert "挡在你眼睛前面" in hint and "被挡住的地方不说看到了什么" in hint
    assert "最显眼的一两样" in hint and "不要一样样列出来" in hint
    assert "挑一个记录里真有的细节" in hint


def test_where_she_turned_to_look_is_named():
    assert "转向左边后刚看到的" in realtime.fresh_view_hint("左边是一面白墙。", "look_left")
    assert "（刚看到的" in realtime.fresh_view_hint("一面白墙。")


def test_fresh_view_converts_second_person_and_carries_active_style():
    record = "画面有点模糊，左右两边各站着一个人，左边穿深蓝色羽绒服，右边穿棕色上衣抱着胳膊。"
    hint = realtime.fresh_view_hint(record, style_label="机灵")
    assert "你们/你们俩" in hint and "别说“这画面”" in hint
    assert "「机灵」性格" in hint
    assert "远处模糊人影" in hint and "看着挺有意思的" in hint
    scene = realtime.visual_instructions("base", "【眼前画面，2人】一位朋友（左）。另一位朋友（右）。")
    assert "直接称“你”或“你们”" in scene and "主体、动作或位置" not in scene
