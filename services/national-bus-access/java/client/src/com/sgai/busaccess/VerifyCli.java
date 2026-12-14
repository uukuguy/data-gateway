package com.sgai.busaccess;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Standalone CLI for P10.1/P10.2 isolated Java client verification against fixtures. */
public final class VerifyCli {

    private VerifyCli() {}

    @SuppressWarnings("unchecked")
    public static void main(String[] args) throws Exception {
        Map<String, String> opts = parseArgs(args);
        String mode = requireOpt(opts, "--mode");
        Path descriptorPath = Paths.get(requireOpt(opts, "--descriptor"));
        Path fixturePath = Paths.get(requireOpt(opts, "--fixture"));
        String caseName = opts.get("--case");
        String outputPath = opts.get("--output");

        OperationDescriptor descriptor = OperationDescriptor.fromFile(descriptorPath);
        Map<String, Object> fixtureRoot = JsonCodec.parseObject(
            new String(Files.readAllBytes(fixturePath), StandardCharsets.UTF_8));
        Map<String, Object> testCase = caseName != null
            ? (Map<String, Object>) ((Map<String, Object>) fixtureRoot.get("cases")).get(caseName)
            : fixtureRoot;
        if (testCase == null) {
            throw new IllegalArgumentException("Fixture case not found: " + caseName);
        }

        BusAccessClient client;
        if ("remote".equals(mode)) {
            String url = requireOpt(opts, "--url");
            String token = requireOpt(opts, "--token");
            int maxBytes = opts.containsKey("--max-response-bytes")
                ? Integer.parseInt(opts.get("--max-response-bytes"))
                : OperationDescriptor.HARD_MAX_RESPONSE_BYTES;
            client = BusAccessClient.remote(url, token, descriptor, maxBytes);
        } else if ("replay".equals(mode)) {
            Path store = Paths.get(requireOpt(opts, "--replay-store"));
            client = BusAccessClient.replay(store, descriptor);
        } else {
            throw new IllegalArgumentException("Unsupported --mode: " + mode);
        }

        String callId = opts.containsKey("--call-id") ? opts.get("--call-id") : "java-verify-" + System.nanoTime();
        String parentExecId = opts.containsKey("--parent-execution-id")
            ? opts.get("--parent-execution-id") : "java-parent-1";
        String delegation = opts.getOrDefault("--delegation", "");
        long deadlineMs = opts.containsKey("--deadline-ms")
            ? Long.parseLong(opts.get("--deadline-ms")) : 5000L;
        Map<String, Object> params = (Map<String, Object>) testCase.get("params");

        Map<String, Object> report = new LinkedHashMap<String, Object>();
        report.put("mode", mode);
        report.put("case_id", testCase.get("case_id"));
        report.put("operation_id", descriptor.getOperationId());
        report.put("operation_revision", descriptor.getRevision());

        List<String> diffs = new ArrayList<String>();
        try {
            BusAccessResponse resp = client.invoke(callId, parentExecId, delegation, deadlineMs, params);
            report.put("outcome", "response");
            report.put("execution_mode", resp.getExecutionMode());
            report.put("source_status", resp.getSourceStatus());
            report.put("completeness", resp.getCompleteness());
            report.put("completeness_reason", resp.getCompletenessReason());
            report.put("evidence_ref", resp.getEvidenceRef());
            report.put("usage", resp.getUsage());
            report.put("raw_wire_bytes", Long.valueOf(resp.getRawWireBytes()));
            report.put("payload_canonical_sha256",
                JsonCodec.sha256CanonicalHex(resp.getPayload().toWireJson()));
            report.put("payload", resp.getPayload().toWireJson());

            Map<String, Object> expected = (Map<String, Object>) testCase.get("expected_response");
            if (expected == null) {
                diffs.add("Expected error, but received response");
            } else {
                compareField(diffs, "operation_id", expected.get("operation_id"), resp.getOperationId());
                compareField(diffs, "operation_revision", expected.get("operation_revision"), resp.getOperationRevision());
                compareField(diffs, "source_status", expected.get("source_status"), resp.getSourceStatus());
                compareField(diffs, "completeness", expected.get("completeness"), resp.getCompleteness());
                compareField(diffs, "completeness_reason", expected.get("completeness_reason"), resp.getCompletenessReason());
                TypedValue expectedPayload = TypedValue.fromWireJson(expected.get("payload"));
                if (!expectedPayload.equals(resp.getPayload())) {
                    diffs.add("payload mismatch: expected=" + expectedPayload + " actual=" + resp.getPayload());
                }
                // Verify lossless host conversion round-trip on client side
                resp.getPayload().toHostValue();
            }
        } catch (BusAccessException err) {
            report.put("outcome", "error");
            Map<String, Object> errMap = new LinkedHashMap<String, Object>();
            errMap.put("category", err.getCategory());
            errMap.put("code", err.getCode());
            errMap.put("source_code", err.getSourceCode());
            errMap.put("retryable", Boolean.valueOf(err.isRetryable()));
            errMap.put("message", err.getMessage());
            report.put("error", errMap);

            Map<String, Object> expectedErr = (Map<String, Object>) testCase.get("expected_error");
            if (expectedErr == null) {
                if (Boolean.parseBoolean(opts.getOrDefault("--expect-error", "false"))) {
                    // Caller explicitly expects an error (e.g., replay_miss negative test)
                } else {
                    diffs.add("Expected response, but got error: " + err.getCategory() + "/" + err.getCode() + ": " + err.getMessage());
                }
            } else {
                compareField(diffs, "error.category", expectedErr.get("category"), err.getCategory());
                compareField(diffs, "error.code", expectedErr.get("code"), err.getCode());
                if (expectedErr.containsKey("source_code")) {
                    compareField(diffs, "error.source_code", expectedErr.get("source_code"), err.getSourceCode());
                }
                if (expectedErr.containsKey("retryable")) {
                    compareField(diffs, "error.retryable", expectedErr.get("retryable"), Boolean.valueOf(err.isRetryable()));
                }
            }
        }

        report.put("diffs", diffs);
        report.put("passed", Boolean.valueOf(diffs.isEmpty()));
        String jsonOut = JsonCodec.toJson(report);
        if (outputPath != null) {
            Files.write(Paths.get(outputPath), jsonOut.getBytes(StandardCharsets.UTF_8));
        }
        System.out.println(jsonOut);
        if (!diffs.isEmpty()) {
            System.exit(1);
        }
    }

    private static void compareField(List<String> diffs, String name, Object expected, Object actual) {
        if (expected == null ? actual != null : !expected.equals(actual)) {
            diffs.add(name + " mismatch: expected=" + expected + " actual=" + actual);
        }
    }

    private static Map<String, String> parseArgs(String[] args) {
        Map<String, String> map = new LinkedHashMap<String, String>();
        for (int i = 0; i < args.length; i++) {
            String arg = args[i];
            if (arg.startsWith("--")) {
                if (i + 1 >= args.length) {
                    throw new IllegalArgumentException("Missing value for " + arg);
                }
                map.put(arg, args[++i]);
            }
        }
        return map;
    }

    private static String requireOpt(Map<String, String> opts, String key) throws IOException {
        String val = opts.get(key);
        if (val == null || val.isEmpty()) {
            throw new IllegalArgumentException("Missing required option: " + key);
        }
        return val;
    }
}
