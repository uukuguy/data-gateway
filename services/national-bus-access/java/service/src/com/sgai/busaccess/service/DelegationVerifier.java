package com.sgai.busaccess.service;

import com.sgai.busaccess.BusAccessException;
import com.sgai.busaccess.JsonCodec;
import com.sgai.busaccess.OperationDescriptor;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Verifies HMAC-signed delegation tokens, revocations, policy revisions, and atomic parent-execution budgets. */
public final class DelegationVerifier {
    private final byte[] secret;
    private final OperationDescriptor descriptor;
    private final Path revocationFile;
    private final Set<String> allowedToolRevisions;
    private final Set<String> allowedProgramSha256s;
    private final Set<String> revokedIds = new HashSet<String>();
    private final Map<String, Integer> budgetUsedByParent = new HashMap<String, Integer>();

    @SuppressWarnings("unchecked")
    public DelegationVerifier(
            String secretText,
            OperationDescriptor descriptor,
            Path revocationFile,
            Path policyFile) throws IOException {
        if (secretText == null || secretText.length() < 16) {
            throw new IllegalArgumentException("Delegation secret must be at least 16 chars");
        }
        this.secret = secretText.getBytes(StandardCharsets.UTF_8);
        this.descriptor = descriptor;
        this.revocationFile = revocationFile;
        Set<String> toolRevs = null;
        Set<String> progShas = null;
        if (policyFile != null && Files.exists(policyFile)) {
            Map<String, Object> policy = JsonCodec.parseObject(
                new String(Files.readAllBytes(policyFile), StandardCharsets.UTF_8));
            if (policy.get("allowed_tool_revisions") instanceof List) {
                toolRevs = toStringSet((List<?>) policy.get("allowed_tool_revisions"));
            }
            if (policy.get("allowed_program_sha256s") instanceof List) {
                progShas = toStringSet((List<?>) policy.get("allowed_program_sha256s"));
            }
        }
        this.allowedToolRevisions = toolRevs;
        this.allowedProgramSha256s = progShas;
    }

    public static final class VerifiedDelegation {
        public final String delegationId;
        public final String parentExecutionId;
        public final String userId;
        public final String toolId;
        public final String toolRevision;
        public final String programSha256;
        public final long deadlineEpochMs;
        public final int maxCalls;
        public final int maxResponseBytes;

        public VerifiedDelegation(
                String delegationId,
                String parentExecutionId,
                String userId,
                String toolId,
                String toolRevision,
                String programSha256,
                long deadlineEpochMs,
                int maxCalls,
                int maxResponseBytes) {
            this.delegationId = delegationId;
            this.parentExecutionId = parentExecutionId;
            this.userId = userId;
            this.toolId = toolId;
            this.toolRevision = toolRevision;
            this.programSha256 = programSha256;
            this.deadlineEpochMs = deadlineEpochMs;
            this.maxCalls = maxCalls;
            this.maxResponseBytes = maxResponseBytes;
        }
    }

    public static final class BudgetReservation {
        public final int used;
        public final int limit;

        public BudgetReservation(int used, int limit) {
            this.used = used;
            this.limit = limit;
        }
    }

