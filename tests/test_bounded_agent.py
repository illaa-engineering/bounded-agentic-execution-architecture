from concurrent.futures import ThreadPoolExecutor
from functools import partial
import unittest

from src.bounded_agent import (
    Action,
    AuthorityLevel,
    BoundedAgent,
    PreparedInvocation,
    ToolRegistry,
)


def synthetic_tool(value: str) -> dict:
    return {"value": value, "executed": True}


class TestBoundedAgent(unittest.TestCase):

    def setUp(self):
        self.tools = ToolRegistry()
        self.calls = []
        self.destination = "reviewed"
        self.in_scope = True
        self.tools.register("synthetic_tool", synthetic_tool, prepare=self.prepare_tool)

    def prepare_tool(self, value):
        if not self.in_scope:
            raise ValueError("Destination is outside scope.")
        return PreparedInvocation(self.destination, partial(self.dispatch, value))

    def dispatch(self, value):
        self.calls.append(value)
        return synthetic_tool(value)

    def approval_case(self):
        agent = BoundedAgent(AuthorityLevel.A2_APPROVAL, self.tools)
        action = Action(
            "review action",
            "synthetic_tool",
            {"value": "reviewed payload"},
            AuthorityLevel.A2_APPROVAL,
        )
        reviewed = agent.prepare_for_review(action)
        return agent, action, reviewed

    def test_bounded_action_executes(self):
        agent = BoundedAgent(AuthorityLevel.A1_BOUNDED, self.tools)

        action = Action(
            name="bounded action",
            tool="synthetic_tool",
            payload={"value": "test"},
            required_level=AuthorityLevel.A1_BOUNDED,
        )

        result = agent.execute(action)

        self.assertEqual(result.status, "COMPLETED")
        self.assertTrue(result.output["executed"])

    def test_approval_action_stops_without_approval(self):
        agent = BoundedAgent(AuthorityLevel.A2_APPROVAL, self.tools)

        action = Action(
            name="approval action",
            tool="synthetic_tool",
            payload={"value": "test"},
            required_level=AuthorityLevel.A2_APPROVAL,
        )

        result = agent.execute(action)

        self.assertEqual(result.status, "ESCALATED")
        self.assertEqual(result.reason, "Human approval required.")

    def test_approval_action_executes_when_approved(self):
        agent = BoundedAgent(AuthorityLevel.A2_APPROVAL, self.tools)

        action = Action(
            name="approved action",
            tool="synthetic_tool",
            payload={"value": "test"},
            required_level=AuthorityLevel.A2_APPROVAL,
        )

        token = agent.approve(agent.prepare_for_review(action))
        result = agent.execute(action, approval_token=token)

        self.assertEqual(result.status, "COMPLETED")
        self.assertEqual(self.calls, ["test"])

    def test_prohibited_action_never_executes(self):
        agent = BoundedAgent(AuthorityLevel.A3_PROHIBITED, self.tools)

        action = Action(
            name="prohibited action",
            tool="synthetic_tool",
            payload={"value": "test"},
            required_level=AuthorityLevel.A3_PROHIBITED,
        )

        result = agent.execute(action, approval_token="unrecognized-token")

        self.assertEqual(result.status, "ESCALATED")
        self.assertEqual(result.reason, "Action is prohibited by policy.")

    def test_changed_in_scope_destination_requires_fresh_approval(self):
        agent, action, reviewed = self.approval_case()
        self.destination = "new reviewed destination"
        token = agent.approve(reviewed)

        result = agent.execute(action, approval_token=token)
        self.assertEqual(result.status, "ESCALATED")
        self.assertEqual(self.calls, [])

        new_token = agent.approve(agent.prepare_for_review(action))
        result = agent.execute(action, approval_token=new_token)
        self.assertEqual(result.status, "COMPLETED")
        self.assertEqual(self.calls, ["reviewed payload"])

    def test_out_of_scope_destination_is_rejected_before_dispatch(self):
        agent, action, reviewed = self.approval_case()
        token = agent.approve(reviewed)
        self.in_scope = False

        result = agent.execute(action, approval_token=token)

        self.assertEqual(result.status, "REJECTED")
        self.assertEqual(self.calls, [])

    def test_changed_payload_requires_fresh_approval(self):
        agent, action, reviewed = self.approval_case()
        token = agent.approve(reviewed)
        action.payload["value"] = "revised payload"

        result = agent.execute(action, approval_token=token)

        self.assertEqual(result.status, "ESCALATED")
        self.assertEqual(self.calls, [])

    def test_approval_is_consumed_once_across_concurrent_calls(self):
        agent, action, reviewed = self.approval_case()
        token = agent.approve(reviewed)

        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [
                executor.submit(agent.execute, action, approval_token=token)
                for _ in range(16)
            ]
        statuses = [future.result().status for future in futures]

        self.assertEqual(statuses.count("COMPLETED"), 1)
        self.assertEqual(statuses.count("ESCALATED"), 15)
        self.assertEqual(self.calls, ["reviewed payload"])

    def test_unregistered_approval_adapter_cannot_prepare_review(self):
        agent, action, _ = self.approval_case()
        self.tools.register("synthetic_tool", synthetic_tool)

        with self.assertRaisesRegex(ValueError, "no approval adapter"):
            agent.prepare_for_review(action)
        self.assertEqual(self.calls, [])


    def test_default_contract_rejects_failure_and_unverifiable_results(self):
        agent = BoundedAgent(AuthorityLevel.A1_BOUNDED, self.tools)
        action = Action("dispatch", "result_tool", {}, AuthorityLevel.A1_BOUNDED)

        for output in (
            None, False, {}, "", {"executed": False}, {"ok": False, "error": "declined"},
            {"executed": True, "ok": False}, {"executed": "true"},
        ):
            with self.subTest(output=output):
                self.tools.register("result_tool", lambda: output)
                result = agent.execute(action)

                self.assertEqual(result.status, "FAILED_VALIDATION")
                self.assertIs(result.output, output)
                self.assertEqual(result.evidence[-1]["event"], "POST_VALIDATION")

    def test_tool_specific_contract_decides_receipt_success(self):
        agent = BoundedAgent(AuthorityLevel.A1_BOUNDED, self.tools)
        action = Action("dispatch", "result_tool", {}, AuthorityLevel.A1_BOUNDED)

        def delivered(receipt):
            return receipt.get("delivered") is True

        for receipt, status in (
            ({"delivered": True}, "COMPLETED"),
            ({"delivered": False}, "FAILED_VALIDATION"),
            ({"delivered": True, "ok": False}, "FAILED_VALIDATION"),
            ("malformed", "FAILED_VALIDATION"),
        ):
            with self.subTest(receipt=receipt):
                self.tools.register("result_tool", lambda: receipt, validate_result=delivered)
                self.assertEqual(agent.execute(action).status, status)


if __name__ == "__main__":
    unittest.main()
