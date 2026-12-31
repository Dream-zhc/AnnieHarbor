"""Bounded per-session language policy; observations never write persistent preferences."""

import re
import time
from collections import OrderedDict

from annie_core.speech_style import CHINESE_DIALECTS, DIALECTS

LANGUAGES = frozenset('zh yue en ja de ko ru fr pt ar it es hi id th tr uk vi ms fil'.split())
# Every language/dialect the TTS can speak (annie_core.speech_style), by the
# names people actually say. 白话 is left out: “说白话” means “speak plainly”.
_NAME_GROUPS = {
    ('zh', 'mandarin'): '普通话 国语',
    ('zh', 'unknown'): '中文 汉语 华语',
    ('zh', 'sichuan'): '四川话 四川方言 川话 成都话',
    ('zh', 'henan'): '河南话 河南方言 郑州话',
    ('zh', 'shaanxi'): '陕西话 陕西方言 西安话 关中话',
    ('zh', 'chongqing'): '重庆话 重庆方言',
    ('zh', 'dongbei'): '东北话 东北方言 东北口音',
    ('zh', 'shanghai'): '上海话 上海方言 沪语',
    ('zh', 'yunnan'): '云南话 云南方言 昆明话',
    ('zh', 'guizhou'): '贵州话 贵州方言 贵阳话',
    ('zh', 'hubei'): '湖北话 湖北方言 武汉话',
    ('zh', 'hunan'): '湖南话 湖南方言 长沙话',
    ('zh', 'jiangxi'): '江西话 江西方言 南昌话',
    ('zh', 'zhejiang'): '浙江话 浙江方言 杭州话',
    ('zh', 'ningbo'): '宁波话 宁波方言',
    ('zh', 'shandong'): '山东话 山东方言 济南话',
    ('zh', 'qingdao'): '青岛话 青岛方言',
    ('zh', 'hebei'): '河北话 河北方言',
    ('zh', 'shanxi'): '山西话 山西方言 太原话',
    ('zh', 'gansu'): '甘肃话 甘肃方言 兰州话',
    ('zh', 'ningxia'): '宁夏话 宁夏方言 银川话',
    ('yue', 'cantonese'): '粤语 广东话 广州话 香港话',
    ('en', 'unknown'): '英语 英文',
    ('ja', 'unknown'): '日语 日文 日本话',
    ('ko', 'unknown'): '韩语 韩文 韩国话 朝鲜语',
    ('ru', 'unknown'): '俄语 俄文 俄罗斯语 俄罗斯话',
    ('fr', 'unknown'): '法语 法文',
    ('de', 'unknown'): '德语 德文',
    ('es', 'unknown'): '西班牙语 西班牙文 西语',
    ('pt', 'unknown'): '葡萄牙语 葡萄牙文 葡语',
    ('it', 'unknown'): '意大利语 意大利文 意语',
    ('ar', 'unknown'): '阿拉伯语 阿拉伯文 阿语',
    ('hi', 'unknown'): '印地语',
    ('id', 'unknown'): '印尼语 印度尼西亚语',
    ('th', 'unknown'): '泰语 泰文 泰国话',
    ('tr', 'unknown'): '土耳其语',
    ('uk', 'unknown'): '乌克兰语',
    ('vi', 'unknown'): '越南语 越南话',
    ('ms', 'unknown'): '马来语',
    ('fil', 'unknown'): '菲律宾语 他加禄语',
}
NAMES = {name: pair for pair, names in _NAME_GROUPS.items() for name in names.split()}
SPOKEN_NAMES = {pair: names.split()[0] for pair, names in _NAME_GROUPS.items()}
_NAME_PATTERN = '|'.join(sorted(NAMES, key=len, reverse=True))  # 西班牙语 before 西语
_ENGLISH_NAMES = {
    'english': ('en', 'unknown'), 'chinese': ('zh', 'unknown'), 'mandarin': ('zh', 'mandarin'),
    'cantonese': ('yue', 'cantonese'), 'japanese': ('ja', 'unknown'),
    'korean': ('ko', 'unknown'), 'russian': ('ru', 'unknown'), 'french': ('fr', 'unknown'),
    'german': ('de', 'unknown'), 'spanish': ('es', 'unknown'),
    'portuguese': ('pt', 'unknown'), 'italian': ('it', 'unknown'),
    'arabic': ('ar', 'unknown'), 'hindi': ('hi', 'unknown'),
    'indonesian': ('id', 'unknown'), 'thai': ('th', 'unknown'),
    'turkish': ('tr', 'unknown'), 'ukrainian': ('uk', 'unknown'),
    'vietnamese': ('vi', 'unknown'), 'malay': ('ms', 'unknown'),
    'filipino': ('fil', 'unknown'),
}
# What a model writes instead of the schema value: 11-05 it sent "northeast".
DIALECT_ALIASES = {
    'northeast': 'dongbei', 'northeastern': 'dongbei', 'northeast_mandarin': 'dongbei',
    'shanghainese': 'shanghai', 'sichuanese': 'sichuan', 'szechuan': 'sichuan',
    'szechuanese': 'sichuan', 'putonghua': 'mandarin', 'standard': 'mandarin', 'yue': 'cantonese',
}
IDENTITY_KEYS = ('robot_id', 'room_id', 'chat_id', 'persona_id', 'generation', 'session_epoch')


