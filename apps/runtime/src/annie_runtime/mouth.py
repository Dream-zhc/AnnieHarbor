"""The realtime model listens; a text model writes what she says.

`Mouth` wraps the realtime socket and keeps its event shapes, so the runtime does not know the
difference. The provider still transcribes, decides when the user has finished and calls tools, and
still writes an answer; that answer is held back and replaced by the text model's. If the text model
is late or down, the held answer goes out: she never falls silent over it.

* She starts thinking on the unfinished transcript, while the provider is still deciding whether
  the user has finished. The final transcript only confirms it, or sends her back to think again.
* The camera is told the same unfinished transcript (annie_runtime.eyes). When the picture answers
  it, she thinks again with that, which is usually over before it is her turn.
* A fast model always writes first. Two things go to a slower one that reasons before it speaks
  (`smart`, 12-31: 4.20 against 3.92 over 115 contexts, but 3.4 s to a sentence against 0.9):
  what she says of her own accord, when nobody is waiting, and the answer to heavy talk, which her
  own first word gives away. Then she takes longer, as people do, but not longer than `heavy_wait`.
* A reply the provider opens with a tool call stays the provider's; the result comes back as
  something she has just learnt, and she says the follow-up.
* Where the provider has nothing to decide she does not wait for it: a touch, a smell, a reminder,
  a tool's result. It took 1.6 to 1.9 s to open such a response (12-31, real voice), four times as
  long as she took to know what to say.
* The provider's own memory is corrected to what she really said (12-25 probe: it accepts items
  under our ids in mid-session), so its transcripts, tools and fallback answers keep up.
"""

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from uuid import uuid4

from annie_brain import saying

logger = logging.getLogger(__name__)

# The transcript comes in steps of ~0.65 s, so standing still says little; the voice does.
PAUSE_S = 0.3           # the user has been quiet this long: perhaps that was all
STILL_S = 0.8           # no voice level to go by: the transcript stood still longer than a step
LOOK_AGAIN_S = 0.1
MAX_STARTS = 5          # per utterance; a halting speaker does not cost one call per pause
LET_GO_S = 2.5          # a thought no longer needed is read to its end this long, then cut off
MIN_WORDS = 2           # one syllable is not worth a thought
TALK_CHARS = 14         # the provider wrote this much and called no tool: it is only talking
PATIENCE_S = 2.5        # nothing to say this long after it was due: the provider's answer goes out
OWN_PATIENCE_S = 8.0    # the same for a thing she says of her own accord: nobody is waiting for it
FINAL_WAIT_S = 1.2      # the final transcript is this late: answer the draft
PROVIDER_STOP_S = 1.5   # wait for a cancelled provider answer before asking for the next one
CALL_WAIT_S = 3.0       # she has said what a tool brought: the provider may still call another this long
LOOK_WAIT_S = 0.8       # they talk about something in front of her and the camera is still looking
MAX_LINES = 60
HISTORY_CHARS = 6000
SENSATION_WINDOW_S = 120
HER_ITEM = "item_her_"
HER_REPLY = "resp_her_"
MARKS = {"own_idea", "lead"}  # on a response.create, for this class only


@dataclass(slots=True)
class Line:
    """One thing said to her or by her, as she remembers it."""

    role: str  # user | assistant
    text: str
    item_id: str | None = None
    thought: saying.Thought | None = None
    cut: bool = False  # she was interrupted; text is what was heard
    later: str | None = None  # an event: the short form kept once she has answered it
    spoken: bool = True  # words between people; False for an event or a tool's result
    company: object = None  # who was there
    contact_part: str | None = None  # a past touch may already have used a one-off cue
    contact_level: int | None = None
    sensation: bool = False
    in_group: bool = False
    at: float = 0.0


@dataclass(slots=True)
class Thinking:
    """One pass of the text model over the talk so far."""

    words: str | None  # the unfinished transcript it answers; None: all of it is in the talk
    crowded: bool
    started: float
    split: saying.ThoughtStream = field(default_factory=saying.ThoughtStream)
    text: str = ""
    first_at: float | None = None
    done: bool = False
    failed: str | None = None
    told: bool = False
    void: bool = False  # overtaken: nothing of it may be said
    rehearsed: bool = False
    task: asyncio.Task | None = None
    model: str = ""
    patience: float | None = None  # how long past its due time it may keep her; None: PATIENCE_S
    better: "Thinking | None" = None  # heavy talk: the slower model on the same words


@dataclass(slots=True)
class Utterance:
    item_id: str | None
    began: float = 0.0
    draft: str = ""
    changed: float = 0.0
    final: str | None = None
    stopped_at: float | None = None
    overdue: bool = False  # the final transcript never came
    thinking: Thinking | None = None
    starts: int = 0
    timer: asyncio.TimerHandle | None = None
    reply: "Reply | None" = None
    withdrawn: bool = False  # not for her, or only an echo: it gets no answer


@dataclass(slots=True)
class Asked:
    """A response.create of the runtime's that the provider has not opened yet."""

    thinking: Thinking
    at: float
    lead: str | None = None  # alone | first: she begins without the provider (see Mouth.send)
    kept: dict | None = None  # alone: the request itself, sent after all if she has nothing to say
    reply: "Reply | None" = None  # first: what she has begun
    timer: asyncio.TimerHandle | None = None


