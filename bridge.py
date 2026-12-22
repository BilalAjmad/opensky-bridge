"""OpenAI-compatible bridge so Opensky's "Connect your own server" can drive Kilo Code CLI.

Opensky POSTs chat completions (text + screenshot images) here; this server
spawns `kilo run` headlessly and returns the model's reply.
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

# Free OpenRouter models (daily free quota resets 00:00 UTC / 05:00 PKT):
#   super-vl = native vision, best for reading screenshots
#   flint    = fallback; sees images via tool calls, proven working
KILO_MODEL = "openrouter/nvidia/nemotron-3.5-super-vl:free"
FALLBACK_MODEL = "openrouter/recursive/flint-v1.1:free"
RUN_TIMEOUT = 120  # seconds per kilo invocation

_kilo_cmd = shutil.which("kilo")
if not _kilo_cmd:
    raise RuntimeError("kilo CLI not found in PATH")
# Invoke kilo through node directly: no shell, so prompts containing
# & | % or quotes cannot break the command line.
KILO_JS = str(Path(_kilo_cmd).parent / "node_modules" / "@kilocode" / "cli" / "bin" / "kilo")
if not os.path.exists(KILO_JS):
    raise RuntimeError(f"kilo entry script not found: {KILO_JS}")


def _run_kilo(prompt, image_paths, model):
    # message must come BEFORE -f: yargs treats args after -f as more files
    cmd = ["node", KILO_JS, "run", prompt, "--auto", "--format", "json"]
    if model:
        cmd += ["-m", model]
    for img in image_paths:
        cmd += ["-f", img]

    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=RUN_TIMEOUT,
            cwd=os.path.dirname(os.path.abspath(__file__)),
        )
    except subprocess.TimeoutExpired:
        # during OpenRouter's daily free-quota exhaustion kilo retries the
        # 429 internally until this timeout fires
        return f"Kilo CLI timed out after {RUN_TIMEOUT}s (model may be rate-limited or busy)."
    except OSError as e:
        return f"Error running Kilo CLI: {e}"

    # --format json emits NDJSON events; the reply is in "text" events,
    # model-side failures arrive as an "error" event.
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

    reply = "\n".join(texts).strip()
    if not reply:
        reply = (r.stderr or r.stdout or "Done.").strip()
    return reply


def _should_fallback(reply):
    # Quota errors hit every free model, retrying only doubles the wait.
    return (not reply) or (reply.startswith("Model error:") and "Rate limit" not in reply)


def _reply_for(prompt, image_paths):
    try:
        reply = _run_kilo(prompt, image_paths, KILO_MODEL)
        if FALLBACK_MODEL and FALLBACK_MODEL != KILO_MODEL and _should_fallback(reply):
            reply = _run_kilo(prompt, image_paths, FALLBACK_MODEL)
        return reply
    finally:
        for p in image_paths:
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
        "data": [{"id": "kilo-free-cli", "object": "model", "owned_by": "local"}],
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

    # kilo blocks for up to RUN_TIMEOUT; keep it off the event loop or
    # uvicorn stops accepting connections (and dies on Windows proactor).
    reply = await asyncio.to_thread(_reply_for, prompt, image_paths)

    return {
        "id": f"chatcmpl-{int(time.time())}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": "kilo-free-cli",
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
    # localhost only: anything on this machine could otherwise drive kilo --auto
    uvicorn.run(app, host="127.0.0.1", port=8000)
