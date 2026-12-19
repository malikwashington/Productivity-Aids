// Program.cs - the service-skeleton contract as an ASP.NET Core minimal API, in-box packages only.
//
// Answers "what is the least .NET service an operator, a load balancer and a smoke test accept?".
// Same contract as ../python/service.py (see ../README.md):
//   GET /healthz, GET /readyz (pluggable IReadyCheck), GET /version, /api/v1/items (GET, GET {id}, POST)
//   JSON console logs with correlation id (X-Correlation-ID | traceparent | minted), echoed back
//   config validated at start (every error listed, exit 2), request timeout, body cap (408/413)
//   SIGTERM/Ctrl+C: readyz -> not_ready, wait DrainDelayS, then Kestrel drains (ShutdownTimeout)
//
// NOT COMPILED HERE (no .NET SDK in the authoring environment). Targets net8.0; uses only
// Microsoft.AspNetCore.App (shared framework). Build: dotnet build; run: dotnet run -- --port 8080
// Env overrides: SERVICE_NAME SERVICE_VERSION SERVICE_COMMIT SERVICE_BUILD_TIME SERVICE_ENV
//                SERVICE_HOST SERVICE_PORT
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.AspNetCore.Http.Timeouts;
using Microsoft.Extensions.Logging.Console;

var cfg = ServiceConfig.Load(args, out var configErrors);
if (configErrors.Count > 0)
{
    foreach (var e in configErrors) Console.Error.WriteLine($"config error: {e}");
    return 2;
}

var builder = WebApplication.CreateBuilder(args);
builder.Logging.ClearProviders();
builder.Logging.AddJsonConsole(o =>
{
    o.IncludeScopes = true;                       // correlation_id rides on a logging scope
    o.TimestampFormat = "yyyy-MM-ddTHH:mm:ss.fffZ";
    o.UseUtcTimestamp = true;
    o.JsonWriterOptions = new JsonWriterOptions { Indented = false };
});
builder.WebHost.ConfigureKestrel(k =>
{
    k.Limits.MaxRequestBodySize = cfg.MaxBodyBytes;
    k.Limits.RequestHeadersTimeout = TimeSpan.FromSeconds(cfg.RequestTimeoutS);
});
builder.WebHost.UseUrls($"http://{cfg.Host}:{cfg.Port}");
builder.Services.Configure<HostOptions>(o => o.ShutdownTimeout = TimeSpan.FromSeconds(cfg.ShutdownGraceS));
builder.Services.AddRequestTimeouts(o => o.DefaultPolicy = new RequestTimeoutPolicy
{
    Timeout = TimeSpan.FromSeconds(cfg.RequestTimeoutS),
    TimeoutStatusCode = 408,
});
builder.Services.AddSingleton(cfg);
builder.Services.AddSingleton<ShutdownState>();
builder.Services.AddSingleton<ItemStore>();
// Pluggable readiness: register one IReadyCheck per dependency (DB ping, queue, mount).
builder.Services.AddSingleton<IReadyCheck>(new DelegateCheck("config_loaded", () => (true, "")));

var app = builder.Build();
var log = app.Logger;
var state = app.Services.GetRequiredService<ShutdownState>();

app.Lifetime.ApplicationStopping.Register(() =>
{
    state.Draining = true;                         // /readyz answers 503 from here on
    log.LogInformation("shutdown: readiness off");
    Thread.Sleep(TimeSpan.FromSeconds(cfg.DrainDelayS)); // let the balancer notice before Kestrel stops
});

app.Use(async (ctx, next) =>
{
    var cid = Correlation.From(ctx.Request.Headers, out var source);
    ctx.Response.Headers["X-Correlation-ID"] = cid;
    ctx.Response.Headers["Cache-Control"] = "no-store";
    ctx.Response.Headers["X-Content-Type-Options"] = "nosniff";
    var sw = Stopwatch.StartNew();
    using (log.BeginScope(new Dictionary<string, object> { ["correlation_id"] = cid, ["cid_source"] = source,
               ["service"] = cfg.Name, ["version"] = cfg.Version, ["env"] = cfg.Env }))
    {
        try { await next(); }
        catch (BadHttpRequestException ex) when (ex.StatusCode == 413)
        {
            ctx.Response.StatusCode = 413;
            await ctx.Response.WriteAsJsonAsync(new { error = $"body exceeds {cfg.MaxBodyBytes} bytes" });
        }
        var status = ctx.Response.StatusCode;
        var level = status >= 500 ? LogLevel.Error : status >= 400 ? LogLevel.Warning
                  : (ctx.Request.Path == "/healthz" || ctx.Request.Path == "/readyz") ? LogLevel.Debug : LogLevel.Information;
        log.Log(level, "{method} {path} {status} {duration_ms}", ctx.Request.Method, ctx.Request.Path.Value, status,
                Math.Round(sw.Elapsed.TotalMilliseconds, 2));
    }
});
app.UseRequestTimeouts();

