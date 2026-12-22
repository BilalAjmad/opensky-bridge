"""OpenAI-compatible bridge so Opensky's "Connect your own server" can drive
free CLI agents (Kilo Code, OpenCode, or any CLI added to BACKENDS).

Opensky POSTs chat completions (text + screen captures) here; this server
spawns the chosen CLI headlessly and returns its reply.
"""

import asyncio
import base64
import binascii
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request

app = FastAPI()

_kilo = shutil.which("kilo")
if not _kilo:
    raise RuntimeError("kilo CLI not found in PATH")
# Invoke kilo through node directly: no shell, so prompts containing
# & | % or quotes cannot break the command line.
KILO_JS = str(Path(_kilo).parent / "node_modules" / "@kilocode" / "cli" / "bin" / "kilo")
if not os.path.exists(KILO_JS):
    raise RuntimeError(f"kilo entry script not found: {KILO_JS}")

_opencode = shutil.which("opencode")
# the npm shim is a .cmd/.ps1 that subprocess cannot launch directly;
# prefer the real executable it wraps
OPENCODE_EXE = None
if _opencode:
    _exe = Path(_opencode).parent / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
    OPENCODE_EXE = str(_exe) if _exe.exists() else _opencode

# Add any free CLI/agent here: one dict per CLI. It is called as
#   <cmd> <prompt> <extra> [-m model] [-f file ...]
# The OpenAI "model" name Opensky sends selects the backend (unknown -> DEFAULT_BACKEND).
BACKENDS = {
    "kilo": {
        "cmd": ["node", KILO_JS, "run"],
        "extra": ["--auto", "--format", "json"],
        "model": "openrouter/nvidia/nemotron-3.5-super-vl:free",
        "retry": "openrouter/recursive/flint-v1.1:free",  # tried once if the model errors
    },
}
if OPENCODE_EXE:
    BACKENDS["opencode"] = {
        "cmd": [OPENCODE_EXE, "run"],
        "extra": ["--auto"],
        "model": "",  # empty = the CLI's own default model
        "retry": "",
    }
DEFAULT_BACKEND = "kilo"
RUN_TIMEOUT = 120  # seconds per CLI invocation
RETRY_TIMEOUT = 300  # the fallback model is slower: it reads images with tools


def _build(backend, prompt, files, model=None):
    b = BACKENDS[backend]
    # prompt must come BEFORE -f: yargs treats args after -f as more files
    cmd = b["cmd"] + [prompt] + b["extra"]
    m = model or b["model"]
    if m:
        cmd += ["-m", m]
    for f in files:
        cmd += ["-f", f]
    return cmd


def _run(backend, prompt, files, model=None, timeout=RUN_TIMEOUT):
    try:
        r = subprocess.run(
            _build(backend, prompt, files, model),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=os.path.dirname(os.path.abspath(__file__)),
        )
    except subprocess.TimeoutExpired:
        # during OpenRouter's daily free-quota exhaustion the CLI retries the
        # 429 internally until this timeout fires
        return f"CLI timed out after {timeout}s (model may be rate-limited or busy)."
    except OSError as e:
        return f"Error running CLI: {e}"

    # kilo --format json emits NDJSON events; the reply is in "text" events,
    # model-side failures arrive as an "error" event. Plain-text CLIs have
    # no parseable events and fall through to the raw output below.
    texts = []
    for line in r.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "text":
            t = (ev.get("part") or {}).get("text")
            if t:
                texts.append(t)
        elif ev.get("type") == "error":
            msg = ((ev.get("error") or {}).get("data") or {}).get("message")
            if msg:
                texts.append(f"Model error: {msg}")

    return "\n".join(texts).strip() or (r.stdout or r.stderr or "Done.").strip()


def _should_fallback(reply):
    # Quota errors hit every free model, retrying only doubles the wait.
    if not reply or reply.startswith("CLI timed out"):
        return True
    return reply.startswith("Model error:") and "Rate limit" not in reply


def _reply_for(backend, prompt, files):
    try:
        reply = _run(backend, prompt, files)
        retry = BACKENDS[backend]["retry"]
        if retry and _should_fallback(reply):
            reply = _run(backend, prompt, files, retry, RETRY_TIMEOUT)
        return reply
    finally:
        for p in files:
            try:
                os.remove(p)
            except OSError:
                pass


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/v1/models")
async def list_models():
    return {
        "object": "list",
        "data": [{"id": name, "object": "model", "owned_by": "local"} for name in BACKENDS],
    }


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    prompt_parts = []
    image_paths = []

    for msg in body.get("messages") or []:
        role = str(msg.get("role", "user")).upper()
        content = msg.get("content", "")
        if isinstance(content, str):
            if content:
                prompt_parts.append(f"{role}: {content}")
        elif isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text" and item.get("text"):
                    prompt_parts.append(f"{role}: {item['text']}")
                elif item.get("type") == "image_url":
                    url = (item.get("image_url") or {}).get("url", "")
                    if url.startswith("data:image") and "," in url:
                        try:
                            data = base64.b64decode(url.split(",", 1)[1])
                        except (binascii.Error, ValueError):
                            continue
                        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
                        tmp.write(data)
                        tmp.close()
                        image_paths.append(tmp.name)

    prompt = "\n".join(prompt_parts) or "Hello"
    if image_paths:
        # fallback models have no native vision; this is what makes them
        # read the screenshot with a Python script instead of giving up
        prompt += "\n(If you cannot view the image directly, inspect it with a short Python script using PIL.)"
    backend = body.get("model") if body.get("model") in BACKENDS else DEFAULT_BACKEND

    # the CLI blocks for up to RUN_TIMEOUT; keep it off the event loop or
    # uvicorn stops accepting connections (and dies on Windows proactor).
    reply = await asyncio.to_thread(_reply_for, backend, prompt, image_paths)

    return {
        "id": f"chatcmpl-{int(time.time())}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": backend,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": reply},
                "finish_reason": "stop",
            }
        ],
    }


if __name__ == "__main__":
    # selector loop: the Windows proactor loop drops its listener on
    # transient accept errors (WinError 64)
    if os.name == "nt":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    # localhost only: anything on this machine could otherwise drive the CLIs with --auto
    uvicorn.run(app, host="127.0.0.1", port=8000)
