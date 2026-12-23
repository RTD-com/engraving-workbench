"""Explicitly unassigned contours keep their own identity across edits."""

from dataclasses import replace
import unittest

from engraving.commands import ENTITY_PAGE_LIMIT
from engraving.document import WorkbenchError
from s11_support import ContourMcpMixin


class UnassignedTests(ContourMcpMixin, unittest.TestCase):
    def test_diagnostics_include_all_pairs_in_stable_pages_and_reject_stale_continuation(self):
        from itertools import combinations
        ids = [self.line() for _ in range(24)]
        first = self.tool("inspect_contours", dict(entity_ids=ids, document_id=self.c.document.id))
        self.assertEqual(first["unlisted_issue_count"], 20)
        self.assertEqual(first["next_issue_offset"], 256)
        args = dict(entity_ids=ids, issue_offset=first["next_issue_offset"], **self.c.guard())
        second = self.tool("inspect_contours", args)
        self.assertEqual(second["issue_counts"], first["issue_counts"])
        self.assertIsNone(second["next_issue_offset"])
        self.assertEqual([tuple(r["entity_ids"]) for r in first["issues"] + second["issues"]],
                         list(combinations(ids, 2)))
        self.line()
        self.assertEqual(self.tool("inspect_contours", args, error=True)["code"], "STALE_DOCUMENT")
        for offset in (True, -1, 1):
            with self.assertRaises(WorkbenchError):
                self.c.inspect_contours(self.c.document.id, ids, issue_offset=offset)

    def line(self):
        return self.c.create_line([0, 0], [3, 4], **self.c.guard())["entity_id"]

    def mark(self, ids, role):
        self.c.set_contour_roles([dict(entity_id=i, role=role) for i in ids], **self.c.guard())

    def page(self, **kw):
        return self.c.list_contour_roles(**self.c.guard(), unassigned_only=True, **kw)

    def test_mcp_pages_skip_ignored_without_selecting_coincident_siblings(self):
        a, b, c = self.line(), self.line(), self.line()
        self.mark([b], "ignore")
        self.c.select_entities([b])
        doc = self.c.document
        stamp = self.c.guard(), doc.selection, doc.selection_epoch, doc.drawing
        self.assertEqual(self.tool("list_contour_roles", self.c.guard())["roles"],
                         [dict(entity_id=b, role="ignore")])
        for n, key in enumerate([a, c]):
            args = dict(unassigned_only=True, offset=n, limit=1, **self.c.guard())
            row = self.tool("list_contour_roles", args)
            self.assertEqual(row, self.c.list_contour_roles(**args))
            self.assertEqual(row["roles"], [dict(entity_id=key, role=None)])
            self.assertEqual((row["count"], row["next_offset"]), (2, 1 if n == 0 else None))
        self.assertEqual(stamp, (self.c.guard(), doc.selection, doc.selection_epoch, doc.drawing))

    def test_clear_delete_undo_and_all_or_none(self):
        self.assertEqual(self.page()["count"], 0)
        ids = [self.line(), self.line()]
        self.assertEqual([r["entity_id"] for r in self.page()["roles"]], ids)
        self.mark(ids, "on_line")
        self.assertEqual(self.page()["roles"], [])
        self.mark(ids[:1], None)
        before = self.page()
        self.assertEqual(before["roles"], [dict(entity_id=ids[0], role=None)])
        doc = self.c.document
        doc.edit(replace(doc.drawing, entities=doc.drawing.entities[1:]))
        self.assertEqual(self.page()["count"], 0)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.page()["roles"], before["roles"])

    def test_invalid_flag_page_and_stale_version(self):
        stale = self.c.guard()
        self.line()
        for opts in (dict(unassigned_only=1), dict(unassigned_only=None), dict(offset=-1),
                     dict(limit=0), dict(limit=ENTITY_PAGE_LIMIT+1), dict(offset=True)):
            with self.subTest(opts=opts), self.assertRaises(WorkbenchError) as caught:
                self.c.list_contour_roles(**self.c.guard(), **opts)
            self.assertEqual(caught.exception.code, "INVALID_ARGUMENT")
        self.assertEqual(self.page(offset=10**40)["roles"], [])
        with self.assertRaises(WorkbenchError) as caught:
            self.c.list_contour_roles(**stale, unassigned_only=True)
        self.assertEqual(caught.exception.code, "STALE_DOCUMENT")
