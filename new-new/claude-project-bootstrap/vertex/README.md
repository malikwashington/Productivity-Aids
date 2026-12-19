# vertex

`settings.fragment.json` routes Claude Code through Google Cloud Vertex AI. Merge it with
`init --provider vertex`, then replace every `<placeholder>` in `.claude/settings.json`.

- Credentials come from Application Default Credentials (`gcloud auth application-default login`
  or a workload identity); nothing secret goes into settings.
- Use the Vertex model ids enabled for the Claude models in your project and region.
- Not executed here: the fragment was not run against a live project.
