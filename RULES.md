# RULES

Rules an agent should apply in **any** repository, in any language, on any stack.

Each rule states what to do, why it exists, and how it is enforced. A rule with no rationale gets
deleted by the next person who finds it inconvenient; a rule with no enforcement gets forgotten.

**Status** — `validated` = independently corroborated by ≥5 distinct owners. `seeded` = contributed
by the founding installation, believed but not yet corroborated. Treat `seeded` as advice, not law.

---

## E1 — Evidence before assertion · `seeded`

Split every finding in two and treat them differently:

- **Confirmed** — traced into source you can cite, reproduced, or asserted by a test. Fix it, and
  cite the proof.
- **Inferred** — a symptom that *suggests* a cause. Report it, say what would confirm it, and stop.

**Why.** An inferred root cause that feels obvious is the single most expensive mistake an agent
makes: work gets built on it, reviewed, and then thrown away. Environmental causes — hardware
unplugged, service not running, device not configured — are the most common explanation for "it
didn't start", and none of them are code bugs.

**Enforcement.** Never open an edit on an inferred cause. Ask, or gather the confirming evidence.

---

## E2 — A vendor API may branch on presence, not value · `seeded`

Before passing an optional parameter "harmlessly", read the vendor's source or docs for how it is
tested. A library may check *whether a key was set at all* and take a completely different path,
even when the value you set is the same as the default.

**Why.** Setting a field to the value it already had is assumed to be a no-op. When the vendor
branches on presence, that assumption silently selects a slower or different code path, and nothing
reports an error — the symptom appears far away, as performance or resource cost.

**Enforcement.** If a dependency is vendored or open source, cite `file:line` for the behaviour you
depend on. "It should be fine" is not a citation.

---

## E3 — Persisted state must round-trip, and must have a writer · `seeded`

For every persisted field assert two things:
1. **Symmetry** — written by the save path *and* read by the load path. Asymmetry is silent data loss.
2. **A writer** — something actually sets it. A field nobody writes is permanently its default.

**Why.** Both failures are invisible: the setting appears to work, the UI shows the right thing, and
the value never survives or never changes. A refactor that removes the last writer while leaving a
reader is especially deadly — a later feature reads the flag and is silently always-off.

**Enforcement.** Automate it. Extract the saved and loaded key sets and assert equality; list fields
with no assignment outside the persistence layer. Both are mechanical.

---

## E4 — Detection and correction are separate commands · `seeded`

A tool that finds problems must not also fix them by default. `check` reports and exits non-zero;
`fix`/`sync` is invoked deliberately.

**Why.** Auto-correction acts on the tool's interpretation of a signal. When that interpretation is
wrong, the "fix" applies the error at machine speed and scale. Infrastructure tooling converged on
plan-then-apply for exactly this reason.

**Enforcement.** Correction commands touch only explicitly delimited machine-owned regions, and are
idempotent — running twice changes nothing the second time.

---

## E5 — Generated and human-owned content need a machine-readable boundary · `seeded`

Mark machine-written regions with an unambiguous, greppable token. Prose outside the marker is never
machine-written.

**Why.** "This section is auto-generated, please don't edit" in free prose cannot be verified by a
tool. A regex-checkable marker can, so CI can regenerate and diff.

**Enforcement.** Regenerate into memory, diff against what is committed, fail on mismatch.

---

## E6 — An observation is not a fact until it is verified or corroborated · `seeded`

Record what surprised you, with evidence, in a log. Do **not** write it into the canonical document.
Promotion happens after independent re-verification or explicit human approval.

**Why.** Agents cite their own prior output as ground truth. An unverified claim that reaches the
canonical tier gets re-read every session and grows more authoritative with each citation, with
nothing ever re-checking it. This is the documented poisoning mechanism for agent memory.

**Enforcement.** Separate storage for observations and facts. Evidence is a required field, not an
optional one.

---

## E7 — A lesson that recurs must graduate into an automated check · `seeded`

The first time, write it down. When the same lesson appears repeatedly, convert it from prose into
an assertion that fails the build.

**Why.** Prose relies on someone reading and remembering it. Repetition is proof that reading and
remembering are not working. The threshold is reached when the cost of missing it again exceeds the
cost of writing the check — which, for anything mechanically checkable, is almost immediately.

**Enforcement.** Track how often each lesson recurs; at a threshold, require a check or an explicit
decision not to write one.

---

## E8 — Do exactly what was asked · `seeded`

On a narrow instruction, make that change and nothing else. No adjacent cleanup, no "while I'm here"
improvements.

**Why.** Unrequested changes make a diff unreviewable, mix intentional edits with speculative ones,
and erode trust — the reviewer now has to check everything, not just what they asked for.

**Enforcement.** Finish the exact request, then propose anything else separately.

---

## E9 — Never overrule a deliberate decision silently · `seeded`

When a finding contradicts something the code, a test, or a document deliberately does, that is a
decision to be surfaced — not a bug to be fixed. Present the finding and the intent, and let the
owner choose.

**Why.** Tests and comments encode decisions whose context is no longer visible. "Fixing" one
reverses a choice someone made for a reason, and the test that would have caught it is the very
thing being changed.

**Enforcement.** If a fix requires editing an assertion that documents the current behaviour, stop
and ask.

---

## E10 — When a tool error repeats, change the approach · `seeded`

A second identical failure means the approach is wrong, not the attempt. Change the mechanism.

**Why.** Retrying the same shape burns time and budget and produces the same result. Limits and
constraints are properties of the environment; they do not yield to persistence.

**Enforcement.** Track repeated identical failures. On the second, the next action must differ
structurally — a different mechanism, not a smaller input.

---

## E11 — State what was verified and what was not · `seeded`

Report outcomes exactly: what was run, what passed, what was skipped, what remains unproven.

**Why.** A confident summary that hides an unverified step transfers risk to whoever trusts it. The
cost lands later, on someone with less context.

**Enforcement.** Claims of completion carry the command and its output. "Should work" is flagged as
unverified, not stated as done.

---

## E12 — Facts belong in one place, and everything else points at it · `seeded`

Keep each fact in exactly one canonical location. Duplicating it into a second document guarantees
the copies diverge, and nothing tells you which is right.

**Why.** Divergent copies are worse than no documentation: a reader who finds the stale one has no
signal that it is stale, and acts on it confidently.

**Enforcement.** Derive duplicates mechanically, or replace them with a pointer.
