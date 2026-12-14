package com.sgai.busaccess;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Verified operation descriptor with request validation, wire mapping, and completeness signals. */
public final class OperationDescriptor {
    public static final int HARD_MAX_REQUEST_BYTES = 65536;
    public static final int HARD_MAX_RESPONSE_BYTES = 2162688;

    private final Map<String, Object> raw;
    private final String operationId;
    private final String revision;
    private final String maturity;
    private final String sourceService;
    private final String sourceMethod;
    private final String wireSuffix;
    private final String descriptorSha256;
    private final int maxRequestBytes;
    private final int maxResponseBytes;
    private final int maxObjects;
    private final Set<Integer> allowedDataTypes;
    private final Set<Integer> allowedIntervals;
    private final Set<Integer> allowedTimeSpaces;
    private final List<Map<String, Object>> completeSignals;
    private final List<Map<String, Object>> partialSignals;
    private final Map<String, Map<String, Object>> sourceCodeMappings;

    @SuppressWarnings("unchecked")
    private OperationDescriptor(Map<String, Object> raw) {
        this.raw = raw;
        if (!"1.0".equals(raw.get("schema_version"))) {
            throw new IllegalArgumentException("Unsupported descriptor schema_version");
        }
        if (!Boolean.TRUE.equals(raw.get("read_only"))) {
            throw new IllegalArgumentException("Descriptor must be read_only=true");
        }
        String declaredSha = (String) raw.get("descriptor_sha256");
        if (declaredSha == null || declaredSha.length() != 64) {
            throw new IllegalArgumentException("Descriptor missing descriptor_sha256");
        }
        Map<String, Object> withoutDigest = new LinkedHashMap<String, Object>(raw);
        withoutDigest.remove("descriptor_sha256");
        String computedSha = JsonCodec.sha256CanonicalHex(withoutDigest);
        if (!declaredSha.equals(computedSha)) {
            throw new IllegalArgumentException(
                "Descriptor sha256 mismatch: declared=" + declaredSha + " computed=" + computedSha);
        }
        this.descriptorSha256 = declaredSha;
        this.operationId = requireString(raw, "operation_id");
        this.revision = requireString(raw, "revision");
        this.maturity = requireString(raw, "maturity");
        this.sourceService = requireString(raw, "source_service");
        this.sourceMethod = requireString(raw, "source_method");
        this.wireSuffix = requireString(raw, "wire_suffix");

        Map<String, Object> limits = (Map<String, Object>) raw.get("limits");
        this.maxRequestBytes = Math.min(HARD_MAX_REQUEST_BYTES, asInt(limits.get("max_request_bytes")));
        this.maxResponseBytes = Math.min(HARD_MAX_RESPONSE_BYTES, asInt(limits.get("max_response_bytes")));
        this.maxObjects = asInt(limits.get("max_objects"));
        this.allowedDataTypes = toIntSet((List<?>) limits.get("allowed_data_types"));
        this.allowedIntervals = toIntSet((List<?>) limits.get("allowed_intervals"));
        this.allowedTimeSpaces = toIntSet((List<?>) limits.get("allowed_time_spaces"));

        Map<String, Object> comp = (Map<String, Object>) raw.get("completeness_signals");
        this.completeSignals = copySignalList((List<?>) comp.get("complete_signals"));
        this.partialSignals = copySignalList((List<?>) comp.get("partial_signals"));

        Map<String, Object> errMap = (Map<String, Object>) raw.get("error_mappings");
        Map<String, Object> rawCodes = (Map<String, Object>) errMap.get("source_codes");
        Map<String, Map<String, Object>> codeCopy = new LinkedHashMap<String, Map<String, Object>>();
        for (Map.Entry<String, Object> e : rawCodes.entrySet()) {
            codeCopy.put(e.getKey(), new LinkedHashMap<String, Object>((Map<String, Object>) e.getValue()));
        }
        this.sourceCodeMappings = Collections.unmodifiableMap(codeCopy);
    }

    public static OperationDescriptor fromFile(Path path) throws IOException {
        String text = new String(Files.readAllBytes(path), StandardCharsets.UTF_8);
        return fromJson(text);
    }

    public static OperationDescriptor fromJson(String jsonText) {
        return new OperationDescriptor(JsonCodec.parseObject(jsonText));
    }

    public Map<String, Object> toRawMap() {
        return Collections.unmodifiableMap(raw);
    }

