# Technical findings

Notes behind the patch. Numbers are from the retail Xbox-free PC build (Skyrim SE 1.5.97) with
FSMP, measured on the *SMP Cum Drip* strands.

## 1. What the engine actually uses for culling

For each `BSTriShape` the engine tests the `Bounding Sphere` stored in the NIF (`NiAVObject`
bounding volume). For skinned shapes this sphere is authored around the bind pose and is **not**
recomputed from the runtime (skinned / morphed) vertex positions.

Checks performed on all 69 strand NIFs:

| Candidate | Result |
|---|---|
| `BSBound` extra data | absent |
| `NiLODNode` / `NiSwitchNode` | absent |
| `BSMultiBoundNode` / `BSMultiBound*` | absent |
| `BSFadeNode` root (distance fade) | absent — root is `NiNode` |
| Root / shape `NiAVObject` translation | `0.0000` on all 69 |
| Stored sphere vs. vertices | centre = AABB centre (`delta 0.0000`), radius = farthest vertex (`ratio 1.00000`) |

So the sphere is the *only* culling input, and it is as tight as it can be — which is exactly the
problem for a mesh whose geometry moves at runtime.

## 2. Why incremental "correct" values fail

Recorded on a different mod (`TRX Futanari addon`, same mechanism, geometry pushed out of the bind
envelope by an arousal-driven pose):

| Attempt | Result |
|---|---|
| Recompute the sphere from the vertices and write it back (r ≈ 2.47) | still culled |
| Scale the sphere ×2 and every bone radius ×4 | still culled |
| Insert an unreferenced "phantom" vertex to enlarge the computed bounds | still culled |
| **Set the sphere radius and every bone radius to 512** | **fixed, confirmed in game** |

Conclusion: the decision is not "does the sphere contain the geometry" but depends on the magnitude
of the radius. A sphere that is merely correct is still treated as a small object. Hence the fix
uses an absurd value rather than a careful one.

## 3. A "perfect" sphere is not a safe sphere

The strand NIFs measure *perfectly* (`ratio 1.00000`, `centre delta 0.0000`) and are still culled,
because the sphere is perfect **for the bind pose**. Any rule of the form "the sphere is fine if it
covers the authored vertices" will therefore pass a broken mesh. For animated/physics-driven meshes
the correct question is "is the sphere large enough for where the geometry can *go*".

## 4. Measurement pitfalls

* `distance > radius` with a float32 radius makes the few vertices that sit exactly on the sphere
  count as "outside". A 3–4 vertex shape can report **100 % outside** purely from rounding
  (overshoot ≤ 3e-6 units). Judge by `farthest / radius` and the centre offset, not by a percentage.
* Skeleton bones legitimately carry their bind translation (`NPC Pelvis` z ≈ 68.9, `NPC Head`
  z ≈ 120.3 …). When auditing "unbaked node transform" bugs, look at the **root node and the shape
  itself**, not at bone nodes, or every file looks broken.
* Morph sliders (RaceMenu/BODYTRI) and physics both change vertex positions in place — reading the
  NIF's vertex buffer gives the authored geometry, not what is on screen.

## 5. Verification recipe

1. `python scripts/boundsfix.py audit --root <dir> --recurse --strict` → the target shapes should
   report `ratio ≈ 1.00000` before, and a tiny ratio (0.00x) after.
2. Fully restart the game (NIFs are read at startup).
3. Reproduce the two camera positions: stand very close and orbit; then step back and yaw until the
   mesh sits at the screen edge. It must stay visible.
4. `python scripts/boundsfix.py restore --root <dir> --recurse --apply` restores the originals
   byte-for-byte if you want to double-check that the symptom comes back.
