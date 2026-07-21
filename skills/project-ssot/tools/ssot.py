#!/usr/bin/env python3
"""ssot — make a project's single-source-of-truth document machine-queryable and self-maintaining.

Repo-agnostic: all project-specific knowledge lives in a JSON config (default `.ssot/config.json`),
never in this file. Drop this file + a config into any repository, in any language.

Design follows established practice rather than invention (see tools/ssot/README.md for citations):

  * DETECTION AND CORRECTION ARE SEPARATE STEPS. `check` is report-only and never writes, like
    `terraform plan`; `sync` is the explicit, human-invoked correction, like `terraform apply`.
    Silent auto-correction on drift is the failure mode that motivates the split.
  * GENERATED VS CURATED IS AN EXPLICIT, GREPPABLE BOUNDARY. Facts live inside
    `<!-- SSOT:GENERATED key=... -->` ... `<!-- SSOT:END -->` fences and are rewritten from code.
    Prose outside a fence is human-owned and never touched, following the `DO NOT EDIT` /
    doctoc-fence convention.
  * EPISODIC AND SEMANTIC MEMORY ARE DIFFERENT TIERS. An observation ("the doc said X, reality was
    Y") is episodic: it lands in a feedback log with mandatory evidence. It only reaches the
    semantic tier (the doc) through an explicit promotion gate. Writing observations straight into
    the doc is how a memory poisons itself.
  * A RECURRING LESSON GRADUATES INTO A CHECK. Prose nobody reads does not prevent a repeat; an
    automated assertion does. `feedback review` flags entries that recur often enough to encode.

Exit codes are a stable API: 0 = clean, 1 = drift/violations found, 2 = tool or config error.
Output is JSON when stdout is not a TTY (agent-friendly), human text when it is.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

EXIT_OK, EXIT_DRIFT, EXIT_ERROR = 0, 1, 2

GEN_OPEN = re.compile(r"<!--\s*SSOT:GENERATED\s+key=([A-Za-z0-9_.-]+)\s*-->")
GEN_CLOSE = "<!-- SSOT:END -->"

DEFAULT_CONFIG_PATH = ".ssot/config.json"


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def die(msg: str) -> "NoReturn":  # type: ignore[valid-type]
    print(f"ssot: {msg}", file=sys.stderr)
    sys.exit(EXIT_ERROR)


def repo_root(start: Path) -> Path:
    """Nearest ancestor containing .git, else `start`. Keeps the tool runnable from any subdir."""
    for d in [start, *start.parents]:
        if (d / ".git").exists():
            return d
    return start


def is_tty() -> bool:
    try:
        return sys.stdout.isatty()
    except Exception:
        return False


def emit(payload: dict, human: str | None = None) -> None:
    """JSON for machines, text for humans. Agents get parseable output without asking for a flag."""
    if is_tty() and human is not None:
        print(human)
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Extraction — every fact is re-derivable from the code, and carries how it was derived
# ---------------------------------------------------------------------------


@dataclass
class Extractor:
    """One declarative rule for pulling a set of facts out of the tree.

    Deliberately regex-over-files rather than shelling out to grep: no external dependency, same
    behaviour on every OS, and the exact pattern is recorded as the fact's provenance.
    """

    key: str
    description: str
    include: list[str]
    pattern: str
    group: int = 1
    exclude: list[str] = field(default_factory=list)
    unique: bool = True
    sort: bool = True

    def run(self, root: Path) -> list[str]:
        rx = re.compile(self.pattern)
        out: list[str] = []
        for path in iter_files(root, self.include, self.exclude):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in rx.finditer(text):
                try:
                    out.append(m.group(self.group))
                except IndexError:
                    continue
        if self.unique:
            out = list(dict.fromkeys(out))
        if self.sort:
            out = sorted(out)
        return out

    def provenance(self) -> dict:
        return {"include": self.include, "exclude": self.exclude, "pattern": self.pattern, "group": self.group}


def iter_files(root: Path, include: list[str], exclude: list[str]) -> list[Path]:
    """Glob include patterns relative to root, minus excludes. Skips VCS/build noise."""
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "build", "build_x64", ".deps", "dist"}
    seen: list[Path] = []
    for pat in include:
        for p in sorted(root.glob(pat)):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if any(part in skip_dirs for part in p.relative_to(root).parts[:-1]):
                continue
            if any(fnmatch.fnmatch(rel, ex) for ex in exclude):
                continue
            if p not in seen:
                seen.append(p)
    return seen


# ---------------------------------------------------------------------------
# Checks — a lesson that recurs becomes an assertion, not a paragraph
# ---------------------------------------------------------------------------


@dataclass
class Check:
    """An executable rule. `why` is mandatory: a check whose rationale is lost gets deleted by the
    next person who finds it inconvenient."""

    key: str
    kind: str  # forbid | require | set_equal | subset
    why: str
    message: str
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    pattern: str = ""
    a: str = ""
    b: str = ""

    def run(self, root: Path, facts: dict[str, list[str]]) -> list[str]:
        """Returns a list of violation strings (empty == pass)."""
        if self.kind == "forbid":
            rx = re.compile(self.pattern)
            hits = []
            for path in iter_files(root, self.include, self.exclude):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for i, line in enumerate(text.splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{path.relative_to(root).as_posix()}:{i}: {line.strip()[:120]}")
            return hits
        if self.kind == "require":
            rx = re.compile(self.pattern)
            missing = []
            for path in iter_files(root, self.include, self.exclude):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if not rx.search(text):
                    missing.append(path.relative_to(root).as_posix())
            return missing
        if self.kind in ("set_equal", "subset"):
            sa, sb = set(facts.get(self.a, [])), set(facts.get(self.b, []))
            out = []
            for x in sorted(sa - sb):
                out.append(f"in {self.a} but not {self.b}: {x}")
            if self.kind == "set_equal":
                for x in sorted(sb - sa):
                    out.append(f"in {self.b} but not {self.a}: {x}")
            return out
        raise ValueError(f"unknown check kind: {self.kind}")


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass
class Config:
    root: Path
    doc: Path
    feedback_log: Path
    project: str
    decision_log: str
    extractors: dict[str, Extractor]
    checks: dict[str, Check]
    welcome: dict

    @staticmethod
    def load(root: Path, path: str | None) -> "Config":
        cfg_path = root / (path or DEFAULT_CONFIG_PATH)
        if not cfg_path.exists():
            die(f"no config at {cfg_path}. Run `ssot init` to create one.")
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            die(f"config is not valid JSON ({cfg_path}): {e}")
        ex = {k: Extractor(key=k, **v) for k, v in raw.get("extractors", {}).items()}
        ck = {k: Check(key=k, **v) for k, v in raw.get("checks", {}).items()}
        return Config(
            root=root,
            doc=root / raw.get("doc", "docs/SSOT.md"),
            feedback_log=root / raw.get("feedback_log", ".ssot/feedback.jsonl"),
            project=raw.get("project", root.name),
            decision_log=raw.get("decision_log", "my_digital_experience.jsonl"),
            extractors=ex,
            checks=ck,
            welcome=raw.get("welcome", {}),
        )


# ---------------------------------------------------------------------------
# Generated-block handling
# ---------------------------------------------------------------------------


def find_blocks(text: str) -> dict[str, tuple[int, int, str]]:
    """key -> (body_start, body_end, current_body). Only fenced regions are ever machine-written."""
    blocks: dict[str, tuple[int, int, str]] = {}
    for m in GEN_OPEN.finditer(text):
        key = m.group(1)
        body_start = m.end()
        close = text.find(GEN_CLOSE, body_start)
        if close == -1:
            continue
        blocks[key] = (body_start, close, text[body_start:close])
    return blocks


def render_block(key: str, values: list[str], ex: Extractor) -> str:
    """Deterministic rendering — `sync` run twice must produce identical bytes, or `check` would
    report drift against itself."""
    lines = [
        "",
        f"<!-- derived by ssot from: {ex.pattern} over {', '.join(ex.include)} -->",
        f"*{len(values)} item(s) — {ex.description}*",
        "",
        "```",
    ]
    lines += values if values else ["(none)"]
    lines += ["```", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_query(cfg: Config, args) -> int:
    """Scoped lookup. Deliberately NOT a dump-everything verb: an agent paying per token should be
    able to ask one question and get one answer."""
    if args.fact in ("", "?", "list"):
        payload = {k: v.description for k, v in cfg.extractors.items()}
        emit(payload, "\n".join(f"{k:28} {v}" for k, v in payload.items()))
        return EXIT_OK
    ex = cfg.extractors.get(args.fact)
    if not ex:
        near = [k for k in cfg.extractors if args.fact in k]
        emit(
            {"error": "unknown fact", "fact": args.fact, "did_you_mean": near, "available": list(cfg.extractors)},
            f"unknown fact '{args.fact}'. did you mean: {', '.join(near) or '(run `ssot query list`)'}",
        )
        return EXIT_ERROR
    values = ex.run(cfg.root)
    emit(
        {"fact": args.fact, "description": ex.description, "count": len(values), "values": values,
         "provenance": ex.provenance()},
        f"{args.fact} ({len(values)}): " + ", ".join(values),
    )
    return EXIT_OK


def cmd_check(cfg: Config, args) -> int:
    """Report-only. Never writes. Exit 1 on any drift or violation, so CI can gate on it."""
    facts = {k: ex.run(cfg.root) for k, ex in cfg.extractors.items()}
    drift: list[dict] = []

    # 1. Generated blocks vs a fresh extraction.
    if cfg.doc.exists():
        text = cfg.doc.read_text(encoding="utf-8")
        blocks = find_blocks(text)
        for key, ex in cfg.extractors.items():
            if key not in blocks:
                continue
            want = render_block(key, facts[key], ex)
            if blocks[key][2] != want:
                drift.append({"type": "block_stale", "key": key,
                              "detail": f"generated block '{key}' does not match the code"})
        for key in blocks:
            if key not in cfg.extractors:
                drift.append({"type": "block_orphan", "key": key,
                              "detail": f"doc has a generated block '{key}' with no extractor"})
    else:
        drift.append({"type": "doc_missing", "key": "", "detail": f"{cfg.doc} does not exist"})

    # 2. Executable rules.
    violations: list[dict] = []
    for key, ck in cfg.checks.items():
        try:
            hits = ck.run(cfg.root, facts)
        except Exception as e:  # a broken check must be loud, not skipped
            violations.append({"check": key, "error": str(e), "why": ck.why})
            continue
        if hits:
            violations.append({"check": key, "why": ck.why, "message": ck.message,
                               "count": len(hits), "hits": hits[:20]})

    ok = not drift and not violations
    payload = {"ok": ok, "project": cfg.project, "drift": drift, "violations": violations,
               "checked": {"extractors": len(cfg.extractors), "checks": len(cfg.checks)}}
    human = _human_check(payload)
    emit(payload, human)
    return EXIT_OK if ok else EXIT_DRIFT


def _human_check(p: dict) -> str:
    if p["ok"]:
        return f"clean — {p['checked']['extractors']} facts, {p['checked']['checks']} checks, no drift"
    out = ["DRIFT / VIOLATIONS", ""]
    for d in p["drift"]:
        out.append(f"  [{d['type']}] {d['detail']}")
    for v in p["violations"]:
        out.append(f"  [check:{v['check']}] {v.get('message', v.get('error'))}")
        out.append(f"      why: {v['why']}")
        for h in v.get("hits", [])[:5]:
            out.append(f"      {h}")
    out.append("")
    out.append("`ssot sync` rewrites stale generated blocks. Violations must be fixed in code.")
    return "\n".join(out)


def cmd_sync(cfg: Config, args) -> int:
    """The explicit correction step. Touches ONLY fenced generated regions — never curated prose."""
    if not cfg.doc.exists():
        die(f"{cfg.doc} does not exist")
    text = cfg.doc.read_text(encoding="utf-8")
    blocks = find_blocks(text)
    if not blocks:
        emit({"changed": [], "note": "no SSOT:GENERATED blocks in the document"},
             "no generated blocks found — nothing to sync")
        return EXIT_OK

    changed = []
    # Rebuild back-to-front so earlier offsets stay valid.
    for key in sorted(blocks, key=lambda k: blocks[k][0], reverse=True):
        if args.section and key != args.section:
            continue
        ex = cfg.extractors.get(key)
        if not ex:
            continue
        start, end, current = blocks[key]
        want = render_block(key, ex.run(cfg.root), ex)
        if current != want:
            text = text[:start] + want + text[end:]
            changed.append(key)

    if changed:
        cfg.doc.write_text(text, encoding="utf-8")
    emit({"changed": changed, "doc": str(cfg.doc.relative_to(cfg.root))},
         f"synced: {', '.join(changed) if changed else '(already current)'}")
    return EXIT_OK


def cmd_welcome(cfg: Config, args) -> int:
    """the_welcoming_package — one call, everything an agent needs to start work correctly.

    Kept small on purpose. A briefing that costs more than reading the code defeats its own point.
    """
    facts_summary = {k: len(ex.run(cfg.root)) for k, ex in cfg.extractors.items()}

    # Reuse `check` without printing it, so the briefing states the CURRENT truth about drift.
    saved, sys.stdout = sys.stdout, open(os.devnull, "w")
    try:
        drift_code = cmd_check(cfg, argparse.Namespace())
    finally:
        sys.stdout.close()
        sys.stdout = saved

    pending = _feedback_load(cfg)
    open_stories = [f for f in pending if f.get("status") == "story"]

    payload = {
        "project": cfg.project,
        "read_first": cfg.welcome.get("read_first", []),
        "invariants": cfg.welcome.get("invariants", []),
        "rules": cfg.welcome.get("rules", []),
        "facts_available": facts_summary,
        "doc": str(cfg.doc.relative_to(cfg.root)),
        "drift_clean": drift_code == EXIT_OK,
        "feedback_pending": len(open_stories),
        "how_to": {
            "one_fact": "ssot query <fact>            # never re-grep for something listed here",
            "list_facts": "ssot query list",
            "verify": "ssot check                   # report-only, exit 1 on drift",
            "fix_generated": "ssot sync                    # rewrites generated blocks only",
            "report_surprise": "ssot feedback record --fact <f> --expected <x> --observed <y> --evidence <cmd>",
        },
        "prime_directive": (
            "If a fact is available above, read it with `ssot query` instead of searching. "
            "If reality contradicts this briefing, record it with `ssot feedback record` in the same "
            "turn you discover it — an unreported surprise is a bug the next agent inherits."
        ),
    }
    emit(payload, _human_welcome(payload))
    return EXIT_OK


def _human_welcome(p: dict) -> str:
    out = [f"=== {p['project']} — welcome package ===", ""]
    if p["read_first"]:
        out += ["READ FIRST:"] + [f"  - {x}" for x in p["read_first"]] + [""]
    if p["invariants"]:
        out += ["INVARIANTS (settled — do not re-litigate):"] + [f"  - {x}" for x in p["invariants"]] + [""]
    if p["rules"]:
        out += ["RULES:"] + [f"  - {x}" for x in p["rules"]] + [""]
    out += [f"FACTS (via `ssot query <name>`): {', '.join(p['facts_available'])}", ""]
    out += [f"drift: {'clean' if p['drift_clean'] else 'DRIFT PRESENT — run `ssot check`'}",
            f"unpromoted feedback: {p['feedback_pending']}", "", p["prime_directive"]]
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Feedback — episodic tier. Evidence is mandatory; promotion is gated.
# ---------------------------------------------------------------------------


def _feedback_load(cfg: Config) -> list[dict]:
    if not cfg.feedback_log.exists():
        return []
    out = []
    for line in cfg.feedback_log.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def pattern_fingerprint(fact: str, expected: str, observed: str) -> str:
    """A content-free signature of the SHAPE of a surprise.

    Two agents in unrelated repositories hitting the same class of problem must produce the same
    fingerprint, without either of them shipping the specifics. Numbers, quoted strings, paths and
    hex are normalised away precisely so the fingerprint cannot smuggle private detail — it is what
    lets corroboration be counted across repos while the story itself stays sealed.
    """
    def norm(s: str) -> str:
        s = s.lower()
        s = re.sub(r"[a-z]:\\[^\s\"']+|/[\w./-]{4,}", "<path>", s)
        s = re.sub(r"\"[^\"]*\"|'[^']*'", "<str>", s)
        s = re.sub(r"\b0x[0-9a-f]+\b|\b\d+\b", "<n>", s)
        s = re.sub(r"[^a-z<>_ ]+", " ", s)
        return " ".join(sorted(set(s.split())))
    basis = f"{norm(fact)}|{norm(expected)}|{norm(observed)}"
    return hashlib.sha256(basis.encode()).hexdigest()[:16]


def cmd_feedback_record(cfg: Config, args) -> int:
    if not args.evidence:
        emit({"error": "evidence is required",
              "why": "an observation without evidence is an opinion, and opinions must never become durable facts"},
             "refused: --evidence is required (the command, diff or log line that proves it)")
        return EXIT_ERROR
    entry = {
        "id": hashlib.sha256(f"{time.time()}{args.fact}".encode()).hexdigest()[:12],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "fact": args.fact,
        "expected": args.expected,
        "observed": args.observed,
        "evidence": args.evidence,
        "fingerprint": pattern_fingerprint(args.fact, args.expected, args.observed),
        "status": "story",  # never a truth until corroborated or verified
        "confidence": 0.0,
    }
    cfg.feedback_log.parent.mkdir(parents=True, exist_ok=True)
    with cfg.feedback_log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    emit({"recorded": entry, "next": "ssot feedback review"},
         f"recorded {entry['id']} as a STORY (fingerprint {entry['fingerprint']}). "
         "It is not a fact yet — it needs verification or corroboration.")
    return EXIT_OK


def cmd_feedback_review(cfg: Config, args) -> int:
    """Surfaces what is pending, and — the important part — which lessons have recurred often
    enough that they should stop being prose and become a check."""
    entries = _feedback_load(cfg)
    by_fp: dict[str, list[dict]] = {}
    for e in entries:
        by_fp.setdefault(e.get("fingerprint", "?"), []).append(e)

    graduate = [
        {"fingerprint": fp, "occurrences": len(v), "fact": v[0]["fact"],
         "recommendation": "recurring — encode as a `check` in .ssot/config.json instead of prose"}
        for fp, v in by_fp.items() if len(v) >= int(cfg.welcome.get("graduate_after", 3))
    ]
    payload = {
        "total": len(entries),
        "stories": [e for e in entries if e.get("status") == "story"],
        "distinct_patterns": len(by_fp),
        "graduate_to_check": graduate,
    }
    emit(payload, _human_review(payload))
    return EXIT_OK


def _human_review(p: dict) -> str:
    out = [f"feedback: {p['total']} entries, {p['distinct_patterns']} distinct patterns", ""]
    for e in p["stories"][:15]:
        out.append(f"  [{e['id']}] {e['fact']}")
        out.append(f"       expected: {e['expected']}")
        out.append(f"       observed: {e['observed']}")
    if p["graduate_to_check"]:
        out += ["", "RECURRING — these should become automated checks:"]
        for g in p["graduate_to_check"]:
            out.append(f"  {g['fact']} (x{g['occurrences']}) — {g['recommendation']}")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# my_digital_experience — the decision trace
# ---------------------------------------------------------------------------
#
# One line per decision: what went in, which rules filtered it, what was decided, what happened.
# Every line carries a reference so a decision can be judged LATER, when its consequences are known
# — which is the only honest moment to judge it.
#
# Valence is earned, never assumed:
#   neutral   a decision that has happened once and proved nothing yet. Everything starts here.
#   positive  the same pattern has recurred and never been flagged. Repetition without harm is the
#             only evidence available for "this way of deciding works".
#   bad       explicitly flagged after the fact. A flag is retroactive and contagious: it demotes
#             every other decision sharing the pattern, because the pattern is what was wrong, not
#             the single instance.
#
# Deliberately NOT self-scored by the agent that made the decision. An agent rating its own choice
# at the moment it makes it records confidence, not correctness.


def _decisions_path(cfg: Config) -> Path:
    return cfg.root / cfg.decision_log


def _decisions_load(cfg: Config) -> list[dict]:
    p = _decisions_path(cfg)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _valence(entries: list[dict], promote_after: int) -> dict[str, str]:
    """Compute valence per reference from the full history. Derived, never stored — so a late flag
    correctly rewrites the standing of everything that shares its pattern."""
    by_fp: dict[str, list[dict]] = {}
    for e in entries:
        by_fp.setdefault(e["fingerprint"], []).append(e)
    val: dict[str, str] = {}
    for fp, group in by_fp.items():
        flagged = any(e.get("flagged") for e in group)
        for e in group:
            if e.get("flagged"):
                val[e["ref"]] = "bad"
            elif flagged:
                val[e["ref"]] = "suspect"  # a sibling of this pattern turned out wrong
            elif len(group) >= promote_after:
                val[e["ref"]] = "positive"
            else:
                val[e["ref"]] = "neutral"
    return val


def cmd_decide_record(cfg: Config, args) -> int:
    entries = _decisions_load(cfg)
    ref = f"D{len(entries) + 1:05d}"
    entry = {
        "ref": ref,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "inputs": args.inputs,
        "rules": args.rules,
        "decision": args.decision,
        "outcome": args.outcome,
        "fingerprint": pattern_fingerprint(args.rules, args.decision, args.outcome),
        "flagged": False,
    }
    p = _decisions_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(
            "# my_digital_experience — one line per decision (inputs | rules | decision | outcome).\n"
            "# Valence is derived, not stored: neutral -> positive on repetition, bad when flagged.\n"
            "# Flag a decision that turned out wrong:  ssot decide flag <ref> --reason \"...\"\n",
            encoding="utf-8",
        )
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    emit({"ref": ref, "valence": "neutral", "fingerprint": entry["fingerprint"]},
         f"{ref} recorded (neutral — it has proved nothing yet)")
    return EXIT_OK


def cmd_decide_flag(cfg: Config, args) -> int:
    entries = _decisions_load(cfg)
    if not any(e["ref"] == args.ref for e in entries):
        emit({"error": "unknown ref", "ref": args.ref}, f"no decision {args.ref}")
        return EXIT_ERROR
    for e in entries:
        if e["ref"] == args.ref:
            e["flagged"] = True
            e["flag_reason"] = args.reason
            e["flagged_ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            fp = e["fingerprint"]
    p = _decisions_path(cfg)
    header = [l for l in p.read_text(encoding="utf-8").splitlines() if l.startswith("#")]
    p.write_text("\n".join(header + [json.dumps(e, ensure_ascii=False) for e in entries]) + "\n",
                 encoding="utf-8")
    siblings = [e["ref"] for e in entries if e["fingerprint"] == fp and e["ref"] != args.ref]
    emit({"flagged": args.ref, "reason": args.reason, "pattern": fp, "now_suspect": siblings},
         f"{args.ref} flagged bad. {len(siblings)} sibling decision(s) sharing this pattern are now suspect: "
         + (", ".join(siblings) or "(none)"))
    return EXIT_OK


def cmd_decide_review(cfg: Config, args) -> int:
    entries = _decisions_load(cfg)
    promote_after = int(cfg.welcome.get("promote_decision_after", 3))
    val = _valence(entries, promote_after)
    counts: dict[str, int] = {}
    for v in val.values():
        counts[v] = counts.get(v, 0) + 1
    bad = [e for e in entries if val.get(e["ref"]) in ("bad", "suspect")]
    proven = sorted({e["rules"] for e in entries if val.get(e["ref"]) == "positive"})
    payload = {"total": len(entries), "valence_counts": counts,
               "proven_patterns": proven,
               "bad_or_suspect": [{"ref": e["ref"], "decision": e["decision"],
                                   "reason": e.get("flag_reason", "sibling of a flagged pattern")} for e in bad]}
    human = [f"decisions: {len(entries)}  " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())), ""]
    if proven:
        human += ["PROVEN (repeated, never flagged) — safe to keep applying:"] + [f"  - {r}" for r in proven] + [""]
    if payload["bad_or_suspect"]:
        human += ["BAD / SUSPECT — do not repeat:"] + [
            f"  [{b['ref']}] {b['decision']} — {b['reason']}" for b in payload["bad_or_suspect"]
        ]
    emit(payload, "\n".join(human))
    return EXIT_OK


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

STARTER_CONFIG = {
    "project": "",
    "doc": "docs/SSOT.md",
    "feedback_log": ".ssot/feedback.jsonl",
    "decision_log": "my_digital_experience.jsonl",
    "welcome": {"read_first": ["docs/SSOT.md"], "invariants": [], "rules": [], "graduate_after": 3},
    "extractors": {},
    "checks": {},
}


def cmd_init(cfg_root: Path, args) -> int:
    path = cfg_root / (args.config or DEFAULT_CONFIG_PATH)
    if path.exists() and not args.force:
        die(f"{path} already exists (use --force to overwrite)")
    path.parent.mkdir(parents=True, exist_ok=True)
    starter = dict(STARTER_CONFIG)
    starter["project"] = cfg_root.name
    path.write_text(json.dumps(starter, indent=2) + "\n", encoding="utf-8")
    emit({"created": str(path)}, f"created {path} — add extractors and checks, then run `ssot check`")
    return EXIT_OK


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ssot", description=__doc__.splitlines()[0])
    ap.add_argument("--config", help=f"path to config (default {DEFAULT_CONFIG_PATH})")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("welcome", help="one-call session briefing (the welcoming package)")
    q = sub.add_parser("query", help="look up ONE fact (use 'list' to see available facts)")
    q.add_argument("fact", nargs="?", default="list")
    sub.add_parser("check", help="report drift + rule violations; never writes; exit 1 if unclean")
    s = sub.add_parser("sync", help="rewrite generated blocks from the code (explicit correction)")
    s.add_argument("--section", help="only this generated block")
    i = sub.add_parser("init", help="write a starter config")
    i.add_argument("--force", action="store_true")

    fb = sub.add_parser("feedback", help="record/review surprises (episodic memory)")
    fbs = fb.add_subparsers(dest="fbcmd", required=True)
    r = fbs.add_parser("record", help="record that reality differed from the document")
    r.add_argument("--fact", required=True)
    r.add_argument("--expected", required=True)
    r.add_argument("--observed", required=True)
    r.add_argument("--evidence", required=True, help="command, diff or log line proving it")
    fbs.add_parser("review", help="list pending stories; flag lessons that should become checks")

    dc = sub.add_parser("decide", help="my_digital_experience — the decision trace")
    dcs = dc.add_subparsers(dest="dccmd", required=True)
    dr = dcs.add_parser("record", help="log one decision (starts neutral; earns valence later)")
    dr.add_argument("--inputs", required=True, help="what you had to work with")
    dr.add_argument("--rules", required=True, help="which rules/filters you applied")
    dr.add_argument("--decision", required=True, help="what you decided")
    dr.add_argument("--outcome", required=True, help="what happened / what you expect to happen")
    df = dcs.add_parser("flag", help="mark a past decision bad now that its outcome is known")
    df.add_argument("ref")
    df.add_argument("--reason", required=True)
    dcs.add_parser("review", help="valence summary: proven patterns vs bad/suspect ones")

    args = ap.parse_args(argv)
    root = repo_root(Path.cwd())

    if args.cmd == "init":
        return cmd_init(root, args)

    cfg = Config.load(root, args.config)
    if args.cmd == "welcome":
        return cmd_welcome(cfg, args)
    if args.cmd == "query":
        return cmd_query(cfg, args)
    if args.cmd == "check":
        return cmd_check(cfg, args)
    if args.cmd == "sync":
        return cmd_sync(cfg, args)
    if args.cmd == "feedback":
        if args.fbcmd == "record":
            return cmd_feedback_record(cfg, args)
        if args.fbcmd == "review":
            return cmd_feedback_review(cfg, args)
    if args.cmd == "decide":
        if args.dccmd == "record":
            return cmd_decide_record(cfg, args)
        if args.dccmd == "flag":
            return cmd_decide_flag(cfg, args)
        if args.dccmd == "review":
            return cmd_decide_review(cfg, args)
    die(f"unhandled command {args.cmd}")
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
