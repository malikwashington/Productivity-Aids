// CorrelationMiddleware.cs - log-kit for ASP.NET Core: correlation id in, scope on every log line,
// id echoed and propagated, secrets redacted. In-box packages only (Microsoft.AspNetCore.App).
//
// NOT COMPILED HERE (no .NET SDK in the authoring environment). Targets net8.0.
//
// Wire-up in Program.cs:
//   builder.Logging.ClearProviders();
//   builder.Logging.AddJsonConsole();                       // options come from appsettings.Logging.json
//   builder.Services.AddSingleton(LogRedactor.FromConfig(builder.Configuration.GetSection("LogKit:Redaction")));
//   builder.Services.AddTransient<CorrelationHandler>();
//   builder.Services.AddHttpClient("downstream").AddHttpMessageHandler<CorrelationHandler>();
//   var app = builder.Build();
//   app.UseMiddleware<CorrelationMiddleware>();
//
// Log with structured templates; values pass through LogRedactor when you call log.Safe(...):
//   log.LogInformation("order accepted {event} {order_id}", "order.accepted", 42);
//
// The JSON console formatter writes {"Timestamp","EventId","LogLevel","Category","Message","State",
// "Scopes"}. Field names differ from SCHEMA.md; logq.py reads them through --where on the nested
// path (Scopes.0.correlation_id), or map them at the collector. See ../README.md.
using System.Diagnostics;
using System.Text.RegularExpressions;

public static class CorrelationContext
{
    private static readonly AsyncLocal<string?> _cid = new();
    private static readonly AsyncLocal<string?> _span = new();
    public static string? CorrelationId { get => _cid.Value; set => _cid.Value = value; }
    public static string? SpanId { get => _span.Value; set => _span.Value = value; }

    private static readonly Regex CidOk = new("^[A-Za-z0-9._:-]{1,128}$", RegexOptions.Compiled);
    private static readonly Regex Tp = new("^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$", RegexOptions.Compiled);

    public static (string cid, string? parent, string source) FromHeaders(IHeaderDictionary h)
    {
        var cid = h["X-Correlation-ID"].ToString().Trim();
        if (CidOk.IsMatch(cid)) return (cid, null, "header");
        var m = Tp.Match(h["traceparent"].ToString().Trim().ToLowerInvariant());
        if (m.Success && m.Groups[1].Value != new string('0', 32)) return (m.Groups[1].Value, m.Groups[2].Value, "traceparent");
        return (Guid.NewGuid().ToString("N"), null, "minted");
    }

    public static string TraceIdFor(string cid) =>
        Regex.IsMatch(cid, "^[0-9a-f]{32}$") ? cid
        : Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(cid)))[..32].ToLowerInvariant();
}

public sealed class CorrelationMiddleware
{
    private readonly RequestDelegate _next;
    private readonly ILogger<CorrelationMiddleware> _log;
    public CorrelationMiddleware(RequestDelegate next, ILogger<CorrelationMiddleware> log) { _next = next; _log = log; }

    public async Task InvokeAsync(HttpContext ctx)
    {
        var (cid, parent, source) = CorrelationContext.FromHeaders(ctx.Request.Headers);
        CorrelationContext.CorrelationId = cid;
        CorrelationContext.SpanId = Guid.NewGuid().ToString("N")[..16];
        ctx.Response.Headers["X-Correlation-ID"] = cid;
        var sw = Stopwatch.StartNew();
        using (_log.BeginScope(new Dictionary<string, object?>
               { ["correlation_id"] = cid, ["span_id"] = CorrelationContext.SpanId, ["parent_span_id"] = parent, ["cid_source"] = source }))
        {
            try { await _next(ctx); }
            finally
            {
                var status = ctx.Response.StatusCode;
                var level = status >= 500 ? LogLevel.Error : status >= 400 ? LogLevel.Warning : LogLevel.Information;
                _log.Log(level, "{method} {path} {status} {event} {duration_ms}", ctx.Request.Method, ctx.Request.Path.Value,
                         status, "http.request", Math.Round(sw.Elapsed.TotalMilliseconds, 2));
            }
        }
    }
}

/// <summary>Adds X-Correlation-ID and traceparent to every outgoing HttpClient request.</summary>
public sealed class CorrelationHandler : DelegatingHandler
{
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
    {
        var cid = CorrelationContext.CorrelationId ?? Guid.NewGuid().ToString("N");
        var span = CorrelationContext.SpanId ?? Guid.NewGuid().ToString("N")[..16];
        req.Headers.Remove("X-Correlation-ID");
        req.Headers.TryAddWithoutValidation("X-Correlation-ID", cid);
        req.Headers.Remove("traceparent");
        req.Headers.TryAddWithoutValidation("traceparent", $"00-{CorrelationContext.TraceIdFor(cid)}-{span}-01");
        return base.SendAsync(req, ct);
    }
}

/// <summary>Same rules as python/log_kit.py: deny-listed keys and secret-shaped values -> [REDACTED].</summary>
public sealed class LogRedactor
{
    public const string Redacted = "[REDACTED]";
    private readonly string[] _deny;
    private readonly HashSet<string> _allow;
    private readonly Regex[] _patterns;

    public static readonly string[] DefaultDeny = { "password", "passwd", "pwd", "secret", "token", "authorization", "api_key",
        "apikey", "cookie", "set-cookie", "private_key", "client_secret", "credential", "session", "ssn", "x-api-key" };
    public static readonly string[] DefaultAllow = { "token_count", "tokens", "input_tokens", "output_tokens", "session_count" };
    public static readonly string[] DefaultPatterns = {
        @"\bbearer\s+[a-z0-9._~+/=-]{8,}",
        @"\b(proxy-)?authorization\s*[:=]\s*\S+(\s+[a-z0-9._~+/=-]{8,})?",
        @"\beyJ[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}",
        @"\bAKIA[0-9A-Z]{16}\b",
        @"\bgh[pousr]_[a-z0-9]{30,}",
        @"\bxox[abprs]-[a-z0-9-]{10,}",
        @"\bsk-[a-z0-9_-]{20,}",
        @"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)",
        @"\b(password|passwd|pwd|secret|token|api[_-]?key)\s*[=:]\s*[^\s,;&""']+",
        @"\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^@\s/]+@",
    };

    private static string Norm(string k) => Regex.Replace(k.ToLowerInvariant(), @"[-_\s]", "");

    public LogRedactor(IEnumerable<string>? deny = null, IEnumerable<string>? allow = null, IEnumerable<string>? patterns = null)
    {
        _deny = (deny ?? DefaultDeny).Select(Norm).ToArray();
        _allow = (allow ?? DefaultAllow).Select(Norm).ToHashSet();
        _patterns = (patterns ?? DefaultPatterns).Select(p => new Regex(p, RegexOptions.IgnoreCase | RegexOptions.Compiled)).ToArray();
    }

    public static LogRedactor FromConfig(IConfigurationSection s) => new(
        s.GetSection("deny_keys").Get<string[]>(), s.GetSection("allow_keys").Get<string[]>(), s.GetSection("value_patterns").Get<string[]>());

    public bool KeyDenied(string key) { var n = Norm(key); return !_allow.Contains(n) && _deny.Any(d => d.Length > 0 && n.Contains(d)); }

    public string Text(string s) => _patterns.Aggregate(s, (acc, p) => p.Replace(acc, Redacted));

    public object? Value(string key, object? v) => KeyDenied(key) ? Redacted : v is string str ? Text(str) : v;
}
