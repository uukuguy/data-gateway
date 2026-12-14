package com.sgai.busaccess;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/** Strict UTF-8 JSON parser and canonical serializer with zero float coercion. */
public final class JsonCodec {

    private JsonCodec() {}

    /** Preserves raw JSON numeric lexeme so callers never coerce via double. */
    public static final class JsonNumber {
        private final String raw;

        public JsonNumber(String raw) {
            this.raw = raw;
        }

        public String raw() {
            return raw;
        }

        public boolean isInteger() {
            for (int i = 0; i < raw.length(); i++) {
                char c = raw.charAt(i);
                if (c == '.' || c == 'e' || c == 'E') {
                    return false;
                }
            }
            return true;
        }

        public long toLongExact() {
            if (!isInteger()) {
                throw new IllegalArgumentException("Expected integer JSON number, got: " + raw);
            }
            return Long.parseLong(raw);
        }

        @Override
        public String toString() {
            return raw;
        }

        @Override
        public boolean equals(Object obj) {
            return obj instanceof JsonNumber && raw.equals(((JsonNumber) obj).raw);
        }

        @Override
        public int hashCode() {
            return raw.hashCode();
        }
    }

    public static final class JsonSyntaxException extends IllegalArgumentException {
        public JsonSyntaxException(String message) {
            super(message);
        }
    }

    private static final Comparator<String> CODEPOINT_ORDER = new Comparator<String>() {
        @Override
        public int compare(String a, String b) {
            int i = 0;
            int j = 0;
            while (i < a.length() && j < b.length()) {
                int ca = a.codePointAt(i);
                int cb = b.codePointAt(j);
                if (ca != cb) {
                    return Integer.compare(ca, cb);
                }
                i += Character.charCount(ca);
                j += Character.charCount(cb);
            }
            return Integer.compare(a.length() - i, b.length() - j);
        }
    };

    public static Object parse(String text) {
        if (text == null) {
            throw new JsonSyntaxException("Null JSON input");
        }
        Parser p = new Parser(text);
        Object value = p.readValue();
        p.skipWs();
        if (!p.eof()) {
            throw new JsonSyntaxException("Trailing content at position " + p.pos);
        }
        return value;
    }

    @SuppressWarnings("unchecked")
    public static Map<String, Object> parseObject(String text) {
        Object v = parse(text);
        if (!(v instanceof Map)) {
            throw new JsonSyntaxException("Expected JSON object");
        }
        return (Map<String, Object>) v;
    }

    public static String toJson(Object value) {
        StringBuilder sb = new StringBuilder();
        writeJson(value, sb, false);
        return sb.toString();
    }

    public static String toCanonicalJson(Object value) {
        StringBuilder sb = new StringBuilder();
        writeJson(value, sb, true);
        return sb.toString();
    }

    public static String sha256Hex(byte[] data) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(data);
            StringBuilder hex = new StringBuilder(digest.length * 2);
            for (byte b : digest) {
                hex.append(Character.forDigit((b >>> 4) & 0xF, 16));
                hex.append(Character.forDigit(b & 0xF, 16));
            }
            return hex.toString();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    public static String sha256CanonicalHex(Object value) {
        return sha256Hex(toCanonicalJson(value).getBytes(StandardCharsets.UTF_8));
    }

