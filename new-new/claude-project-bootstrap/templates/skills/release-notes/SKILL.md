---
name: release-notes
description: Draft release notes for {{project_name}} from the git history between two refs. Drafts only; a person publishes.
---

# release-notes

1. Ask for (or default to) the range: the last tag to `HEAD`.
2. Read `git log --no-merges <from>..<to>` and `git diff --stat <from>..<to>`.
3. Group changes into **Added / Changed / Fixed / Security / Removed**. One line each, in user terms,
   not commit-message terms.
4. List anything that needs action from a reader (config change, migration, new permission) under
   **Upgrade notes** at the top.
5. Write the draft to `out/release-notes-<to>.md`. Never tag, push or publish.
