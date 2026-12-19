// JsonLogFormatter.java - log-kit for the JDK: a java.util.logging Formatter that writes one JSON
// line per record per ../SCHEMA.md, plus LogContext, an MDC-like ThreadLocal correlation context.
// JDK only, no SLF4J/Logback needed.
//
// NOT COMPILED HERE (no JDK in the authoring environment). Java 17+.
//
//   Logger root = Logger.getLogger("");
//   for (Handler h : root.getHandlers()) root.removeHandler(h);
//   StreamHandler h = new StreamHandler(System.out, new JsonLogFormatter("orders-api", "1.4.0", "prod"));
//   root.addHandler(h);                                  // call h.flush() or use autoflush wrapper
//
//   try (var scope = JsonLogFormatter.LogContext.bind(
//            exchange.getRequestHeaders().getFirst("X-Correlation-ID"),
//            exchange.getRequestHeaders().getFirst("traceparent"))) {
//       LogContext.put("order_id", 42);
//       log.info("order accepted");                      // carries correlation_id, span_id, order_id
//       conn.setRequestProperty("X-Correlation-ID", LogContext.correlationId());
//       conn.setRequestProperty("traceparent", LogContext.traceparent());
//   }
//
// Structured fields: LogContext.put(k, v) for the scope, or pass a Map<String,Object> as the single
// log parameter: log.log(Level.INFO, "db query", Map.of("event", "db.query", "duration_ms", 12.5)).
// ThreadLocal does not follow work handed to an executor; wrap tasks with LogContext.wrap(runnable).
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.*;
import java.util.logging.Formatter;
import java.util.logging.Level;
import java.util.logging.LogRecord;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class JsonLogFormatter extends Formatter {
    public static final String REDACTED = "[REDACTED]";
    static final List<String> DENY = List.of("password", "passwd", "pwd", "secret", "token", "authorization", "api_key", "apikey",
            "cookie", "set-cookie", "private_key", "client_secret", "credential", "session", "ssn", "x-api-key");
    static final Set<String> ALLOW = Set.of("tokencount", "tokens", "inputtokens", "outputtokens", "sessioncount");
    static final List<Pattern> PATTERNS = List.of(
            "\\bbearer\\s+[a-z0-9._~+/=-]{8,}",
            "\\b(proxy-)?authorization\\s*[:=]\\s*\\S+(\\s+[a-z0-9._~+/=-]{8,})?",
            "\\beyJ[a-z0-9_-]{5,}\\.[a-z0-9_-]{5,}\\.[a-z0-9_-]{5,}",
            "\\bAKIA[0-9A-Z]{16}\\b",
            "\\bgh[pousr]_[a-z0-9]{30,}",
            "\\bxox[abprs]-[a-z0-9-]{10,}",
            "\\bsk-[a-z0-9_-]{20,}",
            "-----BEGIN [A-Z ]*PRIVATE KEY-----[\\s\\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)",
            "\\b(password|passwd|pwd|secret|token|api[_-]?key)\\s*[=:]\\s*[^\\s,;&\"']+",
            "\\b[a-z][a-z0-9+.-]*://[^/\\s:@]+:[^@\\s/]+@"
    ).stream().map(p -> Pattern.compile(p, Pattern.CASE_INSENSITIVE)).toList();
    static final Set<String> CORE = Set.of("ts", "level", "msg", "service", "version", "env");

    private final String service, version, env;

    public JsonLogFormatter(String service, String version, String env) {
        this.service = service; this.version = version; this.env = env;
    }

    static String norm(String k) { return k.toLowerCase(Locale.ROOT).replaceAll("[-_\\s]", ""); }

    public static boolean keyDenied(String key) {
        String n = norm(key);
        if (ALLOW.contains(n)) return false;
        for (String d : DENY) if (n.contains(norm(d))) return true;
        return false;
    }

    public static String redact(String s) {
        if (s == null) return null;
        for (Pattern p : PATTERNS) s = p.matcher(s).replaceAll(Matcher.quoteReplacement(REDACTED));
        return s;
    }

    static String q(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"' -> b.append("\\\"");
                case '\\' -> b.append("\\\\");
                case '\n' -> b.append("\\n");
                case '\r' -> b.append("\\r");
                case '\t' -> b.append("\\t");
                default -> { if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c); }
            }
        }
        return b.append('"').toString();
    }

    static String json(Object v) {
        if (v == null) return "null";
        if (v instanceof Number || v instanceof Boolean) return v.toString();
        return q(redact(v.toString()));
    }

    static String level(Level l) {
        int v = l.intValue();
        if (v >= 1000) return "error";      // SEVERE
        if (v >= 900) return "warn";        // WARNING
        if (v >= 800) return "info";        // INFO
        return "debug";                     // CONFIG, FINE, FINER, FINEST
    }

    @Override
    public String format(LogRecord r) {
        Map<String, Object> rec = new LinkedHashMap<>();
        rec.put("ts", Instant.ofEpochMilli(r.getMillis()).truncatedTo(ChronoUnit.MILLIS).toString());
        rec.put("level", level(r.getLevel()));
        rec.put("msg", formatMessage(r));
        rec.put("service", service); rec.put("version", version); rec.put("env", env);
        rec.put("logger", r.getLoggerName());
        LogContext.snapshot().forEach((k, v) -> { if (!CORE.contains(k)) rec.put(k, v); });
        Object[] params = r.getParameters();
        if (params != null && params.length == 1 && params[0] instanceof Map<?, ?> m) {
            m.forEach((k, v) -> { if (!CORE.contains(String.valueOf(k))) rec.put(String.valueOf(k), v); });
        }
        Throwable t = r.getThrown();
        if (t != null) {
            StringWriter sw = new StringWriter();
            t.printStackTrace(new PrintWriter(sw));
            rec.put("err.type", t.getClass().getSimpleName());
            rec.put("err.msg", String.valueOf(t.getMessage()));
            rec.put("err.stack", sw.toString());
        }
        StringBuilder b = new StringBuilder("{");
        boolean first = true;
        for (var e : rec.entrySet()) {
            if (!first) b.append(',');
            first = false;
            boolean deny = !CORE.contains(e.getKey()) && keyDenied(e.getKey());
            b.append(q(e.getKey())).append(':').append(deny ? q(REDACTED) : json(e.getValue()));
        }
        return b.append("}").append(System.lineSeparator()).toString();
    }

    /** MDC-like correlation context on a ThreadLocal. */
    public static final class LogContext {
        private static final Pattern CID_OK = Pattern.compile("^[A-Za-z0-9._:-]{1,128}$");
        private static final Pattern TP = Pattern.compile("^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$");
        private static final ThreadLocal<Map<String, Object>> CTX = ThreadLocal.withInitial(LinkedHashMap::new);

        public static Map<String, Object> snapshot() { return new LinkedHashMap<>(CTX.get()); }
        public static void put(String k, Object v) { CTX.get().put(k, v); }
        public static String correlationId() { return (String) CTX.get().get("correlation_id"); }

        /** Scope handle whose close() restores the previous context and throws nothing. */
        public interface Scope extends AutoCloseable { @Override void close(); }

        /** Accept the header id, else the traceparent trace id, else mint. Close the scope to restore. */
        public static Scope bind(String headerCid, String traceparent) {
            Map<String, Object> saved = snapshot();
            Map<String, Object> m = CTX.get();
            m.clear();
            String cid = headerCid == null ? "" : headerCid.trim();
            if (!CID_OK.matcher(cid).matches()) {
                Matcher t = TP.matcher(traceparent == null ? "" : traceparent.trim().toLowerCase(Locale.ROOT));
                if (t.matches() && !t.group(1).equals("0".repeat(32))) { cid = t.group(1); m.put("parent_span_id", t.group(2)); }
                else cid = UUID.randomUUID().toString().replace("-", "");
            }
            m.put("correlation_id", cid);
            m.put("span_id", UUID.randomUUID().toString().replace("-", "").substring(0, 16));
            return () -> { CTX.get().clear(); CTX.get().putAll(saved); };
        }

        public static String traceparent() {
            String cid = correlationId();
            if (cid == null) cid = UUID.randomUUID().toString().replace("-", "");
            String trace = cid.matches("^[0-9a-f]{32}$") ? cid : sha256Hex(cid).substring(0, 32);
            Object span = CTX.get().getOrDefault("span_id", "0000000000000001");
            return "00-" + trace + "-" + span + "-01";
        }

        /** Carry the caller's context into a task run on another thread. */
        public static Runnable wrap(Runnable task) {
            Map<String, Object> captured = snapshot();
            return () -> {
                Map<String, Object> saved = snapshot();
                CTX.get().clear(); CTX.get().putAll(captured);
                try { task.run(); } finally { CTX.get().clear(); CTX.get().putAll(saved); }
            };
        }

        private static String sha256Hex(String s) {
            try {
                byte[] d = MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8));
                StringBuilder b = new StringBuilder();
                for (byte x : d) b.append(String.format("%02x", x));
                return b.toString();
            } catch (Exception e) { throw new IllegalStateException(e); }
        }
    }
}
