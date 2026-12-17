# Testing and recorded verification

## Focused regression suite

After completing [setup](../LOCAL_SETUP.md), run from this repository root:

```sh
env -u PYTHONPATH \
  LD_LIBRARY_PATH="$PWD/.local-tools/mgba/lib" \
  POKEAGENT_OFFLINE=1 \
  .venv/bin/python -m pytest \
  tests/test_ocr_visibility_performance.py \
  tests/test_frame_transport.py \
  tests/test_control_resume.py \
  tests/test_local_ollama.py \
  tests/test_local_backend_contract.py \
  tests/test_local_server_contract.py \
  tests/test_local_runtime.py \
  tests/test_react_agent.py \
  tests/test_simple_action_outcomes.py \
  tests/test_action_execution_contract.py \
  tests/test_native_checkpoint_lineage.py \
  tests/test_story_milestone_evidence.py \
  tests/test_supervisor_action_integrity.py \
  tests/test_supervisor_checkpoint_generation.py -q

node tests/viewer_fps_contract.cjs
HANG_FIRST_FRAME=1 node tests/viewer_fps_contract.cjs
node tests/viewer_theme_contract.cjs
```

Set `POKEAGENT_TEST_ROM` to an absolute path to a private English Emerald rev 0 ROM to include the native round-trip test. It runs in its own process with a scratch copy of the ROM. The native test checks the checkpoint and story flag decoder using controlled evidence; it does not play through those story events.

After the action and checkpoint integrity fixes: **193 passed, 1 skipped, 44 subtests passed** with the ROM test enabled (the hosted Gemini test was skipped). A separate copied-ROM launcher smoke test confirmed that an obsolete scene was rejected, a matching `WAIT` settled, and both fresh and resumed manual sessions wrote verified checkpoint generations and stopped cleanly. No model or live session was used.

Earlier verification against the **clean publication source snapshot** on 2026-12-17:

- Python: **115 passed, 1 skipped, 44 subtests passed**, 2.53 seconds.
- Normal deterministic browser scheduler: 90 image loads in 3 simulated seconds, **30 FPS**.
- Simulated first-image hang: watchdog recovered; 30 subsequent loads in the remaining second, 31 total requests. The whole 3-second average is 10 FPS because the initial deliberate stall occupies two seconds; that is a recovery test, not the normal delivery benchmark.
- Viewer contract: passed embedded/offline Teto artwork, preserved controls, accessibility and frame-loop checks.
- Portable launcher: shell syntax passed; actual `--help` executed successfully from `/` through a temporary symlink with an intentionally polluted incoming `PYTHONPATH`. It resolved the correct checkout and exposed qwen7b. No game session was launched by that smoke test.

These tests include mocks/synthetic fixtures by design. Passing them does not establish real gameplay progress. For this publication verification, the snapshot used the existing verified virtualenv/native library on the host; a brand-new dependency download/build was not repeated or claimed.

**Do not blindly run the entire inherited suite against a live session.** Some original tests start/kill servers or write default data paths. Others require the deliberately omitted `tests/states/` fixtures. Run real integration tests with isolated/copied data and explicit ports or a network namespace.

## What the regression files cover

| File | Scope |
|---|---|
| `test_local_backend_contract.py` | Real adapter contracts, bounded/strict outputs and native-frame nearest-neighbor scaling |
| `test_local_ollama.py` | Loopback local-GGUF vision backend selection and response validation |
| `test_local_server_contract.py` | Offline route restrictions, action validation and fail-closed state/save/load behavior |
| `test_local_runtime.py` | Sanitized environment, state summaries and stall predicate |
| `test_control_resume.py` | Explicit Play clears stale stall/error history without a hidden game reset |
| `test_frame_transport.py` | PNG/status service does not depend on blocking emulator state HTTP calls |
| `test_ocr_visibility_performance.py` | Visibility decisions/debug behavior retained; normal-mode image analysis avoids the diagnostic pause |
| `test_react_agent.py` | Inherited ReAct unit behavior; not an autonomous acceptance run |
| `test_simple_action_outcomes.py`, `test_supervisor_action_integrity.py`, `test_action_execution_contract.py` | Actual versus proposed inputs, mode and Pause changes, and receipt after the final release frame |
| `test_native_checkpoint_lineage.py`, `test_supervisor_checkpoint_generation.py` | Native map/milestone restore and rewind; manifest hashes, manual-only history preservation, and final-save errors |
| `test_story_milestone_evidence.py` | Stock Emerald badge and story flags; location alone does not award those splits |
| `viewer_fps_contract.cjs` | Deterministic single-image pacing and optional hung-request recovery |
| `viewer_theme_contract.cjs` | Local theme/assets, retained controls, accessibility and scheduling contracts |

