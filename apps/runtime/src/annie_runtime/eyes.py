"""What one robot sees through Vision V3 (annie_adapters.vision_v3), told so that she can use it.

V3 looks once at every sentence it is given and says by itself whether the picture answers it:
`semantic_answer` stays empty for small talk. So nobody here guesses which sentences need her eyes.
The sentence goes out as soon as the person seems to have finished, while the realtime model is
still deciding whether they have: a look takes about 0.7 s, that decision 1 to 2 s, and what the
picture answers is there before it is her turn.

Who is there comes on every frame and is passed on once a second, in the shape the Room's
once-a-second view has (room_monitor): names, arrivals, greetings and face tools need no second way.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from uuid import uuid4

from annie_brain.decision_policy import look_cue
from annie_brain.saying import plain, same_words

logger = logging.getLogger(__name__)
VIEW_SECONDS = 1.0  # room_monitor smooths over messages that come once a second
SCENE_SECONDS = 20  # V3 looks again after 15 s at the latest while somebody is there
CHANGE_SECONDS = 15  # “刚刚”
NEAR_M = 3.5  # V3's own limit for somebody who is with her, not just in the picture
DESCRIPTION_CHARS = 400

_FEELINGS = {"happy": "开心", "curious": "好奇", "surprised": "惊讶", "sad": "难过", "confused": "困惑",
             "tired": "累", "annoyed": "不耐烦"}
_HOW_MUCH = {"subtle": "有点", "moderate": "挺", "strong": "很"}


@dataclass(slots=True)
class Told:
    """The last sentence V3 was given, and the look at it."""

    item_id: str
    text: str
    utterance_id: str
    look: asyncio.Future = field(repr=False)


def where(person, width):
    """“左边，就在面前”: a side of the picture is the same side of hers."""
    box = person.get("face_box") or person.get("body_box")
    side = ""
    if isinstance(box, dict) and width:
        middle = (box["x1"] + box["x2"]) / 2 / width
        side = "左边" if middle < .33 else "右边" if middle > .67 else "正前方"
    away = person.get("distance_m")
    far = ("" if type(away) not in (int, float) else "凑得很近" if away < .5 else "就在面前" if away < 1.5
           else "隔着几步" if away < 3.5 else "离得远")
    return "，".join(part for part in (side, far) if part) or None


def feeling(emotion, intensity=None):
    if emotion == "focused":
        return "正专心忙自己的"
    word = _FEELINGS.get(emotion)
    return None if word is None else f"看着{_HOW_MUCH.get(intensity, '')}{word}"


def answer_in(feedback, said=""):
    """What the picture answers, "" for the rest. Now and then V3 hands the sentence back, speaks for
    her or just chats (12-31, qwen4-35b: “你是真人假人啊？” → “我是机器人”; “是不是我奶茶的味儿？” →
    “不是，是你本人比奶茶甜”), and she took it for something she had seen. So unless they ask about
    something in view, the answer has to name something its own description of the picture has too."""
    answer = str((feedback or {}).get("semantic_answer") or "").strip()
    if not answer or _SPEAKS_FOR_HER.match(answer) or said and same_words(answer, said):
        return ""
    seen = _pairs(answer) & _pairs(feedback.get("scene_summary")) - _pairs(said) - _HERSELF
    return answer if not said or look_cue(said) or seen else ""


def _pairs(text):
    words = plain(str(text or ""))
    return {words[i:i + 2] for i in range(len(words) - 1)}


_HERSELF = _pairs("机器人画面镜头看着正在一个")
_SPEAKS_FOR_HER = re.compile(r"(?:是的|不是|对|没有|因为|所以|其实)?[，,]?(?:我|小安妮|(?:这台|这个)?机器人)")


def view_people(gaze, feelings):
    """V3's people as observation rows (room_monitor.observation_people). A photo is nobody."""
    rows = []
    for person in gaze.get("people") or ():
        if not isinstance(person, dict) or person.get("liveness_ok") is False:
            continue
        known = person.get("identity_state") == "identified" and bool(person.get("name"))
        doing = ["正在说话" if person.get("lip_speaking") else "",
                 "在朝你挥手" if person.get("is_waving") else "",
                 "看着你" if person.get("facing_robot") else "没看着你"]
        rows.append({"subject_id": person.get("person_id"), "label": person.get("label"),
                     "known": known, "name": person.get("name") if known else None,
                     "is_gaze_target": person.get("person_id") == gaze.get("target_person_id"),
                     "position": {"text": where(person, gaze.get("frame_width"))},
                     "action": "，".join(part for part in doing if part),
                     "feeling": feelings.get(person.get("person_id"))})
    return rows


