# serve layer

Aggregates and extracts shaped for one consumer each: `serve_<purpose>`. Consumers read only this
layer; anything they need that is not here is a new serve view, not a direct read of curated.
