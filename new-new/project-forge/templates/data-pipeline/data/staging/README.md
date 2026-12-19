# staging layer

Typed, de-duplicated, lower-cased codes, one row per business key: `stg_<entity>` (see
`migrations/V0002__layers.sql`). No joins across sources yet. dq-assert checks keys and values here.
