# SMP Cum Drip — Strand Bounds Fix

A tiny, fully reversible patch tool that stops **HDT-SMP meshes from being culled while they are
still on screen**. Written for *SMP Cum Drip* strands, but the cause is generic: it works on any
Skyrim SE skinned mesh.

```
python scripts/boundsfix.py audit   --root "<mod>\meshes\SMPCumDrip" --recurse
python scripts/boundsfix.py apply   --root "<mod>\meshes\SMPCumDrip" --recurse --apply
python scripts/boundsfix.py restore --root "<mod>\meshes\SMPCumDrip" --recurse --apply
```

No dependencies beyond Python 3.8+. Nothing is installed, no plugin is replaced, no ESP, XML or
script is touched.

## The symptom

Walk close to a strand, or step back and turn the camera so the strand sits near the edge of the
screen, and the whole mesh pops out of existence for a moment. It happens **even when the physics
is completely still**, which is what makes it look like a rendering bug rather than a physics bug.

## The cause

Skyrim culls a shape with the bounding sphere that is stored in the NIF. That sphere is computed
once, at export time, around the **bind pose** geometry. An HDT-SMP strand is never in its bind
pose at runtime: it hangs, swings and stretches, so the triangles are somewhere else while the
sphere stays where it was authored — and the sphere is tight (radius 0.7 – 30 units in this mod,
`stored radius / distance of the farthest vertex = 1.00000`).

Consequences, both confirmed in game:

* the camera gets **close** → the frustum narrows → the small, stale sphere leaves it first;
* the camera turns so the strand moves to the **edge of the screen** → the sphere crosses a side
  plane first.

In both cases the mesh is still inside the frustum, but the engine no longer thinks so.

Everything else that could cull was ruled out by inspection: these NIFs contain **no `BSBound`,
no `NiLODNode` / `NiSwitchNode` / `BSMultiBound*`**, the root is not a `BSFadeNode`, and the root
and shape translations are exactly zero. The stored sphere is the only culling input available.

## The fix

For every skinned `BSTriShape`:

| Field | Before | After |
|---|---|---|
| `BSTriShape.Bounding Sphere` centre | bind-pose centre | the shape's own geometry centre |
| `BSTriShape.Bounding Sphere` radius | tight (0.7 – 30) | **512** |
| `NiSkinData` bone `Bounding Sphere Radius` | tight | **512** |

Why an absurd radius instead of a "correct" one: a tight-but-correct sphere still fails, because
the sphere has to cover geometry that moves at runtime — it cannot be computed correctly offline.
An oversized sphere is never culled early and costs nothing visually (it only feeds culling).
This was verified against `TRX Futanari addon`, where recomputing the sphere exactly, doubling it
and quadrupling the per-bone radii all failed, while 512 worked.

On *SMP Cum Drip* that is **69 NIFs, 69 shapes, 6 – 64 bones each**: `16 + 4 × bones` bytes per
file, **4,721 bytes in total**, file size / block count / every offset unchanged.

## Safety

* `apply` is a **dry-run unless you pass `--apply`**; it writes `<file>.orig.bak` next to each NIF
  first and **refuses to write** if an existing backup does not match the current file (that would
  mean the backup belongs to a different version and is not a valid rollback anchor).
* Every write is re-parsed and checked: the new radius, every bone radius, the file length, and the
  set of changed bytes must stay inside the expected field ranges (`outside=0`).
* `apply` is **idempotent** — files already at the target radius are skipped, so you can re-run it
  after a mod update.
* `restore` puts the backups back and verifies md5.

A full game restart is required (NIFs are read at startup).

## Requirements / scope

* Skyrim SE / AE, HDT-SMP (FSMP) skinned meshes.
* Python 3.8+. The reader only understands SSE NIFs (`20.2.0.7`, user version 2 = 100).
* The tool changes **only** bounding volumes. It does not fix physics, materials, placement or
  plugin behaviour, and it never ships game assets.

## License

Scripts: MIT — see [LICENSE](LICENSE).
*SMP Cum Drip* itself is **not** included here and remains the work of its author (GPL-3.0 with
the CommonLibSSE-NG modding/linking exception). See [NOTICE.md](NOTICE.md).

---

中文说明见 [README.zh-CN.md](README.zh-CN.md)。
