"""Make a private vLLM module overlay for Qwen-only kernel warmup."""

import os
from pathlib import Path

site = Path(os.environ["PYTHONPATH"].split(":")[0])
dst = Path(os.environ["RUN_DIR"]) / "qwen-runtime"
parts = ["vllm", "model_executor", "warmup", "kernel_warmup.py"]
if not site.is_absolute() or not (site / "vllm").is_dir():
    raise ValueError("First PYTHONPATH entry must be the absolute vLLM site-packages directory")
parent = site
overlay = dst
overlay.mkdir(exist_ok=False)
for n in parts[:-1]:
    if parent != site:
        for p in parent.iterdir():
            link = overlay / p.name
            if p.name != n and not link.is_symlink() and not link.exists():
                link.symlink_to(p)
    parent = parent / n
    overlay = overlay / n
    overlay.mkdir(exist_ok=True)
for p in parent.iterdir():
    if p.name != parts[-1] and not (overlay / p.name).is_symlink() and not (overlay / p.name).exists():
        (overlay / p.name).symlink_to(p)
source = (parent / parts[-1]).read_text()
# This service exclusively serves Qwen3.8. The upstream import pulls in
# MiniMax M3 sparse attention even on architectures which have no MSA layers.
old = "if current_platform.is_cuda():\n        # The MSA kernels"
new = 'if current_platform.is_cuda() and "minimax" in worker.vllm_config.model_config.hf_config.model_type.lower():\n        # The MSA kernels'
if source.count(old) != 1:
    raise RuntimeError("Not the historical vLLM version; do not apply this compatibility overlay")
(overlay / parts[-1]).write_text(source.replace(old, new))
