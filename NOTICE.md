# Notice

## No third-party assets

This repository contains **source code only**. It ships no meshes, textures, animations, sounds,
ESP/ESL plugins, Papyrus scripts, SKSE plugins or any other part of *SMP Cum Drip* or of any other
mod, and no game assets. The scripts operate on the files of a copy you already own.

## SMP Cum Drip

*SMP Cum Drip* and its `SCDMouthAnchor` plugin are the work of **stonicat** and are distributed
under the GNU General Public License v3.0 together with the CommonLibSSE-NG Modding Exception and
GPL-3.0 Linking Exception. This project is not affiliated with, endorsed by, or derived from that
source code; it only patches bounding volumes inside NIF files at runtime-of-the-user's-install.

If the author prefers a different fix, or wants this one folded into the mod, that is entirely up
to them — see the issue/PR that accompanies this repository.

## Method credit

The "make the bounding sphere absurdly large" approach, and the evidence that recomputing, scaling
or padding the vertex data does not work, came from diagnosing the same culling behaviour in
`TRX Futanari addon`. Findings are documented in `docs/FINDINGS.md`.

## Trademarks

The Elder Scrolls, Skyrim and related marks belong to their respective owners. This project is a
non-commercial modding utility.
