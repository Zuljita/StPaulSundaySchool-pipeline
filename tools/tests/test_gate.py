"""Tests for the approval gate.

These exist because the gate's whole value is a claim: "approved text
cannot be changed and still ship." A claim like that is worth nothing
unless something proves it on every commit, which is the same mistake
the em-dash rule made when it lived only in prose.

Run:  python -m unittest discover -s tools/tests -v
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The pipeline is tested against a fixture, never against the private
# data repository, so `python -m unittest` works in a bare checkout.
FIXTURE_STANDARDS = Path(__file__).resolve().parent / "data" / "standards"

from stpaul import approval, hashing
from stpaul.model import load_lesson, load_rules
from stpaul.rules import (ERROR, check_benediction, check_hymn_copyright,
                          check_lesson, check_level_labels, check_manifest,
                          check_required_sections,
                          check_scripture_copyright, check_teacher_guide_ladder,
                          summarize)

LESSON_YML = """\
sunday: 2026-01-04-test
date: 2026-01-04
liturgical_day: "Test Sunday"
status: draft
gospel: "Luke 1:1-4"
translation: ESV
theme: "A theme line, identical on every piece."
lords_prayer_form: trespasses
attribution: >-
  These Sunday School Lessons are built especially for St. Paul Lutheran
  Church by Pastor Bryan Wolfmueller with Claude AI on the same Sunday
  Gospel Lesson.
"""

PIECE = """\
---
piece: family-take-home
type: family_take_home
level: all
order: 1
---

# Family Take-Home

## What They Heard

A plain retelling.

## A Word for the Parents

A pastoral paragraph.

## The Verse to Say This Week

A verse.

## One Question at Dinner

A question.

## From the Small Catechism

Quoted text.

## Pray This Together

A prayer.

## This Week's Hymn

A stanza.

## Credits

