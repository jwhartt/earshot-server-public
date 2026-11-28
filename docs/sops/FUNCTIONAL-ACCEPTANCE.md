# Functional acceptance test plan

Version 1.0 | 2026-11-26 | Maintainer-controlled operational procedure

Scope: a self-hosted Earshot installation. Proposed procedure; no deployment or risk acceptance authorized by this document. Run as authorized root operator; never paste credentials or raw private reports into GitHub. Preserve evidence outside distributable source.

## Scope and execution
Execute on demo with authorized test administrator and two distinct ordinary test users, synthetic/approved media and supported iOS device; repeat appropriate non-destructive smoke checks on production only after authorized promotion. Record exact server image/source, iOS version/build, OS/device, network, timestamp, tester, expected/actual, evidence reference and PASS/FAIL/BLOCKED/NOT RUN. All below initially NOT RUN in this plan. Use no production secrets, redact tokens and personal data. Test failures block release unless explicitly dispositioned by owner.

| ID | Action | Expected evidence |
|---|---|---|
| FA-01 | Login with valid and invalid credentials | Correct role, invalid rejected; no credential leakage |
| FA-02 | Two users create distinct progress, favorites, bookmarks and collections; attempt access to other user's data | Only own records accessible; admin-only routes denied to ordinary users |
| FA-03 | Browse/search known demo library and metadata | Correct library, cover, title, author and chapters; no production-only titles |
| FA-04 | Play multiple formats, seek forward/back, resume and change chapters | Correct audio, byte-range behavior and position |
| FA-05 | Download then disconnect network, play/seek and reconnect | Offline playback works; sync consistent |
| FA-06 | Background, lock screen, interruption and resume | Expected playback and controls; no crash |
| FA-07 | Sync progress between devices and concurrent updates | Correct monotonic/expected conflict behavior and user isolation |
| FA-08 | Logout/revoke token; test expired token using disposable data | Protected endpoint denies old token; fresh login succeeds |
| FA-09 | Test book request and configured notification with approved test recipient | Correct request and delivery; no secret leakage; no unintended duplicate |
| FA-10 | Verify public demo and production routing with authorized accounts | Correct environment/library, TLS and expected Access policy; health JSON alone insufficient |
| FA-11 | Test disconnect, reconnect and representative load in isolated environment | No unexpected crash, bounded resources, documented latency/error results |
| FA-12 | Scan exact candidate with current Trivy DB, review all severity findings and secret coverage | Recorded image ID, tool/database versions and disposition |
| FA-13 | Restore verified staging backup in isolation per recovery SOP | Identity, integrity, data and functional acceptance; elapsed RTO/RPO recorded |
| FA-14 | Verify security headers, token digest, port exposure and host mount confidentiality | Evidence of controls, outstanding risk disposition |
| FA-15 | Beta observation and maintainer sign-off | Named reviewer, date, known defects and explicit release decision |

## Evidence record template
Test ID: ; image/source: ; client build/device: ; timestamp UTC: ; tester: ; expected: ; observed: ; result: NOT RUN; sanitized evidence path: ; defect/POA&M ID: ; retest: ; reviewer: .

## Release decision
All required cases pass or have explicit owner disposition; no unresolved critical gate. Separate production authorization required. Existing automated reports are supporting evidence only. No acceptance is inferred from this document.
