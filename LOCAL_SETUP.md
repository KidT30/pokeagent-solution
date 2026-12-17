# Local setup: Linux / AMD

This is the tested local adaptation, not the upstream default-Gemini setup. Start from the repository root. Installing dependencies and downloading model weights require network access; normal gameplay uses local inference afterward.

## 1. Prerequisites

- Linux, a C/C++ toolchain, Git and `uv` already installed.
- Python **3.10**, supplied by `uv` if needed.
- A working AMD GPU/ROCm environment for the pinned PyTorch profile. Tested: RX 9070 XT (`gfx1201`), ROCm 7.1, about 16 GiB VRAM.
- Development headers/libraries for FFmpeg including avfilter, PNG, zlib, LZMA and the mGBA build dependencies. Exact package names depend on the distribution. No driver installation or system configuration is automated here.
- Tesseract executable and English language data for the upstream OCR fallback.
- Node.js to run the browser-script regression tests, optional for gameplay.
- A Pokémon Emerald ROM supplied by you.

The AMD requirement is the supported/tested dependency profile, not a claim that the code can never run on another GPU. NVIDIA/CPU/macOS/Windows installations need their own validated dependency/native builds.

## 2. Checkout and Python environment

```sh
git clone https://github.com/KidT30/pokeagent-solution.git
cd pokeagent-solution

UV_PYTHON_INSTALL_DIR="$PWD/.local-python" uv python install 3.10
UV_PYTHON_INSTALL_DIR="$PWD/.local-python" uv venv --python 3.10 .venv

env -u PYTHONPATH uv pip install --python .venv/bin/python \
  --index https://download.pytorch.org/whl/rocm7.1 \
  --index-strategy unsafe-best-match -r requirements-local.in

env -u PYTHONPATH uv pip install --python .venv/bin/python 'cmake<4' ninja
```

`requirements-local.in` pins the important local compatibility choices. `requirements-local.freeze.txt` records the previously verified resolved environment; it is not a universal cross-platform lock. The inherited `pyproject.toml`, `.python-version` and `uv.lock` belong to the upstream configuration. **Do not substitute `uv sync` for these local-profile commands**: its dry run selected CUDA/bitsandbytes dependencies that were not used for this AMD setup.

The matched core versions are PyTorch `2.10.0+rocm7.1`, torchvision `0.25.0+rocm7.1`, Transformers `4.56.2` and the Python mGBA binding `0.10.2`. Imported cloud SDKs are retained upstream dependencies; the local supervisor rejects their inference backends.

## 3. Native mGBA 0.10.2

The Python wheel needs a compatible `libmgba.so.0.10`; installing only the wheel is not enough. This setup uses a project-local native library rather than replacing a system library.

```sh
mkdir -p .local-tools
git clone --branch 0.10.2 --depth 1 \
  https://github.com/mgba-emu/mgba.git .local-tools/mgba-src

git -C .local-tools/mgba-src apply "$PWD/local_tools/mgba-headless.patch"
export PATH="$PWD/.venv/bin:$PATH"

env -u PYTHONPATH .venv/bin/cmake \
  -S .local-tools/mgba-src -B .local-tools/mgba-build -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/.local-tools/mgba" \
  -DBUILD_QT=OFF -DBUILD_SDL=OFF -DBUILD_GL=OFF -DBUILD_GLES2=OFF -DBUILD_GLES3=OFF \
  -DBUILD_PYTHON=OFF -DBUILD_TEST=OFF -DUSE_FFMPEG=ON -DUSE_LIBZIP=OFF \
  -DUSE_LZMA=ON -DUSE_PNG=ON -DUSE_SQLITE3=OFF -DENABLE_SCRIPTING=ON \
  -DM_CORE_GB=ON -DUSE_DISCORD_RPC=OFF

env -u PYTHONPATH .venv/bin/cmake --build .local-tools/mgba-build -j 8
env -u PYTHONPATH .venv/bin/cmake --install .local-tools/mgba-build
```

The tested native tag resolves to `2fb55450610a4d10479a1eed1408f905d79318e3`. The narrow patch removes the old FFmpeg video encoder source, whose API no longer matches modern system FFmpeg; it retains scaling/e-reader functions used by the Python wheel. **Native FFmpeg video recording is intentionally unavailable.** No stub symbols or global library symlinks are needed.

Keep FFmpeg, debugger/scripting and LZMA exports available: disabling apparently unused components can break this old wheel at import. CMake can silently disable missing optional dependencies, so a successful build alone is insufficient.

