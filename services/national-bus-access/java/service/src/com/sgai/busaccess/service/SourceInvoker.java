package com.sgai.busaccess.service;

import com.sgai.busaccess.BusAccessException;
import com.sgai.busaccess.JsonCodec;
import com.sgai.busaccess.OperationDescriptor;
import com.sgai.busaccess.TypedValue;

import java.io.IOException;
import java.lang.reflect.Array;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;

/** Source invocation abstraction with deterministic mock and zero-compile-dep reflective SDK bridge. */
public interface SourceInvoker {

    SourceCallResult invoke(
            OperationDescriptor descriptor,
            Map<String, Object> validatedParams,
            Map<String, Object> wireRequest,
            long remainingDeadlineMs);

    int sourceCallCount();

    List<Map<String, Object>> recordedWireRequests();

    void configureMock(Map<String, Object> config);

    final class DisconnectAfterSendException extends RuntimeException {
        public DisconnectAfterSendException(String message) {
            super(message);
        }
    }

    final class SourceCallResult {
        public final String sourceStatus;
        public final String completeness;
        public final String completenessReason;
        public final TypedValue payload;
        public final String evidenceRef;
        public final int exactEnvelopeBytesTarget;

        public SourceCallResult(
                String sourceStatus,
                String completeness,
                String completenessReason,
                TypedValue payload,
                String evidenceRef,
                int exactEnvelopeBytesTarget) {
            this.sourceStatus = sourceStatus;
            this.completeness = completeness;
            this.completenessReason = completenessReason;
            this.payload = payload;
            this.evidenceRef = evidenceRef;
            this.exactEnvelopeBytesTarget = exactEnvelopeBytesTarget;
        }
    }

    /** Deterministic mock source using loaded fixture cases plus dynamic mock behaviors. */
    final class MockSourceInvoker implements SourceInvoker {
        private final OperationDescriptor descriptor;
        private final Map<String, Map<String, Object>> casesByDevId = new ConcurrentHashMap<String, Map<String, Object>>();
        private final Map<String, Map<String, Object>> behaviorsByDevId = new ConcurrentHashMap<String, Map<String, Object>>();
        private final AtomicInteger callCount = new AtomicInteger(0);
        private final List<Map<String, Object>> requests = Collections.synchronizedList(new ArrayList<Map<String, Object>>());

        @SuppressWarnings("unchecked")
        public MockSourceInvoker(OperationDescriptor descriptor, Path fixturesDir) throws IOException {
            this.descriptor = descriptor;
            if (fixturesDir != null && Files.isDirectory(fixturesDir)) {
                loadSingleCase(fixturesDir.resolve("success-measure.json"));
                loadSingleCase(fixturesDir.resolve("source-exception.json"));
                Path edgePath = fixturesDir.resolve("edge-cases.json");
                if (Files.exists(edgePath)) {
                    Map<String, Object> edgeRoot = JsonCodec.parseObject(
                        new String(Files.readAllBytes(edgePath), StandardCharsets.UTF_8));
                    Map<String, Object> cases = (Map<String, Object>) edgeRoot.get("cases");
                    if (cases != null) {
                        for (Object c : cases.values()) {
                            registerCase((Map<String, Object>) c);
                        }
                    }
                }
            }
        }

        private void loadSingleCase(Path path) throws IOException {
            if (Files.exists(path)) {
                registerCase(JsonCodec.parseObject(new String(Files.readAllBytes(path), StandardCharsets.UTF_8)));
            }
        }

        @SuppressWarnings("unchecked")
        private void registerCase(Map<String, Object> testCase) {
            Map<String, Object> params = (Map<String, Object>) testCase.get("params");
            if (params != null && params.get("sg_dev_id") instanceof String) {
                casesByDevId.put((String) params.get("sg_dev_id"), testCase);
            }
        }

