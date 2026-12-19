# curated layer

Conformed entities joined across sources, tenant key carried on every row: `cur_<entity>`. A join is
always on the business key AND the tenant key, so one tenant's rows can never pick up another's.
