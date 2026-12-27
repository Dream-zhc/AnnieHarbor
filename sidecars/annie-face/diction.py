"""Optional lipsync-2d cues for the Sora preview. The A2F / actuator weights stay intact."""
import hashlib
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parent / "models" / "lipsync_student_streaming_fp32.onnx"
REVISION = "ab2160dd6fbb0886c6adee1d1fae6ef0d524ca8f"
SHA256 = "25e7145e9cc408b82d33a2972db1271a4fe315b8868fbe860c862d4d0f5e5782"
STEP = 320  # 20 ms at 16 kHz
LOOKAHEAD = 2  # streaming outputs lag the corresponding PCM by 40 ms


def verified(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("lipsync-2d 模型校验失败")
    return data


def load_model(path=MODEL):
    import onnxruntime as ort
    from lipsync_2d.features import extract_log_mel_np

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    session = ort.InferenceSession(verified(path), sess_options=opts, providers=["CPUExecutionProvider"])
    return lambda: LipStream(session, extract_log_mel_np)


class LipStream:
    """One state per utterance. Advance with the same resampled PCM A2F saw, even on a no-output call."""

    def __init__(self, session, features):
        self.session, self.features = session, features
        self.h = np.zeros((1, 1, 1), np.float32)
        self.cache = np.zeros((1, 288, 248), np.float32)
        self.audio = np.zeros(STEP, np.float32)
        self.curves = np.empty((0, 3), np.float32)
        self.start = -LOOKAHEAD

    def push(self, pcm, last):
        # One previous hop covers the causal mel window. No per-chunk gain or padding at seams.
        self.audio = np.concatenate((self.audio, pcm))
        if last:
            self.audio = np.pad(self.audio, (0, -len(self.audio) % STEP + LOOKAHEAD * STEP))
        n = (len(self.audio) // STEP - 1) * STEP
        if not n:
            return
        mel = self.features(self.audio[:n + STEP], norm="fixed", causal=True)[2:]
        self.audio = self.audio[n:].copy()
        _, _, curves, self.h, self.cache = self.session.run(
            None, {"mel_chunk": mel[None], "h_in": self.h, "conv_cache_in": self.cache})
        if curves.shape != (1, n // STEP, 3) or not np.isfinite(curves).all():
            raise ValueError("invalid lip curves")
        self.curves = np.concatenate((self.curves, curves[0]))
        # Bound memory if the GPU stops producing frames.
        if len(self.curves) > 150:
            self.start += len(self.curves) - 150
            self.curves = self.curves[-150:]

    def sample(self, first, count):
        # Use A2F's absolute frame index, never packet arrival time. Interpolate 50 -> 30 Hz.
        t = np.arange(first, first + count) * (50 / 30) - self.start
        if not count or t[0] < 0 or t[-1] >= len(self.curves):
            return None
        idx = np.arange(len(self.curves))
        # Smooth across packet boundaries, centred one 20 ms hop ahead: lips prepare
        # the vowel before the audible attack. Only use audio already available.
        taps = t[:, None] + np.arange(-1, 4)
        samples = np.stack([np.interp(taps, idx, c) for c in self.curves.T], axis=2)
        return np.average(samples, axis=1, weights=[1, 2, 3, 2, 1]).astype(np.float32)


if __name__ == "__main__":
    from huggingface_hub import hf_hub_download

    source = hf_hub_download("Lumonopolis/lipsync-2d", "onnx/" + MODEL.name, revision=REVISION)
    MODEL.parent.mkdir(exist_ok=True)
    tmp = MODEL.with_suffix(".part")
    tmp.write_bytes(verified(Path(source)))
    load_model(tmp)
    tmp.replace(MODEL)
    print("已安装并校验 3D 咬字辅助模型", MODEL.name)
