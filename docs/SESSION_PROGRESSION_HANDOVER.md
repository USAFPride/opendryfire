# Session progression source handover

## Source checkpoint

- Branch: `fix/session-progression-integrity`
- Current source base: `c6d7eb88ad1dd636dbd444a8af9d53b4008d7bb1`
- Latest committed correction: `386e3a44a01f7d412fd6570739aa8bf7236138f9`
- Changes in this handover: documentation and the unused `timezone` import cleanup, pending the final isolated regression and commit.

## Preserved software corrections

- Session finalization replays retained misses and classified flashes in chronological order through one progression state.
- Result rows, markers and persisted event fields remain associated with their event.
- A new session clears prior displayed rows and marker lists when Start is pressed, before the delay; saved history remains intact.
- Opt-in event lifecycle diagnostics correlate classified, finalized and persisted events by session event ID. They are disabled by default with `OPENDRYFIRE_EVENT_DIAGNOSTICS` unset.
- Overlay revision compatibility correction is present in the source ancestry; it uses shared target geometry and saved lock transformation.

## Acceptance evidence

Evidence package: `C:\projects\opendryfire\OpenDryFire-Acceptance-Evidence`.
The recovered runtime log, its separately matched disposable profile copy,
earlier distinct profile records, and verified SHA-256 manifests are under
`collected-original-runtime`. The README documents both profile origins and
the 12-session/32-event log-to-JSONL consistency result. Five undocumented
sessions count only as software record-integrity evidence, not physical
acceptance.

## Outstanding issues

- Operator-reported visible events missing from final session records. Logged and persisted events reconcile; event completeness is not established.
- Operator-reported initial classification discrepancy. The operator expected a different score for one event; correct physical classification is not independently established.
- Operator-reported oversized overlay following re-lock. Source shares geometry and lock transformation between rendering and classification; the physical scale cause remains unresolved.
- Earlier intermittent overlay visibility symptom remains unresolved.
- Test-isolation incident: a disposable test home contained a Malwarebytes log. Whether that log was removed during earlier cleanup could not be confirmed.

These are separate from the verified synthetic software corrections. Physical
acceptance is incomplete; the evidence package is not release approval.
