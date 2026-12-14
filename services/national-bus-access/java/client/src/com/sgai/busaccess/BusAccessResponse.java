package com.sgai.busaccess;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** Immutable response returned by BusAccessClient for remote and replay calls. */
public final class BusAccessResponse {
    private final String callId;
    private final String operationId;
    private final String operationRevision;
    private final String executionMode;
    private final String sourceStatus;
    private final String completeness;
    private final String completenessReason;
    private final TypedValue payload;
    private final String evidenceRef;
    private final Map<String, Object> usage;
    private final int rawWireBytes;

    public BusAccessResponse(
            String callId,
            String operationId,
            String operationRevision,
            String executionMode,
            String sourceStatus,
            String completeness,
            String completenessReason,
            TypedValue payload,
            String evidenceRef,
            Map<String, Object> usage,
            int rawWireBytes) {
        this.callId = callId;
        this.operationId = operationId;
        this.operationRevision = operationRevision;
        this.executionMode = executionMode;
        this.sourceStatus = sourceStatus;
        this.completeness = completeness;
        this.completenessReason = completenessReason;
        this.payload = payload;
        this.evidenceRef = evidenceRef;
        this.usage = Collections.unmodifiableMap(new LinkedHashMap<String, Object>(usage));
        this.rawWireBytes = rawWireBytes;
    }

    public String getCallId() { return callId; }
    public String getOperationId() { return operationId; }
    public String getOperationRevision() { return operationRevision; }
    public String getExecutionMode() { return executionMode; }
    public String getSourceStatus() { return sourceStatus; }
    public String getCompleteness() { return completeness; }
    public String getCompletenessReason() { return completenessReason; }
    public TypedValue getPayload() { return payload; }
    public String getEvidenceRef() { return evidenceRef; }
    public Map<String, Object> getUsage() { return usage; }
    public int getRawWireBytes() { return rawWireBytes; }
}