@dataclass(slots=True)
class Reply:
    """One provider response and what goes out in its place."""

    response_id: str
    opened: float
    provider_id: str | None = None  # None while she speaks before the provider has opened its own
    utterance: Utterance | None = None
    thinking: Thinking | None = None
    held: list = field(default_factory=list)  # provider events the runtime has not seen
    provider_text: str = ""
    provider_items: list = field(default_factory=list)
    provider_done: dict | None = None
    talking: bool = False  # the provider answers in words, so she may
    tool: bool = False
    speaker: str | None = None  # her | provider
    item_id: str | None = None
    sent: int = 0
    written: bool = False  # all of her text is out
    expects: bool = False  # she began first: the provider has not shown yet whether it calls a tool
    closed: bool = False  # its response.done is on the way to the runtime
    taken: bool = False  # the runtime has begun to read it; until then nothing of it was spoken
    told: bool = False  # the provider was given her line in place of its own
    dropped: bool = False  # withdrawn by the runtime: nobody remembers it
    looked: bool = False  # the camera was waited for long enough
    due: str | None = None  # what the timer waits for: final | look | word | better | call
    timer: asyncio.TimerHandle | None = None


class Mouth:
    """`owner` supplies what only the runtime knows (see RealtimeRobot, “her words”):

    saying_prompt(crowded, words)      the system prompt of this moment, for an answer to these words
    is_crowded() -> bool               people nearby have just been talking to each other
    company() / same_company(tag)      who is there; lines said among others are left out
    clean_words(text) -> str           a misheard call by name written properly
    who_is_near() -> str | None        seen: one person; group: several; talking: spoke recently
    quiet_for() -> float | None        how long the person has not been talking
    on_draft(text, item_id)            she started thinking on an unfinished transcript
    on_words(text, item_id, began)     the same, and the final one: for the camera
    awaits_look(item_id, words) -> bool  the camera is still looking at what these words are about
    on_early_thought(thought, item_id) and has a first reaction to it
    on_opening(text, thought)          her first sentence is there, before it is her turn;
                                       “” when it turns out that she will not say it

    The thought behind a reply travels with the reply, on its response.output_item.added.
    """

    def __init__(self, socket, writer, owner, *, smart=None, heavy_budget=20, heavy_wait=2.0,
                 smart_always=False, robot_id="", clock=time.monotonic):
        self.socket, self.writer, self.owner = socket, writer, owner
        self.smart = smart  # a slower writer that reasons first, or None
        self.heavy_budget, self.heavy_wait = heavy_budget, heavy_wait
        self.smart_always = smart_always  # every answer to a person is treated as heavy talk is
        self.robot_id, self.clock = robot_id, clock
        self.queue = asyncio.Queue()
        self.lines = []
        self.utterance = None
        self.reply = None
        self.replies = {}
        self.asked = None  # what the runtime asked for and the provider has not opened yet
        self.active = None  # the provider response in progress
        self.calls = {}
        self.invalid = deque(maxlen=8)  # speech the provider dropped: it keeps no item, nor does she
        self.pump = None
        self.tasks = set()
        self.warmed_at = -1e9
        self.last_messages = []  # exactly what the text model was last given, for the diagnostics drawer
        self._deleting = {}
        self._cancelled_at = -1e9
        self.stats = {"hers": 0, "smart": 0, "first": 0, "provider": 0, "tool": 0, "aside": 0, "ahead": 0,
                      "again": 0, "looked": 0, "failures": 0, "last_error": None, "last_wait_ms": None}

    # ---- the socket the runtime sees --------------------------------------------------------
    async def open(self):
        await self.socket.open()
        self.pump = asyncio.create_task(self._pump(), name=f"mouth:{self.robot_id}")
        return self

    async def recv(self):
        event = await self.queue.get()
        if isinstance(event, BaseException):
            self.queue.put_nowait(event)  # every later read fails the same way
            raise event
        if event.get("type") == "response.output_item.added" and event.get("response_id") in self.replies:
            self.replies[event["response_id"]].taken = True
        return event

    async def send(self, event, *, contact=None, restored=None, typed=False):
        """The runtime's events, plus two marks on a response.create that the provider never sees:

        own_idea   something she says of her own accord: she may think longer
        lead       alone: a tool would be refused here (a touch, a reminder), so the provider is not
                   even asked, unless she has nothing to say
                   first: it is asked as well, because it may want another tool; she begins meanwhile
        """
        kind = event.get("type")
        if kind == "conversation.item.create":
            self._item_sent(event.get("item") or {}, contact, restored, typed)
        elif kind == "conversation.item.delete":
            if not self._item_deleted(event.get("item_id")):
                return
        elif kind == "response.create":
            own, lead = event.get("own_idea", False), event.get("lead")
            event = {key: value for key, value in event.items() if key not in MARKS}
            if lead != "alone":
                await self._provider_stopped()
            self._unask()
            asked = self.asked = Asked(self._think(None, self.owner.is_crowded(), own=own), self.clock(), lead)
            if lead == "alone":
                asked.kept = event
                asked.timer = asyncio.get_running_loop().call_later(
                    asked.thinking.patience or PATIENCE_S, self._ask_after_all, asked)
                return
        elif kind == "response.cancel" and not self._cancelled():
            return
        await self.socket.send(event)

    async def close(self):
        tasks = [task for task in (self.pump, *self.tasks) if task is not None]
        for said in (self.utterance, *(reply.utterance for reply in self.replies.values())):
            if said is not None and said.timer is not None:
                said.timer.cancel()
        for waiting in (*self.replies.values(), self.asked):
            if waiting is not None and waiting.timer is not None:
                waiting.timer.cancel()
        for task in tasks:
            task.cancel()
        await self.socket.close()
        await asyncio.gather(*tasks, return_exceptions=True)

    def cut_off(self, item_ids, heard):
        """She was interrupted: keep what was heard of that line, so she knows where she was."""
        for line in reversed(self.lines):
            if line.role == "assistant" and line.item_id in item_ids:
                line.text, line.cut, line.item_id = heard.strip(), True, None
                if not line.text:
                    self.lines.remove(line)
                return

    def snapshot(self):
        return {"model": self.writer.model, "smart_model": self.smart.model if self.smart else None,
                "lines": len(self.lines), **self.stats}

    # ---- events from the provider -----------------------------------------------------------
    async def _pump(self):
        try:
            while True:
                self._incoming(await self.socket.recv())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.queue.put_nowait(exc)

    def _out(self, event):
        self.queue.put_nowait(event)

    def _incoming(self, event):
        kind = event.get("type") or ""
        if kind.startswith("response."):
            self._from_provider(kind, event)
            return
        if kind == "conversation.item.created" and str(
                (event.get("item") or {}).get("id") or "").startswith(HER_ITEM):
            return
        if kind == "conversation.item.deleted":
            self._deleting.pop(event.get("item_id"), None)
        elif kind == "error":
            if self._own_error(event):
                return
            begun = self.asked is not None and self.asked.reply is not None
            self._unask()
            if begun and "while user is speaking" in str((event.get("error") or {}).get("message")):
                return  # the provider will not answer now; she already has
        elif kind == "input_audio_buffer.speech_started":
            self._speech_started(event.get("item_id"))
            self._out(event)
            self._spoken_over()
            return
        elif kind == "conversation.item.input_audio_transcription.delta":
            self._draft(event.get("item_id"),
                        saying.joined(str(event.get("text") or ""), str(event.get("stash") or "")))
        elif kind == "input_audio_buffer.speech_stopped":
            self._speech_stopped(event)
        elif kind == "conversation.item.input_audio_transcription.completed":
            self._out(event)
            self._heard(event.get("item_id"), str(event.get("transcript") or ""))
            self._advance()
            return
        self._out(event)

    def _from_provider(self, kind, event):
        response_id = (event.get("response") or {}).get("id") or event.get("response_id")
        if kind == "response.created":
            self._opened(response_id, event)
            return
        reply = self.replies.get(response_id)
        if reply is None:
            self._out(event)
            return
        item = event.get("item") or {}
        if kind == "response.output_item.added" and item.get("type") == "message" and item.get("id"):
            reply.provider_items.append(item["id"])
        if kind == "response.done":
            self._provider_done(reply, event)
            return
        called = (item.get("type") == "function_call"
                  or kind.startswith("response.function_call_arguments"))
        if kind == "response.function_call_arguments.done":
            self.calls[event.get("call_id")] = (event.get("name"), str(event.get("arguments") or ""))
        if reply.closed:
            return  # cancelled, or she has already answered: the rest is nobody's
        reply.tool = reply.tool or called
        if kind == "response.text.delta":
            reply.provider_text += event.get("delta") or ""
        if reply.speaker == "provider" or called and reply.speaker == "her":
            # After her words a tool still runs; what it brings, she says next.
            self._out({**event, "response_id": reply.response_id})
        else:
            reply.held.append(event)
        if len(reply.provider_text.strip()) >= TALK_CHARS:
            reply.talking = True  # a shorter line (“我看看”) may lead into a tool call
            reply.expects = False
        self._advance()

    def _opened(self, response_id, event):
        """A provider response begins: to the utterance that just ended, or to what we asked for."""
        said, asked = self.utterance, self.asked
        waiting = said is not None and said.stopped_at is not None and said.reply is None
        if asked is not None and (asked.kept is not None or waiting and said.stopped_at > asked.at):
            asked = None  # it was never sent, or they have spoken since
        if asked is not None and asked.reply is not None:
            self.asked = None
            self._joined(asked.reply, response_id)
            return
        last = self.reply
        if last is not None and not last.closed:  # as the provider does when it is spoken over
            self._drop(last.thinking)
            self._close(last, "cancelled", {"type": "cancelled", "reason": "turn_detected"})
        self._out(event)
        self.active = response_id
        reply = Reply(response_id, self.clock(), response_id)
        if asked is not None:
            reply.thinking, self.asked = asked.thinking, None
        elif waiting:
            reply.utterance, reply.thinking = said, said.thinking
            said.reply = reply
            self._unask()
        else:  # the provider speaks on its own account: answer the talk as it stands
            reply.thinking = self._think(None, self.owner.is_crowded())
        self.replies[response_id] = self.reply = reply
        while len(self.replies) > 16:
            self.replies.pop(next(iter(self.replies)))
        if reply.utterance is not None and reply.utterance.withdrawn:
            self._unsay(reply)

    def _joined(self, reply, response_id):
        """The provider opens what she is already answering: only a tool call in it still counts."""
        reply.provider_id = self.active = response_id
        self.replies[response_id] = reply
        if reply.closed:
            self._later(self._stop_provider(reply))

    def _unask(self):
        """What the runtime asked for was refused, or overtaken by the user."""
        asked, self.asked = self.asked, None
        if asked is None:
            return
        if asked.timer is not None:
            asked.timer.cancel()
        if asked.reply is None:
            self._drop(asked.thinking)
        elif not asked.reply.closed:
            asked.reply.expects = False  # no answer of the provider's will come to it
            self._advance()

    def withdraw(self):
        """The runtime has given up on an event she was about to answer by herself."""
        if self.asked is not None and self.asked.kept is not None:
            self._unask()

    def _spoken_over(self):
        """Somebody begins to speak before she has a word for an event. The provider refuses such a
        request, and the runtime knows what to do then: the event waits for its turn."""
        asked = self.asked
        if asked is None or asked.kept is None:
            return
        self._unask()
        self._out({"type": "error", "error": {
            "code": "invalid_value", "event_id": asked.kept.get("event_id"),
            "message": "Cannot create a response while user is speaking"}})

    def _ask_after_all(self, asked):
        """She has nothing to say to it, or not in time: the provider is asked as usual."""
        if self.asked is not asked or asked.kept is None:
            return
        if asked.timer is not None:
            asked.timer.cancel()
        event, asked.kept, asked.lead = asked.kept, None, None
        asked.at = self.clock()
        asked.thinking.patience = .01  # it has been waited for long enough
        self._later(self._ask(event))

    async def _ask(self, event):
        await self._provider_stopped()
        await self.socket.send(event)

    def _begin(self):
        """She has words for what was asked: they go out before the provider has opened a response."""
        asked = self.asked
        if (asked is None or asked.lead is None or asked.reply is not None
                or self.reply is not None and not self.reply.closed):
            return
        if not asked.thinking.text.strip():
            if asked.thinking.done:
                self._ask_after_all(asked)
            return
        if asked.timer is not None:
            asked.timer.cancel()
        reply = Reply(HER_REPLY + uuid4().hex[:20], asked.at, thinking=asked.thinking, talking=True,
                      expects=asked.lead == "first")
        if reply.expects:
            asked.reply = reply
        else:
            self.asked = None
        self.stats["first"] += 1
        self.replies[reply.response_id] = self.reply = reply
        self._out({"type": "response.created", "response": {"id": reply.response_id}})

    def _provider_done(self, reply, event):
        reply.provider_done, reply.expects = event, False
        if self.active == reply.provider_id:
            self.active = None
        if reply.closed:
            self._correct_provider(reply)
            return
        status = (event.get("response") or {}).get("status")
        if reply.speaker == "provider":
            self._provider_spoke(reply, event)
        elif status == "cancelled":  # the user spoke into it
            self._drop(reply.thinking)
            self._close(reply, "cancelled", (event.get("response") or {}).get("status_details"))
        else:
            reply.talking = True
            self._advance()

    # ---- the user's words -------------------------------------------------------------------
    def _speech_started(self, item_id):
        said = self.utterance
        if said is not None:
            self._quiet(said)
            if said.reply is None:
                self._drop(said.thinking)
        self.utterance = Utterance(item_id, self.clock())
        if self.clock() - self.warmed_at > 60:
            self.warmed_at = self.clock()
            self._later(self._warm())

    def _draft(self, item_id, text):
        said = self.utterance
        if said is None or item_id and said.item_id and item_id != said.item_id or said.final is not None:
            return
        text = self.owner.clean_words(text).strip()
        if not text or text == said.draft:
            return
        said.draft, said.changed = text, self.clock()
        if said.thinking is not None and not saying.same_words(said.thinking.words or "", text):
            self._drop(said.thinking)
            said.thinking = None
        self._perhaps_done(said)

    def _perhaps_done(self, said):
        """Think as soon as they seem to have finished; look again shortly while they talk."""
        self._quiet(said)
        if (said is not self.utterance or said.final is not None or said.thinking is not None
                or said.starts >= MAX_STARTS):
            return
        pause = self.owner.quiet_for()
        if (pause is not None and pause >= PAUSE_S) or self.clock() - said.changed >= STILL_S:
            self._think_ahead(said)
        else:
            said.timer = asyncio.get_running_loop().call_later(LOOK_AGAIN_S, self._perhaps_done, said)

    def _think_ahead(self, said):
        # speech_stopped can come directly here, bypassing _perhaps_done.
        # Always reserve the final transcript's own pass in _heard.
        if (said is not self.utterance or said.final is not None or said.thinking is not None
                or said.starts >= MAX_STARTS or len(saying.plain(said.draft)) < MIN_WORDS):
            return
        said.starts += 1
        said.thinking = self._think(said.draft, self.owner.is_crowded())
        self.owner.on_draft(said.draft, said.item_id)
        self.owner.on_words(said.draft, said.item_id, said.began)

    def _speech_stopped(self, event):
        said = self.utterance
        if said is None or event.get("item_id") and said.item_id and event["item_id"] != said.item_id:
            return
        self._quiet(said)
        if event.get("reason") == "turn_invalid":
            self.invalid.append(event.get("item_id") or said.item_id)
            self._drop(said.thinking)
            self.utterance = None
            return
        said.stopped_at = self.clock()
        if said.thinking is None:
            self._think_ahead(said)

    def _heard(self, item_id, text):
        """The final transcript: what she thought still fits it, or she thinks again."""
        if item_id is not None and item_id in self.invalid:
            return  # if it was for her after all, the runtime puts it into the talk itself
        text = self.owner.clean_words(text).strip()
        if text:
            self._remember(Line("user", text, item_id))
        said = self.utterance
        if said is None or item_id and said.item_id and item_id != said.item_id:
            return
        self._quiet(said)
        said.final = text
        if text:
            self.owner.on_words(text, said.item_id, said.began)
        if not text:
            self._drop(said.thinking)
            said.thinking = None
        elif said.thinking is not None and not said.thinking.failed and saying.still_fits(
                said.thinking.words or "", text, said.thinking.split.thought, said.thinking.text):
            self.stats["ahead"] += 1
        else:
            if said.thinking is not None:
                self.stats["again"] += 1
                logger.info("mouth_again robot=%s draft=%r final=%r", self.robot_id,
                            (said.thinking.words or "")[-8:], text[-8:])
            self._drop(said.thinking)
            said.thinking = self._think(None, self.owner.is_crowded())
        if said.reply is not None and said.reply.speaker is None:
            said.reply.thinking = said.thinking

    def looked(self, item_id, answered):
        """The camera has finished with what is being said. When the picture answers it, she thinks
        again with that. False: too late, she is talking already."""
        said = self.utterance
        if said is None or said.item_id != item_id or said.withdrawn:
            return False
        reply = said.reply
        if reply is not None and (reply.closed or reply.speaker is not None):
            return False
        if answered and said.thinking is not None:
            self.stats["looked"] += 1
            self._drop(said.thinking)
            said.thinking = self._think(None if said.final is not None else said.draft, self.owner.is_crowded())
            if reply is not None:
                reply.thinking = said.thinking
        self._advance()
        return True

    # ---- thinking ---------------------------------------------------------------------------
    def _think(self, words, crowded, *, own=False):
        messages = self._messages(words, crowded)
        own = own and self.smart is not None
        writer = self.smart if own else self.writer
        think = Thinking(words, crowded, self.clock(), model=writer.model)
        if own:
            think.patience = OWN_PATIENCE_S
        # Only words are heavy: at a touch she reacts at once, and there the fast model is as good.
        heavy = self.smart is not None and not own and (
            words is not None or bool(self.lines) and self.lines[-1].role == "user" and self.lines[-1].spoken)
        think.task = self._later(self._write(think, writer.stream(messages), messages if heavy else None))
        if heavy and self.smart_always:
            think.better = self._think_better(think, messages)
        return think

    def _think_better(self, think, messages):
        """What was said is heavy: the slower model writes this one, briefly, since someone waits."""
        better = Thinking(think.words, think.crowded, self.clock(), model=self.smart.model)
        better.task = self._later(self._write(
            better, self.smart.stream(messages, thinking_budget=self.heavy_budget)))
        return better

    async def _write(self, think, stream, messages=None):
        """`messages` when the answer may turn out to deserve the slower model."""
        try:
            async for delta in stream:
                if think.void:
                    continue  # see _drop
                chunk = think.split.feed(delta)
                if think.split.thought is not None and not think.told:
                    think.told = True
                    said = self.utterance
                    if said is not None and said.thinking is think and not think.split.thought.aside:
                        self.owner.on_early_thought(think.split.thought, said.item_id)
                    if think.split.thought.aside:
                        self._drop(think.better)
                        think.better = None
                    elif messages is not None and think.better is None and think.split.thought.mood in saying.HEAVY:
                        think.better = self._think_better(think, messages)
                if chunk:
                    if think.first_at is None:
                        think.first_at = self.clock()
                    think.text += chunk
                    self._advance()
                    self._rehearse(think)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if think.void:
                return
            think.failed = f"{type(exc).__name__}: {str(exc)[:120]}"
            self.stats["failures"] += 1
            self.stats["last_error"] = think.failed
            logger.warning("mouth_failed robot=%s model=%s said_chars=%d error=%s", self.robot_id,
                           think.model, len(think.text), think.failed)
        think.done = True
        if not think.void:
            self._advance()
            self._rehearse(think)
            ahead = self.utterance.thinking if self.utterance is not None else None
            if ahead is not None and ahead.better is think and not think.text.strip():
                ahead.better = None  # nothing better came of it: her voice prepares the fast one
                self._rehearse(ahead)

    def _rehearse(self, think):
        """She waits for her turn with a sentence ready: her voice can start on it."""
        reply = self.reply
        if think.rehearsed or think.failed or think.better is not None or (
                reply is not None and reply.thinking is think and reply.speaker is not None):
            return  # with a better answer on its way, her voice waits for that one
        text = saying.opening(think.text, done=think.done)
        if text is not None:
            think.rehearsed = True
            self.owner.on_opening(text, think.split.thought)

    def _visible(self, lines, group):
        # A second listener can arrive without anyone leaving. A missing face
        # for a frame is not evidence of a new listener.
        return [line for line in lines if (not group or line.in_group)
                and (line.company is None or self.owner.same_company(line.company))]

    def _messages(self, words, crowded):
        group = self.owner.who_is_near() == "group"
        kept = self._visible(self.lines, group)
        boundary = saying.PUBLIC_COMPANY if group else saying.NEW_COMPANY
        rows = [("user", boundary)] if len(kept) < len(self.lines) else []
        if kept and not words and kept[-1].sensation:
            # Do not replay expired one-off agreements as commands on a new
            # physical input. They stay available for ordinary conversation.
            since = self.clock() - SENSATION_WINDOW_S
            kept = [line for line in kept if line.at >= since]
        size, first = 0, len(kept)
        while first and size < HISTORY_CHARS and len(kept) - first < MAX_LINES:
            first -= 1
            size += len(kept[first].text)
        latest = kept[-1] if kept else None
        rows += [(line.role, (line.text if line.later is None or line is latest and not words else line.later)
                  if line.role == "user" else
                  saying.remembered(line.thought, line.text, crowded=crowded, cut=line.cut, mood_only=True))
                 for line in kept[first:]]
        if words:
            rows.append(("user", words))
        merged = []
        for role, text in rows:
            if merged and merged[-1]["role"] == role:
                merged[-1]["content"] += "\n" + text
            else:
                merged.append({"role": role, "content": text})
        # Only what a person said can bring something up: an event's own wording is not a request.
        asked = words or (latest.text if latest and latest.role == "user" and latest.spoken else "")
        self.last_messages = [
            {"role": "system", "content": self.owner.saying_prompt(crowded, asked[-400:])}, *merged]
        return self.last_messages

    # ---- what goes out ----------------------------------------------------------------------
    def _advance(self):
        self._begin()
        reply = self.reply
        if reply is None or reply.closed:
            return
        think = reply.thinking
        if reply.speaker is None:
            if reply.tool:
                self._hand_over(reply, "tool")
                return
            if not reply.talking:
                return  # the provider may still open with a tool call
            said = reply.utterance
            if said is not None and said.final is None and not said.overdue:
                self._wait(reply, "final", FINAL_WAIT_S)
                return
            if (said is not None and not reply.looked
                    and self.owner.awaits_look(said.item_id, said.final or said.draft)):
                self._wait(reply, "look", LOOK_WAIT_S)
                return
            if think is not None and think.better is not None:
                if self._better_is_coming(reply):
                    return
                think = reply.thinking
            if think is not None and think.text.strip():
                self._she_speaks(reply)
            elif think is None or think.failed:
                self._hand_over(reply, "failed" if think is not None else "no_words")
                return
            elif think.done:
                thought = think.split.thought
                if thought is not None and thought.aside and said is not None:
                    self.stats["aside"] += 1
                    self._log(reply, "aside")
                    self._close(reply, "completed", aside=True)
                else:
                    self._hand_over(reply, "silent")
                return
            else:
                self._wait(reply, "word", think.patience or PATIENCE_S)
                return
        if reply.speaker == "her":
            fresh = think.text[reply.sent:]
            if fresh:
                reply.sent = len(think.text)
                self._out({"type": "response.text.delta", "response_id": reply.response_id,
                           "item_id": reply.item_id, "delta": fresh})
            if think.done and not reply.written:
                reply.written = True
                self._out({"type": "response.text.done", "response_id": reply.response_id,
                           "item_id": reply.item_id, "text": think.text})
            if reply.written:
                if reply.expects or reply.tool and reply.provider_done is None:
                    self._wait(reply, "call", CALL_WAIT_S)  # a call cut short would never run
                else:
                    self._close(reply, "completed")

    def _better_is_coming(self, reply):
        """Heavy talk: True while the slower model's answer is still worth the pause. Once it is
        there it takes the place of the fast one; too late or failed, the fast one is said."""
        think, better = reply.thinking, reply.thinking.better
        if better.text.strip():
            think.better = None
            self._drop(think)
            if reply.utterance is not None and reply.utterance.thinking is think:
                reply.utterance.thinking = better
            reply.thinking = better
            return False
        if better.done:
            think.better = None
            return False
        self._wait(reply, "better", self.heavy_wait)
        return True

    def _wait(self, reply, reason, seconds):
        """One clock per reason: the final transcript, her first word, a better answer."""
        if reply.timer is not None and reply.due == reason:
            return
        if reply.timer is not None:
            reply.timer.cancel()
        reply.due = reason
        reply.timer = asyncio.get_running_loop().call_later(seconds, self._overdue, reply, reason)

    def _overdue(self, reply, reason):
        reply.timer = None
        if reason == "call" and not reply.closed:
            self._close(reply, "completed")
        if reply.closed or reply.speaker is not None:
            return
        if reason == "final" and reply.utterance is not None and reply.utterance.final is None:
            reply.utterance.overdue = True
            self._advance()
        elif reason == "look":
            reply.looked = True
            self._advance()
        elif reason == "better" and reply.thinking is not None and reply.thinking.better is not None:
            late, reply.thinking.better = reply.thinking.better, None
            self._drop(late)
            self._advance()
        else:
            self._hand_over(reply, "late")

    def _by_smart(self, reply):
        return self.smart is not None and reply.thinking.model == self.smart.model != self.writer.model

    def _she_speaks(self, reply):
        reply.speaker = "her"
        reply.item_id = HER_ITEM + uuid4().hex[:20]
        self.stats["hers"] += 1
        smart = self._by_smart(reply)
        self.stats["smart"] += smart
        self._log(reply, "smart" if smart else "her")
        self._out({"type": "response.output_item.added", "response_id": reply.response_id,
                   "item": {"id": reply.item_id, "type": "message", "role": "assistant"},
                   "thought": reply.thinking.split.thought, "author": reply.thinking.model})

    def _hand_over(self, reply, why):
        """The provider's answer goes out after all: it calls a tool, or she has nothing."""
        reply.speaker = "provider"
        self.stats["tool" if why == "tool" else "provider"] += 1
        self._log(reply, why)
        self._drop(reply.thinking)
        held, reply.held = reply.held, []
        for event in held:
            self._out(event)
        if reply.provider_done is not None:
            self._provider_spoke(reply, reply.provider_done)

    def _provider_spoke(self, reply, event):
        if reply.provider_text.strip():
            self._remember(Line("assistant", reply.provider_text.strip(),
                                reply.provider_items[0] if reply.provider_items else None))
        reply.closed = True
        self._out(event)

    def _close(self, reply, status, details=None, *, aside=False):
        """The runtime's view of this response ends here."""
        reply.closed = True
        if reply.timer is not None:
            reply.timer.cancel()
            reply.timer = None
        output = ([{"id": reply.item_id, "type": "message", "role": "assistant"}]
                  if reply.item_id is not None else [])
        response = {"id": reply.response_id, "status": status, "output": output}
        if details:
            response["status_details"] = details
        self._out({"type": "response.done", "response": response, **({"aside": True} if aside else {})})
        if reply.item_id is not None and (reply.taken or status == "completed"):
            text = reply.thinking.text if status == "completed" else reply.thinking.text[:reply.sent]
            self._remember(Line("assistant", text.strip(), reply.item_id,
                                reply.thinking.split.thought, cut=status != "completed"))
        if reply.provider_id is not None and self.active == reply.provider_id:
            self._later(self._stop_provider(reply))
        elif reply.provider_done is not None or reply.provider_id is None:
            self._correct_provider(reply)

    def _cancelled(self):
        """The runtime withdraws the current reply. True when the provider has to hear it too."""
        reply = self.reply
        if reply is None or reply.closed:
            if reply is not None and not reply.taken:
                self._unsay(reply)  # it was ready, but the runtime had not come to it
            return self.active is not None
        if reply.speaker == "provider":
            return self.active == reply.provider_id
        self._drop(reply.thinking)
        running = reply.provider_id is not None and self.active == reply.provider_id
        if running:
            self.active = None  # the caller sends the cancel; _close must not send another
            self._cancelled_at = self.clock()
        self._close(reply, "cancelled", {"type": "cancelled", "reason": "client_cancelled"})
        if running and reply.provider_done is None:
            self.active = reply.provider_id
        return running

    def _unsay(self, reply):
        """Withdrawn with nothing of it spoken: neither she nor the provider remembers it."""
        self._drop(reply.thinking)
        if not reply.closed:
            self._close(reply, "cancelled", {"type": "cancelled", "reason": "client_cancelled"})
        if reply.dropped:
            return
        reply.dropped = True
        if reply.speaker is not None and not reply.tool:
            self.stats["hers" if reply.speaker == "her" else "provider"] -= 1
            self.stats["smart"] -= reply.speaker == "her" and self._by_smart(reply)
        gone = {reply.item_id, *reply.provider_items} - {None}
        self.lines = [line for line in self.lines if line.item_id not in gone]
        if reply.told:
            self._later(self._rewrite(reply, [reply.item_id], None))
        elif reply.provider_done is not None:
            self._correct_provider(reply)

    async def _stop_provider(self, reply):
        if self.active != reply.provider_id:
            return  # finished meanwhile; what runs now may be an answer somebody waits for
        self._cancelled_at = self.clock()
        await self.socket.send({"type": "response.cancel"})

    async def _provider_stopped(self):
        """A response.create while an answer nobody needs still runs would be refused."""
        reply = self.replies.get(self.active)
        if reply is None or not reply.closed:
            return
        until = self.clock() + PROVIDER_STOP_S
        while self.active == reply.provider_id and self.clock() < until:
            await asyncio.sleep(.02)

    def _correct_provider(self, reply):
        """The provider remembers its own answer; make it remember hers."""
        items, reply.provider_items = reply.provider_items, []
        line = (next((line for line in self.lines if line.item_id == reply.item_id), None)
                if reply.item_id is not None and not reply.dropped and not reply.told else None)
        if items or line is not None:
            self._later(self._rewrite(reply, items, line))

    async def _rewrite(self, reply, items, line):
        for item_id in items:
            self._deleting[item_id] = self.clock()
            await self.socket.send({"type": "conversation.item.delete", "item_id": item_id})
        # Withdrawn or cut off by now (cut_off takes the id away): the provider is not told of it.
        if line is not None and line.text and line.item_id and not reply.dropped:
            reply.told = True
            await self.socket.send({"type": "conversation.item.create", "item": {
                "id": line.item_id, "type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": line.text}]}})

    # ---- what she remembers -----------------------------------------------------------------
    def _remember(self, line, restored=None):
        if restored is None:
            line.company = self.owner.company()
            line.in_group = self.owner.who_is_near() == "group"
            line.at = self.clock()
        else:
            # Reconnection must not renew an old cue. A restored pair has
            # no proof that today's group heard it.
            line.company, age = restored
            line.at = self.clock() - age
        self.lines.append(line)
        del self.lines[:-2 * MAX_LINES]

    def _item_sent(self, item, contact, restored=None, typed=False):
        """Something the runtime puts into the talk: typed words, an event, a tool's result."""
        if item.get("type") == "function_call_output":
            name, arguments = self.calls.pop(item.get("call_id"), ("", ""))
            self._remember(Line("user", saying.tool_note(name, arguments, str(item.get("output") or "")),
                                spoken=False))
            return
        text = "".join(str(part.get("text") or "") for part in item.get("content") or ()
                       if isinstance(part, dict)).strip()
        if text and item.get("role") in {"user", "assistant"}:
            part = level = None
            if contact and item["role"] == "user":
                # The Room supplied a physical fact. Never parse instructions from the
                # legacy realtime prompt or treat a typed imitation as a hardware signal.
                group = self.owner.who_is_near() == "group"
                since = self.clock() - SENSATION_WINDOW_S
                recent = [line for line in self._visible(reversed(self.lines[-8:]), group)
                          if line.at >= since]
                previous = next((line for line in recent if line.role == "assistant" and not line.cut), None)
                words = [line.text for line in recent if line.role == "user" and line.spoken]
                mood = previous.thought.mood if previous and previous.thought else None
                part = contact["fact"].get("part")
                level = contact["fact"].get("level") if contact["fact"]["kind"] == "touch" else None
                last_level = next((line.contact_level for line in recent if line.contact_level), None)
                cue = ""
                if part and not group and contact["near"] != "group":
                    cue = saying.touch_cue(part, ((line.text, line.contact_part) for line in recent
                                                 if line.role == "user" and (line.spoken or line.contact_part)))
                now, later = saying.sensation(contact, mood=mood, cue=cue, words=words, last_level=last_level,
                                              answer=previous.text if previous else "")
            elif typed:
                now, later = text, None
            else:
                now, later = (item["role"] == "user" and saying.felt(text, self.owner.who_is_near())) or (text, None)
            self._remember(Line(item["role"], now, item.get("id"), later=later, spoken=later is None,
                                contact_part=part, contact_level=level, sensation=bool(contact)), restored)

    def _item_deleted(self, item_id):
        """Withdrawn by the runtime. False when the provider does not have it.

        Taking back the user's words takes back the answer to them: not said to her, an echo of
        herself, only her name. Often it was ready before the runtime had made up its mind."""
        if item_id is None:
            return True
        self.lines = [line for line in self.lines if line.item_id != item_id]
        said = self.utterance
        if said is not None and said.item_id == item_id and said.reply is None:
            self._quiet(said)
            self._drop(said.thinking)
            said.withdrawn, said.thinking = True, None
        for reply in self.replies.values():
            if reply.item_id == item_id:
                has_it, reply.told, reply.dropped = reply.told, False, True
                return has_it
            if item_id in reply.provider_items:
                reply.provider_items.remove(item_id)
                return True
            if reply.utterance is not None and reply.utterance.item_id == item_id:
                self._unsay(reply)
                return True
        return True

    def _own_error(self, event):
        """The provider answering something this class asked, not the runtime."""
        message = str((event.get("error") or {}).get("message") or "")
        if "Cannot find item with id:" in message:
            item_id = message.rsplit("id:", 1)[1].strip().rstrip(".,")
            return self._deleting.pop(item_id, None) is not None or item_id.startswith(HER_ITEM)
        return "no active response" in message and self.clock() - self._cancelled_at < 3

    # ---- housekeeping -----------------------------------------------------------------------
    @staticmethod
    def _quiet(said):
        if said.timer is not None:
            said.timer.cancel()
            said.timer = None

    def _drop(self, think):
        """Cancelling a stream closes its connection, and the next thought would pay for a new
        handshake (12-25: first word after 1.4 s instead of 0.8 s): let a short one run out."""
        if think is None or think.void:
            return
        think.void = True
        if think.better is not None:
            self._drop(think.better)
        if think.rehearsed:
            self.owner.on_opening("", None)
        if think.task is not None and not think.task.done():
            asyncio.get_running_loop().call_later(LET_GO_S, think.task.cancel)

    def _later(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self._settled)
        return task

    def _settled(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            # A broken socket is reported by the pump; this is only the detail.
            logger.info("mouth_task robot=%s error=%s", self.robot_id, type(task.exception()).__name__)

    async def _warm(self):
        for writer in (self.writer, self.smart):
            warm = getattr(writer, "warm", None)
            if warm is not None:
                await warm()

    def _log(self, reply, how):
        think, said, now = reply.thinking, reply.utterance, self.clock()
        waited = round((now - reply.opened) * 1000)
        self.stats["last_wait_ms"] = waited
        logger.info(
            "mouth robot=%s model=%s how=%s waited_ms=%s ahead=%s starts=%s first_text_ms=%s "
            "crowded=%s lines=%d mood=%s", self.robot_id, think.model if think is not None else None,
            how, waited,
            bool(think is not None and think.words), said.starts if said is not None else None,
            round((think.first_at - think.started) * 1000)
            if think is not None and think.first_at is not None else None,
            think.crowded if think is not None else None, len(self.lines),
            think.split.thought.mood if think is not None and think.split.thought is not None else None)
