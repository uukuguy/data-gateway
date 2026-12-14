package com.sgai.busaccess.service;

import com.sgai.busaccess.JsonCodec;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.LinkedHashMap;
import java.util.Map;

/** Append-only JSONL audit logger excluding credentials, delegation secrets, and raw business payloads. */
public final class AuditLogger {
    private final Path logPath;

    public AuditLogger(Path logPath) throws IOException {
        this.logPath = logPath;
        if (logPath != null && logPath.getParent() != null) {
            Files.createDirectories(logPath.getParent());
        }
    }

    public synchronized void record(
            String callId,
            String delegationId,
            String parentExecutionId,
            String operationId,
            String operationRevision,
            String descriptorSha256,
            Map<String, Object> sanitizedParams,
            long queueMs,
            long sourceMs,
            long totalMs,
            int sourceCalls,
            int budgetUsed,
            int budgetLimit,
            String status,
            String completeness,
            String errorCategory) {
        if (logPath == null) {
            return;
        }
        Map<String, Object> entry = new LinkedHashMap<String, Object>();
        entry.put("timestamp_ms", Long.valueOf(System.currentTimeMillis()));
        entry.put("call_id", callId);
        entry.put("delegation_id", delegationId);
        entry.put("parent_execution_id", parentExecutionId);
        entry.put("operation_id", operationId);
        entry.put("operation_revision", operationRevision);
        entry.put("descriptor_sha256", descriptorSha256);
        entry.put("sanitized_params", sanitizedParams);
        entry.put("queue_ms", Long.valueOf(queueMs));
        entry.put("source_ms", Long.valueOf(sourceMs));
        entry.put("total_ms", Long.valueOf(totalMs));
        entry.put("source_calls", Integer.valueOf(sourceCalls));
        entry.put("budget_used", Integer.valueOf(budgetUsed));
        entry.put("budget_limit", Integer.valueOf(budgetLimit));
        entry.put("status", status);
        entry.put("completeness", completeness);
        entry.put("error_category", errorCategory);
        String line = JsonCodec.toJson(entry) + "\n";
        try {
            Files.write(
                logPath,
                line.getBytes(StandardCharsets.UTF_8),
                StandardOpenOption.CREATE,
                StandardOpenOption.WRITE,
                StandardOpenOption.APPEND);
        } catch (IOException ignored) {
            // Audit log write failure should not synthesize business payloads.
        }
    }
}