Check the native import and GPU:

```sh
./local_tools/pokeagent-local diagnostics
```

This runs a real HIP matrix operation and imports the native binding. It does not boot the game. If it fails, stop and inspect the actual missing export/library or GPU error instead of proceeding.

## 4. Private ROM

```sh
mkdir -p .local-runtime
cp -- /path/to/your/emerald.gba .local-runtime/rom.gba
sha1sum .local-runtime/rom.gba
```

The previously tested English ROM SHA-1 is `f3ae088181bf583e55daf962a92bb46f4f1d07b7`. Memory decoding relies on compatible addresses; other revisions/translations are unverified.

The local launcher explicitly selects `.local-runtime/rom.gba`. ROMs and saved states from upstream were deliberately omitted from this clean source snapshot. The older `Emerald-GBAdvance/rom.gba` default mentioned in upstream material is not the local entry point.

## 5. Choose the model

### Recommended available profile: qwen7b / Ollama

Use an already-installed Ollama worker bound to **127.0.0.1:11434**, with its real vision-capable local model:

```sh
# Preparation only; pulls require network access.
ollama pull qwen2.5vl:7b
ollama show qwen2.5vl:7b
```

If Ollama is not installed/running, set that up separately before using this profile. Do not start a second worker on the same port. The local adapter checks local GGUF storage, vision capability and absence of remote-host/model metadata. It rejects cloud tags rather than silently switching providers. No API credentials are required.

The tested model was Q4_K_M, reported as 8.3B parameters, with an 8192-token context. Its loopback worker was already present on the test host; it was **not** contained within the earlier network-namespace test. GPU residency and hardware compatibility need rechecking on a new installation.

### Original baseline: qwen2b / Transformers

```sh
env -u PYTHONPATH .venv/bin/python local_tools/download_model.py
```

This downloads `Qwen/Qwen2-VL-2B-Instruct`, pinned to revision `1860c46f12b7449d0f5b426a7474ab715342bc65`, into `.local-models/Qwen2-VL-2B-Instruct/`. Download metadata/hashes are recorded locally, but existing files are skipped and their hashes are not compared against published expected values by this downloader. Runtime loading uses local safetensors only, with no remote code or cloud fallback.

The CLI default remains **qwen2b**. Explicitly pass `--profile qwen7b` for Ollama. Model downloads and caches are not committed.

## 6. First launch and resume

```sh
# On a new clone with no playthrough save:
./local_tools/pokeagent-local manual --fresh --profile qwen7b
```

Open http://127.0.0.1:8001/. The emulator runs, but autonomous decisions stay paused until Play. Manual mode loads the model lazily.

In another terminal:

```sh
./local_tools/pokeagent-local save
./local_tools/pokeagent-local status   # Wait until last_save changes
./local_tools/pokeagent-local stop
```

Then resume the same save:

```sh
./local_tools/pokeagent-local manual --profile qwen7b
# Or explicitly enable AI at startup:
./local_tools/pokeagent-local resume --profile qwen7b
```

`fresh` refuses to overwrite a populated run. A new named run is explicit:

```sh
./local_tools/pokeagent-local manual --fresh --run experiment --profile qwen7b
./local_tools/pokeagent-local manual --run experiment --profile qwen7b
```

Only one local session may run per checkout. A new clone contains no `CURRENT` pointer, so `resume` before a first saved run fails intentionally. Do not copy only a `checkpoint.state` into place and expect model/maps/history to be restored; preserve its complete generation and run metadata.

## 7. Optional launcher from any directory

The supplied script is already executable in Git. From the repository root, an optional user-local symlink makes it available on a configured PATH:

```sh
mkdir -p "$HOME/.local/bin"
# Only if that destination is unused; do not overwrite another installation's launcher.
ln -s "$PWD/local_tools/pokeagent-local" "$HOME/.local/bin/pokeagent-local"
```

The script resolves symlinks to find this checkout. Alternatively invoke its absolute path and create no symlink.

## Verification and limits

See [TESTING.md](docs/TESTING.md) for the focused, fixture-independent regression suite. Real boot and inference checks require your local ROM/model. Scripts using an assisted save need that private fixture supplied separately; the source snapshot does not contain upstream checkpoint binaries.

Installation and frame delivery are verified separately from autonomous progress. Both evaluated profiles have stalled; start with manual viewing before leaving the AI unattended. ReAct and inherited training tools are outside the verified local default.
