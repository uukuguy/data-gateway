package com.sgai.busaccess.service;

import com.sgai.busaccess.BusAccessException;
import com.sgai.busaccess.JsonCodec;
import com.sgai.busaccess.OperationDescriptor;
import com.sgai.busaccess.TypedValue;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import com.sun.net.httpserver.HttpServer;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;

/** Standalone JDK 8 HTTP access service enforcing delegation, queuing, budgets, and response limits. */
public final class BusAccessServer {
    private final OperationDescriptor descriptor;
    private final SourceInvoker sourceInvoker;
    private final DelegationVerifier delegationVerifier;
    private final AuditLogger auditLogger;
    private final byte[] serviceToken;
    private final byte[] adminToken;
    private final String mode;
    private final Semaphore concurrencyGate;
    private final HttpServer server;

    public BusAccessServer(
            String bindHost,
            int port,
            String mode,
            OperationDescriptor descriptor,
            SourceInvoker sourceInvoker,
            DelegationVerifier delegationVerifier,
            AuditLogger auditLogger,
            String serviceToken,
            String adminToken,
            int maxConcurrency) throws IOException {
        this.mode = mode;
        this.descriptor = descriptor;
        this.sourceInvoker = sourceInvoker;
        this.delegationVerifier = delegationVerifier;
        this.auditLogger = auditLogger;
        this.serviceToken = serviceToken.getBytes(StandardCharsets.UTF_8);
        this.adminToken = adminToken.getBytes(StandardCharsets.UTF_8);
        this.concurrencyGate = new Semaphore(Math.max(1, maxConcurrency), true);
        this.server = HttpServer.create(new InetSocketAddress(bindHost, port), 64);
        this.server.setExecutor(Executors.newCachedThreadPool());
        registerRoutes();
    }

    public int getPort() {
        return server.getAddress().getPort();
    }

    public void start() {
        server.start();
    }

    public void stop() {
        server.stop(0);
    }

