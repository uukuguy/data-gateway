package com.sgai.busaccess;

import java.math.BigDecimal;
import java.math.BigInteger;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.regex.Pattern;

/** Lossless cross-language typed value representation for P10 payloads. */
public final class TypedValue {

    public enum Kind {
        STRING,
        BOOLEAN,
        NULL,
        ARRAY,
        INT64,
        BIGINT,
        DECIMAL,
        FLOAT32,
        FLOAT64,
        NON_FINITE,
        TYPED_MAP_ENTRIES,
        UNRECOVERABLE
    }

    public enum NonFiniteValue {
        NAN("NaN"),
        POS_INFINITY("+Infinity"),
        NEG_INFINITY("-Infinity");

        private final String wireValue;

        NonFiniteValue(String wireValue) {
            this.wireValue = wireValue;
        }

        public String wireValue() {
            return wireValue;
        }

        public static NonFiniteValue fromWire(String value) {
            for (NonFiniteValue item : values()) {
                if (item.wireValue.equals(value)) {
                    return item;
                }
            }
            throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                "Invalid non_finite value: " + value);
        }
    }

    public static final class FloatBits {
        private final String floatType;
        private final String bitsHex;

        public FloatBits(String floatType, String bitsHex) {
            if ("float32".equals(floatType)) {
                if (bitsHex == null || !HEX8.matcher(bitsHex).matches()) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "Invalid float32 bits_hex: " + bitsHex);
                }
                int bits = (int) Long.parseLong(bitsHex, 16);
                if ((bits & 0x7f800000) == 0x7f800000) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "Non-finite bits in float32 tag: " + bitsHex);
                }
            } else if ("float64".equals(floatType)) {
                if (bitsHex == null || !HEX16.matcher(bitsHex).matches()) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "Invalid float64 bits_hex: " + bitsHex);
                }
                long bits = new BigInteger(bitsHex, 16).longValue();
                if ((bits & 0x7ff0000000000000L) == 0x7ff0000000000000L) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "Non-finite bits in float64 tag: " + bitsHex);
                }
            } else {
                throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                    "Invalid float type: " + floatType);
            }
            this.floatType = floatType;
            this.bitsHex = bitsHex;
        }

        public String floatType() {
            return floatType;
        }

        public String bitsHex() {
            return bitsHex;
        }

        public float asFloat32() {
            if (!"float32".equals(floatType)) {
                throw new IllegalStateException("Not a float32");
            }
            return Float.intBitsToFloat((int) Long.parseLong(bitsHex, 16));
        }

        public double asFloat64() {
            if (!"float64".equals(floatType)) {
                throw new IllegalStateException("Not a float64");
            }
            return Double.longBitsToDouble(new BigInteger(bitsHex, 16).longValue());
        }

        public boolean isNegativeZero() {
            return "80000000".equals(bitsHex) || "8000000000000000".equals(bitsHex);
        }

        @Override
        public boolean equals(Object obj) {
            if (!(obj instanceof FloatBits)) {
                return false;
            }
            FloatBits other = (FloatBits) obj;
            return floatType.equals(other.floatType) && bitsHex.equals(other.bitsHex);
        }

        @Override
        public int hashCode() {
            return Objects.hash(floatType, bitsHex);
        }

        @Override
        public String toString() {
            return floatType + ":" + bitsHex;
        }
    }

    public static final class TypedMapEntry {
        private final TypedValue key;
        private final TypedValue value;

        public TypedMapEntry(TypedValue key, TypedValue value) {
            this.key = Objects.requireNonNull(key, "key");
            this.value = Objects.requireNonNull(value, "value");
        }

        public TypedValue key() {
            return key;
        }

        public TypedValue value() {
            return value;
        }

        @Override
        public boolean equals(Object obj) {
            if (!(obj instanceof TypedMapEntry)) {
                return false;
            }
            TypedMapEntry other = (TypedMapEntry) obj;
            return key.equals(other.key) && value.equals(other.value);
        }

        @Override
        public int hashCode() {
            return Objects.hash(key, value);
        }
    }

    public static final class UnrecoverableValue {
        private final String sourceType;
        private final String reason;

        public UnrecoverableValue(String sourceType, String reason) {
            this.sourceType = Objects.requireNonNull(sourceType, "sourceType");
            this.reason = Objects.requireNonNull(reason, "reason");
        }

        public String sourceType() {
            return sourceType;
        }

        public String reason() {
            return reason;
        }

        @Override
        public boolean equals(Object obj) {
            if (!(obj instanceof UnrecoverableValue)) {
                return false;
            }
            UnrecoverableValue other = (UnrecoverableValue) obj;
            return sourceType.equals(other.sourceType) && reason.equals(other.reason);
        }

        @Override
        public int hashCode() {
            return Objects.hash(sourceType, reason);
        }
    }

    private static final Pattern INT_PATTERN = Pattern.compile("^-?(?:0|[1-9][0-9]*)$");
    private static final Pattern DECIMAL_PATTERN = Pattern.compile("^-?(?:0|[0-9]+)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$");
    private static final Pattern HEX8 = Pattern.compile("^[0-9a-f]{8}$");
    private static final Pattern HEX16 = Pattern.compile("^[0-9a-f]{16}$");

    private final Kind kind;
    private final Object raw;
    private final String extraType;

    private TypedValue(Kind kind, Object raw, String extraType) {
        this.kind = kind;
        this.raw = raw;
        this.extraType = extraType;
    }

    public static TypedValue ofNull() {
        return new TypedValue(Kind.NULL, null, null);
    }

    public static TypedValue ofString(String value) {
        return new TypedValue(Kind.STRING, Objects.requireNonNull(value), null);
    }

    public static TypedValue ofBoolean(boolean value) {
        return new TypedValue(Kind.BOOLEAN, Boolean.valueOf(value), null);
    }

    public static TypedValue ofArray(List<TypedValue> items) {
        return new TypedValue(Kind.ARRAY, Collections.unmodifiableList(new ArrayList<TypedValue>(items)), null);
    }

    public static TypedValue ofInt64(long value) {
        return new TypedValue(Kind.INT64, Long.valueOf(value), null);
    }

    public static TypedValue ofBigInt(BigInteger value) {
        return new TypedValue(Kind.BIGINT, Objects.requireNonNull(value), null);
    }

    public static TypedValue ofDecimalText(String exactDecimal) {
        if (exactDecimal == null || !DECIMAL_PATTERN.matcher(exactDecimal).matches()) {
            throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                "Invalid decimal text: " + exactDecimal);
        }
        new BigDecimal(exactDecimal);
        return new TypedValue(Kind.DECIMAL, exactDecimal, null);
    }

    public static TypedValue ofFloat32(float value) {
        if (!Float.isFinite(value)) {
            if (Float.isNaN(value)) {
                return ofNonFinite(NonFiniteValue.NAN, "float32");
            }
            return ofNonFinite(value > 0 ? NonFiniteValue.POS_INFINITY : NonFiniteValue.NEG_INFINITY, "float32");
        }
        int bits = Float.floatToRawIntBits(value);
        String hex = String.format("%08x", Integer.valueOf(bits));
        return new TypedValue(Kind.FLOAT32, new FloatBits("float32", hex), null);
    }

    public static TypedValue ofFloat64(double value) {
        if (!Double.isFinite(value)) {
            if (Double.isNaN(value)) {
                return ofNonFinite(NonFiniteValue.NAN, "float64");
            }
            return ofNonFinite(value > 0 ? NonFiniteValue.POS_INFINITY : NonFiniteValue.NEG_INFINITY, "float64");
        }
        long bits = Double.doubleToRawLongBits(value);
        String hex = String.format("%016x", Long.valueOf(bits));
        return new TypedValue(Kind.FLOAT64, new FloatBits("float64", hex), null);
    }

    public static TypedValue ofFloatBits(FloatBits bits) {
        Kind kind = "float32".equals(bits.floatType()) ? Kind.FLOAT32 : Kind.FLOAT64;
        return new TypedValue(kind, bits, null);
    }

    public static TypedValue ofNonFinite(NonFiniteValue value, String floatType) {
        if (!"float32".equals(floatType) && !"float64".equals(floatType)) {
            throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                "Invalid float_type for non_finite: " + floatType);
        }
        return new TypedValue(Kind.NON_FINITE, Objects.requireNonNull(value), floatType);
    }

    public static TypedValue ofMapEntries(List<TypedMapEntry> entries) {
        return new TypedValue(Kind.TYPED_MAP_ENTRIES,
            Collections.unmodifiableList(new ArrayList<TypedMapEntry>(entries)), null);
    }

    public static TypedValue ofUnrecoverable(String sourceType, String reason) {
        return new TypedValue(Kind.UNRECOVERABLE, new UnrecoverableValue(sourceType, reason), null);
    }

    public Kind kind() {
        return kind;
    }

    public String extraType() {
        return extraType;
    }

    @SuppressWarnings("unchecked")
    public Object toHostValue() {
        switch (kind) {
            case NULL: return null;
            case STRING:
            case BOOLEAN:
            case INT64:
            case BIGINT:
            case FLOAT32:
            case FLOAT64:
            case NON_FINITE:
            case TYPED_MAP_ENTRIES:
            case UNRECOVERABLE:
                return raw;
            case DECIMAL:
                return new BigDecimal((String) raw);
            case ARRAY: {
                List<Object> out = new ArrayList<Object>();
                for (TypedValue tv : (List<TypedValue>) raw) {
                    out.add(tv.toHostValue());
                }
                return Collections.unmodifiableList(out);
            }
            default:
                throw new IllegalStateException("Unhandled kind: " + kind);
        }
    }

    @SuppressWarnings("unchecked")
    public List<TypedMapEntry> asMapEntries() {
        if (kind != Kind.TYPED_MAP_ENTRIES) {
            throw new IllegalStateException("Expected TYPED_MAP_ENTRIES, got " + kind);
        }
        return (List<TypedMapEntry>) raw;
    }

    @SuppressWarnings("unchecked")
    public Object toWireJson() {
        switch (kind) {
            case NULL: return null;
            case STRING:
            case BOOLEAN:
                return raw;
            case ARRAY: {
                List<Object> out = new ArrayList<Object>();
                for (TypedValue item : (List<TypedValue>) raw) {
                    out.add(item.toWireJson());
                }
                return out;
            }
            case INT64: {
                Map<String, Object> m = new LinkedHashMap<String, Object>();
                m.put("type", "int64");
                m.put("value", ((Long) raw).toString());
                return m;
            }
            case BIGINT: {
                Map<String, Object> m = new LinkedHashMap<String, Object>();
                m.put("type", "bigint");
                m.put("value", ((BigInteger) raw).toString());
                return m;
            }
            case DECIMAL: {
                Map<String, Object> m = new LinkedHashMap<String, Object>();
                m.put("type", "decimal");
                m.put("value", raw);
                return m;
            }
            case FLOAT32:
            case FLOAT64: {
                FloatBits fb = (FloatBits) raw;
                Map<String, Object> m = new LinkedHashMap<String, Object>();
                m.put("type", fb.floatType());
                m.put("bits_hex", fb.bitsHex());
                return m;
            }
            case NON_FINITE: {
                Map<String, Object> m = new LinkedHashMap<String, Object>();
                m.put("type", "non_finite");
                m.put("value", ((NonFiniteValue) raw).wireValue());
                m.put("float_type", extraType);
                return m;
            }
            case TYPED_MAP_ENTRIES: {
                List<Object> items = new ArrayList<Object>();
                for (TypedMapEntry entry : (List<TypedMapEntry>) raw) {
                    Map<String, Object> item = new LinkedHashMap<String, Object>();
                    item.put("key", entry.key().toWireJson());
                    item.put("value", entry.value().toWireJson());
                    items.add(item);
                }
                Map<String, Object> m = new LinkedHashMap<String, Object>();
                m.put("type", "typed_map_entries");
                m.put("entries", items);
                return m;
            }
            case UNRECOVERABLE: {
                UnrecoverableValue uv = (UnrecoverableValue) raw;
                Map<String, Object> m = new LinkedHashMap<String, Object>();
                m.put("type", "unrecoverable");
                m.put("source_type", uv.sourceType());
                m.put("reason", uv.reason());
                return m;
            }
            default:
                throw new IllegalStateException("Unhandled kind: " + kind);
        }
    }

    @SuppressWarnings("unchecked")
    public static TypedValue fromWireJson(Object obj) {
        if (obj == null) {
            return ofNull();
        }
        if (obj instanceof String) {
            return ofString((String) obj);
        }
        if (obj instanceof Boolean) {
            return ofBoolean(((Boolean) obj).booleanValue());
        }
        if (obj instanceof JsonCodec.JsonNumber || obj instanceof Number) {
            throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                "Bare JSON number is forbidden in typed payload: " + obj);
        }
        if (obj instanceof List) {
            List<TypedValue> out = new ArrayList<TypedValue>();
            for (Object item : (List<?>) obj) {
                out.add(fromWireJson(item));
            }
            return ofArray(out);
        }
        if (obj instanceof Map) {
            Map<String, Object> map = (Map<String, Object>) obj;
            Object tagObj = map.get("type");
            if (!(tagObj instanceof String)) {
                throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                    "Untagged JSON object in typed payload");
            }
            String tag = (String) tagObj;
            if ("int64".equals(tag)) {
                String v = requireStringField(map, "value", "int64");
                if (!INT_PATTERN.matcher(v).matches()) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "Invalid int64 text: " + v);
                }
                try {
                    return ofInt64(Long.parseLong(v));
                } catch (NumberFormatException e) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "int64 out of signed 64-bit range: " + v);
                }
            }
            if ("bigint".equals(tag)) {
                String v = requireStringField(map, "value", "bigint");
                if (!INT_PATTERN.matcher(v).matches()) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "Invalid bigint text: " + v);
                }
                return ofBigInt(new BigInteger(v));
            }
            if ("decimal".equals(tag)) {
                String v = requireStringField(map, "value", "decimal");
                return ofDecimalText(v);
            }
            if ("float32".equals(tag) || "float64".equals(tag)) {
                String hex = requireStringField(map, "bits_hex", tag);
                return ofFloatBits(new FloatBits(tag, hex));
            }
            if ("non_finite".equals(tag)) {
                String val = requireStringField(map, "value", "non_finite");
                String ft = requireStringField(map, "float_type", "non_finite");
                return ofNonFinite(NonFiniteValue.fromWire(val), ft);
            }
            if ("typed_map_entries".equals(tag)) {
                Object entriesObj = map.get("entries");
                if (!(entriesObj instanceof List)) {
                    throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                        "typed_map_entries requires entries list");
                }
                List<TypedMapEntry> entries = new ArrayList<TypedMapEntry>();
                for (Object item : (List<?>) entriesObj) {
                    if (!(item instanceof Map)) {
                        throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                            "typed_map_entries item must be object");
                    }
                    Map<String, Object> entryMap = (Map<String, Object>) item;
                    if (!entryMap.containsKey("key") || !entryMap.containsKey("value")) {
                        throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                            "typed_map_entries item requires key and value");
                    }
                    entries.add(new TypedMapEntry(
                        fromWireJson(entryMap.get("key")),
                        fromWireJson(entryMap.get("value"))));
                }
                return ofMapEntries(entries);
            }
            if ("unrecoverable".equals(tag)) {
                String sourceType = requireStringField(map, "source_type", "unrecoverable");
                String reason = requireStringField(map, "reason", "unrecoverable");
                return ofUnrecoverable(sourceType, reason);
            }
            throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                "Unsupported typed tag: " + tag);
        }
        throw new BusAccessException("unsupported_type", "unsupported_typed_value",
            "Unsupported value type: " + obj.getClass().getName());
    }

    private static String requireStringField(Map<String, Object> map, String field, String tag) {
        Object val = map.get(field);
        if (!(val instanceof String)) {
            throw new BusAccessException("unsupported_type", "unsupported_typed_value",
                "Tag '" + tag + "' requires string field '" + field + "'");
        }
        return (String) val;
    }

    @Override
    public boolean equals(Object obj) {
        if (!(obj instanceof TypedValue)) {
            return false;
        }
        TypedValue other = (TypedValue) obj;
        return kind == other.kind && Objects.equals(raw, other.raw) && Objects.equals(extraType, other.extraType);
    }

    @Override
    public int hashCode() {
        return Objects.hash(kind, raw, extraType);
    }

    @Override
    public String toString() {
        return JsonCodec.toCanonicalJson(toWireJson());
    }
}