        @Override
        @SuppressWarnings("unchecked")
        public void configureMock(Map<String, Object> config) {
            if (Boolean.TRUE.equals(config.get("reset"))) {
                callCount.set(0);
                requests.clear();
                behaviorsByDevId.clear();
            }
            Object overrides = config.get("behaviors");
            if (overrides instanceof Map) {
                for (Map.Entry<String, Object> entry : ((Map<String, Object>) overrides).entrySet()) {
                    behaviorsByDevId.put(entry.getKey(), (Map<String, Object>) entry.getValue());
                }
            }
        }

        @Override
        public int sourceCallCount() {
            return callCount.get();
        }

        @Override
        public List<Map<String, Object>> recordedWireRequests() {
            synchronized (requests) {
                return new ArrayList<Map<String, Object>>(requests);
            }
        }

        @Override
        @SuppressWarnings("unchecked")
        public SourceCallResult invoke(
                OperationDescriptor desc,
                Map<String, Object> validatedParams,
                Map<String, Object> wireRequest,
                long remainingDeadlineMs) {
            int seq = callCount.incrementAndGet();
            Map<String, Object> record = new LinkedHashMap<String, Object>(wireRequest);
            record.put("call_seq", Integer.valueOf(seq));
            record.put("timestamp_ms", Long.valueOf(System.currentTimeMillis()));
            requests.add(record);

            String devId = (String) validatedParams.get("sg_dev_id");
            Map<String, Object> behavior = behaviorsByDevId.get(devId);
            if (behavior != null) {
                if (behavior.get("delay_ms") != null) {
                    long delayMs = ((JsonCodec.JsonNumber) behavior.get("delay_ms")).toLongExact();
                    if (delayMs > remainingDeadlineMs) {
                        try {
                            Thread.sleep(Math.max(1L, remainingDeadlineMs + 50L));
                        } catch (InterruptedException ie) {
                            Thread.currentThread().interrupt();
                        }
                        throw new BusAccessException("timeout", "source_timeout", null, 504, null, false,
                            "Simulated source timeout");
                    }
                    try {
                        Thread.sleep(delayMs);
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        throw new BusAccessException("timeout", "interrupted", null, 504, null, false,
                            "Interrupted during mock source delay");
                    }
                }
                if (Boolean.TRUE.equals(behavior.get("disconnect_after_send"))) {
                    throw new DisconnectAfterSendException("Simulated connection drop after source send");
                }
                if (behavior.get("exact_envelope_bytes") != null) {
                    int targetBytes = (int) ((JsonCodec.JsonNumber) behavior.get("exact_envelope_bytes")).toLongExact();
                    TypedValue payload = buildSizeTestPayload(devId, targetBytes);
                    return new SourceCallResult(
                        "ok",
                        "complete",
                        "matched_complete_signal:completeness_hint",
                        payload,
                        "mock://size-boundary/" + seq,
                        targetBytes);
                }
            }

            Map<String, Object> matchedCase = casesByDevId.get(devId);
            if (matchedCase == null) {
                throw new BusAccessException("source_exception", "mock_case_not_found", null, 502, null, false,
                    "No mock fixture registered for sg_dev_id=" + devId);
            }
            Map<String, Object> mockResp = (Map<String, Object>) matchedCase.get("mock_source_response");
            if (!Boolean.TRUE.equals(mockResp.get("sdk_success"))) {
                String srcCode = (String) mockResp.get("source_code");
                Map<String, Object> mapped = desc.mapSourceError(srcCode);
                throw new BusAccessException(
                    (String) mapped.get("category"),
                    (String) mapped.get("code"),
                    srcCode,
                    502,
                    null,
                    Boolean.TRUE.equals(mapped.get("retryable")),
                    (String) mockResp.getOrDefault("source_message", "Mock source exception"));
            }

            TypedValue payload = TypedValue.fromWireJson(mockResp.get("payload"));
            Map<String, Object> signals = (Map<String, Object>) mockResp.get("completeness_signals");
            OperationDescriptor.CompletenessDecision decision = desc.evaluateCompleteness(signals);

            String sourceStatus = "ok";
            if ("partial".equals(decision.completeness)) {
                sourceStatus = "partial";
            } else if (isEmptyResult(payload)) {
                sourceStatus = "ok_empty";
            }

            return new SourceCallResult(
                sourceStatus,
                decision.completeness,
                decision.reason,
                payload,
                "mock://" + matchedCase.get("case_id") + "#" + seq,
                -1);
        }

