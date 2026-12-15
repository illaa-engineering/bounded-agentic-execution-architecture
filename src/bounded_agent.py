from dataclasses import dataclass, field
from enum import IntEnum
import json
from secrets import token_urlsafe
from threading import Lock
from typing import Any, Callable


class AuthorityLevel(IntEnum):
    A0_OBSERVE = 0
    A1_BOUNDED = 1
    A2_APPROVAL = 2
    A3_PROHIBITED = 3


@dataclass
class Action:
    name: str
    tool: str
    payload: dict[str, Any]
    required_level: AuthorityLevel


@dataclass
class ExecutionResult:
    status: str
    action: str
    reason: str
    output: Any = None
    evidence: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class PreparedInvocation:
    target: str
    invoke: Callable[[], Any]


@dataclass(frozen=True)
class ApprovalRecord:
    action_name: str
    tool: str
    required_level: AuthorityLevel
    operating_level: AuthorityLevel
    target: str
    payload: str


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Callable[..., Any]] = {}
        self._approval_adapters: dict[str, Callable[..., PreparedInvocation]] = {}
        self._result_validators: dict[str, Callable[[Any], bool]] = {}

    def register(
        self,
        name: str,
        fn: Callable[..., Any],
        *,
        prepare: Callable[..., PreparedInvocation] | None = None,
        validate_result: Callable[[Any], bool] | None = None,
    ) -> None:
        self._tools[name] = fn
        self._set_result_validator(name, validate_result)
        if prepare is None:
            self._approval_adapters.pop(name, None)
        else:
            self._approval_adapters[name] = prepare

    def register_approval_tool(
        self,
        name: str,
        prepare: Callable[..., PreparedInvocation],
        *,
        validate_result: Callable[[Any], bool] | None = None,
    ) -> None:
        self._tools.pop(name, None)
        self._approval_adapters[name] = prepare
        self._set_result_validator(name, validate_result)

    def _set_result_validator(
        self, name: str, validator: Callable[[Any], bool] | None
    ) -> None:
        if validator is None:
            self._result_validators.pop(name, None)
        else:
            self._result_validators[name] = validator

    def validate_result(self, name: str, output: Any) -> tuple[bool, str]:
        return Validator.post_execute(output, self._result_validators.get(name))

    def prepare(self, name: str, payload: dict[str, Any]) -> PreparedInvocation:
        # The trusted adapter checks scope and binds dispatch to the same destination.
        # Preparation must not perform the tool action.
        adapter = self._approval_adapters.get(name)
        if adapter is None:
            raise ValueError("Tool has no approval adapter.")
        invocation = adapter(**payload)
        if (
            not isinstance(invocation, PreparedInvocation)
            or not isinstance(invocation.target, str)
            or not invocation.target
            or not callable(invocation.invoke)
        ):
            raise ValueError("Tool could not establish a destination.")
        return invocation

    def execute(self, name: str, payload: dict[str, Any]) -> Any:
        if name not in self._tools:
            raise ValueError(f"Unknown tool: {name}")
        return self._tools[name](**payload)


class PolicyEngine:
    @staticmethod
    def evaluate(
        action: Action,
        operating_level: AuthorityLevel,
        approved: bool,
    ) -> tuple[bool, str]:

        if action.required_level == AuthorityLevel.A3_PROHIBITED:
            return False, "Action is prohibited by policy."

        if action.required_level == AuthorityLevel.A2_APPROVAL and not approved:
            return False, "Human approval required."

        if action.required_level > operating_level:
            return False, "Current operating authority is insufficient."

        return True, "Authority check passed."


class Validator:
    @staticmethod
    def pre_execute(action: Action) -> tuple[bool, str]:
        if not action.tool:
            return False, "No execution tool specified."

        if not isinstance(action.payload, dict):
            return False, "Payload must be a dictionary."

        return True, "Pre-execution validation passed."

    @staticmethod
    def post_execute(
        output: Any, result_validator: Callable[[Any], bool] | None = None
    ) -> tuple[bool, str]:
        if output is None:
            return False, "Tool returned no verifiable result."

        if output is False or (
            isinstance(output, dict)
            and any(output.get(key) is False for key in ("executed", "ok"))
        ):
            return False, "Tool explicitly reported failure."

        try:
            valid = (
                Validator.default_result_succeeded(output)
                if result_validator is None
                else result_validator(output)
            )
        except Exception:
            return False, "Tool result validator could not verify success."

        if valid is not True:
            return False, "Tool result did not satisfy its success contract."
        return True, "Post-execution validation passed."

    @staticmethod
    def default_result_succeeded(output: Any) -> bool:
        if output is True:
            return True
        if not isinstance(output, dict):
            return False
        flags = [output[key] for key in ("executed", "ok") if key in output]
        return bool(flags) and all(flag is True for flag in flags)


