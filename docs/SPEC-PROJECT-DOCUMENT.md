# Spec — the `.printerpilot` project document

Stage 0. Both models in the architecture debate independently named this **the single most
expensive decision in the whole plan**, over the tab layout, over Tauri, over the slicer sync
tooling, for one reason: *everything else can be redone without touching a customer's files.*

A tab can be renamed, a kernel can be swapped, the relay can be rewritten. A project format that
loses a customer's work, or that cannot be opened by next year's build, is unrecoverable and will be
blamed on us correctly.

So it is specified before any code reads or writes it.

---

## 1. Shape

A **bundle** (a directory, presented as a single document by the OS), not a single file. Chosen
because the contents are heterogeneous and some of them are large: a single opaque file means
rewriting megabytes to change one dimension, and it makes partial recovery from a corrupt write
impossible.

```
MyPart.printerpilot/
  manifest.json            format version, created-by, the compatibility tuple
  originals/               the files the customer gave us, byte-for-byte, never rewritten
  revisions/
    01J.../                one immutable revision per committed change
      features.json          the feature graph (our model)
      geometry.step          frozen B-rep snapshot
      geometry.glb           frozen display mesh
      plate.json             layout, per-object settings, target printer(s)
      settings.delta.json    our deltas against the named profile chain
      slice/                 gcode + toolpath binary + the resolved 623-key dump
      stamp.json             the exact tuple that produced this revision
  head                     which revision the editor is showing
  thumbnail.png
```

---

## 2. The seven invariants

These are the contract. A change that breaks one of them is a breaking change to customers' data and needs the user, not a
reviewer.

### 2.1 Revisions are immutable
A revision directory is written once and never modified. Editing creates a new revision. A print
(`SPEC-PRINT-LEDGER.md`) points at a **revision**, never at the project, so editing a project after
printing can never change what the Ledger says was printed.

### 2.2 Originals are preserved byte-for-byte
The STL / 3MF / STEP the customer imported is kept exactly as supplied, forever, in `originals/`.
It is never the only copy, never rewritten in place, never "upgraded". If every other thing in this
spec fails, the customer still has the file they started with. This is the floor.

### 2.3 Every artifact carries its stamp
`stamp.json` records the Orca version, the profiles version, the schema version, the intent-map
version and the CAD kernel version that produced that revision. Without it, a regression caused by
an upstream upgrade is indistinguishable from one caused by a settings change, and §1.3 of the plan
(the blessed tuple) is unverifiable after the fact.

### 2.4 Unknown keys and unknown features are preserved verbatim
A project written by a newer build, opened by an older one, keeps every field the older build does
not understand and writes them back unchanged. Likewise any slicer key outside the generated schema
(the schema is best-effort by design, so this is not an edge
case, it is the normal case for part of the key space).

**Unknown means read-only, never dropped.** The UI shows such a setting, lets it be searched, and
refuses to let the AI touch it. A format that silently discards what it does not recognise destroys
work invisibly, which is the worst failure mode available to a document format.

### 2.5 A frozen geometry snapshot accompanies every revision
`geometry.step` + `geometry.glb` are written at commit time. If the CAD kernel upgrade breaks
replay of `features.json`, the customer's part degrades to **"frozen geometry, history not
replayable"** and stays printable, viewable and exportable. It does not become a file that opens to
an error. This is what makes §1.5's honest position ("one kernel, not swappable") survivable.

### 2.6 Forward and backward rules are written down, not emergent
`manifest.json` carries `format: <major>.<minor>`.
- **Minor up** (new optional fields): older builds open it, preserve what they do not know (2.4) and
  keep working.
- **Major up**: an older build **refuses to write**, opens read-only, and says so in one plain
  sentence naming the version it needs. It never half-opens, and it never writes a file it cannot
  fully represent.
- Migration up is **non-destructive**: a migrated project keeps the pre-migration revisions intact,
  so a migration bug is recoverable by the customer rather than by us.

### 2.7 Single writer, and that is deliberate
One adapter writes a project at a time, enforced by a lock file carrying the writer's identity and a
timestamp. **Multi-device concurrent editing and conflict resolution are explicitly out of scope**,
and this is recorded here rather than left to be discovered: the Library may sit in iCloud or
Dropbox, so a conflict is possible, and the honest behaviour is to detect it, keep both, and tell
the customer which is which. Silently merging two divergent feature graphs is not something we can
do correctly, so we will not pretend to.

---

## 3. What we own and what the kernel owns

Corrected from the first draft after the debate. The first draft claimed a universal feature graph
compiled to any kernel; both models attacked it and they were right, because topological naming
(a stable reference to *that* face after the part changes) cannot be abstracted across kernels, and
a lowest-common-denominator vocabulary would lag the kernel's real capability forever.

| Ours, portable, diffable | The kernel's |
| --- | --- |
| Feature identity and ordering | Geometry evaluation |
| Named variables, units, equations | Topological naming |
| Intent and provenance: which change was the customer's, which was the AI's, and why | B-rep representation |
| The print-aware layer: tolerances per printer, fit allowances, fit-test sections | STEP import/export |

Kernel-specific features are **namespaced** (`b123d:loft_multi_wire`) rather than flattened into a
pretend-universal verb. So a project says honestly which parts of itself are portable and which are
not, instead of claiming a portability it does not have.

---

## 4. Validation before the format is committed to

The debate's recommendation, adopted: **a throwaway corpus test runs before any product code depends
on this.** Build a corpus of parts (a simple box, a constrained-sketch part, a loft, a threaded
part, an assembly, an imported STEP, an imported mesh-only STL, one deliberately carrying unknown
keys), then:

1. write, read back, assert byte-identical originals and identical geometry;
2. edit a variable, commit a revision, assert the earlier revision is unchanged;
3. upgrade the CAD kernel to the next version and assert every part either replays identically or
   degrades to frozen geometry — never to an error;
4. open a `major+1` file with the current reader and assert it refuses to write and says why;
5. open a `minor+1` file, round-trip it, and assert the unknown fields come back unchanged;
6. corrupt one revision directory and assert the project still opens at an earlier revision.

**Test 3 and test 6 are the ones that matter**, because they are the two failures that would
otherwise reach a customer as lost work.

---

## 5. Relationship to the rest of the plan

- The Ledger (`SPEC-PRINT-LEDGER.md`) references `project_revision`, which is why 2.1 is not
  negotiable.
- The blessed tuple (plan §1.3) is what `stamp.json` records, which is why 2.3 exists.
- The best-effort schema (plan §1.2) is why 2.4 is the normal case rather than an edge case.
- "One kernel, not swappable" (plan §1.5) is only survivable because of 2.5.