    private void registerRoutes() {
        server.createContext("/v1/health", new HttpHandler() {
            @Override
            public void handle(HttpExchange exchange) throws IOException {
                if (!"GET".equals(exchange.getRequestMethod())) {
                    sendJson(exchange, 405, errorEnvelope(null, "rejected", "method_not_allowed", null, false, "GET required"));
                    return;
                }
                Map<String, Object> body = new LinkedHashMap<String, Object>();
                body.put("status", "ready");
                body.put("mode", mode);
                body.put("operation_id", descriptor.getOperationId());
                body.put("operation_revision", descriptor.getRevision());
                body.put("descriptor_sha256", descriptor.getDescriptorSha256());
                sendJson(exchange, 200, body);
            }
        });

        server.createContext("/v1/capabilities", new HttpHandler() {
            @Override
            public void handle(HttpExchange exchange) throws IOException {
                if (!"GET".equals(exchange.getRequestMethod())) {
                    sendJson(exchange, 405, errorEnvelope(null, "rejected", "method_not_allowed", null, false, "GET required"));
                    return;
                }
                if (!isAuthorized(exchange, serviceToken)) {
                    sendJson(exchange, 401, errorEnvelope(null, "rejected", "unauthorized", null, false, "Invalid service token"));
                    return;
                }
                Map<String, Object> body = new LinkedHashMap<String, Object>();
                body.put("execution_mode", "remote");
                body.put("operation_id", descriptor.getOperationId());
                body.put("revision", descriptor.getRevision());
                body.put("descriptor_sha256", descriptor.getDescriptorSha256());
                body.put("descriptor", descriptor.toRawMap());
                sendJson(exchange, 200, body);
            }
        });

        server.createContext("/v1/invoke", new HttpHandler() {
            @Override
            public void handle(HttpExchange exchange) throws IOException {
                handleInvoke(exchange);
            }
        });

        server.createContext("/v1/admin/revoke", new HttpHandler() {
            @Override
            @SuppressWarnings("unchecked")
            public void handle(HttpExchange exchange) throws IOException {
                if (!"POST".equals(exchange.getRequestMethod())) {
                    sendJson(exchange, 405, errorEnvelope(null, "rejected", "method_not_allowed", null, false, "POST required"));
                    return;
                }
                if (!isAuthorized(exchange, adminToken)) {
                    sendJson(exchange, 401, errorEnvelope(null, "rejected", "unauthorized", null, false, "Invalid admin token"));
                    return;
                }
                byte[] reqBytes = readBoundedRequest(exchange.getRequestBody(), OperationDescriptor.HARD_MAX_REQUEST_BYTES);
                if (reqBytes == null) {
                    sendJson(exchange, 413, errorEnvelope(null, "invalid_argument", "request_limit_exceeded", null, false, "Request too large"));
                    return;
                }
                Map<String, Object> body = JsonCodec.parseObject(new String(reqBytes, StandardCharsets.UTF_8));
                String targetId = (String) body.get("target_id");
                delegationVerifier.revoke(targetId);
                Map<String, Object> resp = new LinkedHashMap<String, Object>();
                resp.put("ok", Boolean.TRUE);
                resp.put("revoked_id", targetId);
                sendJson(exchange, 200, resp);
            }
        });

        server.createContext("/v1/mock/stats", new HttpHandler() {
            @Override
            public void handle(HttpExchange exchange) throws IOException {
                if (!"GET".equals(exchange.getRequestMethod())) {
                    sendJson(exchange, 405, errorEnvelope(null, "rejected", "method_not_allowed", null, false, "GET required"));
                    return;
                }
                if (!"mock".equals(mode)) {
                    sendJson(exchange, 404, errorEnvelope(null, "rejected", "not_found", null, false, "Not in mock mode"));
                    return;
                }
                if (!isAuthorized(exchange, adminToken)) {
                    sendJson(exchange, 401, errorEnvelope(null, "rejected", "unauthorized", null, false, "Invalid admin token"));
                    return;
                }
                Map<String, Object> resp = new LinkedHashMap<String, Object>();
                resp.put("source_call_count", Integer.valueOf(sourceInvoker.sourceCallCount()));
                resp.put("wire_requests", sourceInvoker.recordedWireRequests());
                sendJson(exchange, 200, resp);
            }
        });

        server.createContext("/v1/mock/configure", new HttpHandler() {
            @Override
            public void handle(HttpExchange exchange) throws IOException {
                if (!"POST".equals(exchange.getRequestMethod())) {
                    sendJson(exchange, 405, errorEnvelope(null, "rejected", "method_not_allowed", null, false, "POST required"));
                    return;
                }
                if (!"mock".equals(mode)) {
                    sendJson(exchange, 404, errorEnvelope(null, "rejected", "not_found", null, false, "Not in mock mode"));
                    return;
                }
                if (!isAuthorized(exchange, adminToken)) {
                    sendJson(exchange, 401, errorEnvelope(null, "rejected", "unauthorized", null, false, "Invalid admin token"));
                    return;
                }
                byte[] reqBytes = readBoundedRequest(exchange.getRequestBody(), OperationDescriptor.HARD_MAX_REQUEST_BYTES);
                if (reqBytes == null) {
                    sendJson(exchange, 413, errorEnvelope(null, "invalid_argument", "request_limit_exceeded", null, false, "Request too large"));
                    return;
                }
                Map<String, Object> body = JsonCodec.parseObject(new String(reqBytes, StandardCharsets.UTF_8));
                sourceInvoker.configureMock(body);
                Map<String, Object> resp = new LinkedHashMap<String, Object>();
                resp.put("ok", Boolean.TRUE);
                sendJson(exchange, 200, resp);
            }
        });
    }

    @SuppressWarnings("unchecked")
    private void handleInvoke(HttpExchange exchange) throws IOException {
        long startNs = System.nanoTime();
        if (!"POST".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, errorEnvelope(null, "rejected", "method_not_allowed", null, false, "POST required"));
            return;
        }
        if (!isAuthorized(exchange, serviceToken)) {
            sendJson(exchange, 401, errorEnvelope(null, "rejected", "unauthorized", null, false, "Invalid service token"));
            return;
        }
        byte[] reqBytes = readBoundedRequest(exchange.getRequestBody(), descriptor.getMaxRequestBytes());
        if (reqBytes == null) {
            sendJson(exchange, 413, errorEnvelope(null, "invalid_argument", "request_limit_exceeded", null, false,
                "Request exceeds max_request_bytes"));
            return;
        }

