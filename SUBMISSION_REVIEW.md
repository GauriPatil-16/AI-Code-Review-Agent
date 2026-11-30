# Submission review

Status: user approved a local commit. No GitHub push is authorized or performed.

## Safe Git audit

The original index contained 50 backend files. Local backend-only exclusions hid the frontend, README, Compose file and documentation; those exclusion entries were backed up and removed. All 50 stored Git blobs and proposed working files were scanned for exact current private credentials and recognized token/private-key formats. No matches were detected; this does not guarantee detection of unknown or encoded historic secrets. No private environments, databases or runtime backups were tracked.

## Publication boundary

SUBMISSION_FILES.txt is the explicit proposed file list. Only sanitized copies under evaluation/results/submission are proposed for evaluation evidence. Original results, private settings, local databases, dependencies, caches, logs and backups remain on the laptop and are ignored. The seeded fixture files will be ordinary files, not an unavailable Git submodule. Local nested Git metadata remains private.

## Fresh-export verification

A fresh submission export containing only the proposed files was created in a temporary directory, without private environment files, databases, virtual environments, node_modules or nested Git metadata. The documented Python and frontend dependencies were installed into new isolated environments.

| Check | Actual result |
| --- | --- |
| Fresh Python requirements installation | Completed successfully |
| Fresh Python dependency compatibility | No broken requirements |
| Fresh-export backend tests | 340 passed, 26 skipped, 1 existing Authlib deprecation warning; 146.92 seconds |
| Fresh-export frontend tests | 101 passed |
| Fresh-export frontend lint/build | Passed; existing Monaco bundle-size warning remains |
| Isolated backend, Swagger docs and frontend startup | HTTP 200 for all three |
| Documentation links | README, expected cases, evaluation report and fix guide links checked |
| Sanitized evaluation copies | Laptop paths and host identity removed; all numeric results unchanged |

The 26 skips are 25 opt-in live AI evaluations plus the real Docker test because Docker is unavailable. No new billable model benchmark or GitHub write was performed in this pass. The frontend lockfile retains the existing ESLint deprecation warning; dependencies were not upgraded in the working project.

This verifies a clean export equivalent to the proposed commit contents. An actual remote fresh clone awaits an approved push. Users must supply their own private credentials; empty examples are included. Local source, application logic, frontend design, private configuration and production data were preserved. Only submission rules, documentation, test-result sanitization and the test-only fixture metadata portability check changed.

## Reviewable file list

SUBMISSION_FILES.txt lists all 203 files in the proposed commit snapshot. Git staging uses these explicit files, including fixture source as regular files; no submodule, raw private results, dependencies, backups or secret files are included.
