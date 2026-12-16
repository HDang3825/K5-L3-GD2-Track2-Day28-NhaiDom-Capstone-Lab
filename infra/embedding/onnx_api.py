"""Serve the laptop profile's MiniLM encoder through the embeddings API."""

from pathlib import Path

import numpy as np
import onnxruntime as ort
from fastapi import FastAPI
from pydantic import BaseModel
from tokenizers import Tokenizer

MODEL_DIR = Path("/models/paraphrase-multilingual-MiniLM-L12-v2")
tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
tokenizer.enable_truncation(max_length=512)
options = ort.SessionOptions()
options.intra_op_num_threads = 2
options.inter_op_num_threads = 1
session = ort.InferenceSession(
    str(MODEL_DIR / "onnx/model_quint8_avx2.onnx"),
    sess_options=options,
    providers=["CPUExecutionProvider"],
)
app = FastAPI()


class EmbeddingRequest(BaseModel):
    model: str
    input: str | list[str]


@app.post("/v1/embeddings")
def embeddings(request: EmbeddingRequest):
    texts = [request.input] if isinstance(request.input, str) else request.input
    data = []
    token_count = 0
    for start in range(0, len(texts), 8):
        encoded = tokenizer.encode_batch(texts[start : start + 8])
        mask = np.asarray([item.attention_mask for item in encoded], dtype=np.int64)
        inputs = {
            "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.asarray([item.type_ids for item in encoded], dtype=np.int64),
        }
        token_states = session.run(None, inputs)[0]
        weights = mask[:, :, None].astype(np.float32)
        vectors = (token_states * weights).sum(axis=1) / weights.sum(axis=1).clip(min=1)
        token_count += int(mask.sum())
        data.extend(
            {"object": "embedding", "index": start + index, "embedding": vector.tolist()}
            for index, vector in enumerate(vectors)
        )
    return {
        "object": "list",
        "model": request.model,
        "data": data,
        "usage": {"prompt_tokens": token_count, "total_tokens": token_count},
    }
