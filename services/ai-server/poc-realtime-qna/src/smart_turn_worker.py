"""Process-isolated Smart Turn v3.2 ONNX runner (audio bytes on stdin)."""
from __future__ import annotations

import json
import subprocess
import sys

import numpy as np
import onnxruntime as ort
from transformers import WhisperFeatureExtractor


def main() -> None:
    model_path = sys.argv[1]
    audio_bytes = sys.stdin.buffer.read()
    decoded = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
         "-f", "f32le", "-ar", "16000", "-ac", "1", "pipe:1"],
        input=audio_bytes, capture_output=True, check=True, timeout=30,
    )
    samples = np.frombuffer(decoded.stdout, dtype=np.float32).copy()[-8 * 16000:]
    extractor = WhisperFeatureExtractor(chunk_length=8)
    features = extractor(
        samples, sampling_rate=16000, return_tensors="np", padding="max_length",
        max_length=8 * 16000, truncation=True, do_normalize=True,
    ).input_features
    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(
        model_path, sess_options=options, providers=["CPUExecutionProvider"]
    )
    probability = float(session.run(
        None, {"input_features": np.asarray(features, dtype=np.float32)}
    )[0][0].item())
    print(json.dumps({"probability": probability}))


if __name__ == "__main__":
    main()
