# Copyright 2024-2025 The Alibaba 3DAIGC Team Authors. Licensed under the Apache License 2.0.
# From LAM_Audio2Expression models/encoder/wav2vec.py (see ../README.md): only the inference
# encoder is kept; attention maps are no longer requested (they were never used).
import torch.nn as nn
import torch.nn.functional as F
from transformers import Wav2Vec2Model as _Wav2Vec2Model
from transformers.modeling_outputs import BaseModelOutput


def linear_interpolation(features, input_fps, output_fps, output_len=None):
    features = features.transpose(1, 2)
    seq_len = features.shape[2] / float(input_fps)
    if output_len is None:
        output_len = int(seq_len * output_fps)
    output_features = F.interpolate(features, size=output_len, align_corners=True, mode='linear')
    return output_features.transpose(1, 2)


class Wav2Vec2Model(_Wav2Vec2Model):
    def __init__(self, config):
        super().__init__(config)
        self.lm_head = nn.Linear(1024, 32)

    def forward(self, input_values, attention_mask=None, frame_num=None):
        hidden_states = self.feature_extractor(input_values)
        hidden_states = hidden_states.transpose(1, 2)
        hidden_states = linear_interpolation(hidden_states, 50, 30, output_len=frame_num)
        hidden_states = self.feature_projection(hidden_states)[0]
        encoder_outputs = self.encoder(hidden_states, attention_mask=attention_mask,
                                       output_attentions=False, output_hidden_states=False,
                                       return_dict=True)
        return BaseModelOutput(last_hidden_state=encoder_outputs[0])