        private static TypedValue buildSizeTestPayload(String devId, int approxTarget) {
            List<TypedValue.TypedMapEntry> entries = new ArrayList<TypedValue.TypedMapEntry>();
            entries.add(new TypedValue.TypedMapEntry(TypedValue.ofString("code"), TypedValue.ofString("200")));
            entries.add(new TypedValue.TypedMapEntry(TypedValue.ofString("completeness_hint"), TypedValue.ofString("complete")));
            entries.add(new TypedValue.TypedMapEntry(TypedValue.ofString("sgDevId"), TypedValue.ofString(devId)));
            entries.add(new TypedValue.TypedMapEntry(TypedValue.ofString("sample"), TypedValue.ofDecimalText("123.4500")));
            // Include multi-byte UTF-8 Chinese text so byte-vs-char length is exercised.
            int approxPadBytes = Math.max(100, approxTarget - 600);
            StringBuilder sb = new StringBuilder(approxPadBytes / 3 + 32);
            while (sb.length() * 3 < approxPadBytes - 300) {
                sb.append("国调总线字节边界测试");
            }
            entries.add(new TypedValue.TypedMapEntry(TypedValue.ofString("utf8_pad"), TypedValue.ofString(sb.toString())));
            return TypedValue.ofMapEntries(entries);
        }

        private static boolean isEmptyResult(TypedValue payload) {
            if (payload.kind() != TypedValue.Kind.TYPED_MAP_ENTRIES) {
                return false;
            }
            for (TypedValue.TypedMapEntry e : payload.asMapEntries()) {
                if ("result".equals(e.key().toHostValue())) {
                    if (e.value().kind() == TypedValue.Kind.TYPED_MAP_ENTRIES) {
                        for (TypedValue.TypedMapEntry objEntry : e.value().asMapEntries()) {
                            Object hv = objEntry.value().toHostValue();
                            if (hv instanceof List && !((List<?>) hv).isEmpty()) {
                                return false;
                            }
                        }
                        return true;
                    }
                }
            }
            return false;
        }
    }

    /** Reflective site SDK invoker: compiles with pure JDK 8; captures raw ret_body before normalization. */
    final class ReflectionSdkInvoker implements SourceInvoker {
        private final Object proxy;
        private final Constructor<?> headCtor;
        private final Method invokeMethod;
        private final AtomicInteger callCount = new AtomicInteger(0);
        private final List<Map<String, Object>> requests = Collections.synchronizedList(new ArrayList<Map<String, Object>>());
        private final ExecutorService executor = Executors.newCachedThreadPool(new ThreadFactory() {
            private final AtomicInteger seq = new AtomicInteger(1);

            @Override
            public Thread newThread(Runnable r) {
                Thread t = new Thread(r, "bus-access-sdk-" + seq.getAndIncrement());
                t.setDaemon(true);
                return t;
            }
        });

        public ReflectionSdkInvoker() throws Exception {
            Class<?> busType = Class.forName("dcloud.common.InnerServiceBus.ServiceBus");
            Object bus = busType.getConstructor().newInstance();
            busType.getMethod("init").invoke(bus);
            this.proxy = busType.getMethod("locateService").invoke(bus);
            Class<?> headType = Class.forName("dcloud.common.api.ServiceHead");
            this.headCtor = headType.getConstructor(String.class, String.class, String.class);
            this.invokeMethod = Class.forName("dcloud.common.proxy.DCloudOutProxy").getMethod("invoke", headType, String.class);
        }

        @Override
        public int sourceCallCount() {
            return callCount.get();
        }

        @Override
        public List<Map<String, Object>> recordedWireRequests() {
            synchronized (requests) {
                return new ArrayList<Map<String, Object>>(requests);
            }
        }