    private static void writeJson(Object value, StringBuilder sb, boolean sortKeys) {
        if (value == null) {
            sb.append("null");
        } else if (value instanceof Boolean) {
            sb.append(((Boolean) value).booleanValue() ? "true" : "false");
        } else if (value instanceof String) {
            writeString((String) value, sb);
        } else if (value instanceof JsonNumber) {
            sb.append(((JsonNumber) value).raw());
        } else if (value instanceof Integer || value instanceof Long || value instanceof java.math.BigInteger) {
            sb.append(value.toString());
        } else if (value instanceof Float || value instanceof Double) {
            throw new IllegalArgumentException("Raw float/double forbidden in JsonCodec serialization");
        } else if (value instanceof List) {
            sb.append('[');
            List<?> list = (List<?>) value;
            for (int i = 0; i < list.size(); i++) {
                if (i > 0) {
                    sb.append(',');
                }
                writeJson(list.get(i), sb, sortKeys);
            }
            sb.append(']');
        } else if (value instanceof Map) {
            sb.append('{');
            Map<?, ?> rawMap = (Map<?, ?>) value;
            Map<?, ?> ordered;
            if (sortKeys) {
                TreeMap<String, Object> sorted = new TreeMap<String, Object>(CODEPOINT_ORDER);
                for (Map.Entry<?, ?> e : rawMap.entrySet()) {
                    if (!(e.getKey() instanceof String)) {
                        throw new IllegalArgumentException("JSON object key must be String");
                    }
                    sorted.put((String) e.getKey(), e.getValue());
                }
                ordered = sorted;
            } else {
                ordered = rawMap;
            }
            boolean first = true;
            for (Map.Entry<?, ?> e : ordered.entrySet()) {
                if (!(e.getKey() instanceof String)) {
                    throw new IllegalArgumentException("JSON object key must be String");
                }
                if (!first) {
                    sb.append(',');
                }
                first = false;
                writeString((String) e.getKey(), sb);
                sb.append(':');
                writeJson(e.getValue(), sb, sortKeys);
            }
            sb.append('}');
        } else {
            throw new IllegalArgumentException("Unsupported JSON value type: " + value.getClass().getName());
        }
    }