app.MapGet("/healthz", () => Results.Json(new { status = "ok" }));
app.MapGet("/readyz", async (IEnumerable<IReadyCheck> checks) =>
{
    var results = new List<object>();
    var ok = true;
    if (state.Draining) { results.Add(new { name = "shutdown", ok = false, ms = 0.0, detail = "draining" }); ok = false; }
    foreach (var c in checks)
    {
        var sw = Stopwatch.StartNew();
        bool good; string detail;
        try { (good, detail) = await c.CheckAsync(); }
        catch (Exception ex) { good = false; detail = $"{ex.GetType().Name}: {ex.Message}"; }
        ok &= good;
        results.Add(new { name = c.Name, ok = good, ms = Math.Round(sw.Elapsed.TotalMilliseconds, 2), detail });
    }
    return Results.Json(new { status = ok ? "ready" : "not_ready", checks = results }, statusCode: ok ? 200 : 503);
});
app.MapGet("/version", () => Results.Json(new { name = cfg.Name, version = cfg.Version, commit = cfg.Commit, build_time = cfg.BuildTime }));

app.MapGet("/api/v1/items", (ItemStore s) => Results.Json(new { items = s.List() }));
app.MapGet("/api/v1/items/{id:int}", (int id, ItemStore s) =>
    s.Get(id) is { } item ? Results.Json(item) : Results.Json(new { error = "item not found" }, statusCode: 404));
app.MapPost("/api/v1/items", async (HttpRequest req, ItemStore s) =>
{
    if (!req.HasJsonContentType()) return Results.Json(new { error = "Content-Type must be application/json" }, statusCode: 415);
    JsonElement body;
    try { body = await JsonSerializer.DeserializeAsync<JsonElement>(req.Body); }
    catch (JsonException ex) { return Results.Json(new { error = "body is not valid JSON", errors = new[] { ex.Message } }, statusCode: 400); }
    var errs = ItemStore.Validate(body);
    if (errs.Count > 0) return Results.Json(new { error = "invalid item", errors = errs }, statusCode: 400);
    return Results.Json(s.Add(body), statusCode: 201);
});

app.Run();
return 0;

// ------------------------------------------------------------------------------------------------
public sealed class ServiceConfig
{
    public string Name { get; set; } = "example-service";
    public string Version { get; set; } = "0.0.0";
    public string Commit { get; set; } = "unknown";
    public string BuildTime { get; set; } = "unknown";
    public string Env { get; set; } = "local";
    public string Host { get; set; } = "127.0.0.1";
    public int Port { get; set; } = 8080;
    public double RequestTimeoutS { get; set; } = 10;
    public long MaxBodyBytes { get; set; } = 65536;
    public double DrainDelayS { get; set; } = 0;
    public double ShutdownGraceS { get; set; } = 10;

