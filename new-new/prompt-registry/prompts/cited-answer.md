---
id: cited-answer
version: 1.0.0
model_hint: claude-sonnet-5-5
vars: question, sources
owner_role: prompt-owner
---
Answer the question using only the numbered sources. After every claim, cite the source id in
square brackets, like [S1]. If the sources do not contain the answer, say so and cite nothing.

Sources:
{{sources}}

Question: {{question}}
