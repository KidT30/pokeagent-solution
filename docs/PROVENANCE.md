# Source provenance and publication boundaries

## Upstream

- Immediate upstream: https://github.com/heatz123/pokeagent-solution
- Base commit: `da853b833c96c859b46f26145654f838fcb3ca07`
- Upstream license notice: [MIT](../LICENSE), copyright 2025 PokéAgent Challenge Contributors.
- Original upstream README: [UPSTREAM_README.md](UPSTREAM_README.md), retained verbatim as historical material. Its paths, links, feature claims and cloud/training instructions are not the supported local setup.

This adaptation is a **clean source snapshot**, not a GitHub fork or a mirror of upstream history. Upstream's tracked tree/history contained a ROM and emulator states. Copying that history and deleting those paths only in the latest commit would still upload the old blobs. A separate Git repository avoids uploading them and leaves the working installation/history intact.

The snapshot retains the existing application/source/reference-data layout, MIT notice and local modifications. It does not claim that all original research functionality was exercised. Inherited game-reference data retains upstream provenance; the software license does not transfer ownership of third-party game assets.

## Local adaptation

The supported path adds the standalone supervisor/CLI, offline guards, local Qwen Transformers/Ollama backends, strict action validation, independent hash-verified save generations, Teto viewer and focused regression tests. It also hardens startup/save/load and repairs video delivery/normal-mode OCR diagnostic overhead.

No new policy training or completed playthrough is represented by this source release. The upstream competition-trained weights are not included. Bundled milestones or test fixtures must not be presented as autonomous achievements.

## Excluded from the publication

- All upstream `Emerald-GBAdvance/` ROM/checkpoint material.
- Upstream binary fixtures and associated state data under `tests/states/`.
- `.gba`, `.gb`, `.gbc`, `.nds`, `.sav`, `.srm`, `.state` and serialized local agent histories.
- All private `.local-runtime/` runs, saves, screenshots, traces, manifests, socket-denial logs and backups.
- Model weights/caches, virtual environments, downloaded Python, native source/build/install directories and build outputs.
- Credentials, `.env` files, keys, bytecode, operating-system metadata and recordings.
- Upstream runtime cache files and demo video binaries.
- Original Git metadata/history and unrelated projects or user configuration.

The new `.gitignore` records the runtime/credential exclusions in the repository itself; it does not depend on a machine-local `.git/info/exclude`. Source tests and documentation are intentionally trackable.

## Third-party components

- **mGBA:** installed separately from https://github.com/mgba-emu/mgba, tested tag `0.10.2`; its licensing remains separate. Only a narrow build patch is included here, not a compiled native library.
- **Qwen model weights:** obtained separately under their model licenses; not uploaded here.
- **Kasane Teto:** character/artwork credited to TWINDRILL and the official site in [asset notes](../local_tools/assets/README.md). Embedded viewer art is an unofficial fan use, not a claim of endorsement or MIT relicensing.
- **Pokémon:** trademarks and game assets remain with their respective owners; provide your own compatible ROM.

## Reproduction versus backup

A new clone supplies source and installation instructions. It is not self-contained: native dependencies, ROM and model assets must be supplied locally. Reproducing the environment is distinct from restoring a game. The latter requires a separate private backup of the complete run/generation metadata, which this source repository deliberately does not contain.
