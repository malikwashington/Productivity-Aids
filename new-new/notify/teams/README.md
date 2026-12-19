# teams/

`teams_card.py` builds the JSON a Workflows-style channel webhook accepts: `{"type":"message","attachments":[<Adaptive Card>]}`. It writes the file and prints the `notify.py send --payload-file` argv. It never posts. Put the webhook URL in an env var (`url_env`), because the URL is itself a credential. Not executed against a live tenant.
