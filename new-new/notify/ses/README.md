# ses/

`ses_draft.py` writes an SES v2 `send-email` request file (`--cli-input-json` shape) and prints the `aws sesv2 send-email` argv for a person to run after review. SES has no draft folder, so the request file is the draft. `--allow-domain` is required, and the script refuses recipients outside it. The CLI is never called.