    @SuppressWarnings("unchecked")
    public VerifiedDelegation verifyPreQueue(
            String token,
            String requestParentExecId,
            String requestOpId,
            String requestOpRevision,
            String requestDescriptorSha,
            Map<String, Object> cleanParams) {
        if (token == null || token.isEmpty()) {
            throw new BusAccessException("rejected", "missing_delegation", null, 403, null, false,
                "Delegation token is required");
        }
        int dot = token.indexOf('.');
        if (dot <= 0 || dot >= token.length() - 1 || token.indexOf('.', dot + 1) >= 0) {
            throw new BusAccessException("rejected", "malformed_delegation", null, 403, null, false,
                "Invalid delegation token structure");
        }
        String payloadB64 = token.substring(0, dot);
        String sigB64 = token.substring(dot + 1);
        byte[] payloadBytes;
        byte[] actualSig;
        try {
            payloadBytes = Base64.getUrlDecoder().decode(payloadB64);
            actualSig = Base64.getUrlDecoder().decode(sigB64);
        } catch (IllegalArgumentException e) {
            throw new BusAccessException("rejected", "malformed_delegation", null, 403, null, false,
                "Invalid delegation base64url encoding");
        }
        byte[] expectedSig = hmacSha256(payloadBytes);
        if (!MessageDigest.isEqual(expectedSig, actualSig)) {
            throw new BusAccessException("rejected", "invalid_delegation_signature", null, 403, null, false,
                "Delegation signature verification failed");
        }

        Map<String, Object> claims;
        try {
            claims = JsonCodec.parseObject(new String(payloadBytes, StandardCharsets.UTF_8));
        } catch (RuntimeException e) {
            throw new BusAccessException("rejected", "malformed_delegation_claims", null, 403, null, false,
                "Delegation claims JSON invalid");
        }

        String delegationId = requireClaimString(claims, "delegation_id");
        String parentExecId = requireClaimString(claims, "parent_execution_id");
        String userId = requireClaimString(claims, "user_id");
        String toolId = requireClaimString(claims, "tool_id");
        String toolRev = requireClaimString(claims, "tool_revision");
        String programSha = requireClaimString(claims, "program_sha256");
        String opId = requireClaimString(claims, "operation_id");
        String opRev = requireClaimString(claims, "operation_revision");
        String descSha = requireClaimString(claims, "descriptor_sha256");

        if (!parentExecId.equals(requestParentExecId)) {
            throw new BusAccessException("rejected", "parent_execution_mismatch", null, 403, null, false,
                "parent_execution_id does not match delegation");
        }
        if (!descriptor.getOperationId().equals(opId) || !descriptor.getOperationId().equals(requestOpId)) {
            throw new BusAccessException("version_incompatible", "operation_id_mismatch", null, 409, null, false,
                "operation_id mismatch");
        }
        if (!descriptor.getRevision().equals(opRev) || !descriptor.getRevision().equals(requestOpRevision)) {
            throw new BusAccessException("version_incompatible", "operation_revision_mismatch", null, 409, null, false,
                "operation_revision mismatch");
        }
        if (!descriptor.getDescriptorSha256().equals(descSha)
                || (requestDescriptorSha != null && !descriptor.getDescriptorSha256().equals(requestDescriptorSha))) {
            throw new BusAccessException("version_incompatible", "descriptor_sha256_mismatch", null, 409, null, false,
                "descriptor_sha256 mismatch");
        }
        if (allowedToolRevisions != null && !allowedToolRevisions.contains(toolRev)) {
            throw new BusAccessException("version_incompatible", "tool_revision_not_allowed", null, 403, null, false,
                "tool_revision not allowed by policy: " + toolRev);
        }
        if (allowedProgramSha256s != null && !allowedProgramSha256s.contains(programSha)) {
            throw new BusAccessException("version_incompatible", "program_sha256_not_allowed", null, 403, null, false,
                "program_sha256 not allowed by policy");
        }

        Set<String> allowedObjects = toStringSet((List<?>) claims.get("allowed_objects"));
        Set<String> allowedMetrics = toStringSet((List<?>) claims.get("allowed_metrics"));
        Set<String> allowedSources = toStringSet((List<?>) claims.get("allowed_data_sources"));
        String sgDevId = (String) cleanParams.get("sg_dev_id");
        String measType = (String) cleanParams.get("meas_type");
        String dataSourceId = (String) cleanParams.get("data_source_id");
        if (!allowedObjects.contains(sgDevId)) {
            throw new BusAccessException("rejected", "object_not_authorized", null, 403, null, false,
                "sg_dev_id outside delegation scope");
        }
        if (!allowedMetrics.contains(measType)) {
            throw new BusAccessException("rejected", "metric_not_authorized", null, 403, null, false,
                "meas_type outside delegation scope");
        }
        if (!allowedSources.contains(dataSourceId)) {
            throw new BusAccessException("rejected", "data_source_not_authorized", null, 403, null, false,
                "data_source_id outside delegation scope");
        }

        long winStart = requireClaimInt64(claims, "window_start_ms");
        long winEnd = requireClaimInt64(claims, "window_end_ms");
        long reqStart = ((Long) cleanParams.get("start_time_ms")).longValue();
        long reqEnd = ((Long) cleanParams.get("end_time_ms")).longValue();
        if (reqStart < winStart || reqEnd > winEnd) {
            throw new BusAccessException("rejected", "window_not_authorized", null, 403, null, false,
                "Time window outside delegation scope");
        }

        long deadlineEpochMs = requireClaimInt64(claims, "deadline_epoch_ms");
        if (System.currentTimeMillis() >= deadlineEpochMs) {
            throw new BusAccessException("rejected", "delegation_expired", null, 403, null, false,
                "Delegation token expired");
        }
        int maxCalls = (int) requireClaimInt64(claims, "max_calls");
        int maxRespBytes = (int) requireClaimInt64(claims, "max_response_bytes");
        if (maxCalls < 1 || maxRespBytes < 1) {
            throw new BusAccessException("rejected", "invalid_delegation_budget", null, 403, null, false,
                "Delegation budget limits must be positive");
        }

        VerifiedDelegation verified = new VerifiedDelegation(
            delegationId, parentExecId, userId, toolId, toolRev, programSha,
            deadlineEpochMs, maxCalls, Math.min(OperationDescriptor.HARD_MAX_RESPONSE_BYTES, maxRespBytes));
        checkNotRevoked(verified);
        return verified;
    }