        @Override
        public void configureMock(Map<String, Object> config) {
            throw new UnsupportedOperationException("Cannot configure mock on SDK invoker");
        }

        @Override
        public SourceCallResult invoke(
                OperationDescriptor descriptor,
                Map<String, Object> validatedParams,
                final Map<String, Object> wireRequest,
                long remainingDeadlineMs) {
            int seq = callCount.incrementAndGet();
            requests.add(new LinkedHashMap<String, Object>(wireRequest));
            Future<Object> future = null;
            try {
                final Object head = headCtor.newInstance("sg", wireRequest.get("service"), null);
                final String encoded = (String) wireRequest.get("encoded");
                future = executor.submit(new Callable<Object>() {
                    @Override
                    public Object call() throws Exception {
                        return invokeMethod.invoke(proxy, head, encoded);
                    }
                });
                Object response = future.get(Math.max(1L, remainingDeadlineMs), TimeUnit.MILLISECONDS);
                boolean success = Boolean.TRUE.equals(
                    response.getClass().getMethod("isIs_success").invoke(response));
                Object rawBody = response.getClass().getMethod("getRet_body").invoke(response);
                if (!success) {
                    String sourceCode = extractSourceCode(response, rawBody);
                    Map<String, Object> mapped = descriptor.mapSourceError(sourceCode);
                    throw new BusAccessException(
                        (String) mapped.get("category"),
                        (String) mapped.get("code"),
                        sourceCode,
                        502,
                        null,
                        Boolean.TRUE.equals(mapped.get("retryable")),
                        "Site SDK reported isIs_success=false");
                }
                TypedValue payload = captureBody(rawBody);
                String innerCode = extractInnerCode(payload);
                if (innerCode != null && !"200".equals(innerCode)) {
                    Map<String, Object> mapped = descriptor.mapSourceError(innerCode);
                    throw new BusAccessException(
                        (String) mapped.get("category"),
                        (String) mapped.get("code"),
                        innerCode,
                        502,
                        null,
                        Boolean.TRUE.equals(mapped.get("retryable")),
                        "Site SDK returned non-200 inner code: " + innerCode);
                }
                Map<String, Object> signals = extractTopLevelSignals(payload);
                OperationDescriptor.CompletenessDecision decision = descriptor.evaluateCompleteness(signals);
                String sourceStatus = "ok";
                if ("partial".equals(decision.completeness)) {
                    sourceStatus = "partial";
                } else if (MockSourceInvoker.isEmptyResult(payload)) {
                    sourceStatus = "ok_empty";
                }
                return new SourceCallResult(
                    sourceStatus,
                    decision.completeness,
                    decision.reason,
                    payload,
                    "sdk://call/" + seq,
                    -1);
            } catch (BusAccessException e) {
                throw e;
            } catch (TimeoutException e) {
                if (future != null) {
                    future.cancel(true);
                }
                throw new BusAccessException("execution_unknown", "sdk_call_timeout_after_send", null, 504, null, false,
                    "SDK call exceeded remaining deadline");
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                if (future != null) {
                    future.cancel(true);
                }
                throw new BusAccessException("execution_unknown", "sdk_call_interrupted", null, 504, null, false,
                    "Interrupted waiting for SDK call");
            } catch (ExecutionException e) {
                Throwable cause = e.getCause() != null ? e.getCause() : e;
                throw new BusAccessException("source_exception", "sdk_invocation_failed", null, 502, null, false,
                    cause.getClass().getSimpleName());
            } catch (Exception e) {
                throw new BusAccessException("source_exception", "sdk_invocation_failed", null, 502, null, false,
                    e.getClass().getSimpleName());
            }
        }