    public static ServiceConfig Load(string[] args, out List<string> errors)
    {
        errors = new List<string>();
        var c = new ServiceConfig();
        string? Env(string k) => Environment.GetEnvironmentVariable(k) is { Length: > 0 } v ? v : null;
        c.Name = Env("SERVICE_NAME") ?? c.Name;
        c.Version = Env("SERVICE_VERSION") ?? c.Version;
        c.Commit = Env("SERVICE_COMMIT") ?? c.Commit;
        c.BuildTime = Env("SERVICE_BUILD_TIME") ?? c.BuildTime;
        c.Env = Env("SERVICE_ENV") ?? c.Env;
        c.Host = Env("SERVICE_HOST") ?? c.Host;
        var port = Env("SERVICE_PORT");
        for (var i = 0; i < args.Length - 1; i++) if (args[i] == "--port") port = args[i + 1];
        if (port != null && !int.TryParse(port, out var p)) errors.Add($"port: not an integer: {port}");
        else if (port != null) c.Port = int.Parse(port);
        if (c.Port < 0 || c.Port > 65535) errors.Add("port: must be 0..65535");
        if (!Regex.IsMatch(c.Name, "^[a-z][a-z0-9-]{0,62}$")) errors.Add("name: lowercase letters, digits and '-', starting with a letter");
        foreach (var (k, v) in new[] { ("version", c.Version), ("commit", c.Commit), ("build_time", c.BuildTime), ("env", c.Env), ("host", c.Host) })
            if (string.IsNullOrWhiteSpace(v)) errors.Add($"{k}: must be a non-empty string");
        return c;
    }
}

public sealed class ShutdownState { public volatile bool Draining; }

public interface IReadyCheck { string Name { get; } Task<(bool ok, string detail)> CheckAsync(); }

public sealed class DelegateCheck : IReadyCheck
{
    private readonly Func<(bool, string)> _fn;
    public DelegateCheck(string name, Func<(bool, string)> fn) { Name = name; _fn = fn; }
    public string Name { get; }
    public Task<(bool ok, string detail)> CheckAsync() => Task.FromResult(_fn());
}

public static class Correlation
{
    private static readonly Regex CidOk = new("^[A-Za-z0-9._:-]{1,128}$", RegexOptions.Compiled);
    private static readonly Regex Tp = new("^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$", RegexOptions.Compiled);

    public static string From(IHeaderDictionary h, out string source)
    {
        var cid = h["X-Correlation-ID"].ToString().Trim();
        if (CidOk.IsMatch(cid)) { source = "header"; return cid; }
        var m = Tp.Match(h["traceparent"].ToString().Trim().ToLowerInvariant());
        if (m.Success && m.Groups[1].Value != new string('0', 32)) { source = "traceparent"; return m.Groups[1].Value; }
        source = "minted";
        return Guid.NewGuid().ToString("N");
    }
}

public sealed record Item(int id, string name, int quantity, string[] tags);

public sealed class ItemStore
{
    private readonly ConcurrentDictionary<int, Item> _items = new();
    private int _next;
    public IEnumerable<Item> List() => _items.Values.OrderBy(i => i.id);
    public Item? Get(int id) => _items.TryGetValue(id, out var i) ? i : null;

    public Item Add(JsonElement b)
    {
        var id = Interlocked.Increment(ref _next);
        var qty = b.TryGetProperty("quantity", out var q) ? q.GetInt32() : 0;
        var tags = b.TryGetProperty("tags", out var t) ? t.EnumerateArray().Select(x => x.GetString()!).ToArray() : Array.Empty<string>();
        var item = new Item(id, b.GetProperty("name").GetString()!, qty, tags);
        _items[id] = item;
        return item;
    }

    public static List<string> Validate(JsonElement b)
    {
        var errs = new List<string>();
        if (b.ValueKind != JsonValueKind.Object) { errs.Add("body: must be a JSON object"); return errs; }
        foreach (var p in b.EnumerateObject().Select(p => p.Name).Where(n => n is not ("name" or "quantity" or "tags")).OrderBy(n => n, StringComparer.Ordinal))
            errs.Add($"{p}: unknown field");
        if (!b.TryGetProperty("name", out var n) || n.ValueKind != JsonValueKind.String || n.GetString()!.Trim().Length is < 1 or > 100)
            errs.Add("name: required string, 1..100 characters");
        if (b.TryGetProperty("quantity", out var q) && (q.ValueKind != JsonValueKind.Number || !q.TryGetInt32(out var qi) || qi < 0))
            errs.Add("quantity: integer >= 0");
        if (b.TryGetProperty("tags", out var t) && (t.ValueKind != JsonValueKind.Array || t.GetArrayLength() > 20
            || t.EnumerateArray().Any(x => x.ValueKind != JsonValueKind.String || string.IsNullOrEmpty(x.GetString()))))
            errs.Add("tags: list of up to 20 non-empty strings");
        return errs;
    }
}