def normalize_dialect(dialect):
    """The schema value of a dialect a model named loosely ("northeast", "东北话")."""
    if not isinstance(dialect, str):
        return dialect
    key = dialect.strip().lower().replace(' ', '_').replace('-', '_')
    if key in DIALECTS:
        return key
    return DIALECT_ALIASES.get(key) or NAMES.get(dialect.strip(), (None, dialect))[1]


def typed_text_language(text):
    """Conservative text evidence, not ASR or a general language classifier."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    # Ignore quoted material, code, addresses and mixed-language explanations.
    # Internal English apostrophes (I'm / don't) are ordinary prose.
    prose = re.sub(r"(?<=[A-Za-z])['’](?=[A-Za-z])", '', text)
    if (not prose or re.search(r'[^A-Za-z0-9\s,.!?-]', prose)
            or re.search(r'\b(?:https?|www|SELECT|INSERT|UPDATE|DELETE|const|let|var|import|def)\b',
                         prose, re.IGNORECASE)):
        return None
    words = re.findall(r'[A-Za-z]+', prose.lower())
    short = {'hello', 'hi', 'hey', 'no', 'yes', 'okay', 'ok', 'thanks', 'thank you',
             'good morning', 'good afternoon', 'good evening', 'goodbye'}
    grammar = {'i', 'im', 'you', 'we', 'they', 'he', 'she', 'it', 'a', 'an', 'the',
               'is', 'are', 'was', 'have', 'has', 'would', 'can', 'do', 'dont',
               'what', 'where', 'when', 'how', 'why', 'to', 'at', 'of', 'with', 'my'}
    if (' '.join(words) in short or len(words) >= 3 and len(set(words) & grammar) >= 2):
        return 'en'
    return None


def prose_language_hint(text):
    """Script/grammar hint only; never present it as acoustic language proof."""
    detected = typed_text_language(text)
    if not detected and isinstance(text, str):
        han = len(re.findall(r'[\u4e00-\u9fff]', text))
        latin = len(re.findall(r'[A-Za-z]', text))
        if han >= 2 and han > latin:
            detected = 'zh'
    return detected


# Words only a dialect speaker says in conversation; one is enough. They are
# lexical evidence from the ASR text, labelled as such, never an acoustic
# label. Ambiguous ones are left out: 要得(到), 安逸, 晓得, 俺, 得劲, 额(=嗯).
DIALECT_MARKERS = (
    ('yue', 'cantonese', re.compile(
        r'[哋嘅咗嚟冇喺佢啱睇嘢]|唔(?:係|好|該|该|知|使|系)|乜嘢|點樣|係咪|系咪|傾偈'
        r'|(?<![一有])点样(?![子品本式])')),  # Qwen ASR writes Cantonese in simplified Mandarin
    ('zh', 'sichuan', re.compile(
        r'巴适|要得不|咋个|啥子|莫得|搞快|屋头|娃儿|瓜娃子|得行|撒子|耍嘛|好耍')),
    ('zh', 'henan', re.compile(r'中不中|弄啥嘞|弄啥咧|可中|恁(?!地)|夜儿个|美得很嘞')),
    ('zh', 'shaanxi', re.compile(r'嫽|咥|谝闲传|么麻达|美滴很|哈怂|额们|额滴')),
)
# More dialects the TTS can speak (11-20), only with [dialect_follow] on, so the default
# behaviour does not change before real dialect speakers have been tested.
EXTRA_DIALECT_MARKERS = (
    ('zh', 'dongbei', re.compile(r'咋整|嘎哈|唠嗑|埋汰|嘚瑟|嘎达|旮旯|瞅啥|整挺好|波棱盖|老鼻子')),
    ('zh', 'shandong', re.compile(r'杠赛|拉呱|俺寻思|夜来个|齁咸|齁甜')),
    ('zh', 'shanghai', re.compile(r'侬|阿拉|好伐|对伐|是伐|晓得伐|结棍|白相|辰光|老灵|搿个|伊拉')),
    ('zh', 'hunan', re.compile(r'么子|伢子|妹陀|霸得蛮|咯个')),
)
# A dialect heard by its words keeps being followed this long after the last one.
DIALECT_FOLLOW_SECONDS = 120
# FireRedLID groups (Windows sidecar) the TTS can speak; north/min/mandarin are not a
# follow: “北方官话” could be 东北、陕西、河南… and the TTS has no 闽南话.
LID_DIALECTS = {'zh yue': ('yue', 'cantonese'), 'zh wu': ('zh', 'shanghai'),
                'zh xinan': ('zh', 'sichuan'), 'zh xiang': ('zh', 'hunan')}
LID_MIN_CONFIDENCE = .9  # wrong ones were .97+ too (11-20), so two in a row is the real gate


def dialect_marker(text, *, extra=False):
    """(language, dialect, word) for the first dialect-only word, else None."""
    if not isinstance(text, str) or re.search(r'[“”‘’「」"\']|翻译|引用', text):
        return None
    for language, dialect, pattern in DIALECT_MARKERS + (EXTRA_DIALECT_MARKERS if extra else ()):
        match = pattern.search(text)
        if match:
            return language, dialect, match.group(0)
    return None


def validate_language(language, dialect):
    if language not in LANGUAGES or dialect not in DIALECTS:
        raise ValueError('invalid language or dialect')
    if (dialect in CHINESE_DIALECTS and language != 'zh'
            or dialect == 'cantonese' and language != 'yue'):
        raise ValueError('language and dialect mismatch')


CHAT_SCOPE = re.compile(r'(?i)chat|(?:本|这个|当前|这次|这段)(?:会话|对话|聊天)')
_SWITCH_VERBS = frozenset({'说回', '讲回', '改成', '改用', '改回', '换成', '换到', '换回',
                           '切换', '切换到', '切换成', '切到', '切成', '切回'})
_CHAT_LASTING = re.compile(r'继续|接下来|从现在|之后|后面都|[跟和陪]我(?:聊|说话|讲话)|都用|都说|都讲')
ROBOT_SCOPE = re.compile(r'以后|今后|往后|一直|永远|所有会话|全局|这台机器人')
# What may surround a request that only says how to talk (“小安妮，用河南话跟我说话吧”).
# Anything left over is content for this one reply: “用陕西话说一句话”.
_MANNER_WORDS = re.compile(
    r'(?:小?安妮|好不好|行不行|可以吗|好吗|行吗|能不能|可不可以|要不要|可以|能|请|麻烦'
    r'|你|您|咱们?|我们|都|就|还是|再|先|给我|跟我|和我|对我|同我|陪我|一起'
    r'|说话|讲话|聊天|聊聊|聊|交流|对话|沟通|说|讲'
    r'|吧|呗|啊|呀|嘛|了|哈|哦|喔|[\s，,。.!！?？~～、])+')


# Negations, ability questions, translation/quoting. 能不能/要不要/可不可以
# are requests, not negations: “能不能用粤语说”.
_NOT_A_REQUEST = re.compile(
    r'(?<!要)不要|别(?:用|说|讲)|不用|(?<!能)不能|不想|会说.*[吗么?？]'
    r'|(?:会|能|可以)(?:说|讲)[^，。！？!?个段句首点些]{0,6}[吗么?？]|翻译|引用'
    r'|怎么(?:说|讲|念|读|写)|咋(?:说|讲|念)|什么意思|啥意思|叫什么|叫啥')
_QUOTE_SPAN = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|"[^"]*"|\'[^\']*\'')
_ENGLISH_NAME_PATTERN = '|'.join(_ENGLISH_NAMES)
# Long rambling talks (“…比如说我在说汉语…”) are too ambiguous for a phrase regex;
# keep the fast path for crisp commands and let the decision model judge long turns.
LANGUAGE_FAST_MAX_CHARS = 40


def _language_quoted(text):
    """True only when a language name itself sits inside quotes (not an unrelated quoted word)."""
    for span in _QUOTE_SPAN.finditer(text):
        chunk = span.group(0)
        if re.search(_NAME_PATTERN, chunk) or re.search(rf'\b(?:{_ENGLISH_NAME_PATTERN})\b', chunk, re.I):
            return True
    return False


def _manner_only(text, match):
    return not _MANNER_WORDS.sub('', text[:match.start()] + text[match.end():])


def named_languages(text):
    """Every (language, dialect) the text names, whatever it says about it."""
    if not isinstance(text, str):
        return set()
    return {NAMES[name] for name in re.findall(_NAME_PATTERN, text)}


def unplaced_language_mention(text):
    """A named language the phrase rules can neither place nor rule out:
    “粤语聊天”“整点河南话”, or a long narrative naming a language. The decision model judges it."""
    if (not isinstance(text, str) or _NOT_A_REQUEST.search(text) or _language_quoted(text)
            or explicit_language_request(text) or explicit_language_stop(text)
            or explicit_language_clear(text)):
        return None
    matches = list(re.finditer(_NAME_PATTERN, text))
    return NAMES[matches[-1][0]] if matches else None


def stop_covers(stop, language, dialect):
    """Whether a “别说X了” (stop pair, ('zh', '*') for any dialect) covers this language."""
    return ((language, dialect) == stop
            or stop == ('zh', '*') and dialect not in {'unknown', 'mandarin'})


def explicit_language_stop(text):
    """“别说河南话了”“不要用粤语了”: (language, dialect) the user wants dropped."""
    if not isinstance(text, str) or re.search(r'引用|翻译|[“”‘’「」"\']', text):
        return None
    match = re.search(r'(?:别|不要|不用|甭|不想听)(?:再)?(?:用|说|讲)?\s*(方言|'
                      + _NAME_PATTERN + ')', text)
    if not match:
        return None
    pair = ('zh', '*') if match[1] == '方言' else NAMES[match[1]]
    # “你不用说普通话” drops nothing: Chinese is what she falls back to.
    return None if pair in {('zh', 'mandarin'), ('zh', 'unknown')} else pair


def explicit_language_request(text):
    """Conservative current-user command matcher, not a location/dialect classifier.

    scope: chat/robot when named; a request that only says how to talk holds for this
    chat only with 继续/切换/跟我聊 and the like (“切换普通话”“用东北话跟我聊”);
    bare (“你用陕西话”“说粤语吧”) or with content (“陕西话介绍一下自己”) it is this
    turn only (user decision 11-20, replacing 10-22). Long utterances (>40 chars) are
    left to the decision model via unplaced_language_mention instead of regex matching.
    """
    if (not isinstance(text, str) or len(text.strip()) > LANGUAGE_FAST_MAX_CHARS
            or _NOT_A_REQUEST.search(text) or _language_quoted(text)):
        return None
    lang = '|'.join(_ENGLISH_NAMES)
    english = re.search(
        r'\b(?:please\s+)?(?:speak|talk|reply|respond|answer|switch\s+to|use)'
        rf'\s+(?:to\s+me\s+)?(?:in\s+)?({lang})\b', text, re.IGNORECASE,
    ) or re.search(
        r'\b(?:tell|say|sing|read|explain|describe|introduce|speak|talk|reply|respond|answer)'
        rf'\b.{{0,40}}?\bin\s+({lang})\b', text, re.IGNORECASE,
    )
    if english and not re.search(r'\b(?:don.t|do\s+not|never|stop|translate|quote|what|how|can\s+you|could\s+you)\b',
                                 text, re.IGNORECASE):
        language, dialect = _ENGLISH_NAMES[english[1].lower()]
        scope = ('chat' if re.search(r'\b(?:this|current)\s+(?:chat|conversation)\b', text, re.IGNORECASE)
                 else 'robot' if re.search(r'\b(?:from\s+now\s+on|always|in\s+the\s+future)\b', text, re.IGNORECASE)
                 else 'turn')
        return dict(language=language, dialect=dialect, scope=scope)
    # “我想听你用俄语讲个故事”“来段粤语”“唱首粤语歌”“说两句日语”“切成英文”.
    # 来 needs a measure word: “原来英语这么难” is no request.
    modifier = r'(?:(?:正宗|地道|自然|标准|纯正)的)?\s*'
    measure = r'(?:个|一个|段|一段|句|一句|两句|几句|首|一首|点|一点|些)'
    match = re.search(r'(?:(说回|讲回|用|说|讲|唱|改成|改用|改回|换成|换到|换回|切换到|切换成|切到|切成|切回|切换)\s*'
                      + modifier + '(' + measure + r')?|(来)\s*' + measure + r'\s*' + modifier + r')\s*('
                      + _NAME_PATTERN + ')', text)
    if match:
        verb, counted, came, name = match.groups()
        one_off = bool(counted or came or verb == '唱')
    else:
        # Spoken order without 用: “陕西话介绍一下自己”“俄语来一段”. The verb must
        # read as an order, so “你英语说得真好”“中文讲究…” stay ordinary talk.
        match = re.search('(' + _NAME_PATTERN + r')\s*(?:来|给我|跟我|和我|帮我|对我|再)?\s*'
                          r'(?:介绍|回答|回复|打招呼|问候|夸|评价|描述|解释|讲讲|说说|聊聊|唱唱'
                          r'|(?:讲|说|聊|唱|来|念|读)(?:个|一|段|首|句|两|几|点|下|给|吧|呗))',
                          text)
        if not match:
            return None
        name, one_off, verb = match[1], True, None
    language, dialect = NAMES[name]
    scope = ('chat' if CHAT_SCOPE.search(text)
             else 'robot' if ROBOT_SCOPE.search(text)
             else 'chat' if not one_off and (_CHAT_LASTING.search(text) or (
                 verb in _SWITCH_VERBS and _manner_only(text, match)))
             else 'turn')
    return dict(language=language, dialect=dialect, scope=scope)


def explicit_language_clear(text):
    """“取消这个会话的俄语设置”“恢复默认语言”: chat, robot, any or None."""
    if (not isinstance(text, str) or not re.search(r'清除|清空|删除|取消|恢复默认', text)
            or not re.search(r'语言|语种|方言|' + _NAME_PATTERN, text)
            or re.search(r'不要|别|不清|引用|翻译|[“”‘’「」"\']', text)):
        return None
    return ('chat' if re.search(r'(?i)chat|(?:本|这个|当前|这次|这段)(?:会话|对话|聊天)', text)
            else 'robot' if re.search(r'机器人|全局|所有会话', text) else 'any')


def explicit_style_request(text):
    style = {}
    if re.search(r'引用|翻译|[“”‘’「」"\']', text):
        return style
    if re.fullmatch(r'(?:请)?(?:不要|不用)表演(?:[，, ]*(?:正常|平直|平淡)(?:地)?播报)?[。！! ]*', text):
        return {'delivery': 'natural'}
    if re.search(r'不要|别|不用|不能|不想', text):
        return style
    if re.search(r'(?:讲|说|语气|声音|表达).{0,12}(?:情绪丰富|有感情|抑扬顿挫)', text):
        style['delivery'] = 'expressive'
    elif re.search(r'(?:用|请|语气).{0,8}(?:平直|平淡|无感情|不要表演|正常播报)', text):
        style['delivery'] = 'natural'
    if re.search(r'(?:说|讲|语速|速度).{0,5}(?:慢|放慢)|慢一点', text):
        style['rate'] = .92
    elif re.search(r'(?:说|讲|语速|速度).{0,5}(?:快|加快)|快一点', text):
        style['rate'] = 1.10
    for token, emotion in [('温柔', 'warm'), ('安抚', 'calm'), ('平静', 'calm'),
                           ('严肃', 'serious'), ('调皮', 'playful'), ('俏皮', 'playful'),
                           ('兴奋', 'excited'), ('开心', 'excited'), ('高兴', 'excited'),
                           ('悲伤', 'sad'), ('伤心', 'sad'), ('嘲讽', 'sarcastic'),
                           ('反讽', 'sarcastic'), ('好奇', 'curious'),
                           ('不开心', 'sad'), ('不高兴', 'sad')]:
        guarded = r'(?<!不)' + token
        if re.search(r'(?:用|语气|说得|一点).{0,6}' + guarded + '|'
                     + guarded + r'.{0,6}(?:说|讲|语气)', text):
            style['emotion'] = emotion
    return style


class ReplyLanguageState:
    def __init__(self):
        self.preferences = {'robot': None, 'chat': None}
        self.identity = {}
        self.revision = 0
        self.confirmed_revision = -1
        self.styles = OrderedDict()
        self.dialect_follow_more = False  # [dialect_follow]: extra words + FireRedLID; survives reset
        self.reset({})

    def reset(self, identity):
        self.identity = dict(identity)
        self.observation = None
        self.typed_observation = None
        self.asr_text_observation = None
        self.asr_dialect = None
        self._lid_recent = []
        self.candidate = None
        self.first_pending = False
        self.last_candidate = None
        self.explicit = None
        self.style_request = {}
        self.intent = None
        self._intent_emotion_pending = False
        self._intent_once = False
        self.response = None
        self.application = 'unknown'
        self.last_decision = None
        self.actual_text_language = 'unknown'
        self.styles.clear()
        self.locked_turns = set()
        self.active_turn_id = None
        self.serious_context = False
        self.last_activity = time.monotonic()
        self.confirmed_revision = -1
        self.seen_candidates = set()
        self._last_hint = self.instruction_hint()
        self.revision += 1

    def _refresh_revision(self):
        hint = self.instruction_hint()
        if hint != self._last_hint:
            self._last_hint = hint
            self.revision += 1

    def load_preferences(self, preferences):
        self.preferences = {key: preferences.get(key) for key in ('robot', 'chat')}
        self._refresh_revision()

    def default_selection(self):
        for scope in ('chat', 'robot'):
            row = self.preferences[scope]
            if row:
                return dict(language=row['language'], dialect=row['dialect'], source=f'{scope}_preference')
        return dict(language='zh', dialect='unknown', source='runtime_default')

    def selection(self):
        if self.explicit:
            return {**self.explicit, 'source': 'explicit_user'}
        if self.typed_observation:
            # Typed natural language follows the current user unless an explicit
            # saved preference already answers which language should be used.
            if any(self.preferences.values()):
                return self.default_selection()
            return dict(language=self.typed_observation['language'], dialect='unknown',
                        source='typed_text')
        if self.candidate and self.first_pending:
            return dict(self.candidate)
        if self.intent:
            saved = self.default_selection()
            if (any(self.preferences.values()) and (self.intent['language'], self.intent['dialect'])
                    != (saved['language'], saved['dialect'])):
                # “这个会话一直用俄语” outranks the model's own guess from Chinese input.
                return {**saved, 'emotion': self.intent.get('emotion', 'neutral')}
            return dict(self.intent)
        if self._dialect_followed() and not any(self.preferences.values()):
            # Saved preferences keep their one-reply first follow only.
            return dict(language=self.asr_dialect['language'], dialect=self.asr_dialect['dialect'],
                        source='asr_lexicon')
        if self.asr_text_observation and not any(self.preferences.values()) and not self.candidate:
            return dict(language=self.asr_text_observation['language'], dialect='unknown',
                        source='asr_text_heuristic')
        return self.default_selection()

    def observe(self, observation):
        now = time.monotonic()*1000
        if any(observation.get(k) != self.identity.get(k) for k in IDENTITY_KEYS):
            return False
        stamp = observation.get('observed_monotonic_ms')
        text = observation.get('text', '').strip()
        if (not isinstance(stamp, (float, int)) or not 0 <= now-stamp <= 3000
                or not text or re.fullmatch(r'[\s嗯啊哦呃唔,.，。!?！？]+', text)
                or observation.get('language') not in LANGUAGES):
            return False
        if time.monotonic()-self.last_activity > 180:
            self.candidate = self.intent = None
            self.last_candidate = None
            self.first_pending = False
            self.seen_candidates.clear()
            self._lid_recent.clear()
        self.last_activity = time.monotonic()
        self.observation = {**observation, 'dialect': 'unknown', 'dialect_candidate': None,
                            'dialect_confidence': None, 'evidence_level': 'asr_language'}
        # An ASR zh label cannot identify a province. Only observed language is followed here.
        candidate = dict(language=observation['language'], dialect='unknown', source='asr_language')
        pair = (candidate['language'], candidate['dialect'])
        # A coarse zh result must not repeatedly erase an inferred province dialect.
        if not (self.candidate and self.candidate['language'] == candidate['language']
                and self.candidate['dialect'] != 'unknown'):
            if pair != self.last_candidate:
                self.candidate = candidate
                self.last_candidate = pair
                self.first_pending = pair not in self.seen_candidates
        self._refresh_revision()
        if self.response is not None:
            self.application = 'next_turn'
        return True

    def user_request(self, text, *, input_source='asr_transcript'):
        previous_hint = self.instruction_hint()
        request = explicit_language_request(text)
        stop = explicit_language_stop(text) if request is None else None
        if stop:
            # A stable prefix of this same utterance (“这句用河南话，不，别…”) is not in force.
            self.explicit = None
            current = self.selection()
            if stop_covers(stop, current['language'], current['dialect']):
                # “别说河南话了”: Mandarin from this reply on; the runtime clears the setting.
                request = dict(language='zh', dialect='mandarin', scope='turn')
                self.intent = self.candidate = self.last_candidate = None
                self.first_pending = False
        style = explicit_style_request(text)
        language = typed_text_language(text) if input_source == 'typed' else None
        self.typed_observation = ({'language': language, 'dialect': 'unknown',
                                   'source': 'typed_text', 'evidence_level': 'typed_text_heuristic'}
                                  if language else None)
        if input_source == 'asr_transcript':
            hint = prose_language_hint(text)
            self.asr_text_observation = ({'language': hint, 'dialect': 'unknown',
                                          'source': 'asr_text_heuristic',
                                          'evidence_level': 'text_heuristic'} if hint else None)
            self._hear_dialect(text, request)
        else:
            self.asr_text_observation = None
        # Stable prefixes can be extended by negation/correction. Re-evaluate the
        # whole authoritative prefix/final instead of keeping an earlier command.
        self.explicit = request
        self.style_request = style
        # Distinguish a sad acting instruction from a person's reported distress.
        self.serious_context = bool(re.search(
            r'严肃|求助|去世|焦虑|痛苦|(?:我很|我好|我真的|我感到|我现在|我有点|我太|我特别).{0,6}'
            r'(?:难过|伤心|生气)|我(?:很)?难过', text))
        self._refresh_revision()
        return previous_hint != self.instruction_hint()

    def _hear_dialect(self, text, request):
        """Follow a dialect the user is speaking, by its words in the ASR text.

        Runs on stable partials, so the prompt update usually lands before
        smart_turn starts the reply. "说普通话" and other explicit requests win.
        """
        if request:
            self.asr_dialect = None
            return
        found = dialect_marker(text, extra=self.dialect_follow_more)
        if not found:
            return
        language, dialect, word = found
        self.asr_dialect = {'language': language, 'dialect': dialect, 'evidence': word,
                            'source': 'asr_lexicon', 'evidence_level': 'lexical_inference',
                            'at': time.monotonic()}
        pair = (language, dialect)
        if pair != self.last_candidate:
            self.candidate = dict(language=language, dialect=dialect, source='asr_lexicon')
            self.last_candidate = pair
            self.first_pending = pair not in self.seen_candidates

    def hear_lid(self, label, confidence):
        """FireRedLID heard this sentence's dialect group (11-20). Two sentences in a row of a
        group the TTS can speak are followed like a dialect word; two of Mandarin end it.
        Explicit requests and dialect words in her own text win."""
        if not self.dialect_follow_more or self.explicit or not isinstance(label, str):
            return False
        if type(confidence) not in (int, float) or confidence < LID_MIN_CONFIDENCE:
            return False
        self._lid_recent = (self._lid_recent + [label])[-2:]
        if len(self._lid_recent) < 2 or self._lid_recent[0] != label:
            return False
        heard = self.asr_dialect if self._dialect_followed() else None
        pair = LID_DIALECTS.get(label)
        if pair is None:
            if label == 'zh mandarin' and heard and heard['source'] == 'acoustic_lid':
                self.asr_dialect = None
                self._refresh_revision()
                return True
            return False
        if heard and heard['source'] == 'asr_lexicon' and (heard['language'], heard['dialect']) != pair:
            return False
        changed = not (heard and (heard['language'], heard['dialect']) == pair)
        self.asr_dialect = {'language': pair[0], 'dialect': pair[1],
                            'evidence': f'{label} {confidence:.2f}', 'source': 'acoustic_lid',
                            'evidence_level': 'acoustic_inference', 'at': time.monotonic()}
        if changed:
            # same path as a dialect word: the voice may follow before the prompt is confirmed
            self.candidate = dict(language=pair[0], dialect=pair[1], source='asr_lexicon')
            self.last_candidate = pair
            self.first_pending = pair not in self.seen_candidates
            self._refresh_revision()
        return changed

    def _dialect_followed(self):
        heard = self.asr_dialect
        return bool(heard and time.monotonic() - heard['at'] <= DIALECT_FOLLOW_SECONDS)

    def adopt_request(self, language, dialect, scope):
        """A request the decision model recognised after the phrase rules missed it."""
        validate_language(language, dialect)
        self.explicit = dict(language=language, dialect=dialect, scope=scope)
        self.asr_dialect = None
        if self.response is not None and not self.response['text_started']:
            # The reply has begun but no text yet: its voice can still follow.
            self.response.update(language=language, dialect=dialect, source='explicit_user')
        self._refresh_revision()

    def reply_intent(self, *, language, dialect='unknown', evidence='', emotion='neutral', reason='',
                     transcript='', confirmed=False):
        """confirmed: the decision model judged the current utterance a request for it."""
        dialect = normalize_dialect(dialect)
        if dialect == 'cantonese' and language == 'zh':
            language = 'yue'
        validate_language(language, dialect)
        requested = explicit_language_request(transcript)
        if (dialect not in {'unknown', 'mandarin', 'cantonese'} and not confirmed
                and (not requested or (requested['language'], requested['dialect'])
                     != (language, dialect))):
            # Evidence is a phrase the user really said: the sidecar's stable
            # text, or the main ASR final when the sidecar is off (default).
            # An explicit "用陕西话…" request needs none.
            stable = (self.observation or {}).get('text', '')
            if not evidence.strip() or (evidence not in stable and evidence not in transcript):
                raise ValueError('dialect inference requires a phrase from the current utterance')
            if self.observation:
                self.observation = {**self.observation, 'dialect_candidate': dialect,
                                    'evidence_level': 'lexical_inference',
                                    'dialect_source': 'llm_inferred',
                                    'dialect_evidence': evidence[:120]}
        from annie_core.speech_style import choose_speech_style
        choose_speech_style(language=language, dialect=dialect, emotion=emotion)
        self.intent = dict(language=language, dialect=dialect, emotion=emotion,
                           source='llm_inferred' if evidence else 'llm_early', reason=reason[:120])
        self._intent_emotion_pending = self.response is None or self.active_turn_id in self.locked_turns
        explicit = self.explicit or {}
        self._intent_once = bool(confirmed and explicit.get('scope') == 'turn'
                                 and (explicit.get('language'), explicit.get('dialect')) == (language, dialect))
        pair = (language, dialect)
        if evidence and pair != self.last_candidate:
            self.candidate = dict(self.intent)
            self.last_candidate = pair
            self.first_pending = pair not in self.seen_candidates
        # An early optional FC may set expression; it cannot retroactively alter response language.
        if self.response is not None and self.active_turn_id not in self.locked_turns:
            chosen_emotion = self.style_request.get('emotion', emotion)
            chosen_source = 'explicit_user' if self.style_request else 'llm_early'
            self.response['emotion'] = chosen_emotion
            self.response['source'] = chosen_source
            if self.active_turn_id in self.styles:
                self.styles[self.active_turn_id]['emotion'] = chosen_emotion
                self.styles[self.active_turn_id]['source'] = chosen_source
        elif self.response is not None:
            self.application = 'next_turn'
        self._refresh_revision()

    def mark_serious(self):
        """Decision-model safety valve: keep laughs/banter out of this turn's reply."""
        previous_hint = self.instruction_hint()
        self.serious_context = True
        if self.response is not None:
            self.response['serious'] = True
        if self.active_turn_id in self.styles:
            self.styles[self.active_turn_id]['serious'] = True
        self._refresh_revision()
        return previous_hint != self.instruction_hint()

    def instruction_hint(self):
        selected = self.selection()
        serious_note = ('\n【严肃倾诉】用户正在倾诉难过、困难或求助，认真温柔接住，'
                        '不开玩笑，不发笑声标记。' if self.serious_context else '')
        if (not self.observation and not self.typed_observation and not any(self.preferences.values())
                and not self.explicit and not self.style_request and not self.intent
                and not self.candidate and not self._dialect_followed()):
            return ('\n【语音表达】默认按当前用户实际交谈语种自然回应；英语对话用英语，中文对话用中文，'
                    '不要把基础人格的中文描述误当作输出语言约束。'
                    '这一轮整句是外语时就用该语言回答，不要改用中文点评。'
                    '根据语境与人格安排重音与标点节奏，'
                    '不写情绪标签/JSON/旁白；明确情绪要求优先。'
                    'select_reply_style可选提前提出具体语气，不必每轮调用，不等待工具再开口。'
                    + serious_note)
        saved = {'chat_preference': '本会话', 'robot_preference': '这台机器人'}.get(selected['source'])
        lasting = self.explicit and self.explicit.get('scope') in {'chat', 'robot'}
        # The model follows a name, not a code: 10/22 “ru” alone kept Chinese replies.
        name = SPOKEN_NAMES.get((selected['language'], selected['dialect']),
                                SPOKEN_NAMES.get((selected['language'], 'unknown'), ''))
        return ('\n【语音表达】目标语种=' + selected['language'] + '；方言=' + selected['dialect']
                + (f'（{name}）' if name else '')
                + (f'；这是用户保存的{saved}语言设置：全程用{name}回答，用户这一轮说中文或别的语言'
                   f'也用{name}回答，不要跟着用户切换，历史里别的语言不算；'
                   '只有用户这一轮明确要求换语言才换' if saved else '')
                + (f'；用户这一轮要求{"以后" if self.explicit["scope"] == "robot" else "这次聊天"}'
                   f'一直用{name}，已替你保存，简短答应就行，之后用户说别的语言也继续用{name}'
                   if lasting else '')
                + ('；当前用户用此语种交流，优先用对应语种自然回答；不因历史中文回复改回中文'
                   if selected['source'] in {'typed_text', 'asr_text_heuristic'} else '')
                + ('；用户正用这种方言说话（' + ('听口音判断' if self.asr_dialect['source'] == 'acoustic_lid'
                                              else '说了“' + self.asr_dialect['evidence'] + '”')
                   + '），用它地道的口语词回答，不要只换一两个词'
                   if selected['source'] == 'asr_lexicon' and self.asr_dialect else '')
                + ('；新候选首次跟随一句，之后按语境自然延续或恢复默认' if self.first_pending else '')
                + ('；最近观察=' + self.candidate['language'] + '/' + self.candidate['dialect']
                   + '，非首次可按语境继续或恢复保存默认，不强制每轮跟随' if self.candidate else '')
                + ('；本轮用户表达要求=' + str(self.style_request) if self.style_request else '')
                + '；自然使用对应口语词汇和标点，只输出可朗读文本，不写情绪标签/JSON/旁白。'
                + '引用、翻译、句中夹杂外语词时不机械跟随'
                + ('。' if saved or lasting else '；这一轮整句是外语时仍用该语言回答。')
                + '输入情绪只供温和回应参考。'
                + '仅当前用户明确要求保存/清除Chat或机器人语言偏好时调用对应工具，成功才说已保存。'
                + '可选select_reply_style供有证据的方言推断/语境选择，不必每轮调用，不等待工具再开口。'
                + serious_note)

    def spoken_hint(self):
        """The same choice for the text model that writes her words: a line, and only when it is
        not plain Mandarin talk (its portrait already says to answer in the other's own way)."""
        selected = self.selection()
        pair = (selected['language'], selected['dialect'])
        name = SPOKEN_NAMES.get(pair, SPOKEN_NAMES.get((pair[0], 'unknown'), ''))
        lasting = (selected['source'] in {'chat_preference', 'robot_preference'}
                   or bool(self.explicit and self.explicit.get('scope') in {'chat', 'robot'}))
        lines = []
        if name and pair not in {('zh', 'unknown'), ('zh', 'mandarin')}:
            lines.append(f'一直用{name}说，对方说别的话也用{name}。' if lasting else f'这一句用{name}说。')
            lines.append('用地道的口语词，不是只换一两个字。')
        elif lasting:
            lines.append('一直说普通话。')
        if self.style_request:
            lines.append('对方要的语气：' + '、'.join(str(value) for value in self.style_request.values()) + '。')
        if self.serious_context:
            lines.append('对方正说着难过或要紧的事，别开玩笑，别发笑声。')
        return '\n【怎么说】' + ''.join(lines) if lines else ''

    def confirm(self, revision):
        if revision == self.revision:
            self.confirmed_revision = revision

    def _chosen(self):
        """(language, dialect and tone for a reply that begins now, whether the prompt says so already)."""
        selected = self.selection()
        confirmed = self.confirmed_revision == self.revision
        # A direct typed-language target is known locally even while a provider
        # prompt update is unconfirmed. This does not verify actual LLM wording.
        # Dialect words in this very utterance are local evidence too: the
        # voice follows now, the wording catches up once the prompt lands.
        if not confirmed and selected['source'] not in {'explicit_user', 'typed_text',
                                                        'asr_lexicon'}:
            selected = self.default_selection()
        return selected, confirmed

    def _spoken_as(self, selected):
        return {**selected, 'delivery': 'contextual', **self.style_request,
                **({'source': 'explicit_user'} if self.style_request else {}),
                'serious': self.serious_context,
                'input_emotion': (self.observation or {}).get('emotion', 'neutral')}

    def response_started(self):
        if self.response is not None:  # FC continuation belongs to the same logical reply.
            return
        self.actual_text_language = 'unknown'
        selected, confirmed = self._chosen()
        self.response = {**self._spoken_as(selected), 'revision': self.revision, 'text_started': False}
        if 'emotion' in selected:
            self._intent_emotion_pending = False
        self.application = 'current' if confirmed else 'unknown'
        self.last_decision = dict(self.response)
        if ((confirmed or selected['source'] == 'asr_lexicon')
                and self.first_pending and not self.explicit):
            self.first_pending = False
            self.seen_candidates.add((selected["language"], selected["dialect"]))
            self._refresh_revision()

    def first_text(self, turn_id):
        self.response_started()
        self.response['text_started'] = True
        self.active_turn_id = turn_id
        if turn_id not in self.styles:
            self.styles[turn_id] = dict(self.response)
            while len(self.styles) > 8:
                retired, _ = self.styles.popitem(last=False)
                self.locked_turns.discard(retired)

    def response_text_done(self, text):
        """Conservative text-only evidence; not TTS acoustic verification."""
        detected = prose_language_hint(text)
        self.actual_text_language = detected or 'unknown'

    def style_for(self, turn_id, *, own_mood=False):
        """How this turn is spoken; turn_id None is the reply about to begin. own_mood: her own
        feeling sets the tone, so what the other person sounds like does not set it for her."""
        from annie_core.speech_style import choose_speech_style
        data = (self.styles.get(turn_id) or self.response
                or (self._spoken_as(self._chosen()[0]) if turn_id is None else self.default_selection()))
        data = {'delivery': 'contextual', **data}
        if own_mood:
            data.pop('input_emotion', None)
        if data.get('source') == 'runtime_default':
            data = {**data, 'source': 'runtime_context'}
        return choose_speech_style(**{key: data[key] for key in (
            'language', 'dialect', 'emotion', 'input_emotion', 'source', 'rate', 'pitch', 'volume', 'serious',
            'delivery',
        ) if key in data})

    def response_finished(self):
        self.response = None
        self.active_turn_id = None
        self.explicit = None
        self.style_request = {}
        self.serious_context = False
        if self._intent_once:
            self.intent, self._intent_once = None, False
        if not self._intent_emotion_pending:
            # Language can naturally continue; a consumed acting intent cannot
            # pin unrelated later replies to the same sadness/excitement.
            for selection in (self.intent, self.candidate):
                if selection:
                    selection.pop('emotion', None)
        self._refresh_revision()

    def snapshot(self):
        age = ((time.monotonic()*1000-self.observation['observed_monotonic_ms'])
               if self.observation else None)
        return {'input': {**self.observation, 'age_ms': round(age, 1)} if self.observation else None,
                'typed_input': dict(self.typed_observation) if self.typed_observation else None,
                'asr_text_input': dict(self.asr_text_observation) if self.asr_text_observation else None,
                'asr_dialect': ({k: v for k, v in self.asr_dialect.items() if k != 'at'}
                                if self._dialect_followed() else None),
                'preferences': self.preferences,
                'target': self.selection(), 'llm_decision': self.last_decision,
                'revision': self.revision, 'confirmed_revision': self.confirmed_revision,
                'application': self.application, 'first_follow_pending': self.first_pending,
                'llm_actual_text_language': self.actual_text_language,
                'tts_audibly_verified_language': 'unknown'}
