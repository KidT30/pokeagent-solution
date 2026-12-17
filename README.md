# Teto Arcade · Local Pokémon Emerald Agent

A standalone, local-inference Pokémon Emerald experiment with a headless mGBA core, checkpointed AI controller, and Teto-themed browser viewer.

**Status: working emulator, local inference, save/resume and smooth live viewing. Autonomous gameplay is experimental and can stall.** This is not a trained speedrunning policy, and no completed playthrough is claimed.

Derived from [heatz123/pokeagent-solution](https://github.com/heatz123/pokeagent-solution) at `da853b833c96c859b46f26145654f838fcb3ca07`. This repository is a clean source snapshot of the local adaptation, not a history-preserving fork. See [provenance](docs/PROVENANCE.md) and the [original upstream README](docs/UPSTREAM_README.md).

## What is included

- **Local vision models:** Qwen2.5-VL 7B through an existing loopback Ollama worker, or the original Qwen2-VL 2B Transformers baseline.
- **Standalone supervisor:** one session lock, explicit fresh/resume modes, manual inputs, visible error/stall pauses, and independent save generations.
- **Offline gameplay guards:** sanitized child environments, non-loopback socket blocking, local-only backend selection, and a restricted gameplay API.
- **Teto Arcade viewer:** embedded artwork, responsive keyboard/button controls, model thoughts, last-observed state and raw diagnostics.
- **Independent video path:** PNGs served from the emulator's atomic frame cache, a paced 30 FPS browser loop, and recovery from hung image requests.
- **Regression tests:** backend contracts, offline routes, checkpoints, controls, frame transport, OCR performance and viewer behavior.

**Not included:** ROMs, emulator saves, playthrough history, screenshots from local runs, model weights, downloaded interpreters, native build outputs, virtual environments or credentials. Provide your own ROM and install the dependencies below.

## Setup

Follow **[LOCAL_SETUP.md](LOCAL_SETUP.md)** for the full Linux/AMD installation, including the version-matched native mGBA build. The current dependency profile was tested with Python 3.10, ROCm 7.1 and an RX 9070 XT. Other platforms are not verified.

After installing the dependencies, native library, ROM and selected model:

```sh
# First run: create a new save, but keep the AI paused.
./local_tools/pokeagent-local manual --fresh --profile qwen7b
```

Open **http://127.0.0.1:8001/**. Use Play to enable the AI; arrows, Z, X and Enter provide manual control. Creating another run requires a different `--run` name. Do not use `fresh` to resume an existing game.

Later sessions:

```sh
./local_tools/pokeagent-local manual --profile qwen7b   # Resume, AI paused
./local_tools/pokeagent-local resume --profile qwen7b   # Resume, AI enabled
./local_tools/pokeagent-local status
./local_tools/pokeagent-local pause
./local_tools/pokeagent-local save
./local_tools/pokeagent-local stop
```

Launches run in the foreground. Send control commands from another terminal or use the viewer. The default profile is **qwen2b**, so explicitly select `--profile qwen7b` for Ollama. The supplied launcher resolves the checkout path and clears an inherited `PYTHONPATH`; no Hermes installation is required.

## Architecture

```text
Browser :8001 ── GET /frame ──> atomic PNG frame cache
      │                              ▲
      ├─ controls/status ─> supervisor│
      │                       │      │
      │              state/buttons   │
      │                       ▼      │
      │                 mGBA API :8000
      │                       │
      │                 real Emerald core
      │
      └─ thoughts <─ agent <─ local vision model
                             ├─ Ollama :11434 (qwen7b)
                             └─ Transformers (qwen2b)
```

Both project listeners bind to `127.0.0.1`. Video does not wait for inference or state/OCR requests. The status panel uses the agent's most recent real observation and displays its age; it is not a continuous RAM read.

See **[architecture and API](docs/ARCHITECTURE.md)** and **[operations](docs/OPERATIONS.md)** for control behavior, persistence, offline boundaries and troubleshooting.

## Verification

The focused suite has been exercised against this source snapshot. The upstream integration suite is deliberately separate because it can start servers and requires omitted save fixtures. Commands and recorded results are in **[testing and verification](docs/TESTING.md)**.

The local feed repair was measured with the 7B controller making decisions:

| Check | Recorded result |
|---|---:|
| Real browser image-load delivery | 30.23 FPS over 15 seconds |
| Longest browser image-load gap | 35 ms |
| PNG delivery with status requests at 10 Hz | 600 responses over 20 seconds |
| Distinct producer frame sequences | 600 / 600 |
| Source frame age, p95 / max | 5.404 / 17.668 ms |
| Frame HTTP latency, p95 | 0.697 ms |
| Browser image errors | 0 |

These are local measurements, not universal hardware guarantees. Frame delivery is not evidence that the AI is making story progress. In that run the agent reached 30 decisions and correctly paused at its stall guard.

## Known limitations

- Both tested model profiles can repeat ineffective actions. The 7B model is stronger than the 2B baseline, but reliable autonomous progression is **not established**.
- The stall guard observes repeated map/position/mode/dialogue/party/progress states. It is a safety pause, not a route planner or gameplay solution.
- Missing or unreliable decoded RAM fields remain possible, especially around title screens and transitions. Upstream map/party warnings do not prove actual game-state corruption.
- Simple mode is the tested local default. ReAct has unit coverage, not an accepted autonomous playthrough.
- Full network-namespace isolation was tested for the 2B tree. The 7B profile uses a pre-existing host Ollama service; that worker was not enclosed in the earlier namespace tests.
- The old mGBA native build needs a narrow FFmpeg compatibility patch. Its native FFmpeg recorder is intentionally unavailable.
- Legacy upstream launchers, cloud backends, training code and research-site files are retained for context, not endorsed as the local entry point.
- This upload is **source backup**, not a backup of your current game. Copy your complete private run directory separately to preserve it.

## Credits and licensing

The upstream [MIT license](LICENSE) is preserved. Native mGBA and model weights have their own licenses and are installed separately. Retained game-reference data keeps its upstream provenance; this repository does not claim ownership of Pokémon or Nintendo assets.

Kasane Teto artwork is credited to TWINDRILL and the official source in [the asset notes](local_tools/assets/README.md). This is an unofficial fan-made viewer; that artwork is not relicensed under the source-code MIT license.
