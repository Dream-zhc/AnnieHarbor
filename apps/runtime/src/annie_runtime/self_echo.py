"""Her own voice heard back: pinyin, in order, within a short stretch of what she said (12-08)."""

import re

from pypinyin import lazy_pinyin

NASALS = (("ing", "in"), ("eng", "en"), ("ang", "an"))  # ASR: 硬 heard as 印


def _syllables(text):
    out = []
    for syllable in lazy_pinyin(re.sub(r"[^\u4e00-\u9fff]", "", text)):
        for back, front in NASALS:
            if syllable.endswith(back):
                syllable = syllable[: -len(back)] + front
                break
        out.append(syllable)
    return out


def _common(a, b):
    """Longest common subsequence length."""
    previous = [0] * (len(b) + 1)
    for x in a:
        current = [0]
        for j, y in enumerate(b, 1):
            current.append(previous[j - 1] + 1 if x == y else max(previous[j], current[j - 1]))
        previous = current
    return previous[-1]


def sounds_like_her(heard, said, *, ratio=0.7):
    """Four or more heard syllables, at least ratio of them in order inside a stretch of
    what she said at most two syllables longer: 额头印，哎，这 for …额头硬 + 哎，这味儿…."""
    h, s = _syllables(heard), _syllables(said)
    if len(h) < 4 or len(s) < 4:
        return False
    span = len(h) + 2
    return any(_common(h, s[i:i + span]) >= ratio * len(h) for i in range(max(1, len(s) - span + 1)))
