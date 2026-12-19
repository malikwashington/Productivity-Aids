# bedrock

`settings.fragment.json` routes Claude Code through Amazon Bedrock. Merge it with
`init --provider bedrock`, then replace every `<placeholder>` in `.claude/settings.json`.

- Credentials come from the AWS CLI profile named in `AWS_PROFILE` (SSO or role); no key is ever
  written into settings. Check access first with `aws sts get-caller-identity --profile <name>`.
- Model ids are the Bedrock inference-profile ids your account has enabled for the Claude models;
  list them with `aws bedrock list-inference-profiles --region <aws-region>`.
- Not executed here: these commands and the fragment were not run against a live account.
