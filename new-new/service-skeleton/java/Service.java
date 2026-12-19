// Service.java - the service-skeleton contract on com.sun.net.httpserver, JDK only.
//
// Answers "what is the least JVM service an operator, a load balancer and a smoke test accept?".
// Same contract as ../python/service.py (see ../README.md):
//   GET /healthz, GET /readyz (pluggable checks), GET /version, /api/v1/items (GET, GET {id}, POST)
//   JSON-lines logs with correlation id (X-Correlation-ID | traceparent | minted), echoed back
//   config validated at start (every error listed, exit 2), body cap (413), socket timeouts
//   SIGTERM/SIGINT (shutdown hook): readyz -> not_ready, wait drain delay, stop(grace) drains
//
// NOT COMPILED HERE (no JDK in the authoring environment). Java 17+, single file:
//   java Service.java            (source-launch, no build step)
//   javac Service.java && java Service
// Env: SERVICE_NAME SERVICE_VERSION SERVICE_COMMIT SERVICE_BUILD_TIME SERVICE_ENV SERVICE_HOST
//      SERVICE_PORT SERVICE_MAX_BODY_BYTES SERVICE_DRAIN_DELAY_S SERVICE_SHUTDOWN_GRACE_S
// Note: there is no JSON parser in the JDK. POST validation here uses a deliberately tiny parser
// for flat objects (strings, integers, string arrays) - enough for the example resource; swap in an
// approved library for real payloads.
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class Service {
    static final Pattern CID_OK = Pattern.compile("^[A-Za-z0-9._:-]{1,128}$");
    static final Pattern TP = Pattern.compile("^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$");
    static final Pattern ITEM_ID = Pattern.compile("^/api/v1/items/(\\d+)$");

    record Check(String name, boolean ok, String detail) {}

    final Map<String, String> cfg = new LinkedHashMap<>();
    final Map<String, Supplier<Check>> checks = new LinkedHashMap<>();
    final AtomicBoolean draining = new AtomicBoolean(false);
    final Map<Integer, String> items = new ConcurrentSkipListMap<>();   // id -> item JSON
    final AtomicInteger nextId = new AtomicInteger(1);
    int maxBody;

    // ------------------------------------------------------------------------------------ config
    List<String> loadConfig() {
        String[][] keys = {{"name", "example-service"}, {"version", "0.0.0"}, {"commit", "unknown"},
            {"build_time", "unknown"}, {"env", "local"}, {"host", "127.0.0.1"}, {"port", "8080"},
            {"max_body_bytes", "65536"}, {"drain_delay_s", "0"}, {"shutdown_grace_s", "10"}};
        for (String[] kv : keys) {
            String v = System.getenv("SERVICE_" + kv[0].toUpperCase(Locale.ROOT));
            cfg.put(kv[0], v == null || v.isBlank() ? kv[1] : v);
        }
        List<String> errors = new ArrayList<>();
        if (!cfg.get("name").matches("^[a-z][a-z0-9-]{0,62}$")) errors.add("name: lowercase letters, digits and '-', starting with a letter");
        for (String k : List.of("port", "max_body_bytes", "drain_delay_s", "shutdown_grace_s")) {
            try { if (Integer.parseInt(cfg.get(k)) < 0) errors.add(k + ": must be >= 0"); }
            catch (NumberFormatException e) { errors.add(k + ": not an integer: " + cfg.get(k)); }
        }
        if (errors.isEmpty() && Integer.parseInt(cfg.get("port")) > 65535) errors.add("port: must be 0..65535");
        if (errors.isEmpty()) maxBody = Integer.parseInt(cfg.get("max_body_bytes"));
        return errors;
    }

    // ----------------------------------------------------------------------------------- logging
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

    synchronized void log(String level, String msg, Map<String, Object> fields) {
        StringBuilder b = new StringBuilder("{");
        b.append("\"ts\":").append(q(Instant.now().truncatedTo(ChronoUnit.MILLIS).toString()));
        b.append(",\"level\":").append(q(level)).append(",\"msg\":").append(q(msg));
        for (String k : List.of("name", "version", "env"))
            b.append(',').append(q(k.equals("name") ? "service" : k)).append(':').append(q(cfg.get(k)));
        fields.forEach((k, v) -> {
            if (v == null) return;
            b.append(',').append(q(k)).append(':').append(v instanceof Number || v instanceof Boolean ? v.toString() : q(v.toString()));
        });
        System.out.println(b.append('}'));
    }

    static String[] correlation(HttpExchange ex) {
        String cid = Optional.ofNullable(ex.getRequestHeaders().getFirst("X-Correlation-ID")).orElse("").trim();
        if (CID_OK.matcher(cid).matches()) return new String[]{cid, "header"};
        String tp = Optional.ofNullable(ex.getRequestHeaders().getFirst("traceparent")).orElse("").trim().toLowerCase(Locale.ROOT);
        Matcher m = TP.matcher(tp);
        if (m.matches() && !m.group(1).equals("0".repeat(32))) return new String[]{m.group(1), "traceparent"};
        return new String[]{UUID.randomUUID().toString().replace("-", ""), "minted"};
    }

    // --------------------------------------------------------------------------------- handlers
    record Reply(int status, String json) {}

    Reply readyz() {
        List<String> parts = new ArrayList<>();
        boolean ok = true;
        if (draining.get()) { parts.add("{\"name\":\"shutdown\",\"ok\":false,\"ms\":0,\"detail\":\"draining\"}"); ok = false; }
        for (var e : checks.entrySet()) {
            long t0 = System.nanoTime();
            Check c;
            try { c = e.getValue().get(); } catch (RuntimeException ex) { c = new Check(e.getKey(), false, ex.getClass().getSimpleName() + ": " + ex.getMessage()); }
            double ms = Math.round((System.nanoTime() - t0) / 10_000.0) / 100.0;
            ok &= c.ok();
            parts.add("{\"name\":" + q(e.getKey()) + ",\"ok\":" + c.ok() + ",\"ms\":" + ms + ",\"detail\":" + q(c.detail()) + "}");
        }
        return new Reply(ok ? 200 : 503, "{\"status\":" + q(ok ? "ready" : "not_ready") + ",\"checks\":[" + String.join(",", parts) + "]}");
    }

    Reply postItem(HttpExchange ex) throws IOException {
        String ctype = Optional.ofNullable(ex.getRequestHeaders().getFirst("Content-Type")).orElse("").split(";")[0].trim();
        if (!ctype.equalsIgnoreCase("application/json")) return new Reply(415, "{\"error\":\"Content-Type must be application/json\"}");
        byte[] body;
        try (InputStream in = ex.getRequestBody()) { body = in.readNBytes(maxBody + 1); }
        if (body.length > maxBody) return new Reply(413, "{\"error\":\"body exceeds " + maxBody + " bytes\"}");
        Map<String, Object> obj;
        try { obj = MiniJson.parseFlatObject(new String(body, StandardCharsets.UTF_8)); }
        catch (IllegalArgumentException e) { return new Reply(400, "{\"error\":\"body is not valid JSON\",\"errors\":[" + q(e.getMessage()) + "]}"); }
        List<String> errs = new ArrayList<>();
        new TreeSet<>(obj.keySet()).stream().filter(k -> !Set.of("name", "quantity", "tags").contains(k)).forEach(k -> errs.add(k + ": unknown field"));
        Object name = obj.get("name");
        if (!(name instanceof String s) || s.trim().isEmpty() || s.trim().length() > 100) errs.add("name: required string, 1..100 characters");
        Object qty = obj.getOrDefault("quantity", 0L);
        if (!(qty instanceof Long l) || l < 0) errs.add("quantity: integer >= 0");
        Object tags = obj.getOrDefault("tags", List.of());
        if (!(tags instanceof List<?> tl) || tl.size() > 20 || tl.stream().anyMatch(t -> !(t instanceof String ts) || ts.isEmpty()))
            errs.add("tags: list of up to 20 non-empty strings");
        if (!errs.isEmpty()) return new Reply(400, "{\"error\":\"invalid item\",\"errors\":[" + String.join(",", errs.stream().map(Service::q).toList()) + "]}");
        int id = nextId.getAndIncrement();
        String tagJson = String.join(",", ((List<?>) tags).stream().map(t -> q((String) t)).toList());
        String json = "{\"id\":" + id + ",\"name\":" + q((String) name) + ",\"quantity\":" + qty + ",\"tags\":[" + tagJson + "]}";
        items.put(id, json);
        return new Reply(201, json);
    }

    Reply route(HttpExchange ex) throws IOException {
        String m = ex.getRequestMethod(), p = ex.getRequestURI().getPath();
        Matcher idm = ITEM_ID.matcher(p);
        boolean known = Set.of("/healthz", "/readyz", "/version", "/api/v1/items").contains(p) || idm.matches();
        if (!known) return new Reply(404, "{\"error\":\"not found\"}");
        if (p.equals("/api/v1/items") && m.equals("POST")) return postItem(ex);
        if (!m.equals("GET")) {
            ex.getResponseHeaders().set("Allow", p.equals("/api/v1/items") ? "GET, POST" : "GET");
            return new Reply(405, "{\"error\":\"method not allowed\"}");
        }
        return switch (p) {
            case "/healthz" -> new Reply(200, "{\"status\":\"ok\"}");
            case "/readyz" -> readyz();
            case "/version" -> new Reply(200, "{\"name\":" + q(cfg.get("name")) + ",\"version\":" + q(cfg.get("version"))
                    + ",\"commit\":" + q(cfg.get("commit")) + ",\"build_time\":" + q(cfg.get("build_time")) + "}");
            case "/api/v1/items" -> new Reply(200, "{\"items\":[" + String.join(",", items.values()) + "]}");
            default -> {
                String it = items.get(Integer.parseInt(idm.group(1)));
                yield it == null ? new Reply(404, "{\"error\":\"item not found\"}") : new Reply(200, it);
            }
        };
    }

    void handle(HttpExchange ex) throws IOException {
        long t0 = System.nanoTime();
        String[] cid = correlation(ex);
        int status = 500;
        Throwable err = null;
        try {
            Reply r;
            try { r = route(ex); } catch (RuntimeException e) { err = e; r = new Reply(500, "{\"error\":\"internal error\"}"); }
            status = r.status();
            byte[] out = r.json().getBytes(StandardCharsets.UTF_8);
            var h = ex.getResponseHeaders();
            h.set("Content-Type", "application/json");
            h.set("X-Correlation-ID", cid[0]);
            h.set("Cache-Control", "no-store");
            h.set("X-Content-Type-Options", "nosniff");
            if (draining.get()) h.set("Connection", "close");
            ex.sendResponseHeaders(status, out.length);
            try (OutputStream os = ex.getResponseBody()) { os.write(out); }
        } finally {
            String path = ex.getRequestURI().getPath();
            String level = status >= 500 ? "error" : status >= 400 ? "warn" : "info";
            Map<String, Object> f = new LinkedHashMap<>();
            f.put("event", "http.request"); f.put("correlation_id", cid[0]); f.put("cid_source", cid[1]);
            f.put("method", ex.getRequestMethod()); f.put("path", path); f.put("status", status);
            f.put("duration_ms", Math.round((System.nanoTime() - t0) / 10_000.0) / 100.0);
            if (err != null) { f.put("err.type", err.getClass().getSimpleName()); f.put("err.msg", err.getMessage()); }
            if (!(status < 400 && (path.equals("/healthz") || path.equals("/readyz")))) log(level, ex.getRequestMethod() + " " + path + " " + status, f);
            ex.close();
        }
    }

    public static void main(String[] args) throws Exception {
        // socket timeouts for the built-in server (read/write); set before the server class loads
        System.setProperty("sun.net.httpserver.maxReqTime", "10");
        System.setProperty("sun.net.httpserver.maxRspTime", "10");
        Service s = new Service();
        List<String> errors = s.loadConfig();
        for (int i = 0; i < args.length - 1; i++) if (args[i].equals("--port")) s.cfg.put("port", args[i + 1]);
        if (!errors.isEmpty()) { errors.forEach(e -> System.err.println("config error: " + e)); System.exit(2); }
        s.checks.put("config_loaded", () -> new Check("config_loaded", true, ""));   // replace with real checks

        HttpServer server = HttpServer.create(new InetSocketAddress(s.cfg.get("host"), Integer.parseInt(s.cfg.get("port"))), 128);
        server.createContext("/", ex -> s.handle(ex));
        server.setExecutor(Executors.newFixedThreadPool(16));
        int drain = Integer.parseInt(s.cfg.get("drain_delay_s")), grace = Integer.parseInt(s.cfg.get("shutdown_grace_s"));
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            s.draining.set(true);
            s.log("info", "shutdown: readiness off", Map.of("event", "shutdown.begin"));
            try { Thread.sleep(drain * 1000L); } catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
            server.stop(grace);   // stops accepting, waits up to grace seconds for exchanges to finish
            s.log("info", "shutdown: complete", Map.of("event", "shutdown.end"));
        }));
        server.start();
        s.log("info", "listening on " + s.cfg.get("host") + ":" + server.getAddress().getPort(), Map.of("event", "startup"));
    }

    /** Minimal parser for one flat JSON object: string, integer, boolean, null and string-array values. */
    static final class MiniJson {
        private final String s; private int i;
        private MiniJson(String s) { this.s = s; }

        static Map<String, Object> parseFlatObject(String text) {
            MiniJson p = new MiniJson(text.trim());
            Map<String, Object> out = new LinkedHashMap<>();
            p.expect('{');
            p.ws();
            if (p.peek() == '}') { p.i++; p.end(); return out; }
            while (true) {
                p.ws(); String k = p.str(); p.ws(); p.expect(':'); p.ws();
                out.put(k, p.value());
                p.ws();
                char c = p.next();
                if (c == '}') break;
                if (c != ',') throw new IllegalArgumentException("expected , or } at " + p.i);
            }
            p.end();
            return out;
        }
        private void end() { ws(); if (i != s.length()) throw new IllegalArgumentException("trailing data at " + i); }
        private char peek() { if (i >= s.length()) throw new IllegalArgumentException("unexpected end"); return s.charAt(i); }
        private char next() { char c = peek(); i++; return c; }
        private void ws() { while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++; }
        private void expect(char c) { if (next() != c) throw new IllegalArgumentException("expected " + c + " at " + (i - 1)); }
        private Object value() {
            char c = peek();
            if (c == '"') return str();
            if (c == '[') {
                i++; List<Object> l = new ArrayList<>(); ws();
                if (peek() == ']') { i++; return l; }
                while (true) { ws(); l.add(value()); ws(); char d = next(); if (d == ']') return l; if (d != ',') throw new IllegalArgumentException("bad array at " + i); }
            }
            if (s.startsWith("true", i)) { i += 4; return Boolean.TRUE; }
            if (s.startsWith("false", i)) { i += 5; return Boolean.FALSE; }
            if (s.startsWith("null", i)) { i += 4; return null; }
            int st = i;
            if (peek() == '-') i++;
            while (i < s.length() && Character.isDigit(s.charAt(i))) i++;
            if (i < s.length() && ".eE".indexOf(s.charAt(i)) >= 0) {
                while (i < s.length() && "0123456789.eE+-".indexOf(s.charAt(i)) >= 0) i++;
                return Double.parseDouble(s.substring(st, i));
            }
            if (st == i) throw new IllegalArgumentException("unexpected character at " + i);
            return Long.parseLong(s.substring(st, i));
        }
        private String str() {
            expect('"');
            StringBuilder b = new StringBuilder();
            while (true) {
                char c = next();
                if (c == '"') return b.toString();
                if (c == '\\') {
                    char e = next();
                    switch (e) {
                        case 'n' -> b.append('\n'); case 't' -> b.append('\t'); case 'r' -> b.append('\r');
                        case 'b' -> b.append('\b'); case 'f' -> b.append('\f');
                        case 'u' -> { b.append((char) Integer.parseInt(s.substring(i, i + 4), 16)); i += 4; }
                        default -> b.append(e);
                    }
                } else b.append(c);
            }
        }
    }
}
