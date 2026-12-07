"""Model profiles: what to load, how to serve it, and how to sample.

A profile is the unit the bakeoff measures and the unit review.py ships, so
the benchmarked configuration and the production configuration cannot drift.

Sampling follows each vendor's documented settings. Sampling parameters do
not transfer between models: measured August 2026, Qwen3-Coder-30B-A3B at
the incumbent's temperature 0.2 degenerated on every needle case and scored
9/9 at its own 0.7. A challenger measured at someone else's settings is
measuring the settings.

Modes select the reasoning behaviour per request. "off" disables thinking
where the chat template allows it; "low"/"high" pass reasoning_effort; a
reasoning budget caps thinking tokens so one runaway chunk cannot eat the
300s zat.env timeout.
"""

from copy import deepcopy

from . import hfcache

# Qwen-family sampling, from the model cards.
QWEN_THINK = {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0,
              "presence_penalty": 0.0, "repeat_penalty": 1.0}
QWEN_NOTHINK = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0,
                "presence_penalty": 1.5, "repeat_penalty": 1.0}

MODES = {
    "off":  {"reasoning_effort": "none"},
    "low":  {"reasoning_effort": "low", "reasoning_budget_tokens": 2048},
    "med":  {"reasoning_effort": "medium", "reasoning_budget_tokens": 4096},
    "high": {"reasoning_effort": "high", "reasoning_budget_tokens": 8192},
    # For templates without effort levels: thinking on, bounded.
    "think": {"chat_template_kwargs": {"enable_thinking": True},
              "reasoning_budget_tokens": 4096},
    "nothink": {"chat_template_kwargs": {"enable_thinking": False}},
    # Thinking on with the 2048-token budget the bakeoff measured on Gemma 4.
    "think2k": {"chat_template_kwargs": {"enable_thinking": True},
                "reasoning_budget_tokens": 2048},
    # For models that always think (no effort levels, no switch): cap only.
    "b1k": {"reasoning_budget_tokens": 1024},
    "b2k": {"reasoning_budget_tokens": 2048},
    "default": {},
}

# Tokens of visible answer allowed after reasoning. Review output is a few
# finding lines per file; the cap only stops runaways.
ANSWER_TOKENS = 1536

