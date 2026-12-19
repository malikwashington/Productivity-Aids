# slack/

`slack_blocks.py` builds an incoming-webhook Block Kit payload (fallback `text` plus `blocks`). It escapes `&`, `<` and `>` in user text, so `<!channel>`-style mentions cannot be injected. It prints the `notify.py send --payload-file` argv and never posts. Keep the webhook URL in an env var (`url_env`). Not executed against a live workspace.
