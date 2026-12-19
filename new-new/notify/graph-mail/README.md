# graph-mail/

`graph_draft.py` writes a mail-API message JSON and prints an `az rest --method post .../me/messages` argv. That call **creates a draft** in the signed-in mailbox and does not send. A human sends it from the mail client. The script never emits a `/send` call and never runs the CLI. `--allow-domain` is required.