PROFILES = {
    # Incumbent, re-measured on the new engine and harness as the baseline.
    "qwen25-coder-14b": {
        "model": ("bartowski/Qwen2.5-Coder-14B-Instruct-GGUF",
                  "Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf"),
        "ctx": 65536, "slots": 4,
        "args": ["-ctk", "q8_0", "-ctv", "q8_0"],
        "sampling": {"temperature": 0.2, "top_p": 0.8, "top_k": 20,
                     "repeat_penalty": 1.05},
        "modes": ["default"],
    },
    "qwen3-coder-30b-a3b": {
        "model": ("unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF",
                  "Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf"),
        "ctx": 49152, "slots": 4,
        "args": ["-ctk", "q8_0", "-ctv", "q8_0"],
        "sampling": {"temperature": 0.7, "top_p": 0.8, "top_k": 20,
                     "repeat_penalty": 1.05},
        "modes": ["default"],
    },
    "gemma4-26b-a4b": {
        # Pinned to the revision every Gemma 4 measurement used.
        "model": ("unsloth/gemma-4-26B-A4B-it-GGUF",
                  "gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf",
                  "c099eb48e663fd284577b04978a94ffccb261841"),
        "draft": ("unsloth/gemma-4-26B-A4B-it-GGUF", "mtp-gemma-4-26B-A4B-it.gguf",
                  "c099eb48e663fd284577b04978a94ffccb261841"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": {"temperature": 1.0, "top_p": 0.95, "top_k": 64},
        "modes": ["off", "think"],
    },
    "qwen38-27b": {
        "model": ("unsloth/Qwen3.8-27B-GGUF", "Qwen3.8-27B-UD-Q4_K_M.gguf"),
        "draft": ("unsloth/Qwen3.8-27B-GGUF", "MTP/mtp-Qwen3.8-27B-Q4_0.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": QWEN_NOTHINK, "sampling_think": QWEN_THINK,
        "modes": ["nothink", "think"],
    },
    "qwen38-27b-fable5": {
        "model": ("mradermacher/Qwen3.8-27B-Fable-5-Coding-Distilled-GGUF",
                  "Qwen3.8-27B-Fable-5-Coding-Distilled.Q4_K_M.gguf"),
        "draft": ("unsloth/Qwen3.8-27B-GGUF", "MTP/mtp-Qwen3.8-27B-Q4_0.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": QWEN_NOTHINK, "sampling_think": QWEN_THINK,
        "modes": ["nothink", "think"],
    },
    "qwen4-35b-a3b": {
        "model": ("unsloth/Qwen4-35B-A3B-GGUF",
                  "UD-Q4_K_S/Qwen4-35B-A3B-UD-Q4_K_S-00001-of-00002.gguf"),
        "draft": ("unsloth/Qwen4-35B-A3B-GGUF", "MTP/mtp-Qwen4-35B-A3B-Q8_0.gguf"),
        "ctx": 65536, "slots": 4,
        # Experts that do not fit stay in host RAM; --fit picks how many.
        "args": [],
        "sampling": QWEN_NOTHINK, "sampling_think": QWEN_THINK,
        "modes": ["off", "low", "high"],
    },
    # Flint always thinks: its template takes no effort level and no switch.
    # Unbounded ("default"), it ran into the cap on most chunks and took
    # 340 s on an 8-file diff (December 5 screen), so the budget is the lever.
    "flint-1.1": {
        "model": ("unsloth/flint-v1.1-GGUF", "flint-v1.1-UD-Q3_K_XL.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": {"temperature": 1.0, "top_p": 0.95, "top_k": 20},
        "modes": ["b1k", "b2k", "default"],
    },
    "flint-1.1-q4": {
        "model": ("ggml-org/Flint-v1.1-GGUF", "Flint-v1.1-Q4_K_M.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": {"temperature": 1.0, "top_p": 0.95, "top_k": 20},
        "modes": ["b1k", "b2k", "default"],
    },
    "nemotron35-lightning": {
        "model": ("ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF",
                  "NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_0.gguf"),
        "draft": ("ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF",
                  "mtp-NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_0.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": {"temperature": 0.6, "top_p": 0.95},
        "modes": ["nothink", "think"],
    },
    "north-mini-code": {
        "model": ("unsloth/North-Mini-Code-1.0-GGUF",
                  "North-Mini-Code-1.0-UD-Q4_K_XL.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": {"temperature": 0.7, "top_p": 0.95},
        "modes": ["default"],
    },
    "devstral-small-2": {
        "model": ("unsloth/Devstral-Small-2-24B-Instruct-2512-GGUF",
                  "Devstral-Small-2-24B-Instruct-2512-UD-Q4_K_XL.gguf"),
        "ctx": 65536, "slots": 4,
        "args": ["-ctk", "q8_0", "-ctv", "q8_0"],
        "sampling": {"temperature": 0.15, "top_p": 1.0},
        "modes": ["default"],
    },
    "gpt-oss-20b": {
        "model": ("ggml-org/gpt-oss-20b-GGUF", "gpt-oss-20b-MXFP4.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": {"temperature": 1.0, "top_p": 1.0},
        "modes": ["low", "med", "high"],
    },
    "bonsai25-27b": {
        "model": ("prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
                  "Ternary-Bonsai-2.5-27B-Q2_0-mtp.gguf"),
        "ctx": 65536, "slots": 4,
        "args": [],
        "sampling": QWEN_NOTHINK, "sampling_think": QWEN_THINK,
        "modes": ["nothink", "think"],
    },
}


# Production configurations, chosen by the December 2026 bakeoff (README,
# "Choosing the model"). Both are Gemma 4 26B-A4B with numbered diff lines.
#
# gemma4-union3 (the default): three samples per file, every finding any
# sample raised kept (zlr/vote.py). Judged recall 13.0 of 53 real defects
# (10 to 15 over three runs), about 3 judged-invalid findings per
# defect-free review, under a minute on a 30-file commit. Six slots: each
# request takes three.
#
# gemma4-think2k: one sample with a 2048-token thinking budget. Judged
# recall 9.5 (two runs), 0.9 invalid findings per review, up to 4.5 minutes
# on a 30-file commit. The low-noise alternative.
PROFILES["gemma4-union3"] = dict(
    PROFILES["gemma4-26b-a4b"], slots=6, annotate=True, samples=3, vote=1,
    modes=["off"])
PROFILES["gemma4-think2k"] = dict(
    PROFILES["gemma4-26b-a4b"], annotate=True, modes=["think2k"])


def resolve(name, mode=None):
    """Profile with model files resolved to paths, plus request params.

    Raises FileNotFoundError when a weight file is not in the HF cache."""
    p = deepcopy(PROFILES[name])
    p["name"] = name
    for key in ("model", "draft"):
        if p.get(key):
            repo, fname, *rev = p[key]
            path = hfcache.resolve(repo, fname, rev[0] if rev else None)
            if path is None:
                at = f" at revision {rev[0]}" if rev else ""
                raise FileNotFoundError(f"{repo}/{fname}{at} is not in the HF cache")
            p[key] = path
    mode = mode or p["modes"][0]
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode}")
    thinking = mode not in ("off", "nothink", "default")
    sampling = p.get("sampling_think") if thinking and p.get("sampling_think") else p["sampling"]
    req = dict(sampling)
    req.update(deepcopy(MODES[mode]))
    budget = req.get("reasoning_budget_tokens", 0)
    req["max_tokens"] = budget + ANSWER_TOKENS if thinking else ANSWER_TOKENS
    if mode == "default":
        # Reasoning-by-default models (Flint, gpt-oss) still need room to think.
        req["max_tokens"] = 8192
    p["mode"] = mode
    p["request"] = req
    return p
