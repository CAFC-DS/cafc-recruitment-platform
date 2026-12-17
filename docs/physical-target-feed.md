# Physical Score feed operations

The staff-only `/players/{id}/physical-data` endpoint reads only the selected
player's matched summary and does not expose the snapshot or external identity
map. An absent feed is normal and does not affect other scoring endpoints.

## Preferred source: private object

Set `PHYSICAL_TARGET_BUCKET_KEY=published/physical/physical_target.json` on
the backend. The bucket, endpoint, region, and credentials come from its existing
`DATA_SCORES_*` settings. Do not add an object ACL, copy data into a repository
or static site, or reuse `published/latest.json`. Upload one complete validated
JSON object in a single replace operation. Unset the key to disable that source.
The index refreshes every minute, and transient failures use the last good
index for up to 15 minutes. Access denial/deletion discards it on next refresh.

## Optional one-off source: private service variables

If the private object is not configured, the backend accepts the reduced scorer
sidecar as base64-encoded gzip split across contiguous
`PHYSICAL_TARGET_INLINE_01`…`PHYSICAL_TARGET_INLINE_64` variables (no line breaks;
each part at most 8,192 characters). Set `PHYSICAL_TARGET_INLINE_SHA256` to the
lowercase SHA-256 hex of the **compressed bytes** before base64 encoding. Batch
all values in one backend configuration update, removing stale numbered chunks.
Do not use the frontend environment. Do not combine with `PHYSICAL_TARGET_FILE`.
An explicitly configured bucket does not fall back to inline or the local file.

Use exporter version `skillcorner_championship_physical_v1`, source `SkillCorner`, and
score scale 100/110. The reader rejects workbook-derived player scores in every
mode; the workbook provides position reference values, not player readings.
Do not activate the feed until SkillCorner metric definitions and the supplied
reference values have been verified to be comparable.
Include the seven metric definitions, matching benchmarks, and verified aggregate
rows only. Keep numeric canonical or provider IDs, club, position, match count,
score and per-metric value/score. Remove player names, raw tracking-provider IDs,
per-match data, and unmatched rows. No snapshots are bundled with application
code. To disable inline, remove the digest and all numbered parts in one change.

Inline configuration is validated in an independent background startup task;
misconfigured data leaves the feed unavailable without blocking HTTP startup.
Bucket data is not read during startup. After enabling, use an authorized linked
player profile to verify the expected score, an unlinked profile's no-match state, and the
existing authorization boundary. A successful read logs only source type and
counts of indexed canonical/provider IDs.
