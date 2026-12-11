# Changelog

All notable changes to CloudShare (IT332). The project follows a
`MAJOR.MINOR.PATCH` reading where `MINOR` marks a functional round.

## 2.0.0 — PDF fix, full interface redesign, deployment corrections

### Fixed — PDF upload rejected from the UI (critical)

**Root cause.** `sanitize_filename()` ran `werkzeug.utils.secure_filename()` on the
*whole* filename and then read the extension from the sanitised result.
`secure_filename` removes every non-ASCII character, so:

| Selected file | Old sanitised name | Old extension | Result |
|---------------|--------------------|---------------|--------|
| `ملف.pdf` | `pdf` | *(none)* | `400 unsupported_type` |
| `تقرير المشروع.pdf` | `pdf` | *(none)* | `400 unsupported_type` |
| `صورة.png` | `png` | *(none)* | `400 unsupported_type` |

Any Arabic (or otherwise non-ASCII) filename was therefore rejected regardless of
type — which is why PDF upload "did not work" for the reported workflow while a
direct API call with a Latin filename still succeeded.

**Fix.** The extension is split from the *original* name first, the stem is
sanitised on its own, and the extension is re-attached. A pure non-ASCII stem
falls back to a legal placeholder (`file.pdf`) instead of disappearing, and the
original name is preserved separately for display.

**Verified.** `pytest tests/test_upload.py tests/test_validation.py` plus a live
multipart upload of `تقرير المشروع النهائي.pdf` returning
`200 / object_key …-file.pdf / content_type application/pdf`.

### Added — content-signature validation

* `sniff_family()` classifies a payload from its own bytes (`%PDF-`, PNG magic,
  JPEG SOI, `RIFF….WEBP`, ZIP local header). A browser-supplied MIME type is no
  longer consulted anywhere in the decision.
* Renamed executables now return `400 content_mismatch` instead of being stored.
* Truncated PDFs (`%PDF-` present, no `%%EOF`) return `400 corrupted_file`.
* Binary bytes declared as a text type return `400 content_mismatch`.
* Uppercase extensions (`REPORT.PDF`) are accepted; the object key is lowercased
  so two spellings cannot create two content types for the same document.

### Added — real dashboard statistics

`app/services/upload_metrics.py` records per-process successes, failures, failure
codes and stored bytes behind a lock. `/api/dashboard` merges those counters with
a live `list_objects_v2` inventory:

| Number shown | Source |
|--------------|--------|
| Files uploaded | object count from S3 |
| Storage used | sum of object sizes returned by S3 |
| Successful uploads | process counter |
| Failed uploads + reasons | process counter, keyed by rejection code |
| Type split (PDF / images / other) | extension of each listed key |
| Nodes, leader, term, heartbeat age | node state + each peer's `/node/status` |

No figure is seeded. An unreachable bucket renders as "unavailable", never as `0`.

### Changed — complete interface redesign (Arabic RTL)

The single dark console page was replaced by a seven-page dashboard. Every
navigation entry resolves to a real route; there are no placeholder buttons.

1. **لوحة التحكم** — hero, four real statistics, recent files, type meter, node
   list, storage panel.
2. **رفع الملفات** — drag-and-drop zone, file preview (name, size, type icon),
   progress bar, success/error notifications, per-node upload history.
3. **الملفات المرفوعة** — live bucket table with presigned download links.
4. **الأنظمة الموزعة** — coordinator, term, election state, node cards with
   priority/role/term, split-brain warning, manual election, protocol log.
5. **مراقبة النظام** — live probes against `/healthz`, `/readyz`, `/leader`,
   `/api/objects` with latency, heartbeat ages, event log.
6. **التوثيق** — request pipeline, status codes, Bully explanation, three-student
   role split, endpoint list.
7. **الإعدادات** — effective configuration (read-only), policy summary, runnable
   self-check.

Design system: Cairo typeface, navy `#14213D` sidebar, royal blue `#2563EB`
primary, cyan `#06B6D4` accent, `#F4F7FB` workspace, semantic status colours.
Responsive at 320/375/414 px, tablet, laptop and desktop, with an off-canvas
sidebar and mirrored RTL spacing via logical properties.

Files: `app/templates/{base,dashboard,upload,files,cluster,monitor,docs,settings,_icons}.html`,
`app/static/{app.css,app.js}`. The old `console.html`, `console.css` and
`console.js` were removed.

### Changed — preview launcher

`scripts/preview.sh` used to assume a working interpreter with Flask and moto.
It now:

* scrubs the inherited `PYTHONPATH` (which shadowed the project virtualenv with a
  partially installed Flask in the sandbox),
* verifies `flask`, `boto3` and `moto` import, installing requirements if not,
* probes port 9100 with a socket before starting moto, so a stale or slow start
  cannot produce `EndpointConnectionError`,
* prints the moto log tail and exits non-zero instead of failing later inside
  boto3.

### Fixed — deployment order and configuration

* **Security Group is created before EC2** and its real `sg-…` id is passed to
  `run-instances --security-group-ids`. The previous runbook created the group
  after launch, so the instance could silently inherit the default group.
* IAM policy is rendered first (`./iam/render-policy.sh "$S3_BUCKET"`) and the
  *rendered* file is attached, so no `BUCKET_NAME_PLACEHOLDER` can reach AWS.
* `docker-compose.yml` now forwards `S3_ENDPOINT_URL` to both nodes (an offline
  lab previously had no way to point the containers at a local endpoint), and
  Nginx waits for both nodes to report `service_healthy`.

### Fixed — configuration is read from the running app

`/internal/*` token validation and `/cluster/status` timings read
`current_app.config` instead of the class imported at module load, so a test, a
lab profile or a per-node override is honoured. The private-source check now uses
`ipaddress.is_loopback` as well.

### Preserved

* Bully algorithm, heartbeat supervision, boot term sync, split-brain detection
  and stalled-election recovery are unchanged in behaviour. Verified end to end:
  **9/9** integration checks (`scripts/verify_cluster.py`) including automatic
  takeover 3.0 s after `SIGKILL` of the coordinator and the restarted node
  rejoining as a follower.
* Real S3 path verified with an independent client: **15/15**
  (`scripts/verify_storage.py`) — upload, `head_object`, AES256, listing,
  byte-identical round trip, presigned link, and shared namespace between nodes.
* One Gunicorn worker with 16 threads; election state stays in one process.
* No AWS credential material in source.

### Tests

`108 passed` (was 95). Added coverage for Arabic filenames, uppercase
extensions, signature mismatch, truncated PDF, binary-as-text, upload counters,
the dashboard API, and the existence of every navigation route.