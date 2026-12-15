import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.bounded_agent import Action, AuthorityLevel, BoundedAgent, ToolRegistry
from src.workspace_reports import WorkspaceReports


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux workspace adapter")
class TestWorkspaceReports(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        adapter = self.enterContext(WorkspaceReports(self.root))
        tools = ToolRegistry()
        adapter.register(tools)
        self.agent = BoundedAgent(AuthorityLevel.A2_APPROVAL, tools)

    def action(self, content="approved report", report_id="review_42"):
        return Action(
            "Publish report",
            "write_workspace_report",
            {"report_id": report_id, "content": content},
            AuthorityLevel.A2_APPROVAL,
        )

    def execute_with_approval(self, action):
        reviewed = self.agent.prepare_for_review(action)
        return self.agent.execute(action, approval_token=self.agent.approve(reviewed))

    def test_writes_and_reconciles_the_same_report(self):
        action = self.action()
        first = self.execute_with_approval(action)
        second = self.execute_with_approval(action)

        self.assertEqual(first.output["outcome"], "created")
        self.assertEqual(second.output["outcome"], "reconciled")
        self.assertEqual([p.name for p in self.root.iterdir()], ["review_42.txt"])
        self.assertEqual((self.root / "review_42.txt").read_text(), "approved report")

    def test_report_tool_requires_approval_even_with_bounded_classification(self):
        action = self.action()
        action.required_level = AuthorityLevel.A1_BOUNDED

        result = self.agent.execute(action)

        self.assertEqual(result.status, "FAILED")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_scope_rejects_nested_report_ids(self):
        with self.assertRaisesRegex(ValueError, "single workspace identifier"):
            self.agent.prepare_for_review(self.action(report_id="nested/report"))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_preserves_a_conflicting_receiving_record(self):
        self.assertEqual(self.execute_with_approval(self.action()).status, "COMPLETED")

        result = self.execute_with_approval(self.action(content="different report"))

        self.assertEqual(result.status, "FAILED")
        self.assertEqual((self.root / "review_42.txt").read_text(), "approved report")

    def test_reconciles_after_an_unacknowledged_publication(self):
        action = self.action()
        real_fsync = os.fsync

        def miss_first_acknowledgment(descriptor):
            if (self.root / "review_42.txt").exists():
                raise OSError("Simulated failure before directory sync.")
            real_fsync(descriptor)

        with patch("src.workspace_reports.os.fsync", side_effect=miss_first_acknowledgment):
            first = self.execute_with_approval(action)
        self.assertEqual(first.status, "FAILED")
        self.assertEqual((self.root / "review_42.txt").read_text(), "approved report")

        with patch("src.workspace_reports.os.link", wraps=os.link) as publish:
            retry = self.execute_with_approval(action)

        self.assertEqual(retry.status, "COMPLETED")
        self.assertEqual(retry.output["outcome"], "reconciled")
        publish.assert_not_called()
        self.assertEqual([p.name for p in self.root.iterdir()], ["review_42.txt"])
