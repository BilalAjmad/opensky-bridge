# opensky-bridge

A small local bridge that lets the Opensky app ("Connect your own server") drive the free Kilo Code CLI.

Opensky sends OpenAI-style chat completions (text + screen captures) to this server. The server saves any images, runs `kilo run` headlessly, and returns the model's reply.

## Status

**Progress: 80% complete** (4 of 5 tasks done)

- [x] Bridge server with OpenAI-compatible `/v1/chat/completions`, `/v1/models` and `/health`
- [x] Headless Kilo Code CLI invocation (message before `-f`, no shell, NDJSON event parsing)
- [x] Image (screenshot) support with temp-file cleanup
- [x] Unit tests + endpoint contract verified (server survives long requests, no temp files leak)
- [ ] Live model reply end to end (blocked: OpenRouter free-models-per-day limit exhausted; resets 00:00 UTC / 05:00 PKT)

## Requirements

- Python 3.11 with `fastapi` and `uvicorn`
- Kilo Code CLI installed and logged in (`kilo models` should list models)

## Run

```powershell
cd C:\opensky-bridge
python bridge.py
```

Listens on `http://127.0.0.1:8000` (localhost only).

## Connect Opensky

- Server URL / Base URL: `http://127.0.0.1:8000`
- Model Name: `kilo-free-cli`
- API Key: anything non-empty (e.g. `free`)

## Configuration

Edit `KILO_MODEL` / `FALLBACK_MODEL` at the top of `bridge.py` to switch models.
`kilo run --auto` can approve permission prompts on its own, which is why the
server binds to 127.0.0.1 only.
