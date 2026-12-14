# Copyright 2024-2025 The Alibaba 3DAIGC Team Authors. Licensed under the Apache License 2.0.
# Adapted from LAM_Audio2Expression engines/infer.py Audio2ExpressionInfer.infer_streaming_audio
# (see ../README.md). Changes: runs on cuda or cpu; the audio before a chunk really is its left
# context (upstream never cleared is_initial_input, so every chunk started from silence); optional
# look-ahead audio as right context; the window is resampled in one piece, so chunk joints have
# no filter edges; RMS with numpy instead of librosa.
from math import gcd

import numpy as np
import torch

from .network import Audio2Expression
from .postprocess import (
    ARKitBlendShape,
    apply_frame_blending,
    apply_random_eye_blinks_context,
    apply_savitzky_golay_smoothing,
    smooth_mouth_movements,
    symmetrize_blendshapes,
)

FPS = 30
MODEL_RATE = 16000
WINDOW_FRAMES = 64  # every call looks at 64 frames (2.13 s) of audio, as upstream
MIN_CONTEXT_FRAMES = 8
IDENTITIES = 12


def _checkpoint_state(path, expected):
    state = torch.load(path, map_location="cpu", weights_only=False)["state_dict"]
    renamed = {}
    for key, value in state.items():
        key = key.removeprefix("module.").removeprefix("backbone.")
        # Saved with the old weight_norm (weight_g / weight_v); newer transformers build the
        # positional convolution with the parametrization API (original0 / original1).
        for old, new in ((".weight_g", ".parametrizations.weight.original0"),
                         (".weight_v", ".parametrizations.weight.original1")):
            if key not in expected and key.endswith(old) and key[:-len(old)] + new in expected:
                key = key[:-len(old)] + new
            elif key not in expected and key.endswith(new) and key[:-len(new)] + old in expected:
                key = key[:-len(new)] + old
        renamed[key] = value
    return renamed


def _postprocess(expression, processed, volume, blinks):
    expression = smooth_mouth_movements(expression, processed, volume)
    expression = apply_frame_blending(expression, processed)
    expression, _ = apply_savitzky_golay_smoothing(expression, window_length=5)
    expression = symmetrize_blendshapes(expression)
    if blinks:
        expression = apply_random_eye_blinks_context(expression, processed_frames=processed)
    return expression


class StreamingAudio2Expression:
    """LAM-A2E: speech at any integer sample rate -> 52 ARKit weights (0..1) at 30 fps."""

    names = tuple(ARKitBlendShape)

    def __init__(self, checkpoint, config_path, device="cpu", identity=0, blinks=True):
        model = Audio2Expression(str(config_path))
        model.load_state_dict(_checkpoint_state(checkpoint, set(model.state_dict())), strict=True)
        self.model = model.to(device).eval()
        self.device = device
        self.blinks = blinks
        self.identity = torch.zeros(1, IDENTITIES, device=device)
        self.identity[0, identity] = 1

    @staticmethod
    def new_state():
        return {"history": np.zeros(0, np.float32), "expression": None, "volume": None}

    def infer(self, audio, lookahead, rate, state):
        """Frames for `audio` (float32 at `rate`, a whole number of 1/30 s frames). `lookahead`
        is the audio right after it, used only as context. Returns (frames, new_state)."""
        hop = rate // FPS
        if rate % FPS or len(audio) % hop or len(lookahead) % hop:
            raise ValueError("audio must be whole 1/30 s frames")
        count, ahead = len(audio) // hop, len(lookahead) // hop
        if count < 1 or count + ahead > WINDOW_FRAMES - MIN_CONTEXT_FRAMES:
            raise ValueError(f"chunk of {count}+{ahead} frames does not fit the window")
        window = WINDOW_FRAMES * hop
        joined = np.concatenate([state["history"], audio, lookahead]).astype(np.float32)[-window:]
        joined = np.pad(joined, (window - len(joined), 0))
        divisor = gcd(MODEL_RATE, rate)
        model_audio = resample_audio(joined, MODEL_RATE // divisor, rate // divisor)
        length = MODEL_RATE * WINDOW_FRAMES // FPS  # 34133 samples, as upstream
        model_audio = np.pad(model_audio, (max(0, length - len(model_audio)), 0))[-length:]
        with torch.inference_mode():
            predicted = self.model({
                "id_idx": self.identity,
                "input_audio_array": torch.from_numpy(np.ascontiguousarray(model_audio))[None].to(self.device),
            })
        predicted = predicted[0].float().cpu().numpy()
        frames = predicted[WINDOW_FRAMES - count - ahead:WINDOW_FRAMES - ahead]

        padded = np.pad(audio, (hop // 2, hop - hop // 2))[:count * hop]
        volume = np.sqrt(np.mean(np.square(padded.reshape(count, hop), dtype=np.float64), axis=1))
        previous = state["expression"]
        if previous is None:
            frames = _postprocess(frames, 0, volume, self.blinks)
            expression, volumes = frames.copy(), volume
        else:
            done = len(previous)
            frames = _postprocess(np.concatenate([previous, frames]), done,
                                  np.concatenate([state["volume"], volume]), self.blinks)[done:]
            expression = np.concatenate([previous, frames])[-WINDOW_FRAMES:]
            volumes = np.concatenate([state["volume"], volume])[-WINDOW_FRAMES:]
        state = {"history": np.concatenate([state["history"], audio])[-window:].astype(np.float32),
                 "expression": expression, "volume": volumes}
        return np.clip(frames, 0.0, 1.0).astype(np.float32), state


def resample_audio(audio, up, down):
    if up == down:
        return audio
    from scipy.signal import resample_poly

    return resample_poly(audio, up, down).astype(np.float32)
