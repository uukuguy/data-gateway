# 全网关 MCP 自描述实施计划

用户已批准：不依赖外部交接文档，通过MCP发现、理解和自主组合所有当前发布工具。

**Architecture:** actual FastMCP registry supplies schemas/descriptions; one semantic registry supplies cross-tool identity/time/quality/composition rules; packaged schemas supply versioned/dynamic query structures. Universal discovery is backend-aware and does not probe live databases. All results preserve business payloads and add guidance under extensible provenance.

- [x] Audit existing publication groups and all input shapes; register semantic families for every published tool, with explicit dynamic output resolution rather than invented fixed row schemas.
- [x] Add discover_gateway and describe_gateway_contract plus equivalent MCP resources; expose actual tool schemas, conditional input bindings, shared concepts, model schemas and structured query grammar.
- [x] Add bounded provenance.agent_guidance: contract link, valid next-page/read/poll/drilldown operations; suggestions are optional, no forced workflow. Exclude unpublished tools in every backend profile.
- [x] Add unit/actual MCP tests: complete tool inventory coverage, schema equality, disabled capability filtering, typed references, dynamic schema lookup, action validity and adverse composition cases.
- [x] Run address/auth-only HTTP acceptance on several independent routes (directory→object, semantic table→record query, scope/region, model contract); validate emitted requests against live input schemas and read no repository docs in the client.
- [x] Generate reference documentation/tools schemas from running service; fixed local release, HTTP recheck, state/evidence update. No Capstone edits; no remote update/online Dameng claim.

Verification uses unittest, jsonschema and existing HTTP client; existing dirty changes remain. Whole P06 not closed by this infrastructure task. No claim that a deterministic client establishes unrestricted LLM reasoning quality.

Acceptance: development and fixed integration 20261027-01 both passed 54 contracts / 6 schemas / five route groups. 10 contract, 6 profile, 10 business and 6 electrical MCP tests passed. Error recovery includes code-specific retry conditions and executable contract lookups. Evidence: docs/validation/agent-discovery-2026-10-27/.
