# Claude Desktop wiring

Merge `claude_desktop_config.snippet.json` into `claude_desktop_config.json` (Settings > Developer >
Edit Config), then restart the app. Use absolute paths: the app does not start in your project folder.
Desktop does not expand env vars in `args`, so keep secrets in the launching environment and refer to
them by name in the server config (`headers_env`, `secret_env`). Logs written to stderr appear in the
app's MCP log files.
