# Byzlex: Security & Compliance Architecture

This document describes the **target** security posture for Byzlex. It is the plan, not the current state. Sprint 1 runs on a laptop with synthetic and public documents only. Real client documents are never touched until everything below is in place, which is the job of a dedicated hardening phase before any client trial.

No real client data before: Option C infrastructure is live, KMS encryption is verified, audit logging is tamper-evident, authentication is enforced, and the deployment checklist at the end of this document passes.

---

**DEPLOYMENT MODEL: OPTION C (HOSTED, PER-CLIENT ISOLATED)**

Byzlex runs in **Byzlex's AWS Organization**. Each client gets a **dedicated AWS member account** under that organization, owned and operated by Byzlex. A client's data, keys, databases, and compute are fully isolated from every other client.

**WHY NOT OPTION A (DEPLOY INTO THE CLIENT'S OWN AWS ACCOUNT)**

Considered and rejected. Reasons:
- Operationally non-scalable past ~5 clients for a solo or small team: every update is N deployments into N environments.
- Law firms generally lack the internal IT capacity to own infrastructure running third-party AI code.
- No central observability, which means no feedback loop for improving prompts, catching silent failures, or demonstrating ROI to clients.
- Product becomes a deployment-consulting business, not a software business.

**WHY NOT OPTION B (SHARED MULTI-TENANT)**

Considered and rejected for the legal vertical specifically. Reasons:
- Attorney-client privilege is strained by having two firms' documents in the same database, even with logical isolation.
- Firms routinely represent clients with conflicts against each other, and "your competitor's data is one table-join away" is a hard sell.
- A single SQL injection or IAM misconfiguration could expose many firms at once, an unacceptable blast radius for this domain.

**WHAT OPTION C LOOKS LIKE CONCRETELY**

- **AWS Organizations** with one management account (Byzlex ops + billing) and one member account per client (`byzlex-client-<firm-name>`).
- **Per-client dedicated resources:** VPC, RDS Postgres instance, S3 buckets, KMS keys, Cognito user pool, Secrets Manager entries, CloudWatch log groups.
- **Service Control Policies (SCPs)** at the organization level prevent any member account from opening cross-account network paths, from creating IAM users outside a defined pattern, or from disabling CloudTrail.
- **Shared by all clients:** the Byzlex codebase (same version), the Byzlex on-call rotation, the Anthropic API key (with per-client request tagging for cost attribution), and the Terraform modules that provision each client stack.
- **Onboarding a client** is a single Terraform apply against the org management account that provisions the full member-account stack. Target time: under an hour, excluding domain and DNS setup.

---

**DATA ARCHITECTURE**

**DATA RESIDENCY**

- All client data remains within the client's dedicated AWS member account, in a US region (`us-east-1` or `us-west-2` by default, with the region client-configurable at onboarding).
- Data never transits between client accounts. Cross-account access is blocked by SCPs.
- Data sent to the Anthropic API is subject to the data-handling terms in our commercial agreement with Anthropic (zero-retention, no training use).

**ENCRYPTION**

**At rest:**
- S3 buckets (documents, extractions, backups): AES-256 via per-client KMS keys with automatic annual rotation.
- RDS Postgres: storage encryption via per-client KMS key.
- DynamoDB (audit logs): encryption at rest with a separate per-client KMS key, so audit log access is isolated from document-data access.
- Snapshots and backups inherit the same key material.

**In transit:**
- TLS 1.3 minimum on all public-facing endpoints.
- HTTP is rejected at the API Gateway.
- Intra-VPC traffic uses private subnets and VPC endpoints where possible. Nothing sensitive traverses the public internet inside the boundary.

**Key management:**
- Separate KMS keys per client *and* per resource class (documents vs. audit vs. database) to limit blast radius.
- No Byzlex operator has default decrypt permission on client data keys. Access requires an auditable role assumption (see Break-glass access below).

**PERSONALLY IDENTIFIABLE INFORMATION (PII)**

**Detection at ingestion.** Every uploaded document is scanned for PII patterns (SSN, DOB, credit cards, phone, email, addresses, driver's license numbers) using a combination of regex and an ML-based detector (Presidio or equivalent). Detection results are themselves metadata, while the document itself is stored encrypted with client-scoped keys.

**Masking in derived surfaces.** Raw PII is never written to:
- Audit logs
- CloudWatch logs
- Error reports or stack traces
- Metrics payloads

Wherever PII appears in those surfaces, it is reduced to a type-and-count (e.g., `{"ssn_count": 2, "email_count": 5}`) or masked to a last-4-digit pattern.

**Raw PII lives only where it must.** In the client's encrypted S3 buckets and encrypted RDS tables. Nowhere else.

**LLM DATA FLOW**

This is where many legal-tech vendors get vague. Being concrete:

- Extracted document text is transmitted to Anthropic's API over TLS.
- Per our commercial agreement: **no retention of prompt or completion content** beyond the duration of the request, and **no use of client content for model training**.
- Our internal request logs record: timestamp, client ID, request ID, model, input/output token counts, and cache hit status. They **do not record** the document content or the LLM's output text.
- If a client's security review requires it, they can be shown the specific Anthropic API terms we operate under.

> **Status check, 2026-10-15. What the local demo actually does today:**
> - Done: Inference pinned to US processing (`ANTHROPIC_INFERENCE_GEO=us`, D-022).
> - Done: Server logs no longer print document text or Claude's output (counts and error types only).
> - Done: Uploaded files deleted after every request, including on error.
> - **Warning (unverified):** "no retention beyond the request" assumes a zero-data-retention arrangement
>   with Anthropic. None is recorded in this repo. Until one is in place and confirmed in writing,
>   do not say this to a prospect. State the standard API terms instead. → O-004

---

**ACCESS CONTROL**

**ROLES AND PERMISSIONS**

Four roles, each with an explicit permission set:

- **Partner / Senior Attorney.** View all cases, all contracts, run research for any matter, manage firm settings, view audit logs, manage users.
- **Associate Attorney.** View only assigned cases and contracts, run research for assigned matters, no settings or audit log access.
- **Paralegal.** Upload documents for assigned matters, view contracts read-only, search cases without sensitive data access, cannot run research.
- **Firm Admin.** Manage users and permissions, view audit logs, configure settings. **Cannot view client-matter data.** Admin and attorney roles are deliberately separated.

Permissions are enforced in application middleware on every route. Role assignments are audit-logged.

**AUTHENTICATION**

- **End-user auth:** Cognito user pool per client. MFA required for all users, enforced at policy level, not at user discretion.
- **Session lifetime:** 8 hours, with sliding renewal disabled for Admin role.
- **API keys for programmatic access** (e.g., integrations): 90-day rotation enforced. Key hashes stored, never plaintext. Rotation deactivates the old key and logs the event.
- **Byzlex operator access to client accounts:** see Break-glass access below.

**BREAK-GLASS ACCESS (BYZLEX OPERATORS)**

Byzlex support and engineering must occasionally access a client member account to investigate an incident or apply a fix. This is controlled by:

- Named IAM role (`ByzlexBreakGlass`) in each client account, assumable only by specific Byzlex operator IAM users in the management account.
- Assume-role requires MFA.
- Every assumption is logged to CloudTrail and mirrored to a dedicated audit stream that Byzlex leadership reviews monthly.
- Scope is read-only by default, and write requires a second operator's approval (via a ChatOps or ticketing approval gate, TBD).
- Clients can review the break-glass log for their account on request.

---

**AUDIT LOGGING**

Every action (user access, data modification, administrative change, and security event) is logged.

**WHAT GETS LOGGED**

- **Access:** login, logout, view case/contract/research.
- **Data modification:** upload, analyze, re-analyze, export, delete.
- **Administrative:** user permission changes, API key rotation, settings changes, retention policy application.
- **Security events:** failed login, unauthorized access attempt, KMS key access spike, break-glass role assumption.

Each entry contains: timestamp (UTC), user ID and role, action, resource type and ID, status, request metadata (IP, user agent), and operation-specific details (documents processed, tokens used, latency). **It does not contain** raw document content or unmasked PII.

**IMMUTABILITY**

Audit entries are written to an append-only DynamoDB table per client, with each row signed by an HMAC using a key distinct from the data-encryption key. Tampering is detectable and, because SCPs prevent deleting the audit table, practically impossible without organizational-root compromise.

**RETENTION**

- Audit logs: 7 years (aligns with common legal records retention, jurisdiction-configurable).
- Case documents: client-configured, default "case close plus 3 years."
- PII in logs: never retained (never written in the first place).
- Temp files: 24-hour TTL at the filesystem or S3 lifecycle level.

**DELETION**

- Automatic per the retention policy above.
- Client-initiated deletion is honored. The deletion itself is logged and cannot be reversed.
- We use cryptographic erasure (deleting the KMS key material renders the associated encrypted data unrecoverable) for fast compliance with deletion requests.

---

**COMPLIANCE FRAMEWORKS**

**ABA MODEL RULES (THE ONE THAT MATTERS MOST FOR THIS VERTICAL)**

- **Rule 1.1 (Competence):** Byzlex is a research and analysis tool. The attorney makes every legal decision. The UI is designed to reinforce this: AI outputs are labeled as AI-assisted, confidence scores are shown, and the attorney can override or reject every finding.
- **Rule 1.6 (Confidentiality):** Achieved via Option C isolation, per-client encryption, Anthropic's zero-retention terms, and access controls.
- **Rule 3.3 (Candor to Tribunal):** Every citation from the Research Agent is verified against a real source before display. Hallucinated citations cannot reach a court filing through this system.
- **Rule 5.3 (Responsibility Regarding Nonlawyer Assistance):** Attorneys supervise the AI. We supply documentation and training material to help firms establish supervision policies.

**COLORADO AI TRANSPARENCY ACT (AND SIMILAR LAWS EMERGING IN OTHER STATES)**

- Disclosure of AI use is built into the UI (every summary, extraction, and research output is labeled).
- Confidence scores exposed to the user.
- Human override supported everywhere, with no "AI-only" decision path.
- No protected-class attributes are used as inputs to risk scoring.

**HIPAA (ONLY IF A CLIENT'S MATTER DATA CONTAINS PROTECTED HEALTH INFORMATION)**

- BAA signed with the client before onboarding for any HIPAA-scoped matter.
- Separate audit log for PHI access.
- PHI never leaves the client's dedicated account.
- PHI never sent to the Anthropic API without explicit client-level opt-in. An alternate on-prem or BAA-covered model path would be required if this came up. **Sprint-7 decision deferred.**

**GLBA (FINANCIAL/BANKING CLIENT MATTERS)**

- Same encryption and access control substrate satisfies the Safeguards Rule.
- Client financial data is never required to be shared with Byzlex operations.
- Secure deletion via cryptographic erasure meets the Disposal Rule.

---

**INFRASTRUCTURE SECURITY**

**PER-TENANT NETWORK ISOLATION**

Each client account has its own VPC. Private subnets host compute and data. The public internet reaches only API Gateway and CloudFront. Lambda functions have no public IPs and can only reach RDS, DynamoDB, S3, and the Anthropic API (via a NAT gateway or VPC endpoint).

Cross-account network paths are forbidden by SCP. Two clients cannot talk to each other at the network layer.

**LEAST-PRIVILEGE IAM**

Lambda execution roles are scoped to the specific resources the code needs: the case-documents bucket, the audit log table, the document KMS key. They explicitly cannot:

- Read other S3 buckets.
- Access other DynamoDB tables.
- Read or modify IAM.
- Reach EC2 or RDS outside the designated VPC endpoint.

Every IAM policy is reviewed during sprint-7 hardening and re-reviewed before each client onboarding.

**EDGE DEFENSES**

CloudFront in front of API Gateway, with a WAF applying: rate limiting per IP, AWS-managed common rule set (SQLi, XSS, LFI), geo-restrictions if a client opts in, and bot detection.

**THIRD-PARTY DEPENDENCIES**

Dependency scanning runs in CI. Known-vulnerable versions fail the build. Supply-chain artifacts (Lambda bundles, container images) are built reproducibly and signed. Third-party SDKs are pinned and reviewed on upgrade.

---

**DEPLOYMENT OPERATIONS**

**SINGLE CODEBASE, PER-TENANT STACKS**

- One Git repository.
- One CI pipeline.
- One deploy pipeline that parametrizes a Terraform module per client.
- A production deployment first rolls out to an internal Byzlex test tenant, then to client tenants in a staged order with canary monitoring.

**SECRETS MANAGEMENT**

- AWS Secrets Manager per-tenant for all secrets (DB passwords, API keys, signing keys).
- Never committed to source control, and `.gitignore` enforces this at the repo level (`.env`, `.env.local`).
- CI fetches secrets at deploy time, and no secret material lands on developer machines.

**MONITORING AND ALERTING**

Per-client CloudWatch dashboards track API latency, LLM call success rate, error rates, authentication failures, and KMS access patterns. Alerts page the Byzlex on-call rotation for:

- Unauthorized access attempts above a per-minute threshold.
- Encryption key access anomalies.
- Audit log integrity check failures.
- Break-glass role assumption outside approved hours without a ticket.

**COST AND USAGE OBSERVABILITY**

Anthropic API calls are tagged with a client ID so that Byzlex can attribute usage and detect runaway consumption before it hits the credit card. Per-client budget alerts fire at 75%, 100%, and 150% of the month's expected spend.

---

**INCIDENT RESPONSE**

**TIMELINE TARGETS**

1. **Detect (0–10 min):** CloudWatch alert fires and on-call is paged.
2. **Contain (10–30 min):** Isolate affected systems, revoke compromised credentials, enable enhanced logging.
3. **Investigate (30 min – 2 hr):** Determine scope and root cause from audit logs.
4. **Notify (within 1 hr of confirmation):** Affected client contacted. Regulatory notifications filed inside applicable deadlines (e.g., CCPA / state privacy laws within 30 days, HIPAA within 60 days if PHI).
5. **Remediate (1–7 days):** Fix, deploy, verify.
6. **Post-mortem (within 1 week):** Document, share findings with affected client, update procedures.

**KILL SWITCH**

In a confirmed active breach of a single client, Byzlex can execute a client-scoped kill switch: disable the Cognito user pool, revoke active sessions, block API Gateway traffic, freeze Lambda functions. Executes in under two minutes. Client data itself remains encrypted and intact. Only access is halted.

---

**SECURITY TESTING AND VALIDATION**

**PRE-PRODUCTION (SPRINT 7 EXIT CRITERIA)**

- SAST pass on the backend codebase.
- Secrets scan clean (no credentials, no API keys in source).
- Dependency scan clean (no known-CVE versions at time of deployment).
- Integration tests exercise encryption, authentication, and authorization paths.
- Manual penetration test of the API Gateway endpoints.
- KMS key rotation verified.
- Break-glass role assumption verified and logged.

**ONGOING**

- Monthly: dependency scan, SAST scan, internal config drift check.
- Quarterly: break-glass log review.
- Annually: third-party penetration test and architecture review.

---

**SPRINT 7 DELIVERABLES CHECKLIST**

Before Byzlex accepts real client documents from its first paid engagement, all of the following must be true and verifiable:

**Tenancy isolation**
- [ ] AWS Organization created with management + member-account pattern live.
- [ ] SCPs deny cross-account network paths and CloudTrail disablement.
- [ ] Terraform module provisions a full client stack end-to-end.

**Encryption**
- [ ] Per-client KMS keys provisioned for documents, database, and audit logs (three separate keys).
- [ ] TLS 1.3 enforced on all public endpoints. HTTP rejected.
- [ ] Automatic KMS key rotation verified.

**Data protection**
- [ ] PII detection wired into the upload pipeline.
- [ ] PII masking verified in logs and alerts.
- [ ] LLM request logs contain no document content or PII.
- [ ] Anthropic commercial terms (zero-retention, no-training) in writing.

**Access control**
- [ ] Cognito user pool deployed with MFA enforced.
- [ ] RBAC middleware blocks unauthorized actions in integration tests.
- [ ] Break-glass role deployed, assumption path tested and logged.

**Audit**
- [ ] Per-client append-only audit table deployed.
- [ ] HMAC signing of audit entries verified.
- [ ] Tampering test: modification of an audit row is detected.

**Operations**
- [ ] Per-client CloudWatch dashboards deployed.
- [ ] Alert routing to on-call verified.
- [ ] Kill switch runbook tested against a non-production tenant.

**Documentation**
- [ ] Security architecture diagram (this document plus visuals) ready to send to a firm's IT review.
- [ ] Incident response runbook finalized.
- [ ] Data retention policy documented and enforceable.

---

**WHAT CHANGES IN SPRINT 1 BECAUSE OF THIS PLAN**

Nothing that blocks Sprint 1. Sprint 1 runs locally with synthetic or public data.

One forward-looking habit we start now: all secrets go in `.env`, never in source. That habit costs us nothing today and makes Sprint 7 dramatically easier.
