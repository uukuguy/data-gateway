package com.sgai.busaccess;

/** Typed exception carrying P10 wire error category, code, source code, and retryability. */
public final class BusAccessException extends RuntimeException {
    private final String category;
    private final String code;
    private final String sourceCode;
    private final int httpStatus;
    private final String callId;
    private final boolean retryable;

    public BusAccessException(
            String category,
            String code,
            String sourceCode,
            int httpStatus,
            String callId,
            boolean retryable,
            String message) {
        super(message != null ? message : code);
        this.category = category;
        this.code = code;
        this.sourceCode = sourceCode;
        this.httpStatus = httpStatus;
        this.callId = callId;
        this.retryable = retryable;
    }

    public BusAccessException(String category, String code, String message) {
        this(category, code, null, 0, null, false, message);
    }

    public String getCategory() {
        return category;
    }

    public String getCode() {
        return code;
    }

    public String getSourceCode() {
        return sourceCode;
    }

    public int getHttpStatus() {
        return httpStatus;
    }

    public String getCallId() {
        return callId;
    }

    public boolean isRetryable() {
        return retryable;
    }
}
