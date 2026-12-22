#!/usr/bin/env python
"""Record a doctrinal review against the exact text that was reviewed.

    python tools/approve.py 2026-09-20-trinity-16 \
        --reviewer "Bryan Wolfmueller" --role pastor \
        --note "reviewed 9/18 with the elders, notes applied"

    python tools/approve.py 2026-09-20-trinity-16 \
        --reviewer "Bryan Wolfmueller" --role pastor --changes-requested \
        --note "Primary guide still says Was ist das?"

The review is bound to the content's canonical hash. Editing so much as
a comma afterwards invalidates it, which is the point: an approval is a
statement about specific words, not about a Sunday.

    python tools/approve.py 2026-12-20-advent-4 \\
        --reviewer "Bryan Wolfmueller" \\
        --words "I approve Advent 4." --shown 3f9a1c2b7d40

The second form records an approval a pastor gave in the Claude session
where the review document was read. It asks for the pastor's own words,
which must name the Sunday and say it is approved, and for the start of
the hash of the text that was shown, so that text changed after the
reading cannot be approved by accident. It takes no --force.

A page of the site that belongs to no one Sunday (pages/<slug>/page.yml)
is approved the same way, by its own slug. The linter reads lessons, so
it has nothing to say about a page.

By default this refuses to record an approval while the linter reports
errors, so a reviewer is never asked to sign text that mechanically
violates a written standard. --force overrides that and records why.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
if hasattr(sys.stdout, "reconfigure"):      # Windows consoles default to cp1252
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


from stpaul import runner
from stpaul.approval import (APPROVED, CHANGES_REQUESTED, IN_SESSION, Review,
                             record_review, reviewer_roster)
from stpaul.hashing import content_hash
from stpaul.model import (APPROVALS_DIR, CONTENT_DIR, PAGE_APPROVALS_DIR, PAGES_DIR,
                          load_lesson, load_rules)
from stpaul.rules import check_lesson, summarize


_NOT_YET = re.compile(r"\b(not|don't|do not|can't|cannot|won't|unless|until|once|if|"
                      r"after|when|except|but)\b", re.I)


def _said(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def names_the_sunday(words: str, slug: str, meta: dict) -> bool:
    """Do these words say which Sunday? "Looks good" does not."""
    said = f" {_said(words)} "
    day = str(meta.get("date") or slug[:10])
    if not re.match(r"\d{4}-\d\d-\d\d-", slug):        # a page, not a Sunday
        return f" {_said(slug)} " in said
    names = [slug[11:].replace("-", " "), day, str(meta.get("liturgical_day") or ""),
             str(meta.get("special_day") or "")]
    try:
        from datetime import date
        d = date.fromisoformat(day)
        names += [f"{d:%B} {d.day}", f"{d:%b} {d.day}"]
    except ValueError:
        pass
    return any(f" {_said(n)} " in said for n in names if _said(n))


def in_session_refusal(args, slug: str, meta: dict, entry: dict | None,
                       digest: str) -> str | None:
    """Why this cannot be recorded as an approval given in a session."""
    if not entry or entry.get("role") != "pastor":
        return "Only a pastor on standards/reviewers.yml can approve in a session."
    if args.force:
        return "--force does not apply to an approval given in a session."
    if args.changes_requested:
        return "Make the changes instead. There is nothing to record until it is approved."
    said = args.words.replace("\u2019", "'")
    if not re.search(r"\bapproved?\b", said, re.I) or _NOT_YET.search(said):
        return ("Those words do not plainly approve it. Ask the pastor to say so, "
                "naming the Sunday.")
    if not names_the_sunday(said, slug, meta):
        return "Those words do not name this Sunday. Ask the pastor which one."
    if len(args.shown) < 12 or not digest.startswith(args.shown.lower()):
        return (f"The text is not what was shown. It is now {digest[:12]}. "
                "Show the pastor what changed and ask again.")
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sunday")
    ap.add_argument("--reviewer", required=True, help="reviewer's full name")
    ap.add_argument("--role", default="", help="role, e.g. pastor. Defaults to the roster entry.")
    ap.add_argument("--github", default="", help="GitHub login, if the review came through a PR")
    ap.add_argument("--note", default="", help="what was reviewed, and any caveat")
    ap.add_argument("--changes-requested", action="store_true",
                    help="record a rejection rather than an approval")
    ap.add_argument("--force", action="store_true",
                    help="record even though the linter reports errors")
    ap.add_argument("--words", default="",
                    help="the pastor's own words of approval, given in a Claude session")
    ap.add_argument("--shown", default="",
                    help="with --words: first 12 or more characters of the content hash shown")
    runner.add_local_flag(ap)
    args = ap.parse_args()

    refused = runner.refusal(
        "approve.py",
        "An approval is given by a pastor, who reads the review document in a "
        "Claude session and says so. Record it with --words and --shown.",
        args.local or bool(args.words))
    if refused:
        print(refused, file=sys.stderr)
        return 2

    slug = args.sunday
    is_page = (PAGES_DIR / slug / "page.yml").is_file()
    content_dir = PAGES_DIR if is_page else CONTENT_DIR
    approvals_dir = PAGE_APPROVALS_DIR if is_page else APPROVALS_DIR
    sunday_dir = content_dir / slug
    if not sunday_dir.is_dir():
        print(f"No such Sunday: {slug}", file=sys.stderr)
        return 2

    roster = reviewer_roster()
    known = {r["name"]: r for r in roster.get("reviewers", [])}
    entry = known.get(args.reviewer)
    role = args.role or (entry or {}).get("role", "")
    github = args.github or (entry or {}).get("github", "")

    if not entry:
        print(f"WARNING: '{args.reviewer}' is not in standards/reviewers.yml.")
        print("         Add them there so the approval roster stays reviewable in git.")
    if not role:
        print("A role is required (--role, or add the reviewer to standards/reviewers.yml).",
              file=sys.stderr)
        return 2

    digest, _ = content_hash(sunday_dir)
    if args.words:
        why = in_session_refusal(args, slug, {} if is_page else load_lesson(slug).meta,
                                 entry, digest)
        if why:
            print(f"Not recorded. {why}", file=sys.stderr)
            return 1
        role = entry["role"]

    decision = CHANGES_REQUESTED if args.changes_requested else APPROVED

    if decision == APPROVED and not is_page:
        lesson = load_lesson(slug)
        findings = check_lesson(load_rules(), lesson)
        errors, warnings = summarize(findings)
        if errors and not args.force:
            print(f"\nRefusing to record an approval: {errors} lint error(s) outstanding.\n")
            for f in findings:
                if f.severity == "error":
                    print(f)
            print("\nFix them, or re-run with --force if the reviewer has seen them "
                  "and approved anyway.")
            return 1
        if warnings:
            print(f"note: {warnings} warning(s) outstanding. Run tools/lint.py to read them.")
        if errors and args.force:
            args.note = (args.note + f" [forced over {errors} lint error(s)]").strip()

    method = IN_SESSION if args.words else "local-cli"
    note = " ".join(x for x in (args.words.strip(), args.note) if x)
    review = Review.new(
        reviewer=args.reviewer, role=role, decision=decision,
        content_sha256=digest, note=note, github=github, method=method,
    )
    record_review(slug, review, content_dir=content_dir, approvals_dir=approvals_dir)

    verb = "Approval" if decision == APPROVED else "Changes-requested"
    print(f"\n{verb} recorded for {slug}")
    print(f"  reviewer: {args.reviewer} ({role})")
    print(f"  content:  {digest}")
    print(f"  at:       {review.at}")
    print(f"\nWritten to approvals/{'pages/' if is_page else ''}{slug}.approval.json. Commit it.")
    print("Any edit to this Sunday's content from here invalidates this review.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
