#!/usr/bin/env bash
# Dedicated single-GPU Qwen server, not the H3 service. Run in the team's approved vLLM image.
set -euo pipefail
: "${QWEN_WEIGHTS:?Set QWEN_WEIGHTS to the authorized local FP8 weights directory}"
test -d "$QWEN_WEIGHTS"
export VLLM_WORKER_MULTIPROC_METHOD=spawn HF_HUB_OFFLINE=1
export VLLM_DEEP_GEMM_WARMUP=skip TOKENIZERS_PARALLELISM=false
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
unset PROAI_API_KEY PROAI_API_KEY_FILE QWEN_API_KEY QWEN_API_KEY_FILE
exec "${VLLM_PYTHON:-python3}" -m vllm.entrypoints.openai.api_server \
  --enforce-eager --gdn-prefill-backend triton \
  --model "$QWEN_WEIGHTS" --served-model-name Qwen3.8-27B-FP8 \
  --host 127.0.0.1 --port 18312 --tensor-parallel-size 1 \
  --max-model-len 32768 --max-num-seqs 16 --max-num-batched-tokens 8192 \
  --limit-mm-per-prompt '{"image":8,"video":0}' --disable-uvicorn-access-log