        private static TypedValue captureBody(Object rawBody) {
            if (rawBody instanceof String) {
                String trimmed = ((String) rawBody).trim();
                if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
                    try {
                        return captureParsedJson(JsonCodec.parse(trimmed));
                    } catch (JsonCodec.JsonSyntaxException strictErr) {
                        Object fastjsonParsed = tryParseFastjson(trimmed);
                        if (fastjsonParsed != null) {
                            return captureRawObject(fastjsonParsed);
                        }
                        throw new BusAccessException("unsupported_type", "non_strict_sdk_json", null, 502, null, false,
                            strictErr.getMessage());
                    }
                }
                return TypedValue.ofString((String) rawBody);
            }
            return captureRawObject(rawBody);
        }

        @SuppressWarnings({"unchecked", "rawtypes"})
        private static Object tryParseFastjson(String text) {
            try {
                Class<?> jsonCls = Class.forName("com.alibaba.fastjson.JSON");
                try {
                    Class<?> featureCls = Class.forName("com.alibaba.fastjson.parser.Feature");
                    Object orderedField = Enum.valueOf((Class) featureCls, "OrderedField");
                    Object featureArr = Array.newInstance(featureCls, 1);
                    Array.set(featureArr, 0, orderedField);
                    Method parseWithFeatures = jsonCls.getMethod("parse", String.class, featureArr.getClass());
                    return parseWithFeatures.invoke(null, text, featureArr);
                } catch (ClassNotFoundException noFeatures) {
                    return jsonCls.getMethod("parse", String.class).invoke(null, text);
                }
            } catch (Throwable ignored) {
                return null;
            }
        }

        private static String extractInnerCode(TypedValue payload) {
            if (payload.kind() != TypedValue.Kind.TYPED_MAP_ENTRIES) {
                return null;
            }
            for (TypedValue.TypedMapEntry entry : payload.asMapEntries()) {
                if ("code".equals(entry.key().toHostValue())) {
                    Object v = entry.value().toHostValue();
                    return v == null ? null : String.valueOf(v);
                }
            }
            return null;
        }

        public static TypedValue captureParsedJson(Object parsed) {
            if (parsed == null) {
                return TypedValue.ofNull();
            }
            if (parsed instanceof String) {
                return TypedValue.ofString((String) parsed);
            }
            if (parsed instanceof Boolean) {
                return TypedValue.ofBoolean(((Boolean) parsed).booleanValue());
            }
            if (parsed instanceof JsonCodec.JsonNumber) {
                JsonCodec.JsonNumber num = (JsonCodec.JsonNumber) parsed;
                if (num.isInteger()) {
                    try {
                        return TypedValue.ofInt64(Long.parseLong(num.raw()));
                    } catch (NumberFormatException overflow) {
                        return TypedValue.ofBigInt(new BigInteger(num.raw()));
                    }
                }
                return TypedValue.ofDecimalText(num.raw());
            }
            if (parsed instanceof List) {
                List<TypedValue> out = new ArrayList<TypedValue>();
                for (Object item : (List<?>) parsed) {
                    out.add(captureParsedJson(item));
                }
                return TypedValue.ofArray(out);
            }
            if (parsed instanceof Map) {
                List<TypedValue.TypedMapEntry> entries = new ArrayList<TypedValue.TypedMapEntry>();
                for (Map.Entry<?, ?> entry : ((Map<?, ?>) parsed).entrySet()) {
                    entries.add(new TypedValue.TypedMapEntry(
                        captureParsedJson(entry.getKey()),
                        captureParsedJson(entry.getValue())));
                }
                return TypedValue.ofMapEntries(entries);
            }
            throw new BusAccessException("unsupported_type", "unsupported_sdk_json_node", null, 502, null, false,
                "Unsupported parsed JSON node: " + parsed.getClass().getName());
        }

