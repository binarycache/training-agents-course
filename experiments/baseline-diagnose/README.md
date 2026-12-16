# Where the base model fails: a per-attempt failure analysis

This folder reruns the Unit 1 baseline (Qwen3-1.7B, 257 MBPP test problems, 3 attempts each), keeps a full record of
every attempt, and sorts each failed attempt by the first thing that broke it. No model runs locally: the evaluation runs
on HF Jobs and the analysis is a plain Python script.

## Results (job 6b229cbe3772af0d27bd5891, a100-large, score 0.4712)

451 of 771 attempts failed at least one hidden test. 111 of 257 problems failed in all 3 attempts.

| Main cause of the failed attempt | Attempts | Score lost |
|---|---|---|
| Got the prompt's own example test wrong (94 of them never ran it) | 157 | 0.18 |
| Wrote `\n` as two characters inside the tool call, so its code never parsed | 138 | 0.18 |
| Passes the example, fails other hidden tests | 45 | 0.03 |
| Defined the function under another name than the tests call | 29 | 0.04 |
| Valid Python the course's sandbox refuses (`bin()`, nested comprehensions) | 27 | 0.03 |
| Tool-call JSON the server could not parse, so nothing ran | 26 | 0.03 |
| Crashed on hidden tests, called a missing helper, wrong arguments, other | 29 | 0.03 |

- After the `\n` error, the model's next run repeats it 734 of 1,030 times and parses only 153 times; 127 of the 138
  attempts it killed used all 6 turns. The teacher traces (`mbpp-teacher-traces`) contain this error in 3 of 1,380 traces.
- The teacher runs the example test in 1,262 of 1,380 traces (91%). The student ran it in 23% of its failed attempts and
  47% of its passed ones.

The visual write-up is `pages/base-model-failures.html`. `pages/sft-training-explainer.html` explains the SFT
settings, gradient accumulation and LoRA. Open either in a browser.

## Files

- `eval_diagnose.py`: `scripts/unit1/evaluate.py` plus a record of every attempt (messages, each tool result, the
  tail of each hidden test's error), printed into the logs as compressed `[blob]` lines and written to `/data`.
- `fetch_from_logs.py`: rebuilds `diagnose_records.jsonl` from a job's logs.
- `analyze.py`: one main cause per failed attempt (order documented at the top), flags, points lost, real examples.
- `results/`: `summary.json`, `examples.json` (up to 8 real attempts per cause) and the gzipped records of all 771 attempts.

## Run it

```bash
hf jobs uv run --detach --flavor a100-large --timeout 1h experiments/baseline-diagnose/eval_diagnose.py \
  --models Qwen/Qwen3-1.7B --num-samples 3
python3 -I experiments/baseline-diagnose/fetch_from_logs.py <job_id> out/diagnose_records.jsonl
python3 -I experiments/baseline-diagnose/analyze.py out/diagnose_records.jsonl out
```

About 5 minutes on an A100. For a trained model, mount it read-only as in Unit 2
(`-v hf://<you>/<repo>:/models/sft:ro`, `--models /models/sft --tokenizer Qwen/Qwen3-1.7B`). Scan a records file for
token patterns (`hf_`, `sk-`, `ghp_`, `AKIA`, `-----BEGIN`) before sharing it.