These Sunday School Lessons are built especially for St. Paul Lutheran
Church by Pastor Bryan Wolfmueller with Claude AI on the same Sunday
Gospel Lesson.
"""

SLUG = "2026-01-04-test"


class GateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-test-"))
        self.content = self.tmp / "content"
        self.approvals = self.tmp / "approvals"
        (self.content / SLUG / "pieces").mkdir(parents=True)
        self.approvals.mkdir()
        (self.content / SLUG / "lesson.yml").write_text(LESSON_YML, encoding="utf-8")
        self.piece_path = self.content / SLUG / "pieces" / "01-family-take-home.md"
        self.piece_path.write_text(PIECE, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def approve(self, reviewer="Bryan Wolfmueller", role="pastor"):
        digest, _ = hashing.content_hash(self.content / SLUG)
        review = approval.Review.new(reviewer=reviewer, role=role,
                                     decision=approval.APPROVED,
                                     content_sha256=digest)
        return approval.record_review(SLUG, review, content_dir=self.content,
                                      approvals_dir=self.approvals,
                                      standards_dir=FIXTURE_STANDARDS)

    def verify(self, policy=None):
        return approval.verify(SLUG, content_dir=self.content,
                               approvals_dir=self.approvals, policy=policy)

    # -- hashing -------------------------------------------------------

    def test_hash_is_stable_across_line_endings(self):
        """A Windows checkout and a Linux checkout must agree."""
        lf_bytes = PIECE.replace("\r\n", "\n").encode("utf-8")
        self.piece_path.write_bytes(lf_bytes)
        lf, _ = hashing.content_hash(self.content / SLUG)

        self.piece_path.write_bytes(lf_bytes.replace(b"\n", b"\r\n"))
        crlf, _ = hashing.content_hash(self.content / SLUG)
        self.assertEqual(lf, crlf)

    def test_hash_ignores_a_trailing_newline(self):
        """Editors disagree about the last byte; that is not a doctrinal edit."""
        base = PIECE.replace("\r\n", "\n").encode("utf-8").rstrip(b"\n")
        self.piece_path.write_bytes(base)
        a, _ = hashing.content_hash(self.content / SLUG)
        self.piece_path.write_bytes(base + b"\n\n\n")
        b, _ = hashing.content_hash(self.content / SLUG)
        self.assertEqual(a, b)

    def test_hash_notices_whitespace_inside_a_line(self):
        """Christ died and Christ  died are different text."""
        a, _ = hashing.content_hash(self.content / SLUG)
        text = self.piece_path.read_text(encoding="utf-8")
        self.piece_path.write_text(text.replace("A verse.", "A  verse."), encoding="utf-8")
        b, _ = hashing.content_hash(self.content / SLUG)
        self.assertNotEqual(a, b)

    def test_hash_changes_on_one_character(self):
        before, _ = hashing.content_hash(self.content / SLUG)
        text = self.piece_path.read_text(encoding="utf-8")
        self.piece_path.write_text(text.replace("A verse.", "A verse!"), encoding="utf-8")
        after, _ = hashing.content_hash(self.content / SLUG)
        self.assertNotEqual(before, after)

    def test_hash_changes_when_a_piece_is_deleted(self):
        """Dropping a whole piece must not look like no change at all."""
        before, _ = hashing.content_hash(self.content / SLUG)
        self.piece_path.unlink()
        after, _ = hashing.content_hash(self.content / SLUG)
        self.assertNotEqual(before, after)

    # -- the gate ------------------------------------------------------

    def test_unreviewed_content_is_not_approved(self):
        v = self.verify()
        self.assertFalse(v.ok)
        self.assertEqual(v.status, approval.NO_APPROVAL_FILE)

    def test_approval_makes_it_pass(self):
        self.approve()
        v = self.verify()
        self.assertTrue(v.ok, v.detail)
        self.assertEqual(v.status, approval.OK)

    def test_editing_after_approval_invalidates_it(self):
        """The property the whole pipeline rests on."""
        self.approve()
        self.assertTrue(self.verify().ok)

        text = self.piece_path.read_text(encoding="utf-8")
        self.piece_path.write_text(
            text.replace("A pastoral paragraph.",
                         "A pastoral paragraph, subtly altered."), encoding="utf-8")

        v = self.verify()
        self.assertFalse(v.ok)
        self.assertEqual(v.status, approval.STALE)
        self.assertIn("pieces/01-family-take-home.md", v.changed_files)

    def test_reverting_the_edit_restores_approval(self):
        """The gate tracks bytes, not events, so an undo really is an undo."""
        self.approve()
        original = self.piece_path.read_text(encoding="utf-8")
        self.piece_path.write_text(original + "\nAdded.\n", encoding="utf-8")
        self.assertFalse(self.verify().ok)
        self.piece_path.write_text(original, encoding="utf-8")
        self.assertTrue(self.verify().ok)

    def test_changes_requested_withdraws_an_approval(self):
        self.approve()
        self.assertTrue(self.verify().ok)
        digest, _ = hashing.content_hash(self.content / SLUG)
        approval.record_review(
            SLUG,
            approval.Review.new(reviewer="Bryan Wolfmueller", role="pastor",
                                decision=approval.CHANGES_REQUESTED,
                                content_sha256=digest),
            content_dir=self.content, approvals_dir=self.approvals,
            standards_dir=FIXTURE_STANDARDS)
        v = self.verify()
        self.assertFalse(v.ok)
        self.assertEqual(v.status, approval.INSUFFICIENT)

    def test_one_reviewer_approving_twice_is_one_approval(self):
        self.approve()
        self.approve()   # same reviewer, same content
        two_needed = {"required_approvals": 2, "required_roles": []}
        v = self.verify(policy=two_needed)
        self.assertFalse(v.ok)
        self.assertEqual(v.status, approval.INSUFFICIENT)

    def test_two_distinct_reviewers_satisfy_a_two_approval_policy(self):
        self.approve(reviewer="Bryan Wolfmueller", role="pastor")
        self.approve(reviewer="A Second Pastor", role="pastor")
        v = self.verify(policy={"required_approvals": 2, "required_roles": ["pastor"]})
        self.assertTrue(v.ok, v.detail)

    def test_tightening_the_policy_unapproves_a_passing_sunday(self):
        """Raising the bar must apply to work already sitting approved."""
        self.approve()
        self.assertTrue(self.verify().ok)
        v = self.verify(policy={"required_approvals": 2, "required_roles": ["pastor"]})
        self.assertFalse(v.ok)

    def test_required_role_is_enforced(self):
        self.approve(reviewer="An Elder", role="elder")
        v = self.verify(policy={"required_approvals": 1, "required_roles": ["pastor"]})
        self.assertFalse(v.ok)
        self.assertIn("pastor", v.detail)

    def test_approval_does_not_transfer_between_sundays(self):
        """An approval is about bytes, so it cannot be reused elsewhere."""
        self.approve()
        other = self.content / "2026-01-11-test"
        shutil.copytree(self.content / SLUG, other)
        (other / "pieces" / "01-family-take-home.md").write_text(
            PIECE.replace("A plain retelling.", "Different text."), encoding="utf-8")
        v = approval.verify("2026-01-11-test", content_dir=self.content,
                            approvals_dir=self.approvals)
        self.assertFalse(v.ok)


class RuleTestCase(unittest.TestCase):
    """The linter must actually catch what shipped in Trinity 16."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-rules-"))
        self.content = self.tmp / "content"
        (self.content / SLUG / "pieces").mkdir(parents=True)
        (self.content / SLUG / "lesson.yml").write_text(LESSON_YML, encoding="utf-8")
        self.piece_path = self.content / SLUG / "pieces" / "01-family-take-home.md"
        self.rules = load_rules(FIXTURE_STANDARDS)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def findings_for(self, body: str):
        self.piece_path.write_text(body, encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        return check_lesson(self.rules, lesson)

    def rules_hit(self, body: str) -> set[str]:
        return {f.rule.split(":")[0] for f in self.findings_for(body)}

    def test_clean_piece_has_no_errors(self):
        findings = self.findings_for(PIECE)
        errors = [f for f in findings if f.severity == ERROR]
        self.assertEqual([str(f) for f in errors if f.piece], [])

    def test_em_dash_is_an_error(self):
        findings = self.findings_for(PIECE.replace("A verse.", "A verse — here."))
        hits = [f for f in findings if f.rule.startswith("forbidden-character")]
        self.assertTrue(hits)
        self.assertEqual(hits[0].severity, ERROR)

    def test_retired_was_ist_das_is_an_error(self):
        self.assertIn("forbidden-phrase",
                      self.rules_hit(PIECE.replace("A question.", "Was ist das?")))

    def test_decision_theology_is_an_error(self):
        self.assertIn("forbidden-phrase", self.rules_hit(
            PIECE.replace("A prayer.", "Ask Jesus into your heart.")))

    def test_draft_marker_is_an_error(self):
        self.assertIn("draft-marker", self.rules_hit(
            PIECE.replace("A stanza.", "[Insert stanza text here]")))

    def test_missing_section_is_an_error(self):
        body = PIECE.replace("## Pray This Together\n\nA prayer.\n\n", "")
        self.assertIn("missing-section", self.rules_hit(body))

    def test_an_empty_required_section_is_an_error(self):
        """A heading with nothing under it is not a satisfied requirement.

        This is how a draft holds a place for text it does not own yet,
        Scripture not yet fetched from the publisher among them, so the
        empty section has to be what stops the build rather than a
        bracketed note that reads as finished text to a reader.
        """
        body = PIECE.replace("## Pray This Together\n\nA prayer.", "## Pray This Together\n")
        hit = self.rules_hit(body)
        self.assertIn("empty-section", hit)
        self.assertNotIn("missing-section", hit)

    def test_a_filled_section_is_not_reported_empty(self):
        self.assertNotIn("empty-section", self.rules_hit(PIECE))

    def test_wrong_catechism_heading_is_caught(self):
        self.assertIn("wrong-catechism-heading", self.rules_hit(
            PIECE.replace("## From the Small Catechism", "## Catechism Connection")))

    def test_lords_prayer_debts_form_is_an_error(self):
        self.assertIn("lords-prayer-form", self.rules_hit(
            PIECE.replace("A prayer.", "Forgive us our debts.")))

    def test_attribution_missing_from_family_take_home(self):
        body = PIECE.replace(
            "These Sunday School Lessons are built especially for St. Paul Lutheran\n"
            "Church by Pastor Bryan Wolfmueller with Claude AI on the same Sunday\n"
            "Gospel Lesson.\n", "No credit line.\n")
        self.assertIn("missing-attribution", self.rules_hit(body))

    def test_open_conflicts_are_reported_against_every_sunday(self):
        """A recorded contradiction is surfaced, not left sitting quietly.

        Tested against a synthetic conflict rather than the live list,
        which is empty now that Pastor Wolfmueller has answered all five.
        The mechanism has to keep working for the next disagreement, and
        a test that passes only while the list happens to be non-empty
        would go green for the wrong reason.
        """
        rules = dict(self.rules)
        rules["open_conflicts"] = [{
            "id": "synthetic",
            "severity": "warning",
            "question": "Does the mechanism still report?",
            "positions": [
                {"source": "A.md §1", "says": "one thing"},
                {"source": "B.md §2", "says": "the opposite"},
            ],
        }]
        self.piece_path.write_text(PIECE, encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        hits = [f for f in check_lesson(rules, lesson)
                if f.rule.startswith("open-conflict")]
        self.assertEqual(len(hits), 1)
        self.assertIn("A.md §1", hits[0].message)
        self.assertIn("B.md §2", hits[0].message)

    def test_no_conflicts_are_currently_recorded(self):
        """All five were answered on Sept 7 2026. This is a tripwire.

        If a conflict reappears in rules.yml this fails, which is the
        prompt to get it decided rather than let it accumulate.
        """
        self.assertEqual(self.rules.get("open_conflicts"), [])

    def test_scripture_quotation_requires_a_copyright_notice(self):
        """No translation in use is public domain; both publishers require one."""
        body = PIECE.replace("A verse.", "\"Do not be anxious.\" Matthew 6:25")
        self.assertIn("missing-copyright-notice", self.rules_hit(body))

    def test_esv_notice_satisfies_the_requirement(self):
        body = PIECE.replace(
            "A verse.",
            '"Do not be anxious." Matthew 6:25\n\n'
            "Scripture quotations are from the ESV Bible, copyright 2001 by Crossway.")
        self.assertNotIn("missing-copyright-notice", self.rules_hit(body))

    def test_a_piece_that_quotes_no_scripture_needs_no_notice(self):
        self.assertNotIn("missing-copyright-notice", self.rules_hit(PIECE))

    def test_undefined_from_a_failed_template_is_an_error(self):
        """Found nine times in the Trinity 17 draft, inside lesson plans."""
        self.assertIn("draft-marker", self.rules_hit(
            PIECE.replace("A question.", "10 min. Memory work. undefined")))

    def test_null_translation_is_not_the_string_None(self):
        """A YAML null is an absent value, not four characters of text."""
        (self.content / SLUG / "lesson.yml").write_text(
            LESSON_YML.replace("translation: ESV", "translation: null"), encoding="utf-8")
        self.piece_path.write_text(PIECE, encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        self.assertEqual(lesson.translation, "")

    # -- the sentence this whole project started from ------------------
    #
    # Rally Day Middle School Teacher's Guide, in "September 13, Trinity 15,
    # Sunday School full document.pdf". Three generations of one sentence
    # were all still in circulation: the retired original live in the app,
    # this one in one combined PDF, and the fix in another.

    HERETICAL = (
        "ask the sharpest version of your objection, push back on an answer "
        "you don't buy, refuse to take “because I said so” from anyone, "
        "including Jesus."
    )
    CORRECTED = (
        "push back on an answer you don't buy, “because I said so” isn't "
        "enough. We're looking for the words of Jesus as our authority. We ask "
        "hard questions here because the confession actually holds up, not "
        "because the outcome is open."
    )

    def test_refusing_christs_authority_is_an_error(self):
        self.assertIn("forbidden-phrase",
                      self.rules_hit(PIECE.replace("A question.", self.HERETICAL)))

    def test_the_corrected_wording_passes(self):
        findings = self.findings_for(PIECE.replace("A question.", self.CORRECTED))
        offending = [f for f in findings
                     if f.severity == ERROR and f.rule.startswith("forbidden-phrase")]
        self.assertEqual(offending, [], "the fix must not be flagged")

    def test_argue_with_me_argue_with_the_text_still_passes(self):
        """Piece Specifications 6b keeps this line. It must not be caught."""
        line = "You can ask anything. Argue with me, argue with the text."
        findings = self.findings_for(PIECE.replace("A question.", line))
        offending = [f for f in findings
                     if f.severity == ERROR and f.rule.startswith("forbidden-phrase")]
        self.assertEqual(offending, [])


class BenedictionTestCase(unittest.TestCase):
    """Printed, not named.

    Two documents disagreed about this for weeks, one saying printed in
    full and the other referenced by name, and the outcome was that it
    appeared on none of the twelve Trinity 16 pieces. Naming it is
    specifically not enough now, so the check looks for the text.
    """

    FULL = ("Close with the Apostolic Benediction: \"The grace of our Lord "
            "Jesus Christ, the love of God, and the communion of the Holy "
            "Spirit be with you all.\" (2 Corinthians 13:14)")
    NAMED_ONLY = "Close with the Apostolic Benediction."

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-ben-"))
        self.content = self.tmp / "content"
        (self.content / SLUG / "pieces").mkdir(parents=True)
        (self.content / SLUG / "lesson.yml").write_text(LESSON_YML, encoding="utf-8")
        self.piece = self.content / SLUG / "pieces" / "05-primary-teacher-guide.md"
        self.rules = load_rules(FIXTURE_STANDARDS)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def guide(self, closing: str) -> str:
        return ("---\npiece: primary-teacher-guide\ntype: teacher_guide\n"
                "level: primary\norder: 5\n---\n\n# Primary (1-2)\n\n"
                "## Closing Prayer\n\n" + closing + "\n")

    def hits(self, closing: str) -> list:
        self.piece.write_text(self.guide(closing), encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        return [f for f in check_benediction(self.rules, lesson)]

    def test_printed_in_full_passes(self):
        self.assertEqual(self.hits(self.FULL), [])

    def test_named_only_is_an_error(self):
        hits = self.hits(self.NAMED_ONLY)
        self.assertEqual(len(hits), 1)
        self.assertIn("does not print it", hits[0].message)

    def test_absent_entirely_is_an_error(self):
        hits = self.hits("Say a closing prayer.")
        self.assertEqual(len(hits), 1)
        self.assertIn("missing", hits[0].message)

    def test_earlier_wording_governs_earlier_sundays(self):
        """"With us all" from Trinity 17; "with you all" before it."""
        rules = {"benediction": {
            "applies_to": ["teacher_guide"],
            "printed_marker": "communion of the Holy Spirit be with us all",
            "earlier": [{"printed_marker": "communion of the Holy Spirit be with you all",
                         "until_date": "2026-09-20"}]}}
        self.piece.write_text(self.guide(self.FULL), encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        self.assertEqual(check_benediction(rules, lesson), [])  # dated 2026-01-04
        lesson.meta["date"] = "2026-09-27"
        self.assertEqual(len(check_benediction(rules, lesson)), 1)
        self.piece.write_text(self.guide(self.FULL.replace("with you all", "with us all")),
                              encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        lesson.meta["date"] = "2026-09-27"
        self.assertEqual(check_benediction(rules, lesson), [])


class LadderTestCase(unittest.TestCase):
    """Pre-K has one rung. High School has five.

    Settled Sept 7 2026: the Teacher's Guides get more complex by level
    rather than all carrying one fixed skeleton.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-ladder-"))
        self.content = self.tmp / "content"
        (self.content / SLUG / "pieces").mkdir(parents=True)
        (self.content / SLUG / "lesson.yml").write_text(LESSON_YML, encoding="utf-8")
        self.rules = load_rules(FIXTURE_STANDARDS)
        self.rungs = self.rules["teacher_guide_ladder"]["rungs"]
        self.order = self.rules["teacher_guide_ladder"]["order"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, level, sections):
        order = self.order.index(level) + 3
        body = [f"---\npiece: {level}-teacher-guide\ntype: teacher_guide\n"
                f"level: {level}\norder: {order}\n---\n\n# Guide\n"]
        for sec in sections:
            body.append(f"\n## {sec}\n\nSomething.\n")
        (self.content / SLUG / "pieces" / f"{order:02d}-g.md").write_text(
            "".join(body), encoding="utf-8")

    def hits(self):
        lesson = load_lesson(SLUG, content_dir=self.content)
        return check_teacher_guide_ladder(self.rules, lesson)

    def rungs_up_to(self, level):
        return [self.rungs[lv] for lv in self.order[: self.order.index(level) + 1]]

    def test_a_revision_in_force_reads_the_question_in_one_section(self):
        self.rules["teacher_guide_ladder"]["revisions"] = [
            {"from_date": "2000-01-01", "state_in": "Review Before Class",
             "rungs": {"primary": "Something."}}]
        self.write("primary", ["Review Before Class"])
        self.assertEqual(self.hits(), [])
        self.write("primary", ["Welcome"])
        self.assertEqual(len(self.hits()), 1)

    def test_a_later_revision_does_not_reach_back(self):
        self.rules["teacher_guide_ladder"]["revisions"] = [
            {"from_date": "2999-01-01", "state_in": "Review Before Class"}]
        self.write("high_school", self.rungs_up_to("high_school"))
        self.assertEqual(self.hits(), [])

    def test_a_required_section_can_name_its_levels(self):
        self.rules["required_sections"] = {"teacher_guide": [
            {"name": "The Story", "levels": ["pre_k"]}]}
        self.write("primary", ["Welcome"])
        lesson = load_lesson(SLUG, content_dir=self.content)
        self.assertEqual(check_required_sections(self.rules, lesson), [])
        self.write("pre_k", ["Welcome"])
        lesson = load_lesson(SLUG, content_dir=self.content)
        self.assertEqual(len(check_required_sections(self.rules, lesson)), 1)

    def test_prek_needs_one_rung(self):
        self.write("pre_k", self.rungs_up_to("pre_k"))
        self.assertEqual(self.hits(), [])

    def test_high_school_needs_all_five(self):
        self.write("high_school", self.rungs_up_to("high_school"))
        self.assertEqual(self.hits(), [])

    def test_high_school_with_only_its_own_rung_is_an_error(self):
        """The ladder is cumulative; the top rung alone is not enough."""
        self.write("high_school", [self.rungs["high_school"]])
        hits = self.hits()
        self.assertEqual(len(hits), 1)
        self.assertIn("missing 4", hits[0].message)

    def test_intermediate_needs_three(self):
        self.write("intermediate", self.rungs_up_to("intermediate"))
        self.assertEqual(self.hits(), [])
        self.write("intermediate", self.rungs_up_to("primary"))
        self.assertEqual(len(self.hits()), 1)


if __name__ == "__main__":

    unittest.main(verbosity=2)

class HymnCopyrightTestCase(unittest.TestCase):
    """A reprint licence covers a stanza only if its notice travels with it.

    Two Rally Day pieces went to print quoting the block hymn with no
    notice at all, while Trinity 16 carried it correctly on every piece
    that quoted it. A lapse like that is what a check catches and a person
    does not.

    The fixtures below are invented rather than real hymn text. This
    repository is public precisely because it holds no licensed content,
    and a test is not an exemption from that: the first version of this
    file quoted the actual stanza, and the CI check that exists to keep
    such text out is what caught it.
    """

    MARKER = "flimsy borogove gyres"          # stands in for a stanza line
    STANZA = f"A line of verse, {MARKER}, and another line."
    NOTICE = ('"A Hymn," text by A. Author, (c) 1969 Concordia Publishing '
              "House. Used by permission: LSB Hymn License no. 110004997.")

    RULES = {
        "hymn_copyright": {
            "severity": "error",
            "source": "LSB Hymn License no. 110004997",
            "quoted_markers": [MARKER],
            "required": [
                {"pattern": "Concordia Publishing House", "name": "copyright holder"},
                {"pattern": "1969", "name": "copyright year"},
                {"pattern": "LSB Hymn License|110004997", "name": "licence number"},
            ],
            "message": "Missing the notice the reprint licence requires.",
        }
    }

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-hymn-"))
        self.content = self.tmp / "content"
        (self.content / SLUG / "pieces").mkdir(parents=True)
        (self.content / SLUG / "lesson.yml").write_text(LESSON_YML, encoding="utf-8")
        self.piece = self.content / SLUG / "pieces" / "01-family-take-home.md"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def hits(self, body: str) -> int:
        self.piece.write_text(body, encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        return len(check_hymn_copyright(self.RULES, lesson))

    def test_quoted_stanza_without_notice_is_an_error(self):
        self.assertEqual(self.hits(PIECE.replace("A stanza.", self.STANZA)), 1)

    def test_quoted_stanza_with_the_notice_passes(self):
        self.assertEqual(
            self.hits(PIECE.replace(
                "A stanza.", self.STANZA + "\n\n" + self.NOTICE)), 0)

    def test_naming_the_hymn_without_quoting_it_needs_no_notice(self):
        """Telling a teacher to sing it is not a reproduction."""
        self.assertEqual(
            self.hits(PIECE.replace("A stanza.", 'Sing LSB 578 together.')), 0)

    def test_a_partial_notice_is_still_an_error(self):
        """The case most likely to look fine at a glance."""
        partial = self.STANZA + "\n\nText by A. Author."
        self.assertEqual(self.hits(PIECE.replace("A stanza.", partial)), 1)


class DatedEntriesTestCase(unittest.TestCase):
    """A piece or a label added going forward does not reach backward.

    Nursery 2 joined the manifest at Trinity 17. Trinity 16 was approved
    with twelve pieces and must not start failing for want of a thirteenth.
    """

    RULES = {
        "manifest": {"pieces": [
            {"id": "family-take-home", "type": "family_take_home", "level": "all", "order": 1},
            {"id": "nursery2-notes", "type": "teacher_guide", "level": "nursery_2",
             "order": 13, "from_date": "2026-09-27"},
        ]},
        "level_labels": {
            "canonical": {"nursery": "Nursery 1"},
            "earlier": [{"level": "nursery", "label": "Nursery", "until_date": "2026-09-20"}],
        },
    }

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-dated-"))
        self.content = self.tmp / "content"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def lesson(self, on, pieces):
        slug = f"{on}-test"
        d = self.content / slug / "pieces"
        d.mkdir(parents=True)
        (self.content / slug / "lesson.yml").write_text(
            LESSON_YML.replace("2026-01-04", on), encoding="utf-8")
        for name, text in pieces.items():
            (d / name).write_text(text, encoding="utf-8")
        return load_lesson(slug, content_dir=self.content)

    def nursery(self, label):
        return ("---\npiece: nursery-notes\ntype: nursery_notes\nlevel: nursery\n"
                f"order: 2\n---\n\n# Title\n\n{label} · Birth to 2\n")

    def test_piece_not_required_before_its_date(self):
        lesson = self.lesson("2026-09-20", {"01-f.md": PIECE})
        self.assertEqual([f.rule for f in check_manifest(self.RULES, lesson)], [])

    def test_piece_required_from_its_date(self):
        lesson = self.lesson("2026-09-27", {"01-f.md": PIECE})
        self.assertEqual([f.rule for f in check_manifest(self.RULES, lesson)],
                         ["missing-piece"])

    def test_earlier_label_governs_earlier_sundays(self):
        lesson = self.lesson("2026-09-20", {"02-n.md": self.nursery("Nursery")})
        self.assertEqual(check_level_labels(self.RULES, lesson), [])

    def test_section_required_only_from_its_date(self):
        rules = {"required_sections": {"nursery_notes": [
            "Closing Prayer",
            {"name": "The Story to Tell", "from_date": "2026-09-27"}]}}
        text = self.nursery("Nursery") + "\n## Closing Prayer\n\nA prayer.\n"
        lesson = self.lesson("2026-09-20", {"02-n.md": text})
        self.assertEqual(check_required_sections(rules, lesson), [])
        lesson = self.lesson("2026-09-27", {"02-n.md": text})
        self.assertEqual([f.rule for f in check_required_sections(rules, lesson)],
                         ["missing-section"])

    def test_current_label_governs_later_sundays(self):
        lesson = self.lesson("2026-09-27", {"02-n.md": self.nursery("Nursery")})
        self.assertEqual(len(check_level_labels(self.RULES, lesson)), 1)
        lesson = self.lesson("2026-10-04", {"02-n.md": self.nursery("Nursery 1")})
        self.assertEqual(check_level_labels(self.RULES, lesson), [])


class ScriptureShareTestCase(unittest.TestCase):
    """The work is the whole Sunday, and a passage counts once."""

    RULES = {"scripture_copyright": {"translations": {"ESV": {
        "holder": "Crossway", "max_share_of_work": 0.25,
        "notice_pattern": "English Standard Version", "short_mark": "(ESV)"}}}}

    GOSPEL = " ".join(f"word{i}" for i in range(40))

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-share-"))
        self.content = self.tmp / "content"
        (self.content / SLUG / "pieces").mkdir(parents=True)
        # The memory verse is inside the pericope, Luke 1:1-4.
        (self.content / SLUG / "lesson.yml").write_text(
            LESSON_YML
            + f'gospel_text: "1 {self.GOSPEL}"\n'
            + 'memory_verses:\n'
            + '  pre_k:\n'
            + '    - reference: "Luke 1:2"\n'
            + '      text: "word1 word2"\n',
            encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, n, prose_words):
        prose = " ".join("prose" for _ in range(prose_words))
        text = (f"---\npiece: p{n}\ntype: student_handout\nlevel: primary\norder: {n}\n---\n\n"
                f"# T\n\n## The Text\n\n{self.GOSPEL} (ESV)\n\n## Notes\n\n{prose}\n")
        (self.content / SLUG / "pieces" / f"{n:02d}.md").write_text(text, encoding="utf-8")

    def shares(self):
        lesson = load_lesson(SLUG, content_dir=self.content)
        return [f for f in check_scripture_copyright(self.RULES, lesson)
                if f.rule == "scripture-share-of-work"]

    def test_one_piece_heavy_in_scripture_is_reported(self):
        self.write(1, 20)
        self.assertEqual(len(self.shares()), 1)

    def test_repeating_the_gospel_does_not_count_it_again(self):
        """Eight copies of the Gospel are one Gospel against eight pieces."""
        for n in range(1, 9):
            self.write(n, 20)
        self.assertEqual(self.shares(), [])

    def test_a_memory_verse_inside_the_pericope_is_not_counted_twice(self):
        self.write(1, 20)
        hits = self.shares()
        self.assertEqual(len(hits), 1)
        self.assertIn("(40 of", hits[0].message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
