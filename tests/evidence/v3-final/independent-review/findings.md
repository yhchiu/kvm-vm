# Guest IP recovery review

The fixed intake was `f7ed5c3b8686ed3a94d809029550fc2adff3d3c9`. The Phase 9
report predates this implementation. Production cutover remains gated.

| Finding | Severity | Consequence and evidence | Fix and retest |
| --- | --- | --- | --- |
| Incomplete journal accepted for inspection | Medium | An interrupted operation with a malformed policy path, state/config digest, seed description, or boolean schema version offered recovery choices. Five parameterized inspection tests failed on intake. | `94c28ac` validates the fields during load. The five cases now reject the record and preserve its bytes. |
| Empty live seed rejected after eject | High | On a running v2.1.0-created Debian 13 guest, SIGTERM after successful live eject left a durable POLICY_SAVED journal. The live read-only file CD-ROM had an index-only source. The persistent XML retained the seed. The original recovery returned “Unexpected live CD-ROM source”. | `dbd2556` accepts the numeric libvirt index on an otherwise empty file source. Reusing the very same journal restored the previous static address and reattached the seed. A regression also checks rejection of a different file. |
| Guest write lacked a live system disk binding | High | The IP identity check inspected UUID and NIC on both views. State v1 has no stored domain UUID. With seed updates disabled the legacy writer had no proof the running guest used the managed disk. Native policy lookup checked the persistent disk only. | `c499a83` checks the canonical managed disk in both applicable XML views at the existing identity checkpoints. The regression rejects a divergent live disk before dispatch or journal creation. The selected IP, migration and native lifecycle tests passed. |
| Legacy restore checked pending operations outside the lock | High | The standalone restore writer checked the destination before starting the backup engine. Another writer could acquire the lifecycle lock and create a pending IP allocation during disk reconstruction. | `32f7859` takes the shared lock before destination checks and holds it through publication and verification. Tests inspect the lock when the engine is reached, preserve a competing lock, and verify cleanup after errors. The subsequent real-engine legacy full restore booted successfully on an isolated target. |

## Semantics checked during review

* The host creates the journal before staging and dispatch. The recovery chooser
  reads the original policy and selected families. Its phase can lag guest and
  media changes. In the real after-dispatch SIGKILL case the dead host left
  its directory lock. Recovery initially failed during guest maintenance and
  succeeded on retry after the guest operation finished.
* Recovery claims the current token under the guest maintenance flock, saves a
  fresh token to the journal, then dispatches the next apply. The durable guest
  marker is needed if an earlier call can still arrive. The guest also retains
  per-token backups. Their long-term storage cost and delayed backend actions
  remain review items.
* Snapshot, backup and migration acceptance must distinguish external writers
  from commands participating in the shared state-directory lock. The tests
  above do not establish end-to-end backup consistency or tenant isolation.
