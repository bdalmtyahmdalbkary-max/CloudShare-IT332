# Final fixes — README cleanup section and IAM bucket placeholder

Targeted correction pass on the already-audited `cloudshare/` project. Two issues were addressed; no
application code, tests, Docker configuration, Nginx behaviour or distributed-systems logic was changed.

**Nothing in this document was executed against AWS.** No instance was terminated, no bucket was deleted,
no policy was attached. The AWS-dependent checks below are labelled as such.

---

## Fix 1 — README cleanup instructions

### Problem

`README.md` §26 presented a block of manual AWS CLI commands as the primary cleanup method, and those
commands contained a hardcoded bucket name and a hardcoded instance id. Copy-pasting that block would have
operated on whatever name was written there rather than the bucket and instance the student actually
created — the exact failure mode that destroys an unrelated resource.

### Changes

* `scripts/cleanup.sh` is now stated as the **only supported teardown path**, and the manual sequence is
  demoted to a fallback that is introduced with an explicit warning.
* New §26.1 documents the three variables the script reads — `AWS_REGION`, `EC2_INSTANCE_ID`, `S3_BUCKET`
  — plus `STACK_TAG`, with the default for each and what happens when it is unset.
* New §26.2 shows how to resolve the variables from an existing configuration and how to inspect what the
  script would act on before running it (`sts get-caller-identity`, `head-bucket`, `describe-instances`).
* New §26.3 documents the execution order and the script's own guards.
* New §26.4 states plainly that the operation is destructive, unrecoverable for S3 objects, and must only
  run after the live demonstration and after the deliverables are archived.
* New §26.5 explains why `rb` fails on a versioned bucket and how the script purges versions and delete
  markers first.
* New §26.6 keeps a manual fallback but replaces every literal with a variable reference and guards the
  block with `: "${VAR:?}"` so an empty value aborts instead of acting on an empty name.

### Variable-name consistency

The script's internal variables and the documented names now match one-for-one:

| README §26.1 | `scripts/cleanup.sh` |
|--------------|----------------------|
| `AWS_REGION` | `REGION=${AWS_REGION:-us-east-1}` |
| `S3_BUCKET` | `BUCKET=${S3_BUCKET:-}` |
| `EC2_INSTANCE_ID` | `INSTANCE=${EC2_INSTANCE_ID:-}` |
| `STACK_TAG` | `STACK_TAG=${STACK_TAG:-cloudshare}` |

The script deliberately does not invent a second spelling such as `BUCKET_NAME`: the bucket variable is
`S3_BUCKET` here, in `.env`, in `docker-compose.yml` and in the application, so there is one name to learn.

### Safeguards preserved

Untouched and still enforced: AWS identity precheck, `i-[0-9a-f]{8,17}` instance-id format, `cloudshare`
`Name`-tag requirement, bucket-name retype confirmation, typed `yes` before every destructive step, version
purge before `rb`, and a final listing of running instances. The script was not executed.

---

## Fix 2 — IAM policy bucket placeholder

### Problem

`iam/ec2-s3-least-privilege.json` contained `BUCKET_NAME_PLACEHOLDER`, but nothing in the repository
explained that it is a template, that it appears four times, or that all four must resolve to the same
bucket as the application's `S3_BUCKET`.

### The four occurrences

| # | Statement | Resource |
|---|-----------|----------|
| 1 | `ListOnlyThisBucket` | `arn:aws:s3:::BUCKET_NAME_PLACEHOLDER` |
| 2 | `ObjectActionsOnUploadPrefix` | `arn:aws:s3:::BUCKET_NAME_PLACEHOLDER/uploads/*` |
| 3 | `AllowTlsOnly` (bucket) | `arn:aws:s3:::BUCKET_NAME_PLACEHOLDER` |
| 4 | `AllowTlsOnly` (objects) | `arn:aws:s3:::BUCKET_NAME_PLACEHOLDER/*` |

### Changes

* `README.md` §13.1 explains the template, lists the four occurrences, and states that
  `cloudshare-it332-example` is a marked example that must be replaced by the real bucket.
* The ARN distinction is documented: **bucket ARN** `arn:aws:s3:::BUCKET_NAME` versus **object ARN**
  `arn:aws:s3:::BUCKET_NAME/*`, and why this project narrows object grants to `.../uploads/*`.
* The same bucket string is required in three places — the created bucket, `S3_BUCKET` in `.env`, and the
  rendered policy.
* New `iam/render-policy.sh` generates an attachable policy **without modifying the template**, and fails
  loudly rather than guessing.
