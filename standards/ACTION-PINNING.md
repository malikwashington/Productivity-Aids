# Action pinning

- The kit uses one `actions/checkout` version everywhere: every workflow, template, exporter string and test that shows a pin.
- A pin is the full 40-character commit SHA, one space, then `# vX.Y.Z`: `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1`.
- The owner allowlist is `actions` and `astral-sh`. It is `allowed_owners` in `new-new/pipeline-lint/pipeline-lint.example.json` and `new-new/project-forge/templates/common/forge-pipeline-lint.json`.
- To bump the pin, resolve the new tag with `gh api repos/actions/checkout/git/ref/tags/<tag>` (dereference once more if it returns `"type": "tag"`), then change every file in one commit.
- `kit/system_tests_runner/tests/test_action_pins.py` fails if two different pins exist anywhere in the kit or in `devtools/templates`. Deliberately bad, dirty and clean fixtures are skipped.
