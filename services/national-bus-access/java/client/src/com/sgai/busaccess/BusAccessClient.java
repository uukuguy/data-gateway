package com.sgai.busaccess;

import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Map;

/** Pure JDK 8 client supporting remote BusAccessServer invocation and zero-network replay. */
public final class BusAccessClient {
    private final String baseUrl;
    private final String serviceToken;
    private final OperationDescriptor descriptor;
    private final int maxResponseBytes;
    private final Path replayStorePath;

    private BusAccessClient(
            String baseUrl,
            String serviceToken,
            OperationDescriptor descriptor,
            int maxResponseBytes,
            Path replayStorePath) {
        this.baseUrl = baseUrl;
        this.serviceToken = serviceToken;
        this.descriptor = descriptor;
        this.maxResponseBytes = Math.min(OperationDescriptor.HARD_MAX_RESPONSE_BYTES,
            Math.min(maxResponseBytes, descriptor.getMaxResponseBytes()));
        this.replayStorePath = replayStorePath;
    }

    public static BusAccessClient remote(
            String baseUrl,
            String serviceToken,
            OperationDescriptor descriptor,
            int maxResponseBytes) {
        if (baseUrl == null || baseUrl.isEmpty()) {
            throw new IllegalArgumentException("baseUrl required");
        }
        if (serviceToken == null || serviceToken.isEmpty()) {
            throw new IllegalArgumentException("serviceToken required");
        }
        String normalized = baseUrl.endsWith("/") ? baseUrl.substring(0, baseUrl.length() - 1) : baseUrl;
        return new BusAccessClient(normalized, serviceToken, descriptor, maxResponseBytes, null);
    }

    public static BusAccessClient remote(String baseUrl, String serviceToken, OperationDescriptor descriptor) {
        return remote(baseUrl, serviceToken, descriptor, OperationDescriptor.HARD_MAX_RESPONSE_BYTES);
    }