        private static String extractSourceCode(Object response, Object rawBody) {
            try {
                Method getCode = response.getClass().getMethod("getRet_code");
                Object codeObj = getCode.invoke(response);
                if (codeObj != null) {
                    String s = String.valueOf(codeObj).trim();
                    if (!s.isEmpty()) {
                        return s;
                    }
                }
            } catch (Exception ignored) {
                // Optional SDK method; fall through to getErr_info / rawBody check.
            }
            try {
                Method getErrInfo = response.getClass().getMethod("getErr_info");
                Object errObj = getErrInfo.invoke(response);
                if (errObj != null) {
                    String errText = String.valueOf(errObj).trim();
                    int colon = errText.indexOf(':');
                    String prefix = (colon > 0 ? errText.substring(0, colon) : errText).trim();
                    if (!prefix.isEmpty() && prefix.length() <= 32 && prefix.matches("^[A-Za-z0-9_.-]+$")) {
                        return prefix;
                    }
                }
            } catch (Exception ignored) {
                // Optional SDK method; fall through to rawBody check.
            }
            if (rawBody instanceof Map) {
                Object codeVal = ((Map<?, ?>) rawBody).get("code");
                if (codeVal != null) {
                    return String.valueOf(codeVal);
                }
            } else if (rawBody instanceof String) {
                String trimmed = ((String) rawBody).trim();
                if (trimmed.startsWith("{")) {
                    try {
                        Map<String, Object> parsed = JsonCodec.parseObject(trimmed);
                        Object codeVal = parsed.get("code");
                        if (codeVal != null) {
                            return String.valueOf(codeVal);
                        }
                    } catch (RuntimeException ignored) {
                        // Ignore unparseable error body.
                    }
                }
            }
            return null;
        }

        private static Map<String, Object> extractTopLevelSignals(TypedValue payload) {
            if (payload.kind() != TypedValue.Kind.TYPED_MAP_ENTRIES) {
                return Collections.emptyMap();
            }
            Map<String, Object> signals = new LinkedHashMap<String, Object>();
            for (TypedValue.TypedMapEntry entry : payload.asMapEntries()) {
                if (entry.key().kind() == TypedValue.Kind.STRING) {
                    TypedValue.Kind vk = entry.value().kind();
                    if (vk == TypedValue.Kind.STRING || vk == TypedValue.Kind.BOOLEAN || vk == TypedValue.Kind.NULL) {
                        signals.put((String) entry.key().toHostValue(), entry.value().toHostValue());
                    }
                }
            }
            return signals;
        }

        public static TypedValue captureRawObject(Object raw) {
            if (raw == null) {
                return TypedValue.ofNull();
            }
            if (raw instanceof String) {
                return TypedValue.ofString((String) raw);
            }
            if (raw instanceof Boolean) {
                return TypedValue.ofBoolean(((Boolean) raw).booleanValue());
            }
            if (raw instanceof Byte || raw instanceof Short || raw instanceof Integer || raw instanceof Long) {
                return TypedValue.ofInt64(((Number) raw).longValue());
            }
            if (raw instanceof BigInteger) {
                return TypedValue.ofBigInt((BigInteger) raw);
            }
            if (raw instanceof BigDecimal) {
                return TypedValue.ofDecimalText(((BigDecimal) raw).toString());
            }
            if (raw instanceof Float) {
                return TypedValue.ofFloat32(((Float) raw).floatValue());
            }
            if (raw instanceof Double) {
                return TypedValue.ofFloat64(((Double) raw).doubleValue());
            }
            if (raw instanceof List) {
                List<TypedValue> out = new ArrayList<TypedValue>();
                for (Object item : (List<?>) raw) {
                    out.add(captureRawObject(item));
                }
                return TypedValue.ofArray(out);
            }
            if (raw instanceof Map) {
                List<TypedValue.TypedMapEntry> entries = new ArrayList<TypedValue.TypedMapEntry>();
                for (Map.Entry<?, ?> entry : ((Map<?, ?>) raw).entrySet()) {
                    entries.add(new TypedValue.TypedMapEntry(
                        captureRawObject(entry.getKey()),
                        captureRawObject(entry.getValue())));
                }
                return TypedValue.ofMapEntries(entries);
            }
            throw new BusAccessException("unsupported_type", "unsupported_sdk_object", null, 502, null, false,
                "Unsupported raw Java object from SDK: " + raw.getClass().getName());
        }
    }
}
