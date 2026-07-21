---
name: project-ssot
description: Use at the START of work in any repository, and whenever you need a project fact (a config key, an id, which file owns something, whether a task is done). Runs the welcoming package, answers fact lookups without grepping, detects drift between the docs and the code, records decisions, and contributes generalized lessons to digital_evolution. Trigger on session start, "what is this called", "is X done", "check the docs are accurate", or after any surprise or mistake.
---

# Project SSOT

Query the project's single source of truth instead of re-deriving it; keep it honest automatically;
record what you decide so it can be judged later.

## Always do this first

```bash
python tools/ssot/ssot.py welcome     # or: python <skill>/tools/ssot.py welcome
```

One call returns the invariants, the rules, the available facts, whether the docs currently drift
from the code, and how to look anything up. **Read it before exploring the codebase.** If the repo
has no `.ssot/config.json`, run `ssot.py init` and build one — see *Adopting a new repo* below.

## Never grep for something the SSOT already knows

```bash
python ssot.py query list                 # what facts exist
python ssot.py query <fact>               # ONE fact, with the pattern that derived it
```

A fact returned here is authoritative and current — it is re-extracted from the code on every call,
not read from prose. Searching for it yourself costs more and can be wrong.

## Verify before you trust, and after you change

```bash
python ssot.py check      # report-only. exit 0 clean, 1 drift/violations, 2 error
python ssot.py sync       # rewrite generated blocks. explicit, never automatic
```

`check` never writes. It reports two kinds of problem: **drift** (a generated block no longer
matches the code) and **violations** (an executable rule failed). Violations are fixed in the code,
never by loosening the rule. Run `check` before claiming work is complete.

## Record every decision

```bash
python ssot.py decide record \
  --inputs   "what you had to work with" \
  --rules    "which rules/filters you applied" \
  --decision "what you decided" \
  --outcome  "what happened, or what you expect"
```

Every decision starts **neutral** — it has proved nothing. It becomes **positive** only when the
same pattern recurs without ever being flagged, and **bad** when someone flags it once the outcome
is known:

```bash
python ssot.py decide flag D00007 --reason "..."   # retroactive; demotes every sibling of the pattern
python ssot.py decide review                       # proven patterns vs bad/suspect ones
```

Do not self-score at decision time. An agent rating its own choice as it makes it is recording
confidence, not correctness.

## Report surprises immediately

When reality contradicts the briefing or the document, record it **in the same turn you find it**:

```bash
python ssot.py feedback record --fact <f> --expected <x> --observed <y> --evidence "<command or log line>"
```

Evidence is mandatory — an observation without it is an opinion, and opinions must never become
durable facts. The entry is episodic: it does not touch the document. Promotion happens after
re-verification or human approval. `feedback review` flags lessons that recur often enough that they
should stop being prose and **become a check** in `.ssot/config.json`.

## Contribute the general lesson to digital_evolution

Home: **https://github.com/damjanZGB/digital_evolution** (public — rules + this skill).
Private staging for unvalidated stories: `digital_evolution_local`.


When a lesson would help an agent in a *different* project, contribute the generalized form:

```bash
python tools/evolution.py record \
  --lesson  "imperative, timeless rule, WITH its rationale" \
  --context "when it applies" \
  --evidence-kind verified-in-source
```

**Nothing project-identifying may cross that boundary** — no code, paths, URLs, hosts, symbol names
or secrets. A rejection returns the offending fragment and how to rewrite it; treat it as the
teaching step, rewrite, and resubmit. A contribution is sealed as a *story* and is **not believed or
published** until five distinct **contexts** report it. A context is
`contributor · agent · environment · stack`: a report counts only if **at least one differs** from an
existing one, and the experience grades stronger the more of them differ — `local` → `cross-project`
→ `cross-stack` → `universal`. Pass the dimensions explicitly so the grading is accurate:

```bash
python tools/evolution.py record --lesson "..." --context "..."   --stack cpp-qt --agent claude-opus --environment <repo>
```

Never fabricate corroboration to reach the threshold — it defeats the only thing the repository is
for.

Test a draft without storing anything: `python tools/evolution.py check --text "..."`.

## Adopting a new repo

1. `python ssot.py init` — writes `.ssot/config.json`.
2. Add **extractors**: name → glob + regex for facts that must never be misspelled (config keys,
   command/event ids, public API names, registered object names).
3. Add **checks** — the important part. Each takes a `why`. Encode the bugs this project has
   actually had:
   - `set_equal` between two extractors (e.g. keys saved vs keys loaded) catches silent data loss.
   - `forbid` catches a known-dangerous call or a hard-coded literal that belongs in a token.
   - `require` catches a convention a file must follow.
4. Fence the doc's factual sections with `<!-- SSOT:GENERATED key=... -->` … `<!-- SSOT:END -->`
   and run `sync`. Prose outside a fence is human-owned and never machine-written.
5. Wire `ssot check` into CI so drift fails the build.

## Rules this skill enforces

- **Evidence before assertion.** Fix what you can prove; report what you only infer. Environmental
  causes — hardware unplugged, service not running — explain most "it didn't start" reports.
- **Detection and correction are separate.** Never auto-fix on detect.
- **A recurring lesson becomes a check.** Prose does not prevent repeats; assertions do.
- **Do exactly what was asked.** No unrequested adjacent changes.
- **Never overrule a deliberate decision silently.** A finding that contradicts a test or a
  documented choice is a question for the owner, not a bug to fix.
- **When a tool error repeats, change the approach**, not the retry.