class Eyes:
    """on_view(message) gets the view once a second; on_looked(item_id, answer) is told when the look
    at a sentence is over, with what the picture answers, or None."""

    def __init__(self, robot_id, v3, *, on_view, on_looked, clock=time.monotonic):
        self.robot_id, self.v3, self.clock = robot_id, v3, clock
        self.on_view, self.on_looked = on_view, on_looked
        v3.on_people, v3.on_look = self._people, self._look
        self.told = None
        self.run, self.count = uuid4().hex[:8], 0  # V3 looks once per utterance_id, also after a restart here
        self.scene = None  # (at, text, who was in it): the whole picture in words
        self.change = None  # (at, text): what just happened in it
        self.feelings = {}
        self.gaze, self.viewed_at = None, -1e9
        self.tasks = set()
        self.stats = {"told": 0, "answered": 0, "nothing": 0, "failed": 0, "last_look_ms": None}

    def visible(self):
        return self.v3.visible()

    def snapshot(self):
        return {**self.v3.snapshot(), **self.stats}

    # ---- what is said ---------------------------------------------------------------------------
    def hear(self, text, item_id, *, started_at=None, speaker=None, confidence=None):
        """A sentence that seems finished. The same words again, or with 呢 at the end, are no news."""
        told = self.told
        if (not self.v3.visible() or not text.strip() or told is not None and told.item_id == item_id
                and same_words(told.text, text)):
            return
        self.count += 1
        self.stats["told"] += 1
        started = self.clock()
        look = asyncio.get_running_loop().create_future()
        look.add_done_callback(lambda _done: self.stats.update(
            last_look_ms=round((self.clock() - started) * 1000)))
        self.told = Told(item_id, text, f"{item_id}#{self.run}-{self.count}", look)
        if told is not None and not told.look.done():  # V3 gives it up for the newer one
            told.look.set_result(None)
            if told.item_id != item_id:
                self.on_looked(told.item_id, None)
        told = self.told
        self._later(self._tell(told, None if started_at is None else max(0, round((started - started_at) * 1000)),
                               speaker, confidence))

    async def _tell(self, told, started_ago_ms, speaker, confidence):
        # “说完” means what a recogniser reports, 0.7 s after the voice; for V3 that is now at the earliest.
        if not await self.v3.tell(told.text, told.utterance_id, started_ago_ms=started_ago_ms,
                                  ended_ago_ms=None if started_ago_ms is None else 0,
                                  speaker=speaker, speaker_confidence=confidence) and self.told is told:
            self._over(None)

    def looking(self, item_id):
        """The look at this sentence is still under way."""
        return self.told is not None and self.told.item_id == item_id and not self.told.look.done()

    async def ask(self, question, *, fresh_frame, seconds):
        """A question she has to look for: the look at that very sentence if there is one, else another.

        Answers as annie_runtime.vision_intent does: status ok with a description, or failed."""
        until, told, seen = self.clock() + seconds, self.told, None
        if not fresh_frame and told is not None and same_words(told.text, question):
            try:
                seen = await asyncio.wait_for(asyncio.shield(told.look), seconds)
            except TimeoutError:
                return {"status": "timeout"}
        if seen is None:
            result = await self.v3.direct("ask_vision", seconds=max(.1, until - self.clock()),
                                          question=question, fresh_frame=fresh_frame)
            seen = result.get("feedback") if result.get("ok") else None
            if not isinstance(seen, dict):
                error = result.get("error") or "unknown"
                return {"status": "timeout"} if error == "timeout" else {"status": "failed", "error": error}
            if not fresh_frame:  # after a turn of the head it is not what is in front of her
                self._remember(seen)
        text = " ".join(part for part in (answer_in(seen, question),
                                          str(seen.get("scene_summary") or "").strip()) if part)
        if not text:
            return {"status": "failed", "error": "empty_description"}
        return {"status": "ok", "description": text[:DESCRIPTION_CHARS], "route": "v3", "model": "vision-v3"}

    def _over(self, feedback):
        """The look at the last sentence is over; None: nothing came of it."""
        told = self.told
        if told is None or told.look.done():
            return
        told.look.set_result(feedback)
        answer = answer_in(feedback, told.text)
        self.stats["answered" if answer else "nothing" if feedback else "failed"] += 1
        self.on_looked(told.item_id, answer or None)

    # ---- what is seen ---------------------------------------------------------------------------
    def _look(self, feedback):
        ok = feedback.get("status") == "ok"
        if ok:
            self._remember(feedback)
            if self.gaze is not None:  # she answers with it now, not a second later
                self._people(self.gaze, at_once=True)
        if self.told is not None and feedback.get("utterance_id") == self.told.utterance_id:
            self._over(feedback if ok else None)

    def _remember(self, feedback):
        now = self.clock()
        self.scene = now, str(feedback.get("scene_summary") or "").strip(), {
            person.get("person_id") for person in feedback.get("people") or () if isinstance(person, dict)}
        if feedback.get("trigger") == "scene_change" and answer_in(feedback):
            self.change = now, answer_in(feedback)
        emotions = feedback.get("person_emotions")
        self.feelings = {person_id: feeling(emotion) for person_id, emotion in emotions.items()} if isinstance(
            emotions, dict) else {}
        partner = (feedback.get("active_speaker") or {}).get("person_id")
        if partner is not None and feeling(feedback.get("emotion")):
            self.feelings[partner] = feeling(feedback["emotion"], feedback.get("emotion_intensity"))

    def _people(self, gaze, *, at_once=False):
        now, self.gaze = self.clock(), gaze
        if now - self.viewed_at < VIEW_SECONDS and not at_once:
            return
        self.viewed_at = now
        people = view_people(gaze, self.feelings)
        here = {person["subject_id"] for person in people}
        scene = change = ""
        # Words about whoever stood there before must not be said to the next one.
        if here and self.scene and now - self.scene[0] < SCENE_SECONDS and (not self.scene[2] or here & self.scene[2]):
            scene = self.scene[1]
            if self.change and now - self.change[0] < CHANGE_SECONDS:
                change = self.change[1]
        near = [person.get("person_id") for person in gaze.get("people") or () if isinstance(person, dict)
                and person.get("person_id") in here and (person.get("distance_m") or 0) <= NEAR_M]
        self.on_view({"type": "visualllm", "description": scene, "scene": scene, "change": change,
                      "observations": {"version": 1, "people": people},
                      # Who may be spoken to unasked (annie_runtime.idle): V3 tracks them, that is proof enough.
                      "facts": {"subjects": [{"id": person_id, "kind": "person", "confidence": .9}
                                             for person_id in near]}})

    def _later(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def close(self):
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.v3.close()