    public String getOperationId() { return operationId; }
    public String getRevision() { return revision; }
    public String getMaturity() { return maturity; }
    public String getSourceService() { return sourceService; }
    public String getSourceMethod() { return sourceMethod; }
    public String getWireSuffix() { return wireSuffix; }
    public String getDescriptorSha256() { return descriptorSha256; }
    public int getMaxRequestBytes() { return maxRequestBytes; }
    public int getMaxResponseBytes() { return maxResponseBytes; }
    public int getMaxObjects() { return maxObjects; }

    public Map<String, Object> validateParams(Map<String, Object> params) {
        if (params == null) {
            throw new BusAccessException("invalid_argument", "missing_params", "params must be provided");
        }
        Set<String> expectedKeys = new HashSet<String>();
        expectedKeys.add("sg_dev_id");
        expectedKeys.add("meas_type");
        expectedKeys.add("data_source_id");
        expectedKeys.add("start_time_ms");
        expectedKeys.add("end_time_ms");
        expectedKeys.add("data_type");
        expectedKeys.add("interval");
        expectedKeys.add("time_space");
        for (String key : params.keySet()) {
            if (!expectedKeys.contains(key)) {
                throw new BusAccessException("invalid_argument", "unexpected_param", "Unexpected parameter: " + key);
            }
        }
        String sgDevId = requireNonEmptyStringParam(params, "sg_dev_id", 128);
        String measType = requireNonEmptyStringParam(params, "meas_type", 128);
        String dataSourceId = requireNonEmptyStringParam(params, "data_source_id", 128);
        long startMs = requireInt64Param(params, "start_time_ms");
        long endMs = requireInt64Param(params, "end_time_ms");
        if (startMs >= endMs) {
            throw new BusAccessException("invalid_argument", "invalid_window",
                "start_time_ms must be strictly less than end_time_ms");
        }
        int dataType = (int) requireInt64Param(params, "data_type");
        int interval = (int) requireInt64Param(params, "interval");
        int timeSpace = (int) requireInt64Param(params, "time_space");
        if (!allowedDataTypes.contains(Integer.valueOf(dataType))) {
            throw new BusAccessException("invalid_argument", "disallowed_data_type",
                "data_type not allowed: " + dataType);
        }
        if (!allowedIntervals.contains(Integer.valueOf(interval))) {
            throw new BusAccessException("invalid_argument", "disallowed_interval",
                "interval not allowed: " + interval);
        }
        if (!allowedTimeSpaces.contains(Integer.valueOf(timeSpace))) {
            throw new BusAccessException("invalid_argument", "disallowed_time_space",
                "time_space not allowed: " + timeSpace);
        }

        Map<String, Object> clean = new LinkedHashMap<String, Object>();
        clean.put("sg_dev_id", sgDevId);
        clean.put("meas_type", measType);
        clean.put("data_source_id", dataSourceId);
        clean.put("start_time_ms", Long.valueOf(startMs));
        clean.put("end_time_ms", Long.valueOf(endMs));
        clean.put("data_type", Integer.valueOf(dataType));
        clean.put("interval", Integer.valueOf(interval));
        clean.put("time_space", Integer.valueOf(timeSpace));
        return clean;
    }

    public Map<String, Object> buildWireRequest(Map<String, Object> validatedParams) {
        Map<String, Object> wireParams = new LinkedHashMap<String, Object>();
        List<Object> ids = new ArrayList<Object>(1);
        Map<String, Object> devEntry = new LinkedHashMap<String, Object>(1);
        devEntry.put("sgDevId", validatedParams.get("sg_dev_id"));
        ids.add(devEntry);
        wireParams.put("ids", ids);
        wireParams.put("measType", validatedParams.get("meas_type"));
        wireParams.put("dataSourceId", validatedParams.get("data_source_id"));
        wireParams.put("startTime", validatedParams.get("start_time_ms"));
        wireParams.put("endTime", validatedParams.get("end_time_ms"));
        wireParams.put("dataType", validatedParams.get("data_type"));
        wireParams.put("interval", validatedParams.get("interval"));
        wireParams.put("timeSpace", validatedParams.get("time_space"));

        Map<String, Object> request = new LinkedHashMap<String, Object>();
        request.put("service", sourceService);
        request.put("method", sourceMethod);
        request.put("params", wireParams);
        request.put("encoded", JsonCodec.toJson(wireParams) + wireSuffix);
        return request;
    }

    public String replayKey(Map<String, Object> validatedParams) {
        Map<String, Object> keyObj = new LinkedHashMap<String, Object>();
        keyObj.put("operation_id", operationId);
        keyObj.put("operation_revision", revision);
        keyObj.put("params", validatedParams);
        return JsonCodec.sha256CanonicalHex(keyObj);
    }

