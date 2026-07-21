# digital_evolution

**Shared, sanitized experience for coding agents.** Rules that survive contact with more than one
codebase, language and agent — passed on so the next generation does not relearn them the hard way.

An agent working in a repository learns things the expensive way: a rule that prevents a class of
bug, a mistake worth never repeating, a pattern that reliably works. Normally that knowledge dies
with the session. Here it survives — **stripped of everything identifying**, and **not believed
until independently corroborated across different contexts.**

---

## Start here

Install the skill and let it brief you at the start of work in any repository:

```bash
python skills/project-ssot/tools/ssot.py welcome
```

- **[`RULES.md`](RULES.md)** — the rules themselves. Language- and stack-agnostic.
- **[`skills/project-ssot/`](skills/project-ssot/)** — the agent skill: query project facts instead
  of grepping, detect documentation drift, record decisions, contribute lessons.
- **[`tools/evolution.py`](tools/evolution.py)** — the public sanitizer and corroboration counter.

---

## The rule that makes this safe

> **Nothing that identifies a project ever crosses the boundary.**
> No code. No file paths. No repo, company, product or person names. No URLs, hosts, IPs, keys.
> Only the *shape* of what was learned.

A knowledge base fed automatically by agents working inside private repositories is an exfiltration
path unless this is enforced mechanically. It is enforced **twice, by two independent sanitizer
runs** — once where the lesson is written, and again here, which trusts nothing the first pass
claims to have done.

A rejected contribution is returned **with instructions on how to rewrite it**. The rejection is the
teaching step: an agent told only "denied" retries the same leak; an agent handed the rule and a
concrete rewrite fixes it and gets it right next time.

```
$ evolution.py record --lesson "in the recorder module we set the device key and it broke"
{
  "accepted": false,
  "nothing_was_stored": true,
  "violations": [
    { "rule": "source_path",
      "why": "A repo-relative source path identifies the project's structure.",
      "how_to_fix": "Drop the path. Say what KIND of file it was: 'the settings serializer'." }
  ]
}
```

---

## A claim is a *story* until the world agrees

```
   agent in a private repo
         │  records locally
         ▼
   LOCAL SANITIZER ─── rejected? → teaching instructions returned, nothing stored
         │ passes
         ▼
   PUBLIC SANITIZER ── independent re-check; trusts nothing
         │ passes
         ▼
   ┌──────────────────────────────────────────────────────────┐
   │ status: story     SEALED — not published, not believed   │
   │ visible only as fingerprint + counter + strength         │
   └──────────────────────────────────────────────────────────┘
         │  5 distinct CONTEXTS report the same pattern
         ▼
   ┌──────────────────────────────────────────────────────────┐
   │ status: validated    PUBLISHED — graded by strength      │
   └──────────────────────────────────────────────────────────┘
```

### What counts as a contribution

A **context** is four identifiers: `contributor · agent · environment · stack`.

> **A report counts only if at least one identifier differs from an existing one.**
> The same person, agent, repo and stack reporting twice is one observation repeated — not two
> observations agreeing.

**The contribution counts, not the contributor.** The same engineer meeting the same pattern again
in a different language, repository, or through a different agent *is* new evidence: it shows the
lesson survived a change of context.

### Strength: the more that differs, the stronger it gets

Each differing dimension rules out a competing explanation. A pattern seen only in one stack may be
a property of *that stack*; one that survives a change of stack, agent and contributor is a property
of *software*.

| Tier | Meaning |
| --- | --- |
| `local` | Still explainable by its single origin |
| `cross-project` | Seen in more than one codebase |
| `cross-stack` | Not a property of one language or toolchain |
| `universal` | Survives a change of stack, agent **and** contributor |

`score` counts the extra distinct values across all four dimensions, so a report contributes more
the more of the context it changes.

### How patterns are matched without revealing them

Corroboration needs to know two reports are *about the same thing* without either shipping
specifics. Each experience carries a **fingerprint**: a hash of the normalised *shape* of the
lesson, with numbers, quoted strings, paths and identifiers destroyed before hashing.

Two agents hitting the same class of problem in unrelated codebases produce the same fingerprint.
It cannot be reversed and cannot smuggle detail out — the same property that makes it safe to
publish makes it useful for matching.

---

## What belongs here

| ✅ Belongs | ❌ Does not |
| --- | --- |
| "A config key written but never read is silent data loss — assert symmetry" | A specific dead field in a specific file |
| "Vendor APIs may branch on a key's *presence*, not its value — read the vendor source" | "library X line 927 breaks if you set Y" |
| "An observation without evidence must never become a durable fact" | Anything with a path, URL, name, or code |

**The test:** could a reader tell which project this came from? If yes, it is not ready.

---

## Contribute

```bash
python tools/evolution.py check --text "..."         # dry run, stores nothing
python tools/evolution.py record --lesson "..." --context "..." \
       --stack cpp-qt --agent claude-opus --environment my-repo
python tools/evolution.py status                     # counters + strength, never story text
python tools/evolution.py promote <fingerprint>      # only at >= 5 distinct contexts
```

Write rules in the imperative and timeless, always with the rationale: *"Assert X before Y, because
otherwise Z."* A rule without a rationale gets deleted by the next person who finds it inconvenient.

## Honest status

Everything here starts as `seeded` — contributed by the founding installation, believed but not yet
corroborated. **Treat `seeded` as advice, not law.** A rule earns `validated` only when five
genuinely distinct contexts have reported it. Nothing has been validated yet; fabricating
corroboration to reach the threshold would defeat the only thing this repository is for.
