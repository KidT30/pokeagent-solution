# Architecture and API

## Supported local path

`local_tools/pokeagent-local` resolves its real checkout, clears an inherited `PYTHONPATH`, and executes `local_tools/cli.py` through that checkout's `.venv`. The CLI starts `local_tools/supervisor.py`, which re-execs with the environment assembled by `local_tools/runtime.py`.

The supervisor owns one headless `server.app` child process, the loopback viewer/control HTTP server, the selected Simple/ReAct agent and checkpoint lifecycle. A file lock under `.local-runtime/session.lock` prevents competing local controllers in the same checkout. It is not a cross-checkout machine-wide lock; port binding also prevents the default listeners from being reused.

| Component | Source | Responsibility |
|---|---|---|
| CLI | `local_tools/cli.py` | Profiles, commands, run names and active-session lookup |
| Supervisor | `local_tools/supervisor.py` | Agent loop, controls, status, saves, startup/shutdown |
| Runtime helpers | `local_tools/runtime.py` | Child environment, state summaries and stall predicate |
| Emulator server | `server/app.py` | Button queue, native frame loop, decoded state and save/load API |
| Native wrapper | `pokemon_env/emulator.py` | Real mGBA core, frame capture and serialization |
| RAM decoder | `pokemon_env/memory_reader.py` | Upstream game-state/map/party interpretation |
| Vision adapters | `utils/local_ollama.py`, `utils/local_qwen.py` | Real local image inference and response validation |
| Socket guard | `local_tools/offline_guard/sitecustomize.py` | Non-loopback networking denial/logging |
| Browser | `local_tools/viewer.html` | Embedded Teto theme, display and controls |

## Decision loop

1. Read actual state and screenshot from the emulator API.
2. Convert the real image for the selected local vision backend.
3. Require a validated, bounded button decision; invalid/truncated inference is an error, not an invented A/WAIT action.
4. Recheck the observed scene and control revision before submitting one input. Pause, Play and manual control invalidate decisions from an older revision.
5. The emulator checks the expected scene again when the queued input would begin. The supervisor waits for a matching terminal receipt before reading the result; a stale or unconfirmed input is not learned as an executed move.
6. Record the confirmed input and observed outcome, update the state panel, periodically checkpoint and check for repeated cycles.

The frame loop keeps running while inference is busy. Pause stops the controller's decisions, not passive emulator animations. State requests are not an atomic freeze of every game field. Neither a successful input request nor an animated frame establishes story progress.

## Frame delivery and the hitch fix

The emulator publishes `.pokeagent_cache/frame_cache.json` inside its private run directory. Each publication contains a real PNG encoded in base64, a sequence counter and a timestamp. A temporary file plus rename makes publication atomic.

The viewer's `/frame` endpoint reads this cache directly. It does **not** make an HTTP request to the emulator's `/screenshot` route, which shared an event loop with expensive state/OCR work. Diagnostic response headers expose `X-Frame-Sequence`, `X-Frame-Timestamp` and `X-Frame-Age-Ms`.

The browser requests one image at a time, paced toward 30 FPS. A 1500 ms watchdog and 500 ms retry recover if a request produces neither load nor error. The label changes to `RECONNECTING…` during failure; hidden tabs deliberately throttle. Refreshing old browser tabs is required after a viewer-script update.

State-panel polling no longer performs redundant RAM/OCR work. `Controller.state()` publishes the last real summary with its observation timestamp; `/status` reads that summary. The panel displays its age and manual input refreshes it after execution.

A second hitch was in `utils/ocr_dialogue.py`: normal visibility checks performed per-pixel border/background diagnostics whose results did not affect the method's final center light/text criterion. The non-debug RGB path now evaluates that existing criterion directly. Debug mode and the original thresholds are retained. The change is covered by output-equivalence and performance tests; it does not invent a new game-mode policy.

## HTTP surfaces

Defaults:

| Surface | Address | Purpose |
|---|---|---|
| Viewer/control | `http://127.0.0.1:8001/` | Supported local browser UI |
| Emulator API | `http://127.0.0.1:8000/` | Supervisor-to-emulator communication |
| Existing Ollama | `http://127.0.0.1:11434/` | qwen7b inference |

A `--port N` launch selects emulator `N` and viewer `N+1`. The inherited optional Simple metrics helper still assumes 8000, so prefer the default pair unless that helper is adapted.

Viewer routes:

| Method | Route | Meaning |
|---|---|---|
| GET | `/`, `/stream` | Viewer HTML |
| GET | `/frame` | Latest cached real PNG; query strings may bust browser caching |
| GET | `/status` | Mode, profile, counters, last decision/save/error and last-observed game summary |
| POST | `/play` | Explicitly resume decisions and clear old stall/error history |
| POST | `/pause` | Pause decisions |
| POST | `/manual` | Pause AI and queue `{"buttons":["A"]}` or another validated button list |
| POST | `/save` | Queue an independent checkpoint |
| POST | `/stop` | Request pause, final save and owned-process cleanup |

Control requests are JSON; accepted commands return HTTP 202. Acceptance is not completion: poll status and verify `last_save` or the expected result. The UI also sends Start/Select/directions/shoulders through the same validated manual route.

## Offline boundary

The launcher drops inherited provider credentials/proxy settings and sets local model paths/offline flags. The Python audit hook blocks non-loopback sockets/DNS and logs denials before network syscalls. The emulator server allowlists gameplay routes, rejecting remote generation, code execution and other online tools. The viewer embeds assets and uses an offline-oriented CSP. Normal use binds only to loopback; there is no remote authentication scheme and the application is not designed for public exposure.

These are application-level controls, not a universal OS sandbox for arbitrary native code. Stronger acceptance tests additionally enclosed the **2B gameplay tree** in a user network namespace with only loopback and no external route. The 7B adapter reuses a host Ollama worker, checks local vision/GGUF provenance and rejects remote model tags, but that worker was not enclosed by the earlier namespace test.

Legacy cloud and training entry points remain upstream source; the local guards are activated by the supplied supervisor. Do not equate directly launching an inherited script with the protected local path.

## Persistence

Each completed save generation lives at:

```text
.local-runtime/<run>/
  CURRENT
  saves/<timestamp-unique-id>/
    checkpoint.state
    manifest.json
    ... associated maps, milestones and optional agent history ...
```

The actual filenames are determined by the checkpoint writer. `CURRENT` atomically selects a completed generation; its state hash is checked on resume. Failed resume does not silently start a new game. New saves do not overwrite older generations.

New generations include and hash the raw state, map and milestone sidecars, and optional agent memory. The pointer only changes after those files exist; resume verifies their hashes. Older generations without sidecar hashes still load if the raw state matches, but absent sidecars do not inherit later runtime-cache progress. Preserve complete generations.

Persisted agent history is profile/scaffold-specific; switching from 2B to 7B preserves the emulator checkpoint but does not import mismatched model history. Saving in manual mode before loading a model carries over compatible history from the selected generation. This mechanism captures an agent's `.state` attribute; ReAct's separate history/memory are not persisted by it. Agent-history pickle files are private local state, not portable untrusted interchange: load only generations you trust.