    public static final class CompletenessDecision {
        public final String completeness;
        public final String reason;

        public CompletenessDecision(String completeness, String reason) {
            this.completeness = completeness;
            this.reason = reason;
        }
    }

    public CompletenessDecision evaluateCompleteness(Map<String, Object> signals) {
        if (signals == null) {
            return new CompletenessDecision("unknown", "no_completeness_signal");
        }
        String matchedComplete = null;
        for (Map<String, Object> rule : completeSignals) {
            String path = (String) rule.get("path");
            if (signals.containsKey(path) && signalEquals(signals.get(path), rule.get("equals"))) {
                matchedComplete = path;
                break;
            }
        }
        String matchedPartial = null;
        for (Map<String, Object> rule : partialSignals) {
            String path = (String) rule.get("path");
            if (signals.containsKey(path) && signalEquals(signals.get(path), rule.get("equals"))) {
                matchedPartial = path;
                break;
            }
        }
        if (matchedComplete != null && matchedPartial != null) {
            return new CompletenessDecision("unknown", "conflicting_completeness_signals");
        }
        if (matchedPartial != null) {
            return new CompletenessDecision("partial", "matched_partial_signal:" + matchedPartial);
        }
        if (matchedComplete != null) {
            return new CompletenessDecision("complete", "matched_complete_signal:" + matchedComplete);
        }
        return new CompletenessDecision("unknown", "no_completeness_signal");
    }

    public Map<String, Object> mapSourceError(String sourceCode) {
        if (sourceCode != null && sourceCodeMappings.containsKey(sourceCode)) {
            return sourceCodeMappings.get(sourceCode);
        }
        Map<String, Object> fallback = new LinkedHashMap<String, Object>();
        fallback.put("category", "source_exception");
        fallback.put("code", "source_unmapped_error");
        fallback.put("retryable", Boolean.FALSE);
        return fallback;
    }

    private static boolean signalEquals(Object a, Object b) {
        if (a instanceof JsonCodec.JsonNumber && b instanceof JsonCodec.JsonNumber) {
            return ((JsonCodec.JsonNumber) a).raw().equals(((JsonCodec.JsonNumber) b).raw());
        }
        return a == null ? b == null : a.equals(b);
    }

    private static String requireString(Map<String, Object> map, String key) {
        Object val = map.get(key);
        if (!(val instanceof String) || ((String) val).isEmpty()) {
            throw new IllegalArgumentException("Descriptor missing string field: " + key);
        }
        return (String) val;
    }

    private static String requireNonEmptyStringParam(Map<String, Object> params, String key, int maxLen) {
        Object val = params.get(key);
        if (!(val instanceof String) || ((String) val).isEmpty() || ((String) val).length() > maxLen) {
            throw new BusAccessException("invalid_argument", "invalid_" + key,
                "Parameter '" + key + "' must be a non-empty string up to " + maxLen + " chars");
        }
        return (String) val;
    }

    private static long requireInt64Param(Map<String, Object> params, String key) {
        Object val = params.get(key);
        if (val instanceof Long) {
            return ((Long) val).longValue();
        }
        if (val instanceof Integer) {
            return ((Integer) val).longValue();
        }
        if (val instanceof JsonCodec.JsonNumber) {
            try {
                return ((JsonCodec.JsonNumber) val).toLongExact();
            } catch (IllegalArgumentException e) {
                throw new BusAccessException("invalid_argument", "invalid_" + key, e.getMessage());
            }
        }
        throw new BusAccessException("invalid_argument", "invalid_" + key,
            "Parameter '" + key + "' must be an int64");
    }

    private static int asInt(Object val) {
        if (val instanceof Integer) return ((Integer) val).intValue();
        if (val instanceof Long) return ((Long) val).intValue();
        if (val instanceof JsonCodec.JsonNumber) return (int) ((JsonCodec.JsonNumber) val).toLongExact();
        throw new IllegalArgumentException("Expected integer, got: " + val);
    }

    private static Set<Integer> toIntSet(List<?> list) {
        Set<Integer> out = new HashSet<Integer>();
        for (Object o : list) {
            out.add(Integer.valueOf(asInt(o)));
        }
        return Collections.unmodifiableSet(out);
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> copySignalList(List<?> list) {
        List<Map<String, Object>> out = new ArrayList<Map<String, Object>>();
        for (Object item : list) {
            out.add(Collections.unmodifiableMap(new LinkedHashMap<String, Object>((Map<String, Object>) item)));
        }
        return Collections.unmodifiableList(out);
    }
}
