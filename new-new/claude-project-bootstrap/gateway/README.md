# gateway

`settings.fragment.json` routes Claude Code through an internal LLM gateway / proxy that exposes the
Anthropic Messages API. Merge it with `init --provider gateway`.

- `ANTHROPIC_BASE_URL` is a placeholder host (`llm-gateway.example.com`): replace it.
- The token is never stored in settings. `apiKeyHelper` names a script that prints it at run time,
  e.g. one that reads a secret store or an env var by *name*. A minimal helper:

  ```bash
  #!/usr/bin/env bash
  # prints the gateway token from the env var named in GATEWAY_TOKEN_ENV (default LLM_GATEWAY_TOKEN)
  printf '%s' "${!GATEWAY_TOKEN_ENV:-$LLM_GATEWAY_TOKEN}"
  ```

- If the gateway fronts Bedrock or Vertex, set `CLAUDE_CODE_USE_BEDROCK` / `CLAUDE_CODE_USE_VERTEX`
  and the matching `CLAUDE_CODE_SKIP_BEDROCK_AUTH` / `CLAUDE_CODE_SKIP_VERTEX_AUTH` per the gateway's
  own instructions.
- Not executed here: no gateway was called.
