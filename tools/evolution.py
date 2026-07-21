#!/usr/bin/env python3
"""evolution — contribute cross-project experience without leaking where it came from.

Two properties matter more than anything else here:

1. NOTHING PROJECT-IDENTIFYING CROSSES THE BOUNDARY. Enforced mechanically, twice, by two
   independent sanitizer runs (local, then again publicly). The public side trusts nothing the
   local side claims to have done.

2. A REJECTION TEACHES. When a contribution is refused, the response carries the exact reason, the
   offending fragment, and a rewritten suggestion. An agent that only learns "denied" will retry
   the same leak; an agent handed the rule and a concrete rewrite corrects itself and gets it right
   next time. Rejections are therefore verbose on purpose — they are the training signal.

A contribution is a STORY until five distinct CONTEXTS independently report the same pattern. A
context is (contributor, agent, environment, stack): a report counts only if at least one of those
differs from an existing one, and the experience grows STRONGER the more of them differ — the same
lesson surviving a change of language, agent and codebase is evidence about software itself rather
than about one project. Until validated a story is sealed: only its fingerprint, counter and
strength are shared, never its text.

Exit codes: 0 accepted/clean, 1 rejected/insufficient corroboration, 2 tool error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

EXIT_OK, EXIT_REJECTED, EXIT_ERROR = 0, 1, 2

ROOT = Path(__file__).resolve().parent.parent
STORIES = ROOT / "stories"
VALIDATED = ROOT / "validated"

CORROBORATION_THRESHOLD = 5


# ---------------------------------------------------------------------------
# Sanitizer
# ---------------------------------------------------------------------------
#
# Each rule carries the instruction returned to the agent on a hit. The instruction is written to be
# actionable on its own, because it may be all the agent sees.

FORBIDDEN = [
    {
        "id": "absolute_path",
        "pattern": r"(?:[A-Za-z]:\\[^\s\"']+|(?<![\w-])/(?:home|users|var|etc|opt|usr|mnt)/[^\s\"']+)",
        "why": "An absolute path names a machine, a user account, or a deployment layout.",
        "instruction": "Remove the path entirely. Describe the ROLE of the file instead: "
                       "'the persistence layer', 'the vendor's encoder module'.",
    },
    {
        "id": "source_path",
        "pattern": r"(?<![\w./-])(?:[\w-]+/){1,}[\w-]+\.(?:c|h|cc|hpp|cpp|py|js|ts|go|rs|java|rb|cs|swift|kt|php|json|ya?ml|toml|md)\b",
        "why": "A repo-relative source path identifies the project's structure.",
        "instruction": "Drop the path. Say what KIND of file it was: 'the settings serializer', "
                       "'a UI page', 'the build config'.",
    },
    {
        "id": "file_line_citation",
        "pattern": r"\b[\w.-]+\.(?:c|h|cc|hpp|cpp|py|js|ts|go|rs|java|rb|cs)\s*:\s*\d+",
        "why": "A file:line citation is only meaningful inside the originating codebase.",
        "instruction": "State the BEHAVIOUR you found, not where you found it: "
                       "'the library branches on whether the key is present'.",
    },
    {
        "id": "url",
        "pattern": r"\b(?:https?|ftp|ssh|rtmps?)://[^\s\"']+",
        "why": "A URL can name an employer, a customer, or internal infrastructure.",
        "instruction": "Remove it. If a public standard matters, name the standard, not the link.",
    },
    {
        "id": "host_or_ip",
        "pattern": r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b[\w-]+\.(?:com|net|org|io|dev|cloud|local|internal)\b",
        "why": "Hostnames and IPs identify infrastructure.",
        "instruction": "Remove it. Say 'a remote host' or 'the licence server' if the role matters.",
    },
    {
        "id": "secret_like",
        "pattern": r"\b(?:sk-|ghp_|gho_|github_pat_|xox[baprs]-|AKIA|ASIA)[A-Za-z0-9_-]{8,}|"
                   r"\b[A-Za-z0-9+/]{40,}={0,2}\b",
        "why": "This looks like a credential or key material.",
        "instruction": "Remove it and ROTATE IT if it is real. Never describe a lesson using a live "
                       "secret as the example.",
    },
    {
        "id": "code_fragment",
        "pattern": r"[\w>\)\]]\s*(?:->|::|=>)\s*\w+\s*\(|^\s*(?:def|class|func|fn|public|private|void|int|const|let|var)\s+\w+",
        "why": "A code fragment carries API names, and API names identify a project or a private library.",
        "instruction": "Describe the code's BEHAVIOUR in prose. 'A setter was called with the default "
                       "value' rather than the call itself.",
    },
    {
        "id": "identifier_soup",
        "pattern": r"\b[a-z]+(?:[A-Z][a-z]+){2,}\b|\b[a-z]+_[a-z]+_[a-z]+_[a-z]+\b",
        "why": "A long camelCase or snake_case identifier is almost always a project-specific symbol.",
        "instruction": "Replace the symbol with what it MEANS: 'the offload toggle', "
                       "'the per-camera recorder'.",
    },
]

# Applied after the forbidden scan: a lesson must be general to be worth sharing at all.
QUALITY = [
    {
        "id": "too_short",
        "test": lambda t: len(t.strip()) < 40,
        "why": "A lesson this short cannot carry its own rationale.",
        "instruction": "State what to do AND why it matters, in one or two sentences.",
    },
    {
        "id": "no_rationale",
        "test": lambda t: not re.search(r"\b(because|why|so that|otherwise|leads to|causes|risks|means)\b", t, re.I),
        "why": "A rule without a rationale gets deleted by the next person who finds it inconvenient.",
        "instruction": "Add the consequence: '... because otherwise <what goes wrong>'.",
    },
    {
        "id": "first_person_narrative",
        "test": lambda t: bool(re.search(r"\b(i |we |my |our |today|yesterday|this session)\b", t, re.I)),
        "why": "This is written as a story about one session, not as a reusable rule.",
        "instruction": "Rewrite in the imperative and timeless: 'Assert X before Y, because Z.'",
    },
]


def sanitize(text: str) -> dict:
    """Returns {'ok': bool, 'violations': [...]}. Violations carry teaching instructions."""
    violations = []
    for rule in FORBIDDEN:
        for m in re.finditer(rule["pattern"], text, re.MULTILINE):
            frag = m.group(0)
            violations.append({
                "rule": rule["id"],
                "severity": "blocking",
                "found": frag[:60],
                "why": rule["why"],
                "how_to_fix": rule["instruction"],
            })
            break  # one example per rule is enough to teach; don't bury the agent
    for rule in QUALITY:
        if rule["test"](text):
            violations.append({
                "rule": rule["id"],
                "severity": "blocking",
                "found": "(whole text)",
                "why": rule["why"],
                "how_to_fix": rule["instruction"],
            })
    return {"ok": not violations, "violations": violations}


def fingerprint(lesson: str, context: str) -> str:
    """A content-free signature of the lesson's SHAPE.

    Everything specific is destroyed before hashing — numbers, quoted strings, paths, punctuation,
    and word order. Two agents in unrelated codebases hitting the same class of problem land on the
    same fingerprint; the fingerprint cannot be reversed, and cannot smuggle detail out, precisely
    because the specifics are gone before the hash is taken.
    """
    def norm(s: str) -> str:
        s = s.lower()
        s = re.sub(r"[a-z]:\\[^\s]+|/[\w./-]{4,}", " ", s)
        s = re.sub(r"\"[^\"]*\"|'[^']*'", " ", s)
        s = re.sub(r"\b0x[0-9a-f]+\b|\b\d+\b", " ", s)
        s = re.sub(r"[^a-z ]+", " ", s)
        stop = {"the", "a", "an", "is", "it", "to", "of", "and", "or", "in", "on", "for", "that",
                "this", "be", "as", "at", "by", "with", "not", "but", "if", "then", "was", "are"}
        return " ".join(sorted({w for w in s.split() if len(w) > 2 and w not in stop}))
    return hashlib.sha256(f"{norm(lesson)}|{norm(context)}".encode()).hexdigest()[:16]


# The four dimensions of a CONTEXT. Corroboration counts distinct contexts, not distinct people.
CONTEXT_DIMENSIONS = ("contributor", "agent", "environment", "stack")


def detect_context(args) -> dict:
    """Best-effort identity of the setting a lesson came from.

    Each dimension is hashed separately so the public side can measure DIVERSITY — how many
    different stacks, agents and environments a pattern has appeared in — without learning any of
    the actual values.
    """
    import getpass
    import os
    import platform
    import socket

    def h(v: str) -> str:
        return hashlib.sha256(v.encode()).hexdigest()[:10]

    contributor = args.contributor or f"{getpass.getuser()}@{socket.gethostname()}"
    agent = args.agent or os.environ.get("CLAUDE_AGENT") or os.environ.get("AI_AGENT") or "unknown-agent"
    environment = args.environment or Path.cwd().name
    stack = args.stack or platform.system()
    return {"contributor": h(contributor), "agent": h(agent),
            "environment": h(environment), "stack": h(stack)}


def contribution_id(ctx: dict) -> str:
    """One id per (contributor, agent, environment, stack) combination.

    THE CONTRIBUTION COUNTS, NOT THE CONTRIBUTOR. The same person meeting the same pattern again in
    a different language, a different repository, or through a different agent is genuinely new
    evidence: it says the lesson survived a change of context, which is what makes a rule universal
    rather than local. Two reports from an identical context are not new evidence and collapse to
    one id.
    """
    return hashlib.sha256("|".join(ctx[d] for d in CONTEXT_DIMENSIONS).encode()).hexdigest()[:12]


def strength(entries: list[dict]) -> dict:
    """How strong an experience is, from how WIDELY it has been seen.

    A contribution counts only when at least one identifier differs from an existing one — the same
    person, agent, environment and stack reporting twice is one observation repeated, not two
    observations agreeing.

    Strength then scales with how MANY identifiers differ. The same lesson learned again in another
    language, by another agent, in another codebase is far better evidence than the same lesson
    learned five times in one place: each differing dimension rules out a competing explanation.
    A pattern that only ever appears in one stack may be a property of that stack; one that survives
    a change of stack, agent and contributor is a property of software.

    score = the number of extra distinct values across all four dimensions, so a report adds more
    the more of the context it changes.
    """
    div = diversity(entries)
    score = sum(max(0, v - 1) for v in div.values())
    if div["stack"] > 1 and div["agent"] > 1 and div["contributor"] > 1:
        tier = "universal"        # survives a change of stack, agent AND person
    elif div["stack"] > 1:
        tier = "cross-stack"      # not a property of one language or toolchain
    elif div["environment"] > 1:
        tier = "cross-project"    # not a property of one codebase
    else:
        tier = "local"            # still explainable by its single origin
    return {"score": score, "tier": tier, "diversity": div,
            "distinct_contributions": len({e.get("contribution_id") for e in entries})}


def diversity(entries: list[dict]) -> dict:
    """How many DIFFERENT values each dimension has seen.

    Five corroborations that never left one stack are weaker than five spanning four stacks. The
    spread is published alongside the count so that difference is visible instead of hidden behind
    a single number.
    """
    return {d: len({e["context_dims"][d] for e in entries if "context_dims" in e})
            for d in CONTEXT_DIMENSIONS}


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def out(payload: dict) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def cmd_record(args) -> int:
    text = f"{args.lesson}\n{args.context}"
    result = sanitize(text)
    if not result["ok"]:
        out({
            "accepted": False,
            "nothing_was_stored": True,
            "violations": result["violations"],
            "what_to_do_now": (
                "Rewrite the lesson so it describes a GENERAL pattern with no trace of this project, "
                "then run the same command again. Each violation above tells you exactly what to "
                "change. This is not a failure — a rejected draft costs nothing, a leak is permanent."
            ),
            "worked_example": {
                "rejected": "obs-nvenc at nvenc.c:927 silently disables the texture encoder if you set 'device'",
                "accepted": "A vendor API may branch on whether an optional key is PRESENT rather than on "
                            "its value, so passing the default can still select a different code path — "
                            "read the vendor's source before assuming a parameter is inert.",
            },
        })
        return EXIT_REJECTED

    fp = fingerprint(args.lesson, args.context)
    ctx = detect_context(args)
    entry = {
        "fingerprint": fp,
        "lesson": args.lesson,
        "context": args.context,
        "evidence_kind": args.evidence_kind,
        "contribution_id": contribution_id(ctx),
        "context_dims": ctx,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "story",
    }
    STORIES.mkdir(parents=True, exist_ok=True)
    path = STORIES / f"{fp}.jsonl"
    existing = _load(path)
    if any(e.get("contribution_id") == entry["contribution_id"] for e in existing):
        out({"accepted": True, "stored": False, "fingerprint": fp,
             "note": "NOT COUNTABLE: every identifier (contributor, agent, environment, stack) matches "
                     "an existing report, so this is the same observation repeated rather than a second "
                     "one agreeing. At least ONE identifier must differ to count — and the more that "
                     "differ, the stronger the experience becomes.",
             "distinct_contributions": len({e.get("contribution_id") for e in existing})})
        return EXIT_OK
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    all_e = _load(path)
    n = len({e.get("contribution_id") for e in all_e})
    out({"accepted": True, "stored": True, "fingerprint": fp, "status": "story",
         "distinct_contributions": n, "needed": CORROBORATION_THRESHOLD,
         "strength": strength(all_e),
         "note": f"SEALED as a story. Not published or believed until {CORROBORATION_THRESHOLD} "
                 f"distinct CONTEXTS report it — the same lesson surviving a change of repo, "
                 f"language or agent is what makes it a rule rather than a local quirk."})
    return EXIT_OK


def _load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def cmd_check(args) -> int:
    text = Path(args.file).read_text(encoding="utf-8") if args.file else (args.text or "")
    result = sanitize(text)
    out({"ok": result["ok"], "violations": result["violations"]})
    return EXIT_OK if result["ok"] else EXIT_REJECTED


def cmd_status(args) -> int:
    rows = []
    for p in sorted(STORIES.glob("*.jsonl")):
        entries = _load(p)
        ids = {e.get("contribution_id") for e in entries}
        st = strength(entries)
        rows.append({"fingerprint": p.stem, "distinct_contributions": len(ids),
                     "needed": CORROBORATION_THRESHOLD, "strength": st,
                     "ready": len(ids) >= CORROBORATION_THRESHOLD})
    out({"stories": rows, "validated": [p.stem for p in sorted(VALIDATED.glob("*.json"))],
         "note": "story text is never shown here — only the fingerprint and how many distinct "
                 "owners have independently reported it"})
    return EXIT_OK


def cmd_promote(args) -> int:
    path = STORIES / f"{args.fingerprint}.jsonl"
    entries = _load(path)
    if not entries:
        out({"error": "unknown fingerprint", "fingerprint": args.fingerprint})
        return EXIT_ERROR
    ids = {e.get("contribution_id") for e in entries}
    if len(ids) < CORROBORATION_THRESHOLD:
        out({"promoted": False, "fingerprint": args.fingerprint,
             "distinct_contributions": len(ids), "needed": CORROBORATION_THRESHOLD,
             "strength": strength(entries),
             "reason": "still a story — not enough independent corroboration. It stays sealed."})
        return EXIT_REJECTED
    # Re-sanitize before publishing. The public side never trusts that the local side did its job.
    canonical = entries[0]
    recheck = sanitize(f"{canonical['lesson']}\n{canonical['context']}")
    if not recheck["ok"]:
        out({"promoted": False, "reason": "failed the independent re-sanitize at publication time",
             "violations": recheck["violations"]})
        return EXIT_REJECTED
    VALIDATED.mkdir(parents=True, exist_ok=True)
    (VALIDATED / f"{args.fingerprint}.json").write_text(json.dumps({
        "fingerprint": args.fingerprint,
        "lesson": canonical["lesson"],
        "context": canonical["context"],
        "status": "validated",
        "corroborating_contexts": len(ids),
        "strength": strength(entries),
        "validated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }, indent=2) + "\n", encoding="utf-8")
    out({"promoted": True, "fingerprint": args.fingerprint, "corroborating_contexts": len(ids),
         "next": "add it to RULES.md with status `validated`"})
    return EXIT_OK


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="evolution", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("record", help="contribute an experience (sanitized, then sealed as a story)")
    r.add_argument("--lesson", required=True, help="the general rule, imperative and timeless")
    r.add_argument("--context", required=True, help="when it applies — still no project detail")
    r.add_argument("--evidence-kind", default="incident",
                   choices=["incident", "repeated-incident", "verified-in-source", "test-proven"])
    # Context dimensions — hashed before storage. Pass them explicitly when the auto-detected value
    # would be wrong (a monorepo, a container, an agent invoked through a wrapper).
    r.add_argument("--contributor", help="who (hashed; defaults to user@host)")
    r.add_argument("--agent", help="which agent/model (hashed)")
    r.add_argument("--environment", help="repo or environment (hashed; defaults to directory name)")
    r.add_argument("--stack", help="language/tech culture, e.g. cpp-qt, python-web (hashed)")

    c = sub.add_parser("check", help="dry-run the sanitizer; stores nothing")
    c.add_argument("--text")
    c.add_argument("--file")

    sub.add_parser("status", help="corroboration counts (fingerprints only, never story text)")

    p = sub.add_parser("promote", help="publish a story that reached the corroboration threshold")
    p.add_argument("fingerprint")

    args = ap.parse_args(argv)
    if args.cmd == "record":
        return cmd_record(args)
    if args.cmd == "check":
        return cmd_check(args)
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "promote":
        return cmd_promote(args)
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