    public synchronized BudgetReservation reserveAfterDequeue(VerifiedDelegation verified) {
        checkNotRevoked(verified);
        if (System.currentTimeMillis() >= verified.deadlineEpochMs) {
            throw new BusAccessException("timeout", "delegation_expired_in_queue", null, 504, null, false,
                "Delegation expired while queued");
        }
        int used = budgetUsedByParent.getOrDefault(verified.parentExecutionId, Integer.valueOf(0)).intValue();
        if (used >= verified.maxCalls) {
            throw new BusAccessException("rejected", "budget_exhausted", null, 429, null, false,
                "Shared parent execution budget exhausted");
        }
        int nextUsed = used + 1;
        budgetUsedByParent.put(verified.parentExecutionId, Integer.valueOf(nextUsed));
        return new BudgetReservation(nextUsed, verified.maxCalls);
    }

    public synchronized void revoke(String targetId) throws IOException {
        if (targetId == null || targetId.isEmpty()) {
            throw new IllegalArgumentException("targetId required");
        }
        revokedIds.add(targetId);
        if (revocationFile != null) {
            Map<String, Object> doc = new LinkedHashMap<String, Object>();
            doc.put("revoked_ids", new java.util.ArrayList<String>(revokedIds));
            Files.write(revocationFile, JsonCodec.toJson(doc).getBytes(StandardCharsets.UTF_8));
        }
    }

    @SuppressWarnings("unchecked")
    private synchronized void checkNotRevoked(VerifiedDelegation verified) {
        Set<String> fileRevoked = Collections.emptySet();
        if (revocationFile != null && Files.exists(revocationFile)) {
            try {
                Map<String, Object> doc = JsonCodec.parseObject(
                    new String(Files.readAllBytes(revocationFile), StandardCharsets.UTF_8));
                Object listObj = doc.get("revoked_ids");
                if (listObj instanceof List) {
                    fileRevoked = toStringSet((List<?>) listObj);
                }
            } catch (IOException | RuntimeException e) {
                throw new BusAccessException("rejected", "revocation_store_unreadable", null, 503, null, false,
                    "Revocation store unreadable; failing closed");
            }
        }
        if (revokedIds.contains(verified.delegationId)
                || revokedIds.contains(verified.parentExecutionId)
                || fileRevoked.contains(verified.delegationId)
                || fileRevoked.contains(verified.parentExecutionId)) {
            throw new BusAccessException("rejected", "delegation_revoked", null, 403, null, false,
                "Delegation or parent execution was revoked");
        }
    }

    private byte[] hmacSha256(byte[] data) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret, "HmacSHA256"));
            return mac.doFinal(data);
        } catch (Exception e) {
            throw new IllegalStateException("HmacSHA256 failure", e);
        }
    }

    private static String requireClaimString(Map<String, Object> claims, String key) {
        Object val = claims.get(key);
        if (!(val instanceof String) || ((String) val).isEmpty()) {
            throw new BusAccessException("rejected", "invalid_delegation_claim", null, 403, null, false,
                "Missing delegation string claim: " + key);
        }
        return (String) val;
    }

    private static long requireClaimInt64(Map<String, Object> claims, String key) {
        Object val = claims.get(key);
        if (val instanceof JsonCodec.JsonNumber) {
            try {
                return ((JsonCodec.JsonNumber) val).toLongExact();
            } catch (IllegalArgumentException e) {
                throw new BusAccessException("rejected", "invalid_delegation_claim", null, 403, null, false,
                    "Invalid int64 claim: " + key);
            }
        }
        throw new BusAccessException("rejected", "invalid_delegation_claim", null, 403, null, false,
            "Missing int64 claim: " + key);
    }

    private static Set<String> toStringSet(List<?> list) {
        if (list == null) {
            return Collections.emptySet();
        }
        Set<String> out = new HashSet<String>();
        for (Object item : list) {
            if (item instanceof String) {
                out.add((String) item);
            }
        }
        return out;
    }
}