* `.env.example` uses `cloudshare-it332-example` with a comment tying it to the IAM policy.
* `docs/DEPLOYMENT.md` documents the substitution and uses `S3_BUCKET` consistently.
* `docs/API.md` and the README example payload use the same example bucket name.

### Why a renderer instead of in-place editing

Editing the template in place makes it non-reusable and hides the fact that a substitution happened. The
renderer keeps the template pristine, produces `iam/ec2-s3-least-privilege.rendered.json`, and refuses to
run when the input is wrong:

* no argument → usage error;
* `BUCKET_NAME_PLACEHOLDER` as the bucket name → refused;
* illegal S3 name or IP-like name → refused with the naming rule;
* template no longer containing exactly four placeholders → refused;
* any placeholder surviving `sed` → refused;
* output that is not valid JSON → refused.

The rendered file is git-ignored and docker-ignored, because it contains the real bucket name.

---

## Verification results (actually executed)

```
$ grep -c BUCKET_NAME_PLACEHOLDER iam/ec2-s3-least-privilege.json
4

$ python3 -c "json.load(open('iam/ec2-s3-least-privilege.json'))"   # template parses
statement count: 3
  ListOnlyThisBucket          -> arn:aws:s3:::BUCKET_NAME_PLACEHOLDER
  ObjectActionsOnUploadPrefix -> arn:aws:s3:::BUCKET_NAME_PLACEHOLDER/uploads/*
  AllowTlsOnly                -> arn:aws:s3:::BUCKET_NAME_PLACEHOLDER
  AllowTlsOnly                -> arn:aws:s3:::BUCKET_NAME_PLACEHOLDER/*
template JSON valid

$ ./iam/render-policy.sh cloudshare-it332-example
valid JSON, 3 statements, 4 resource ARNs
Written: iam/ec2-s3-least-privilege.rendered.json

$ # rendered ARN structure
arn:aws:s3:::cloudshare-it332-example            <- bucket ARN, correct
arn:aws:s3:::cloudshare-it332-example/uploads/*  <- scoped object ARN, correct
arn:aws:s3:::cloudshare-it332-example            <- TLS deny, bucket
arn:aws:s3:::cloudshare-it332-example/*          <- TLS deny, all objects
rendered: bucket ARN + object ARN + prefix ARN all correct; 4 placeholders -> 0

$ # guard cases, all rejected with a specific message
BUCKET_NAME_PLACEHOLDER -> refusing to render the placeholder itself
CloudShare_Bucket       -> not a legal S3 bucket name
10.0.0.1                -> looks like an IP address, not a bucket name
(no argument)           -> usage: ./iam/render-policy.sh <bucket-name>

$ bash -n iam/render-policy.sh && bash -n scripts/cleanup.sh
shell syntax OK

$ grep -rn "my-cloudshare-bucket|replace-with-your-bucket-name" --include=*.md --include=*.example ...
none
$ grep -rn "cloudshare-bucket" --include=*.md --include=*.example --include=*.json --include=*.sh .
none

$ python -m pytest -q
68 passed in 0.74s

$ python scripts/verify_cluster.py
9/9 integration checks passed
```

### Least privilege unchanged

The rendered policy contains exactly the same three statements and five actions as the template —
`s3:ListBucket` on the bucket, `s3:PutObject` / `s3:GetObject` / `s3:DeleteObject` /
`s3:AbortMultipartUpload` on `uploads/*`, and the TLS-only deny. No wildcard resource was introduced and
no credential material exists anywhere in the policy, the scripts or the application.

### Not verified here

* **Policy attachment** (`aws iam put-role-policy`) — no AWS account in this environment.
* **Cleanup execution** — deliberate: the task forbids running destructive AWS operations, and the script
  was only syntax-checked and read.
* **Bucket creation and the live S3 upload** — unchanged from the previous audit, still `NOT VERIFIED`.

---

## Files changed in this pass

| File | Change |
|------|--------|
| `README.md` | §13.1 placeholder section; §26 rewritten (5 new subsections, variables, warnings, manual fallback); example bucket unified |
| `iam/render-policy.sh` | new: safe policy renderer with six guard conditions |
| `.env.example` | example bucket name tied to the IAM policy |
| `docs/DEPLOYMENT.md` | `S3_BUCKET` used consistently; example marked as example |
| `docs/API.md` | example bucket name unified |
| `scripts/cleanup.sh` | usage comment updated only — logic untouched |
| `.gitignore`, `.dockerignore` | exclude the rendered policy |
| `docs/FINAL_FIXES.md` | this report |

No application code, test, Dockerfile, compose file or Nginx configuration was modified.