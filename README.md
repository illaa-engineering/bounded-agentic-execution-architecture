# Bounded Agentic Execution Architecture

**Related proof:** [Run the separate 12-check synthetic warehouse example](https://illaa.ai/workflow-verification/#synthetic), including timeouts before and after a write.

[![Bounded Execution Tests](https://github.com/illaa-engineering/bounded-agentic-execution-architecture/actions/workflows/tests.yml/badge.svg)](https://github.com/illaa-engineering/bounded-agentic-execution-architecture/actions/workflows/tests.yml)

**[ILLAA Engineering overview](https://illaa.ai/engineering/)**

**December 2026 update:** [Post-merge CI passed on `025f9bc`](https://github.com/illaa-engineering/bounded-agentic-execution-architecture/actions/runs/49655805618). See [PR #1](https://github.com/illaa-engineering/bounded-agentic-execution-architecture/pull/1) for the independent review acknowledgment and fixes.

**Original milestone:** 4/4 focused synthetic reference tests passed at the documented milestone. This public architectural reference is not an enterprise production deployment.

A reference architecture for AI systems that can reason, select tools and execute actions while remaining inside explicit authority, validation and observability boundaries.

The objective is not maximum autonomy.

The objective is **useful autonomy with controlled authority, evidence and accountability.**

## Why this architecture exists

Most AI systems stop at generation or recommendation.

A more capable system may need to:

1. interpret changing context
2. determine what should happen next
3. select appropriate tools or services
4. determine whether an action is permitted
5. request approval when authority is insufficient
6. execute permitted actions
7. validate the result
8. preserve state and evidence
9. detect failure or uncertainty
10. escalate rather than exceed its authority

The engineering challenge is therefore not simply reasoning quality.

It is the design of the complete control system around reasoning.

## Architecture

```mermaid
flowchart TD
    A["Objective / Event"] --> B["Context Assembly"]
    B --> C["Reasoning and Planning"]
    C --> D["Proposed Action"]

    D --> E{"Authority Check"}

    E -->|Permitted| F["Pre-Execution Validation"]
    E -->|Approval Required| G["Human Approval Gate"]
    E -->|Not Permitted| H["Reject / Escalate"]

    G -->|Approved| F
    G -->|Rejected| H

    F -->|Valid| I["Controlled Tool Execution"]
    F -->|Invalid| H

    I --> J["Result Capture"]
    J --> K["Post-Execution Validation"]

    K -->|Success| L["State Update"]
    K -->|Failure or Uncertainty| M["Failure Handler"]

    L --> N["Evidence and Audit Log"]
    M --> N

    M --> O{"Recovery Allowed?"}
    O -->|Yes| C
    O -->|No| H

    N --> P["Observability / Operator View"]
```

## Core design principles

### 1. Reasoning does not imply authority

The system may determine that an action is desirable without being authorized to perform it.

Reasoning and execution authority remain separate concerns.

### 2. Every consequential action crosses an authority boundary

Actions are classified before execution.

A policy layer determines whether the system may:

- execute automatically
- execute within defined limits
- request human approval
- reject the action
- escalate to an operator

### 3. Validation occurs before and after execution

Pre-execution validation checks whether the proposed action is structurally valid, contextually appropriate and permitted.

Post-execution validation determines whether the intended result actually occurred.

### 4. Tools are capabilities, not permissions

Availability of a tool does not give the agent permission to use it.

The tool registry describes what can technically be done.

The authority model determines what may be done.

### 5. Evidence is part of execution

The system records enough information to reconstruct consequential decisions and actions.

Typical evidence includes:

- triggering objective or event
- relevant context
- proposed action
- authority decision
- approval state
- tool invocation
- execution result
- validation result
- state transition
- failure or recovery path

### 6. Failure should reduce autonomy

When confidence, data quality, system state or validation degrades, the architecture moves toward a safer operating state.

Failure does not justify expanding authority.

## Reference control loop

```text
OBSERVE
  ↓
INTERPRET
  ↓
REASON
  ↓
PROPOSE
  ↓
CHECK AUTHORITY
  ↓
VALIDATE
  ↓
EXECUTE
  ↓
VERIFY
  ↓
RECORD
  ↓
CONTINUE / RECOVER / ESCALATE
```

## Authority model

A simple implementation can classify actions into four levels:

| Level | Meaning | Example behavior |
|---|---|---|
| A0 | Observe only | Read state, analyze, recommend |
| A1 | Low-risk bounded action | Execute within predefined limits |
| A2 | Approval required | Prepare action and request authorization |
| A3 | Prohibited | Refuse execution and escalate |

Authority should be evaluated against the **specific action, current context and operating state**, not assigned permanently to the model.

### Binding approval to the reviewed action

For A2 actions, the trusted operator interface calls `prepare_for_review(action)` and displays the snapshot, including the tool, payload and destination. Once the operator approves that snapshot, the interface calls `approve(reviewed)` and passes the resulting single-use token to `execute(action, approval_token=token)`.

The dispatcher consumes the token once and compares the reviewed snapshot with the prepared invocation. A different in-scope destination or payload requires fresh approval. A destination outside the adapter's scope is rejected before any tool call. An A2 tool must register a preparation function that validates scope without performing the action and binds the returned invocation to that same destination.

The demo uses a synthetic recipient adapter and in-memory approvals scoped to one agent instance. Integrating applications supply authenticated approver identity and multi-process approval storage.

### Local report adapter

`WorkspaceReports` provides an approval-only tool on Linux. Start it with a dedicated, pre-existing directory controlled by the integrating application. Keep the adapter open while the agent is active and restrict directory writes to the application. The adapter pins the directory by descriptor and accepts only flat report IDs. It creates a complete report atomically without replacing an existing record. It never follows report symlinks.

Keep the same report ID and content for a retry. A fresh approval is required. The tool checks that exact receiving record before attempting publication. If the record already contains the expected bytes, it returns `reconciled`. If the ID has different content, it fails without replacing it. An absent record can be created once. A failure after publication can be reconciled on retry without creating a second report. Plug in separate adapters for nested paths and other receiving systems with their own scope and reconciliation rules.

### Tool result validation

The dispatcher records completion only when the result satisfies the tool's success contract. The default accepts Boolean `True` or a dictionary with at least one Boolean `executed` or `ok` flag, with every reported flag set to `True`. Register `validate_result` for tools with a different receipt format. The validator must return Boolean `True` after checking that receipt. An explicit Boolean failure, a missing result or a validator error records `FAILED_VALIDATION`. The original result is available for inspection and the dispatcher does not retry automatically.

## Execution contract

Before an external action is executed, the system should be able to answer:

```text
WHAT is being done?
WHY is it being done?
WHICH tool will perform it?
WHAT authority permits it?
WHAT limits apply?
HOW will success be verified?
WHAT happens if it fails?
WHAT evidence will be preserved?
```

If those questions cannot be answered, execution should not proceed.

## Failure handling

Failure modes should be explicit rather than treated as generic exceptions.

Examples include:

- stale or incomplete context
- unavailable external service
- malformed tool response
- authority violation
- validation failure
- contradictory state
- exceeded retry budget
- unexpected side effect
- insufficient confidence

Possible responses include:

```text
retry
repair
degrade capability
request approval
switch to observation-only mode
halt the workflow
escalate to an operator
```

## Observability

A production implementation should expose more than application logs.

Operators should be able to see:

- current objective
- workflow state
- proposed and completed actions
- authority decisions
- pending approvals
- external tool status
- validation state
- retry and recovery activity
- evidence references
- current autonomy level

The system should make failure visible rather than silently compensating for it.

## What this architecture is not

This is not a design for unrestricted autonomous agents.

It does not assume that an AI system should:

- decide its own authority
- silently expand its permissions
- modify production policy without authorization
- conceal failed actions
- treat successful tool access as permission
- continue indefinitely when validation is unavailable

The architecture is deliberately bounded.

## Intended applications

The pattern can be adapted to:

- enterprise AI agents
- operational automation
- engineering workflows
- decision support systems
- AI-assisted infrastructure operations
- financial workflows
- industrial systems
- multi-agent orchestration
- human-in-the-loop execution systems

The domain may change.

The control architecture remains largely the same.

## Repository roadmap

This repository will expand the reference architecture with:

- authority policy examples
- synthetic tool interfaces
- execution state models
- evidence schemas
- failure and recovery examples
- test scenarios
- additional synthetic tool scenarios and failure-recovery cases for the existing executable reference

## Author

**Riz Datoo**  
Intelligent Autonomous Systems & Innovation Architect | AI Systems Engineer | Inventor of Original Technologies

[ILLAA Engineering](https://illaa.ai/)

## Copyright and licensing

© 2026 Rizwan Datoo, trading as ILLAA Engineering. Public reference; commercial licensing by agreement.