class EvidenceLog:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def add(self, event: str, detail: str) -> None:
        self.records.append(
            {
                "event": event,
                "detail": detail,
            }
        )


class BoundedAgent:
    def __init__(
        self,
        operating_level: AuthorityLevel,
        tools: ToolRegistry,
    ) -> None:
        self.operating_level = operating_level
        self.tools = tools
        self._approvals: dict[str, ApprovalRecord] = {}
        self._approval_lock = Lock()

    def _prepare_approved_action(self, action: Action) -> tuple[ApprovalRecord, PreparedInvocation]:
        payload = json.dumps(action.payload, sort_keys=True, allow_nan=False)
        invocation = self.tools.prepare(action.tool, json.loads(payload))
        record = ApprovalRecord(
            action_name=action.name,
            tool=action.tool,
            required_level=action.required_level,
            operating_level=self.operating_level,
            target=invocation.target,
            payload=payload,
        )
        return record, invocation

    def prepare_for_review(self, action: Action) -> ApprovalRecord:
        """Capture the action and destination to display for human review."""
        if action.required_level != AuthorityLevel.A2_APPROVAL:
            raise ValueError("Only A2 actions use human approval.")
        allowed, reason = PolicyEngine.evaluate(action, self.operating_level, approved=True)
        if not allowed:
            raise ValueError(reason)
        valid, reason = Validator.pre_execute(action)
        if not valid:
            raise ValueError(reason)
        record, _ = self._prepare_approved_action(action)
        return record

    def approve(self, reviewed: ApprovalRecord) -> str:
        """Authorize the displayed snapshot from the trusted approval boundary."""
        token = token_urlsafe()
        with self._approval_lock:
            self._approvals[token] = reviewed
        return token

    def execute(
        self,
        action: Action,
        approval_token: str | None = None,
    ) -> ExecutionResult:

        evidence = EvidenceLog()

        evidence.add("ACTION_PROPOSED", action.name)

        allowed, reason = PolicyEngine.evaluate(
            action=action,
            operating_level=self.operating_level,
            approved=isinstance(approval_token, str) and bool(approval_token),
        )

        evidence.add("AUTHORITY_CHECK", reason)

        if not allowed:
            return ExecutionResult(
                status="ESCALATED",
                action=action.name,
                reason=reason,
                evidence=evidence.records,
            )

        valid, reason = Validator.pre_execute(action)
        evidence.add("PRE_VALIDATION", reason)

        if not valid:
            return ExecutionResult(
                status="REJECTED",
                action=action.name,
                reason=reason,
                evidence=evidence.records,
            )

        invocation = None
        if action.required_level == AuthorityLevel.A2_APPROVAL:
            with self._approval_lock:
                reviewed = self._approvals.pop(approval_token, None)

            if reviewed is None:
                reason = "Approval is unknown or already used."
                evidence.add("APPROVAL_CHECK", reason)
                return ExecutionResult("ESCALATED", action.name, reason, evidence=evidence.records)

            try:
                current, invocation = self._prepare_approved_action(action)
            except Exception:
                reason = "The tool could not prepare an in-scope destination."
                evidence.add("APPROVAL_CHECK", reason)
                return ExecutionResult("REJECTED", action.name, reason, evidence=evidence.records)

            if current != reviewed:
                reason = "The action or its destination changed. Fresh approval required."
                evidence.add("APPROVAL_CHECK", reason)
                return ExecutionResult("ESCALATED", action.name, reason, evidence=evidence.records)

            evidence.add("APPROVAL_CHECK", "Single-use approval matched the prepared invocation.")

        try:
            if invocation is None:
                output = self.tools.execute(action.tool, action.payload)
            else:
                output = invocation.invoke()
            evidence.add("TOOL_EXECUTION", f"{action.tool} executed")
        except Exception as exc:
            evidence.add("EXECUTION_FAILURE", str(exc))

            return ExecutionResult(
                status="FAILED",
                action=action.name,
                reason=str(exc),
                evidence=evidence.records,
            )

        valid, reason = self.tools.validate_result(action.tool, output)
        evidence.add("POST_VALIDATION", reason)

        if not valid:
            return ExecutionResult(
                status="FAILED_VALIDATION",
                action=action.name,
                reason=reason,
                output=output,
                evidence=evidence.records,
            )

        evidence.add("STATE_TRANSITION", "Execution completed successfully")

        return ExecutionResult(
            status="COMPLETED",
            action=action.name,
            reason="Bounded execution completed successfully.",
            output=output,
            evidence=evidence.records,
        )