## Real feed measurements

The video repair was tested separately using a real local browser and the real native emulator. Only timing/dimension/sequence diagnostics were returned; no gameplay screenshots were sent to a hosted vision model.

### Before the complete repair

- The producer could publish over 100 counters/sec while the old viewer proxy waited on the busy emulator API.
- A deliberately hung image request permanently stopped the old JavaScript loop: one request, zero loads, no retry.
- After transport-only changes, requests arrived at about 30 FPS, but the source still reached **195.121 ms p95 / 235.421 ms max age**. Only 321 of 450 sampled sequence counters differed: repeated delivery of stale frames was still a visible hitch.
- A copied checkpoint, separate native core and cProfile isolated the remaining work. Three visibility checks accumulated 0.837 seconds in per-pixel border diagnostics. Those diagnostics did not affect the method's final non-debug visibility criterion.

### After the complete repair

Browser image-load probe, 15 seconds:

| Metric | Result |
|---|---:|
| Image loads | 453 |
| Delivered image-load rate | 30.2325 FPS |
| p95 inter-load gap | 33.7 ms |
| Maximum inter-load gap | 35 ms |
| Image errors | 0 |
| Native frame dimensions | 240 × 160 |

Concurrent 20-second HTTP probe, paced at 30 requests/sec with status polling at 10 Hz:

| Metric | Result |
|---|---:|
| PNG responses | 600 |
| Advancing producer sequences | 600 / 600 |
| Actual response rate | 29.9811 FPS |
| p95 frame HTTP latency | 0.6971 ms |
| Maximum frame HTTP latency | 3.2419 ms |
| p95 source frame age | 5.404 ms |
| Maximum source frame age | 17.668 ms |
| Maximum gap between fresh sampled sequences | 36.0321 ms |
| Status errors | 0 |

The controller made real 7B decisions during this probe, advancing from 23 to 30 and then pausing at its stall guard. The emulator/feed remained alive. Sequence freshness is not a claim that every scene has different pixels or that each AI action made progress.

A separate real-browser latency injection held requests with 5000 ms latency. The UI entered `RECONNECTING…`; restoring normal latency resumed image loads without reloading the page. The scripted unit test also covers a load/error callback that never arrives.

These local observations are not a guarantee of the same timing on other hardware or browsers. Desktop/mobile visual layout and gameplay feel still need a human check, especially in the user's daily browser.

## Earlier integration evidence and its limits

The original local installation exercised real ROM boot, native save/load, local image inference, parser validation and checkpoint resume. The original 2B emulator/inference tree was also exercised in a user network namespace with loopback only, no external route and no recorded external connection attempts.

Three initial 30-decision 2B trials stalled: repeated SELECT from the title, repeated RIGHT after nearest-neighbor upscaling, and an explicitly assisted house fixture that changed position but not map. The assisted fixture is not fresh-game progress and its private checkpoint is omitted from this repository. A model's valid schema and a correctly saved state do not prove an intelligent policy.

The 7B profile uses an existing local Ollama worker, with local model/vision metadata and GPU residency previously checked. It has likewise repeated ineffective actions and hit the stall guard. It was not enclosed by the earlier whole-tree namespace tests. No room-exit, battle-victory or completed-playthrough acceptance claim is made by this source release.
