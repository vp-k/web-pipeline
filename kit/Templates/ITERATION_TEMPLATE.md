# Iteration Log

| Attempt | UTC time | Failure class | Fingerprint | Change | Result |
|---|---|---|---|---|---|

Usage and renewal grants are cumulative across revisions; revision never resets
them. `attempts` counts every Fast/Task/Phase/Full run, while `failed_attempts`
counts failures since the last covering PASS and spends the failure budget. Record additional budget with `loop renew`,
not by editing limits or deleting history. Approval gates are not cleared by renew. A
reached same-failure or external-retry stop is released only by a renew that records
its reason: the user's, or an independent diagnosis bound to a recorded run within the
`autonomy` bounds; a count below its stop is kept.
