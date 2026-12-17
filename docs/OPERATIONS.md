# Operations and troubleshooting

Run commands from the checkout root, or invoke the supplied launcher's absolute path. Install dependencies and your ROM/model first: [LOCAL_SETUP.md](../LOCAL_SETUP.md).

## Daily commands

| Command suffix after `./local_tools/pokeagent-local` | Effect |
|---|---|
| `manual --profile qwen7b` | Resume the saved default run with the AI paused |
| `resume --profile qwen7b` | Resume it with AI decisions enabled |
| `manual --fresh --run new-name --profile qwen7b` | New named game, paused; refuses populated run data |
| `fresh --run new-name --profile qwen7b` | New named game with AI enabled |
| `status` | Read the currently active local session |
| `pause` | Pause decisions, not passive emulator rendering |
| `save` | Queue a checkpoint; check that `last_save` changes |
| `stop` | Request a final save and stop owned emulator/controller processes |
| `diagnostics` | Check the native import and AMD HIP operation |

`pause`, `save`, `stop` and `status` target the active session regardless of which profile/run flags you previously used. `play` in the CLI is a launch/resume alias, **not** a command to an already-running session. Use the viewer's Play button (POST `/play`) to unpause that session.

The default model profile is qwen2b. Always pass `--profile qwen7b` when launching the stronger model. `--scaffold simple` is the tested default; `--scaffold react` is available but its gameplay quality is unverified.

## Controls

- Arrows: directions.
- Z: A. X: B. Enter: Start.
- Space: pause.
- On-screen buttons also expose Select and shoulder buttons.
- Manual input pauses autonomous decisions before execution.

The 13 on-screen controls consist of the gameplay/manual buttons and session controls. Mode/error state is displayed separately from the live feed. Play explicitly clears the prior stall history and error, not the game, model or decision counter. It does not repair the policy responsible for becoming stuck.

## Saves and shutdown

Automatic saves occur every five completed decisions and on save/stop. Save requests are queued: receiving HTTP 202 is not proof that the save finished. Poll status until its `last_save` changes and the checkpoint exists.

To back up a game, pause, request a save, wait for completion and stop cleanly. Copy the complete `.local-runtime/<run>/` directory, including `CURRENT` and its selected `saves/<generation>/` contents, into your own private backup. A source-only GitHub checkout contains none of those files and cannot restore a playthrough by itself.

Do not replace an existing run while its controller is active. Do not mix a generation's state file with another generation's maps, milestones or agent history. New generations validate the raw state and declared sidecars on resume. Older generations may lack sidecars; missing data is not filled from a different generation. No automatic fallback to an older generation is provided.

Ctrl+C requests a clean stop. A bounded in-flight inference may finish before the loop can save; its pending action is discarded after pause/stop. `--max-seconds` is checked between cycles, not a hard model-load/inference kill deadline. A hard kill cannot guarantee a final checkpoint. Stopping the project does **not** stop an independently managed Ollama service or promise that Ollama has unloaded its resident model.

**A nonzero final exit does not necessarily mean checkpoint failure.** The supervisor returns code 1 for a failed shutdown save or a retained agent error (including a prior stall). `stop` only acknowledges the request; check `session-result.json`, the newest log and `CURRENT` for its outcome.

## Important paths

| Path | Contents |
|---|---|
| `.local-runtime/active.json` | Active controller PID, run name and viewer port |
| `.local-runtime/<run>/runtime.log` | Rotating controller/emulator output |
| `.local-runtime/<run>/decisions.jsonl` | Actual inference/action/outcome records |
| `.local-runtime/<run>/last-error.json` | Recorded error; compare against current status, not this file alone |
| `.local-runtime/<run>/network-denied.jsonl` | Blocked external-network attempts, if any |
| `.local-runtime/<run>/CURRENT` | Selected completed save generation |
| `.local-runtime/<run>/saves/` | Independent checkpoint generations |
| `.local-runtime/<run>/.pokeagent_cache/frame_cache.json` | Atomic PNG publication used by the viewer |
| `.local-models/` | Downloaded 2B baseline weights |
| `.local-tools/` | Native library source/build/install |

These paths are ignored by Git. Rotating logs are bounded; save generations are deliberately retained and can grow over time.

## Troubleshooting

### The image looks frozen

1. Hard-refresh the viewer to load the latest image loop.
2. Check that the tab is visible; hidden/background tabs intentionally throttle.
3. Read `/status`. A paused/stalled AI can leave a naturally static scene while the frame service is healthy.
4. Check response headers on `/frame`: sequence counter, source timestamp and frame age.
5. Measure **both** browser delivery and advancing producer sequences. Repeated copies of one stale image are not smooth game video.

The fixed path reads the atomic cache without waiting for `/state` or the inference model. If a browser image request hangs, the watchdog retries. If the cache itself stops advancing, inspect the emulator; increasing browser polling cannot create missing game frames.

### AI repeatedly pauses at 30 decisions

This is the visible stall guard, not a video crash. After at least 30 observations it checks whether the latest 12 fingerprints contain at most two distinct map/position/mode/dialogue/party/progress states. Both tested profiles have hit this guard. Review the real action/outcome log before resuming; repeated Play is not proof of progress.

### `No local Pokemon session is running`

Control commands found no active-session manifest. Start a manual/resume session only after checking that no other intended instance is already using the default ports. `resume` needs a previous completed save; a new clone starts with `manual --fresh` instead.

### `A local Pokemon session is already running` or bind failure

Do not start a competing controller. Use the existing viewer/status route. If a different service intentionally owns 8000/8001, select another adjacent pair with `--port` and note the legacy metrics-helper limitation in [ARCHITECTURE.md](ARCHITECTURE.md).

### Missing native library/export

Recheck the mGBA 0.10.2 build, exported dependencies and project-local library path. The Python wheel and native library must match. Do not create a fake system-wide `libmgba.so.0.10` symlink or stub missing functions. See the [native setup](../LOCAL_SETUP.md#3-native-mgba-0102).

### Missing model or invalid model output

The 2B path requires its completed local download. The 7B path requires the correct local vision model in the existing loopback Ollama worker. Invalid/empty/truncated output pauses visibly; there is no cloud/random-button fallback. Inspect the actual error, model metadata and newest decision log.

### Map/party warnings

The upstream reader may report missing party or map-buffer data in title/intro/transition contexts. A map-buffer warning is a decoder/heuristic warning, not proof of damaged save bytes. Do not synthesize missing party or story progress to make the status look complete.

## Scope

These instructions document the supported local path. Inherited shell scripts contain author-specific paths and may select cloud backends or checkpoints. They are preserved for provenance, not used by the standalone launcher. No service-management unit, container deployment or public web hosting is configured by this snapshot.