    private static void writeString(String s, StringBuilder sb) {
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\b': sb.append("\\b"); break;
                case '\f': sb.append("\\f"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) {
                        sb.append("\\u00");
                        sb.append(Character.forDigit((c >>> 4) & 0xF, 16));
                        sb.append(Character.forDigit(c & 0xF, 16));
                    } else {
                        sb.append(c);
                    }
            }
        }
        sb.append('"');
    }

    private static final class Parser {
        private final String s;
        private final int len;
        private int pos;

        Parser(String s) {
            this.s = s;
            this.len = s.length();
            this.pos = 0;
        }

        boolean eof() {
            return pos >= len;
        }

        void skipWs() {
            while (pos < len) {
                char c = s.charAt(pos);
                if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                    pos++;
                } else {
                    break;
                }
            }
        }

        Object readValue() {
            skipWs();
            if (eof()) {
                throw new JsonSyntaxException("Unexpected EOF");
            }
            char c = s.charAt(pos);
            switch (c) {
                case '{': return readObject();
                case '[': return readArray();
                case '"': return readString();
                case 't': return readLiteral("true", Boolean.TRUE);
                case 'f': return readLiteral("false", Boolean.FALSE);
                case 'n': return readLiteral("null", null);
                default:
                    if (c == '-' || (c >= '0' && c <= '9')) {
                        return readNumber();
                    }
                    throw new JsonSyntaxException("Unexpected character '" + c + "' at " + pos);
            }
        }

        private Object readLiteral(String lit, Object val) {
            if (!s.startsWith(lit, pos)) {
                throw new JsonSyntaxException("Invalid literal at " + pos);
            }
            pos += lit.length();
            return val;
        }

        private Map<String, Object> readObject() {
            pos++; // '{'
            Map<String, Object> map = new LinkedHashMap<String, Object>();
            skipWs();
            if (!eof() && s.charAt(pos) == '}') {
                pos++;
                return map;
            }
            while (true) {
                skipWs();
                if (eof() || s.charAt(pos) != '"') {
                    throw new JsonSyntaxException("Expected object key at " + pos);
                }
                String key = readString();
                skipWs();
                if (eof() || s.charAt(pos) != ':') {
                    throw new JsonSyntaxException("Expected ':' at " + pos);
                }
                pos++;
                Object val = readValue();
                map.put(key, val);
                skipWs();
                if (eof()) {
                    throw new JsonSyntaxException("Unterminated object");
                }
                char sep = s.charAt(pos++);
                if (sep == '}') {
                    return map;
                }
                if (sep != ',') {
                    throw new JsonSyntaxException("Expected ',' or '}' at " + (pos - 1));
                }
            }
        }

        private List<Object> readArray() {
            pos++; // '['
            List<Object> list = new ArrayList<Object>();
            skipWs();
            if (!eof() && s.charAt(pos) == ']') {
                pos++;
                return list;
            }
            while (true) {
                list.add(readValue());
                skipWs();
                if (eof()) {
                    throw new JsonSyntaxException("Unterminated array");
                }
                char sep = s.charAt(pos++);
                if (sep == ']') {
                    return list;
                }
                if (sep != ',') {
                    throw new JsonSyntaxException("Expected ',' or ']' at " + (pos - 1));
                }
            }
        }

        private String readString() {
            pos++; // '"'
            StringBuilder out = new StringBuilder();
            while (pos < len) {
                char c = s.charAt(pos++);
                if (c == '"') {
                    return out.toString();
                }
                if (c < 0x20) {
                    throw new JsonSyntaxException("Unescaped control char in string at " + (pos - 1));
                }
                if (c == '\\') {
                    if (pos >= len) {
                        throw new JsonSyntaxException("Unterminated escape");
                    }
                    char esc = s.charAt(pos++);
                    switch (esc) {
                        case '"': out.append('"'); break;
                        case '\\': out.append('\\'); break;
                        case '/': out.append('/'); break;
                        case 'b': out.append('\b'); break;
                        case 'f': out.append('\f'); break;
                        case 'n': out.append('\n'); break;
                        case 'r': out.append('\r'); break;
                        case 't': out.append('\t'); break;
                        case 'u':
                            if (pos + 4 > len) {
                                throw new JsonSyntaxException("Incomplete unicode escape");
                            }
                            String hex = s.substring(pos, pos + 4);
                            pos += 4;
                            try {
                                out.append((char) Integer.parseInt(hex, 16));
                            } catch (NumberFormatException e) {
                                throw new JsonSyntaxException("Invalid unicode escape: " + hex);
                            }
                            break;
                        default:
                            throw new JsonSyntaxException("Invalid escape '\\" + esc + "'");
                    }
                } else {
                    out.append(c);
                }
            }
            throw new JsonSyntaxException("Unterminated string");
        }

        private JsonNumber readNumber() {
            int start = pos;
            if (s.charAt(pos) == '-') {
                pos++;
            }
            if (pos >= len) {
                throw new JsonSyntaxException("Invalid number at " + start);
            }
            if (s.charAt(pos) == '0') {
                pos++;
            } else if (s.charAt(pos) >= '1' && s.charAt(pos) <= '9') {
                while (pos < len && s.charAt(pos) >= '0' && s.charAt(pos) <= '9') {
                    pos++;
                }
            } else {
                throw new JsonSyntaxException("Invalid number at " + start);
            }
            if (pos < len && s.charAt(pos) == '.') {
                pos++;
                if (pos >= len || s.charAt(pos) < '0' || s.charAt(pos) > '9') {
                    throw new JsonSyntaxException("Invalid fraction at " + start);
                }
                while (pos < len && s.charAt(pos) >= '0' && s.charAt(pos) <= '9') {
                    pos++;
                }
            }
            if (pos < len && (s.charAt(pos) == 'e' || s.charAt(pos) == 'E')) {
                pos++;
                if (pos < len && (s.charAt(pos) == '+' || s.charAt(pos) == '-')) {
                    pos++;
                }
                if (pos >= len || s.charAt(pos) < '0' || s.charAt(pos) > '9') {
                    throw new JsonSyntaxException("Invalid exponent at " + start);
                }
                while (pos < len && s.charAt(pos) >= '0' && s.charAt(pos) <= '9') {
                    pos++;
                }
            }
            return new JsonNumber(s.substring(start, pos));
        }
    }
}
