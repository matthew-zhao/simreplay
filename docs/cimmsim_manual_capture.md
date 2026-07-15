# C-ImmSim manual capture boundary

SimReplay currently treats the hosted C-ImmSim service as a **human-operated external source**, not
as an automatable engine dependency. The `manual_external_capture` contract records enough
provenance to inspect and develop parsers without implying a stronger scientific or operational
claim.

Each capture consists of:

1. A pre-submission request containing a timestamp, service origin, explicit seed, opaque input
   hashes, a submission-UI snapshot hash, a terms snapshot hash, and a fail-closed execution policy.
2. A post-run receipt containing the external job ID, capture timestamp, nullable engine build ID,
   operator attestations, result-UI hash, and a content-addressed artifact manifest.
3. A local import record created only after every retained artifact's byte length and SHA-256 digest
   have been verified.

The schema requires an interactive human operator and forbids remote automation and CI submission.
It does not provide a browser client, queue poller, or service scraper. Those capabilities remain
gated on explicit service permission and a stable execution interface.

The import status is always `unverified_remote_report`. Its content class is `simulator_output`,
while `biological_ground_truth` and `reward_eligible` are always false. PDFs and images may be
retained as provenance artifacts, but numerical reward extraction or plot digitization from them is
forbidden. Until a stable build and raw numerical outputs are available, these captures support only
parser and provenance development; they cannot mint SimReplay labels.
