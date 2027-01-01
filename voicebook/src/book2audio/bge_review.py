"""Offline CPU inference for a trusted, locally installed Voicebook BGE checkpoint."""

import hashlib
import json
import sys
from itertools import islice
from pathlib import Path


def main(root):
    import torch
    from safetensors import safe_open
    from tokenizers import Tokenizer
    from transformers import BertConfig, BertModel

    weights = root / "tuned.safetensors"
    selection = json.loads((root / "selection.json").read_text(encoding="utf-8"))
    if hashlib.sha256(weights.read_bytes()).hexdigest() != selection["sha"]:
        raise ValueError("Invalid checkpoint")
    torch.set_num_threads(4)
    tok = Tokenizer.from_file(str(root / "tokenizer.json"))
    tok.enable_truncation(160)
    tok.enable_padding(length=160)
    cfg = BertConfig.from_json_file(str(root / "config.json"))
    cfg._attn_implementation = "eager"
    with safe_open(weights, framework="pt") as f:
        labels = json.loads(f.metadata()["labels"])
        chosen = json.loads(f.metadata()["chosen"])
        if chosen != selection["chosen"]:
            raise ValueError("Mismatched calibration")
        seen = f.get_tensor("seen")
        bert, head = BertModel(cfg), torch.nn.Linear(cfg.hidden_size, len(labels) + 1)
        for prefix, layer in (("bert.", bert), ("head.", head)):
            layer.load_state_dict({k[len(prefix) :]: f.get_tensor(k) for k in f.keys() if k.startswith(prefix)})
            layer.eval()

    with torch.inference_mode():
        texts = map(json.loads, sys.stdin)
        while batch := list(islice(texts, 32)):
            ids = torch.tensor([item.ids for item in tok.encode_batch(batch)])
            cls = bert(input_ids=ids, attention_mask=(ids != 0).long()).last_hidden_state[:, 0]
            scores = head(cls).sigmoid()
            for row in scores:
                probs = row[:-1] * (1 - row[-1]) if chosen["gate"] else row[:-1]
                print(
                    json.dumps(
                        [
                            labels[i]
                            for i in probs.argsort(descending=True).tolist()
                            if seen[i] and probs[i] >= chosen["threshold"]
                        ]
                    )
                )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
