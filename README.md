# opensky-bridge

A small local bridge that lets the Opensky app ("Connect your own server") drive free CLI agents - Kilo Code, OpenCode, or any CLI you add.

Opensky sends OpenAI-style chat completions (text + screen captures) to this server. The server saves any images, runs the chosen CLI headlessly, and returns the reply.

## Status

**Progress: 100% complete** (8 of 8 tasks done)

- [x] OpenAI-compatible server: `/v1/chat/completions`, `/v1/models`, `/health`
- [x] Headless Kilo CLI invocation (prompt before `-f`, no shell, NDJSON event parsing)
- [x] Screenshot (image) input, verified end to end through the bridge
- [x] Multi-CLI backend registry (Kilo + OpenCode; any CLI is one dict entry in `BACKENDS`)
- [x] One-click start with `start.bat`
- [x] Unit tests + endpoint contract checks
- [x] Live text reply through the bridge (Kilo)
- [x] Live OpenCode backend test (replied `OK` in 25s through the bridge)

## Requirements

- Python 3.11 with `fastapi` and `uvicorn`
- Kilo Code CLI installed and logged in (`kilo models` should list models)
- OpenCode CLI optional

## Start

Double-click `start.bat`, or:

```powershell
cd C:\opensky-bridge
python bridge.py
```

Listens on `http://127.0.0.1:8000` (localhost only).

## Connect Opensky

- Server URL / Base URL: `http://127.0.0.1:8000`
- Model Name: `kilo` (or `opencode`)
- API Key: anything non-empty (e.g. `free`)

The model name selects the backend; an unknown name falls back to
`DEFAULT_BACKEND` (`kilo`).

## Backends

At the top of `bridge.py`:

```python
BACKENDS = {
    "kilo": { "cmd": [...], "extra": [...], "model": "...", "retry": "..." },
    "opencode": { "cmd": ["opencode", "run"], "extra": ["--auto"], "model": "", "retry": "" },
}
```

Each entry is called as `<cmd> <prompt> <extra> [-m model] [-f file ...]`.
`model: ""` means the CLI's own default; `retry` is tried once (with a longer
timeout) after a failure. Any free CLI that takes that argument shape can be
added with one dict. The `opencode` backend only appears when OpenCode is
installed.

## Notes

- During OpenRouter/Nvidia outages, image replies can take 3-6 minutes: the
  fallback model reads the screenshot with tools instead of native vision.
- Free-model daily quota resets at 00:00 UTC (05:00 PKT).
- `--auto` lets the CLIs approve their own permission prompts, which is why
  the server binds to `127.0.0.1` only.
