# Changelog

## 1.0.0 — 2026-11-26

First release.

* `boundsfix.py audit` — read-only table of every skinned shape: vertex count, bone count, stored
  radius, distance of the farthest vertex, `farthest / radius`, and the offset between the stored
  centre and the geometry centre.
* `boundsfix.py apply` — sets the bounding sphere centre to the geometry centre, the radius to
  `--radius` (default 512) and every `NiSkinData` bone radius to the same value; keeps
  `<file>.orig.bak`, refuses a mismatched backup, re-parses and verifies every write, idempotent.
* `boundsfix.py restore` — restores `<file>.orig.bak` and verifies md5.
* `scripts/nifprobe.py` — minimal, self-consistent SSE NIF reader used by the above (block size
  table cross-check, `BSTriShape` / `NiSkinInstance` / `NiSkinData` / `NiSkinPartition` parsing).

Tested on all 69 strand NIFs of *SMP Cum Drip* (69/69 patched, `outside=0`, 4,721 bytes changed in
total) and on a previously diagnosed case in *TRX Futanari addon*.