    public static BusAccessClient replay(Path replayStorePath, OperationDescriptor descriptor) {
        if (replayStorePath == null) {
            throw new IllegalArgumentException("replayStorePath required");
        }
        return new BusAccessClient(null, null, descriptor, OperationDescriptor.HARD_MAX_RESPONSE_BYTES, replayStorePath);
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> fetchCapabilities() throws IOException {
        if (replayStorePath != null) {
            Map<String, Object> out = new LinkedHashMap<String, Object>();
            out.put("execution_mode", "replay");
            out.put("operation_id", descriptor.getOperationId());
            out.put("revision", descriptor.getRevision());
            out.put("descriptor_sha256", descriptor.getDescriptorSha256());
            return out;
        }
        HttpURLConnection conn = (HttpURLConnection) new URL(baseUrl + "/v1/capabilities").openConnection();
        conn.setRequestMethod("GET");
        conn.setConnectTimeout(5000);
        conn.setReadTimeout(5000);
        conn.setRequestProperty("Authorization", "Bearer " + serviceToken);
        int status = conn.getResponseCode();
        InputStream stream = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
        byte[] bytes = readBounded(stream, maxResponseBytes, null, status);
        Map<String, Object> envelope = JsonCodec.parseObject(new String(bytes, StandardCharsets.UTF_8));
        if (status != 200) {
            throw new BusAccessException("rejected", "capabilities_failed", null, status, null, false,
                "Capabilities request failed with HTTP " + status);
        }
        return envelope;
    }

    public BusAccessResponse invoke(
            String callId,
            String parentExecutionId,
            String delegationToken,
            long remainingDeadlineMs,
            Map<String, Object> params) {
        if (callId == null || callId.isEmpty()) {
            throw new BusAccessException("invalid_argument", "missing_call_id", "call_id is required");
        }
        Map<String, Object> cleanParams = descriptor.validateParams(params);
        if (remainingDeadlineMs <= 0) {
            throw new BusAccessException("timeout", "deadline_exceeded", null, 0, callId, false,
                "remaining_deadline_ms must be positive");
        }
        if (replayStorePath != null) {
            return invokeReplay(callId, cleanParams);
        }
        return invokeRemote(callId, parentExecutionId, delegationToken, remainingDeadlineMs, cleanParams);
    }

    @SuppressWarnings("unchecked")
    private BusAccessResponse invokeReplay(String callId, Map<String, Object> cleanParams) {
        try {
            String storeText = new String(Files.readAllBytes(replayStorePath), StandardCharsets.UTF_8);
            Map<String, Object> store = JsonCodec.parseObject(storeText);
            String storeSha = (String) store.get("descriptor_sha256");
            if (!descriptor.getDescriptorSha256().equals(storeSha)) {
                throw new BusAccessException("version_incompatible", "replay_descriptor_mismatch",
                    null, 0, callId, false, "Replay store descriptor_sha256 mismatch");
            }
            Map<String, Object> entries = (Map<String, Object>) store.get("entries");
            String key = descriptor.replayKey(cleanParams);
            if (entries == null || !entries.containsKey(key)) {
                throw new BusAccessException("replay_miss", "replay_miss", null, 0, callId, false,
                    "No replay entry for digest " + key);
            }
            Map<String, Object> entry = (Map<String, Object>) entries.get(key);
            String kind = (String) entry.get("kind");
            if ("error".equals(kind)) {
                Map<String, Object> err = (Map<String, Object>) entry.get("error");
                throw toException(err, 0, callId);
            }
            Map<String, Object> resp = (Map<String, Object>) entry.get("response");
            TypedValue payload = TypedValue.fromWireJson(resp.get("payload"));
            return new BusAccessResponse(
                callId,
                (String) resp.get("operation_id"),
                (String) resp.get("operation_revision"),
                "replay",
                (String) resp.get("source_status"),
                (String) resp.get("completeness"),
                (String) resp.get("completeness_reason"),
                payload,
                (String) resp.get("evidence_ref"),
                (Map<String, Object>) resp.get("usage"),
                0);
        } catch (BusAccessException e) {
            throw e;
        } catch (IOException e) {
            throw new BusAccessException("replay_miss", "replay_store_unreadable", null, 0, callId, false,
                e.getMessage());
        }
    }

    @SuppressWarnings("unchecked")
    private BusAccessResponse invokeRemote(
            String callId,
            String parentExecutionId,
            String delegationToken,
            long remainingDeadlineMs,
            Map<String, Object> cleanParams) {
        Map<String, Object> req = new LinkedHashMap<String, Object>();
        req.put("call_id", callId);
        req.put("parent_execution_id", parentExecutionId);
        req.put("delegation_token", delegationToken);
        req.put("operation_id", descriptor.getOperationId());
        req.put("operation_revision", descriptor.getRevision());
        req.put("descriptor_sha256", descriptor.getDescriptorSha256());
        req.put("remaining_deadline_ms", Long.valueOf(remainingDeadlineMs));
        req.put("params", cleanParams);

        byte[] reqBytes = JsonCodec.toJson(req).getBytes(StandardCharsets.UTF_8);
        if (reqBytes.length > descriptor.getMaxRequestBytes()) {
            throw new BusAccessException("invalid_argument", "request_limit_exceeded",
                null, 0, callId, false, "Request exceeds max_request_bytes");
        }

        HttpURLConnection conn = null;
        boolean requestSent = false;
        try {
            conn = (HttpURLConnection) new URL(baseUrl + "/v1/invoke").openConnection();
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            int timeoutMs = (int) Math.min(Integer.MAX_VALUE, Math.max(100L, remainingDeadlineMs));
            conn.setConnectTimeout(timeoutMs);
            conn.setReadTimeout(timeoutMs);
            conn.setRequestProperty("Authorization", "Bearer " + serviceToken);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            conn.setFixedLengthStreamingMode(reqBytes.length);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(reqBytes);
                out.flush();
            }
            requestSent = true;

            int status = conn.getResponseCode();
            InputStream stream = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            byte[] rawBytes = readBounded(stream, maxResponseBytes, callId, status);
            String bodyText = new String(rawBytes, StandardCharsets.UTF_8);
            Map<String, Object> envelope;
            try {
                envelope = JsonCodec.parseObject(bodyText);
            } catch (RuntimeException parseErr) {
                throw new BusAccessException("execution_unknown", "malformed_response",
                    null, status, callId, false, "Malformed response JSON: " + parseErr.getMessage());
            }

            if (Boolean.TRUE.equals(envelope.get("ok"))) {
                TypedValue payload = TypedValue.fromWireJson(envelope.get("payload"));
                return new BusAccessResponse(
                    (String) envelope.get("call_id"),
                    (String) envelope.get("operation_id"),
                    (String) envelope.get("operation_revision"),
                    (String) envelope.get("execution_mode"),
                    (String) envelope.get("source_status"),
                    (String) envelope.get("completeness"),
                    (String) envelope.get("completeness_reason"),
                    payload,
                    (String) envelope.get("evidence_ref"),
                    (Map<String, Object>) envelope.get("usage"),
                    rawBytes.length);
            }
            Map<String, Object> err = (Map<String, Object>) envelope.get("error");
            if (err == null) {
                throw new BusAccessException("execution_unknown", "missing_error_body",
                    null, status, callId, false, "Error response missing error body");
            }
            throw toException(err, status, callId);
        } catch (BusAccessException e) {
            throw e;
        } catch (SocketTimeoutException e) {
            throw new BusAccessException("timeout", "request_timeout", null, 0, callId, false, e.getMessage());
        } catch (EOFException | SocketException e) {
            if (requestSent) {
                throw new BusAccessException("execution_unknown", "connection_lost_after_send",
                    null, 0, callId, false, e.getMessage());
            }
            throw new BusAccessException("rejected", "connection_failed", null, 0, callId, false, e.getMessage());
        } catch (IOException e) {
            if (requestSent) {
                throw new BusAccessException("execution_unknown", "transport_error_after_send",
                    null, 0, callId, false, e.getMessage());
            }
            throw new BusAccessException("rejected", "transport_error", null, 0, callId, false, e.getMessage());
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static byte[] readBounded(InputStream stream, int limit, String callId, int status) throws IOException {
        if (stream == null) {
            return new byte[0];
        }
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] chunk = new byte[8192];
        int total = 0;
        while (true) {
            int n = stream.read(chunk);
            if (n < 0) {
                break;
            }
            total += n;
            if (total > limit) {
                throw new BusAccessException("source_response_limit", "source_response_limit",
                    null, status, callId, false,
                    "Response exceeds limit of " + limit + " bytes");
            }
            buf.write(chunk, 0, n);
        }
        return buf.toByteArray();
    }

    private static BusAccessException toException(Map<String, Object> err, int status, String callId) {
        return new BusAccessException(
            (String) err.get("category"),
            (String) err.get("code"),
            (String) err.get("source_code"),
            status,
            callId,
            Boolean.TRUE.equals(err.get("retryable")),
            (String) err.get("message"));
    }
}
