"""Run a private llama.cpp server with continuous batching and no prompt reuse."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path


def command(
    server: Path,
    model: Path,
    port: int,
    slots: int,
    context: int,
    alias: str,
    *,
    pool: int | None = None,
    prompt_draft: bool = False,
    gpu_greedy: bool = False,
    long_generation: bool = False,
    direct_decode: bool = False,
    low_latency: bool = False,
    gpu_fp16_kv: bool = False,
) -> list[str]:
    if not 1 <= slots <= 64 or not 1024 <= port <= 65535 or context < 1024:
        raise ValueError("invalid slot count, port or context")
    if not alias.strip() or not model.is_file() or not server.is_file():
        raise ValueError("provide a local server, GGUF file and model alias")
    if pool is not None and not context <= pool <= slots * context:
        raise ValueError("pool must fit a complete request and not exceed the static allocation")
    if long_generation:
        gpu_greedy = prompt_draft = True
    if low_latency and not direct_decode:
        raise ValueError("low latency requires direct decoding")
    if direct_decode:
        if prompt_draft:
            raise ValueError("direct decoding cannot enable speculative proposals")
        gpu_greedy = True
    precision = "f16" if gpu_fp16_kv else "q8_0"
    args = [
        str(server.resolve()),
        "--model",
        str(model.resolve()),
        "--alias",
        alias,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--offline",
        "--no-webui",
        "--no-slots",
        "--no-context-shift",
        "--no-cache-prompt",
        "--cache-ram",
        "0",
        "--parallel",
        str(slots),
        "--ctx-size",
        str(pool or context * slots),
        "--cont-batching",
        "--flash-attn",
        "on",
        "--cache-type-k",
        precision,
        "--cache-type-v",
        precision,
        "--reasoning",
        "off",
        "--log-verbosity",
        "3",
    ]
    if gpu_fp16_kv:
        # Keep the model fully on the GPU when the larger live KV allocation
        # would make the server's automatic fitting move layers onto the CPU.
        args.extend(["--gpu-layers", "all"])
    if pool is not None:
        args.extend(
            [
                "--kv-unified",
                "--kv-unified-per-slot",
                str(context),
                "--no-cache-idle-slots",
                "--kv-unified-preempt",
            ]
        )
    if direct_decode:
        # A single target decoder avoids draft verification and variable-size
        # lookahead batches. Keep the original context limits and slot count.
        args.extend(["--threads", "1" if low_latency else "4", "--spec-type", "none"])
        if low_latency:
            # Leave host cores available to the API and isolated verification.
            args.extend(["--threads-batch", "1", "--slot-prompt-similarity", "0"])
    if prompt_draft:
        # Match only the active sequence. The target model verifies every draft.
        match, length = (4, 10) if gpu_greedy else (6, 8)
        if long_generation:
            # Fewer false continuations on prose while retaining short source copies.
            match, length = 5, 7
            args.extend(["--threads", "4"])
        args.extend(
            [
                "--spec-type",
                "ngram-simple",
                "--spec-ngram-simple-size-n",
                str(match),
                "--spec-ngram-simple-size-m",
                str(length),
                "--spec-ngram-simple-min-hits",
                "1",
            ]
        )
    if gpu_greedy:
        # Dedicated temperature-zero server. Keep the normal sampler chain
        # for general-purpose clients and leave all context limits intact.
        args.extend(
            [
                "--backend-sampling",
                "--samplers",
                "temperature",
                "--temp",
                "0",
                "--batch-size",
                str(min(2048 if direct_decode else 8192, pool or context * slots)),
                "--ubatch-size",
                str(min(512 if direct_decode else 1536, pool or context * slots)),
            ]
        )
    return args


def environment(backend: Path | None = None) -> dict[str, str]:
    key = os.environ.get("OPENAI_COMPATIBLE_API_KEY", "").strip()
    if not key or "," in key:
        raise ValueError("set a dedicated local OPENAI_COMPATIBLE_API_KEY")
    env = dict(os.environ, LLAMA_API_KEY=key)
    if backend:
        if not backend.is_file():
            raise ValueError("backend library missing")
        env["GGML_BACKEND_PATH"] = str(backend.resolve())
        env["PATH"] = str(backend.resolve().parent) + os.pathsep + env.get("PATH", "")
    return env


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server", type=Path, required=True)
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--backend", type=Path)
    p.add_argument("--port", type=int, default=11517)
    p.add_argument("--slots", type=int, default=8)
    p.add_argument("--context", type=int, default=2048, help="tokens per slot")
    p.add_argument(
        "--direct-decode",
        action="store_true",
        help="Single-model GPU greedy sampling without drafts, for dedicated local batch servers",
    )
    p.add_argument(
        "--low-latency",
        action="store_true",
        help="Use one host thread for GPU decoding and prefill on a shared workstation",
    )
    p.add_argument(
        "--gpu-fp16-kv",
        action="store_true",
        help="Use FP16 for live attention keys and values and offload all model layers to GPU (needs more VRAM)",
    )
    p.add_argument(
        "--long-generation",
        action="store_true",
        help="Experimental four-thread GPU greedy and same-sequence draft settings for reports",
    )
    p.add_argument(
        "--gpu-greedy",
        action="store_true",
        help="For dedicated temperature-zero inference only. Requires backend sampling support.",
    )
    p.add_argument(
        "--prompt-draft",
        action="store_true",
        help="Try same-sequence speculative decoding for copy-heavy tasks such as code repair",
    )
    p.add_argument(
        "--pool", type=int, help="total live token capacity shared dynamically by active requests"
    )
    args = p.parse_args()
    if args.direct_decode and (args.long_generation or args.prompt_draft):
        p.error("--direct-decode cannot be mixed with draft modes")
    if args.low_latency and not args.direct_decode:
        p.error("--low-latency requires --direct-decode")
    cmd = command(
        args.server,
        args.model,
        args.port,
        args.slots,
        args.context,
        os.environ["OPENAI_COMPATIBLE_MODEL"],
        pool=args.pool,
        prompt_draft=args.prompt_draft,
        gpu_greedy=args.gpu_greedy,
        long_generation=args.long_generation,
        direct_decode=args.direct_decode,
        low_latency=args.low_latency,
        gpu_fp16_kv=args.gpu_fp16_kv,
    )
    subprocess.run(cmd, env=environment(args.backend), check=True)


if __name__ == "__main__":
    main()