        String callId = null;
        String delegationId = null;
        String parentExecId = null;
        Map<String, Object> sanitizedParams = new LinkedHashMap<String, Object>();
        long queueMs = 0L;
        long sourceMs = 0L;
        int sourceCalls = 0;
        int budgetUsed = 0;
        int budgetLimit = 0;
        boolean acquired = false;
        try {
            Map<String, Object> req = JsonCodec.parseObject(new String(reqBytes, StandardCharsets.UTF_8));
            callId = asNullableString(req.get("call_id"));
            parentExecId = asNullableString(req.get("parent_execution_id"));
            String delegationToken = asNullableString(req.get("delegation_token"));
            String reqOpId = asNullableString(req.get("operation_id"));
            String reqOpRev = asNullableString(req.get("operation_revision"));
            String reqDescSha = asNullableString(req.get("descriptor_sha256"));
            long remainingMs = req.get("remaining_deadline_ms") instanceof JsonCodec.JsonNumber
                ? ((JsonCodec.JsonNumber) req.get("remaining_deadline_ms")).toLongExact()
                : 0L;
            if (callId == null || callId.isEmpty()) {
                throw new BusAccessException("invalid_argument", "missing_call_id", null, 400, null, false,
                    "call_id is required");
            }
            if (remainingMs <= 0) {
                throw new BusAccessException("timeout", "deadline_exceeded", null, 504, callId, false,
                    "remaining_deadline_ms must be positive");
            }

            Map<String, Object> rawParams = (Map<String, Object>) req.get("params");
            Map<String, Object> cleanParams = descriptor.validateParams(rawParams);
            sanitizedParams = summarizeParams(cleanParams);

            DelegationVerifier.VerifiedDelegation verified = delegationVerifier.verifyPreQueue(
                delegationToken, parentExecId, reqOpId, reqOpRev, reqDescSha, cleanParams);
            delegationId = verified.delegationId;
            budgetLimit = verified.maxCalls;

            long waitCapMs = Math.min(remainingMs, Math.max(1L, verified.deadlineEpochMs - System.currentTimeMillis()));
            long queueStartNs = System.nanoTime();
            try {
                acquired = concurrencyGate.tryAcquire(waitCapMs, TimeUnit.MILLISECONDS);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                throw new BusAccessException("timeout", "queue_interrupted", null, 504, callId, false,
                    "Interrupted waiting in execution queue");
            }
            queueMs = (System.nanoTime() - queueStartNs) / 1_000_000L;
            if (!acquired) {
                throw new BusAccessException("timeout", "queue_timeout", null, 504, callId, false,
                    "Timed out waiting for execution slot");
            }

            // Post-dequeue, pre-source re-check of revocation, deadline, and atomic budget reservation.
            DelegationVerifier.BudgetReservation reservation = delegationVerifier.reserveAfterDequeue(verified);
            budgetUsed = reservation.used;
            budgetLimit = reservation.limit;

            long effectiveRemainingMs = Math.min(
                remainingMs - queueMs,
                verified.deadlineEpochMs - System.currentTimeMillis());
            if (effectiveRemainingMs <= 0) {
                throw new BusAccessException("timeout", "deadline_exceeded", null, 504, callId, false,
                    "Deadline elapsed before source call");
            }

            Map<String, Object> wireRequest = descriptor.buildWireRequest(cleanParams);
            long srcStartNs = System.nanoTime();
            sourceCalls = 1;
            SourceInvoker.SourceCallResult result = sourceInvoker.invoke(
                descriptor, cleanParams, wireRequest, effectiveRemainingMs);
            sourceMs = (System.nanoTime() - srcStartNs) / 1_000_000L;

            long totalMs = (System.nanoTime() - startNs) / 1_000_000L;
            int maxRespBytes = Math.min(descriptor.getMaxResponseBytes(), verified.maxResponseBytes);
            Map<String, Object> envelope = buildSuccessEnvelope(
                callId, result, queueMs, sourceMs, totalMs, sourceCalls, budgetUsed, budgetLimit);
            byte[] encoded = serializeEnvelopeWithOptionalMockSize(envelope, result.exactEnvelopeBytesTarget);
            if (encoded.length > maxRespBytes) {
                auditLogger.record(
                    callId, delegationId, parentExecId, descriptor.getOperationId(), descriptor.getRevision(),
                    descriptor.getDescriptorSha256(), sanitizedParams, queueMs, sourceMs, totalMs,
                    sourceCalls, budgetUsed, budgetLimit, "failed", "unknown", "source_response_limit");
                sendJson(exchange, 502, errorEnvelope(
                    callId, "source_response_limit", "source_response_limit", null, false,
                    "Response size " + encoded.length + " exceeds limit " + maxRespBytes));
                return;
            }

            auditLogger.record(
                callId, delegationId, parentExecId, descriptor.getOperationId(), descriptor.getRevision(),
                descriptor.getDescriptorSha256(), sanitizedParams, queueMs, sourceMs, totalMs,
                sourceCalls, budgetUsed, budgetLimit, result.sourceStatus, result.completeness, null);
            sendRawJson(exchange, 200, encoded);
        } catch (SourceInvoker.DisconnectAfterSendException disc) {
            long totalMs = (System.nanoTime() - startNs) / 1_000_000L;
            auditLogger.record(
                callId, delegationId, parentExecId, descriptor.getOperationId(), descriptor.getRevision(),
                descriptor.getDescriptorSha256(), sanitizedParams, queueMs, sourceMs, totalMs,
                sourceCalls, budgetUsed, budgetLimit, "execution_unknown", "unknown", "execution_unknown");
            // Drop socket abruptly without HTTP body to simulate mid-flight connection loss.
            exchange.close();
        } catch (BusAccessException err) {
            long totalMs = (System.nanoTime() - startNs) / 1_000_000L;
            auditLogger.record(
                callId, delegationId, parentExecId, descriptor.getOperationId(), descriptor.getRevision(),
                descriptor.getDescriptorSha256(), sanitizedParams, queueMs, sourceMs, totalMs,
                sourceCalls, budgetUsed, budgetLimit, "failed", "unknown", err.getCategory());
            int httpStatus = err.getHttpStatus() > 0 ? err.getHttpStatus() : 400;
            sendJson(exchange, httpStatus, errorEnvelope(
                callId, err.getCategory(), err.getCode(), err.getSourceCode(), err.isRetryable(), err.getMessage()));
        } catch (RuntimeException err) {
            long totalMs = (System.nanoTime() - startNs) / 1_000_000L;
            auditLogger.record(
                callId, delegationId, parentExecId, descriptor.getOperationId(), descriptor.getRevision(),
                descriptor.getDescriptorSha256(), sanitizedParams, queueMs, sourceMs, totalMs,
                sourceCalls, budgetUsed, budgetLimit, "failed", "unknown", "invalid_argument");
            sendJson(exchange, 400, errorEnvelope(
                callId, "invalid_argument", "bad_request", null, false, "Malformed request"));
        } finally {
            if (acquired) {
                concurrencyGate.release();
            }
        }
    }

    private Map<String, Object> buildSuccessEnvelope(
            String callId,
            SourceInvoker.SourceCallResult result,
            long queueMs,
            long sourceMs,
            long totalMs,
            int sourceCalls,
            int budgetUsed,
            int budgetLimit) {
        Map<String, Object> envelope = new LinkedHashMap<String, Object>();
        envelope.put("ok", Boolean.TRUE);
        envelope.put("call_id", callId);
        envelope.put("operation_id", descriptor.getOperationId());
        envelope.put("operation_revision", descriptor.getRevision());
        envelope.put("execution_mode", "remote");
        envelope.put("source_status", result.sourceStatus);
        envelope.put("completeness", result.completeness);
        envelope.put("completeness_reason", result.completenessReason);
        envelope.put("evidence_ref", result.evidenceRef);
        Map<String, Object> usage = new LinkedHashMap<String, Object>();
        usage.put("source_calls", Integer.valueOf(sourceCalls));
        usage.put("budget_used", Integer.valueOf(budgetUsed));
        usage.put("budget_limit", Integer.valueOf(budgetLimit));
        usage.put("queue_ms", Long.valueOf(queueMs));
        usage.put("source_ms", Long.valueOf(sourceMs));
        usage.put("total_ms", Long.valueOf(totalMs));
        envelope.put("usage", usage);
        envelope.put("payload", result.payload.toWireJson());
        return envelope;
    }

    private byte[] serializeEnvelopeWithOptionalMockSize(Map<String, Object> envelope, int exactTarget) {
        byte[] initial = JsonCodec.toJson(envelope).getBytes(StandardCharsets.UTF_8);
        if (!"mock".equals(mode) || exactTarget <= 0 || initial.length == exactTarget) {
            return initial;
        }
        // Adjust mock utf8_pad entry so final wire JSON equals exactTarget bytes down to 1 byte.
        TypedValue payload = TypedValue.fromWireJson(envelope.get("payload"));
        List<TypedValue.TypedMapEntry> entries = new ArrayList<TypedValue.TypedMapEntry>(payload.asMapEntries());
        int padIdx = -1;
        String basePad = "";
        for (int i = 0; i < entries.size(); i++) {
            if ("utf8_pad".equals(entries.get(i).key().toHostValue())) {
                padIdx = i;
                basePad = (String) entries.get(i).value().toHostValue();
                break;
            }
        }
        if (padIdx >= 0) {
            int delta = exactTarget - initial.length;
            String adjusted;
            if (delta > 0) {
                StringBuilder sb = new StringBuilder(basePad);
                for (int i = 0; i < delta; i++) {
                    sb.append('a');
                }
                adjusted = sb.toString();
            } else {
                byte[] baseBytes = basePad.getBytes(StandardCharsets.UTF_8);
                int cutBytes = baseBytes.length + delta;
                // Trim by characters safely while keeping valid UTF-8, then pad ASCII 'a' if needed.
                StringBuilder sb = new StringBuilder();
                int usedBytes = 0;
                for (int i = 0; i < basePad.length(); i++) {
                    String ch = basePad.substring(i, i + 1);
                    int bLen = ch.getBytes(StandardCharsets.UTF_8).length;
                    if (usedBytes + bLen > cutBytes) {
                        break;
                    }
                    sb.append(ch);
                    usedBytes += bLen;
                }
                while (usedBytes < cutBytes) {
                    sb.append('a');
                    usedBytes += 1;
                }
                adjusted = sb.toString();
            }
            entries.set(padIdx, new TypedValue.TypedMapEntry(
                TypedValue.ofString("utf8_pad"), TypedValue.ofString(adjusted)));
            envelope.put("payload", TypedValue.ofMapEntries(entries).toWireJson());
            return JsonCodec.toJson(envelope).getBytes(StandardCharsets.UTF_8);
        }
        return initial;
    }

    private static Map<String, Object> summarizeParams(Map<String, Object> cleanParams) {
        Map<String, Object> summary = new LinkedHashMap<String, Object>();
        summary.put("object_count", Integer.valueOf(1));
        summary.put("data_type", cleanParams.get("data_type"));
        summary.put("interval", cleanParams.get("interval"));
        summary.put("time_space", cleanParams.get("time_space"));
        long startMs = ((Long) cleanParams.get("start_time_ms")).longValue();
        long endMs = ((Long) cleanParams.get("end_time_ms")).longValue();
        summary.put("window_ms", Long.valueOf(endMs - startMs));
        return summary;
    }

    private boolean isAuthorized(HttpExchange exchange, byte[] expectedToken) {
        String auth = exchange.getRequestHeaders().getFirst("Authorization");
        if (auth == null || !auth.startsWith("Bearer ")) {
            return false;
        }
        byte[] actual = auth.substring("Bearer ".length()).getBytes(StandardCharsets.UTF_8);
        return MessageDigest.isEqual(expectedToken, actual);
    }

    private static byte[] readBoundedRequest(InputStream in, int maxBytes) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        int total = 0;
        while (true) {
            int n = in.read(chunk);
            if (n < 0) {
                break;
            }
            total += n;
            if (total > maxBytes) {
                return null;
            }
            buf.write(chunk, 0, n);
        }
        return buf.toByteArray();
    }

    private static Map<String, Object> errorEnvelope(
            String callId,
            String category,
            String code,
            String sourceCode,
            boolean retryable,
            String message) {
        Map<String, Object> err = new LinkedHashMap<String, Object>();
        err.put("category", category);
        err.put("code", code);
        err.put("source_code", sourceCode);
        err.put("retryable", Boolean.valueOf(retryable));
        err.put("message", message);
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        out.put("ok", Boolean.FALSE);
        out.put("call_id", callId);
        out.put("error", err);
        return out;
    }

    private static void sendJson(HttpExchange exchange, int status, Map<String, Object> body) throws IOException {
        sendRawJson(exchange, status, JsonCodec.toJson(body).getBytes(StandardCharsets.UTF_8));
    }

    private static void sendRawJson(HttpExchange exchange, int status, byte[] bytes) throws IOException {
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }

    private static String asNullableString(Object val) {
        return val instanceof String ? (String) val : null;
    }

    public static void main(String[] args) throws Exception {
        Map<String, String> opts = parseArgs(args);
        String bind = opts.getOrDefault("--bind", "127.0.0.1");
        int port = Integer.parseInt(opts.getOrDefault("--port", "0"));
        String portFile = opts.get("--port-file");
        String mode = opts.getOrDefault("--mode", "mock");
        Path descriptorPath = Paths.get(requireOpt(opts, "--descriptor"));
        String fixturesOpt = opts.get("--fixtures");
        Path fixturesDir = fixturesOpt != null ? Paths.get(fixturesOpt) : null;
        String serviceToken = readSecretOpt(opts, "--service-token", "--service-token-file");
        String adminToken = readSecretOpt(opts, "--admin-token", "--admin-token-file");
        String delegationSecret = readSecretOpt(opts, "--delegation-secret", "--delegation-secret-file");
        Path revocationFile = opts.containsKey("--revocation-file") ? Paths.get(opts.get("--revocation-file")) : null;
        Path policyFile = opts.containsKey("--policy-file") ? Paths.get(opts.get("--policy-file")) : null;
        Path auditLog = opts.containsKey("--audit-log") ? Paths.get(opts.get("--audit-log")) : null;
        int maxConcurrency = Integer.parseInt(opts.getOrDefault("--max-concurrency", "4"));

        OperationDescriptor descriptor = OperationDescriptor.fromFile(descriptorPath);
        SourceInvoker invoker;
        if ("mock".equals(mode)) {
            invoker = new SourceInvoker.MockSourceInvoker(descriptor, fixturesDir);
        } else if ("sdk".equals(mode)) {
            invoker = new SourceInvoker.ReflectionSdkInvoker();
        } else {
            throw new IllegalArgumentException("Unsupported --mode: " + mode);
        }

        DelegationVerifier verifier = new DelegationVerifier(delegationSecret, descriptor, revocationFile, policyFile);
        AuditLogger logger = new AuditLogger(auditLog);
        BusAccessServer app = new BusAccessServer(
            bind, port, mode, descriptor, invoker, verifier, logger, serviceToken, adminToken, maxConcurrency);
        app.start();
        if (portFile != null) {
            Files.write(Paths.get(portFile), String.valueOf(app.getPort()).getBytes(StandardCharsets.UTF_8));
        }
        System.out.println("BUS_ACCESS_SERVER_READY " + bind + ":" + app.getPort());
        System.out.flush();
    }

    private static Map<String, String> parseArgs(String[] args) {
        Map<String, String> map = new LinkedHashMap<String, String>();
        for (int i = 0; i < args.length; i++) {
            if (args[i].startsWith("--")) {
                if (i + 1 >= args.length) {
                    throw new IllegalArgumentException("Missing value for " + args[i]);
                }
                map.put(args[i], args[++i]);
            }
        }
        return map;
    }

    private static String requireOpt(Map<String, String> opts, String key) {
        String val = opts.get(key);
        if (val == null || val.isEmpty()) {
            throw new IllegalArgumentException("Missing required option: " + key);
        }
        return val;
    }

    private static String readSecretOpt(Map<String, String> opts, String directKey, String fileKey) throws IOException {
        if (opts.containsKey(fileKey)) {
            return new String(Files.readAllBytes(Paths.get(opts.get(fileKey))), StandardCharsets.UTF_8).trim();
        }
        return requireOpt(opts, directKey);
    }
}
