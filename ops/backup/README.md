# SnackSales backups (provider-agnostic)

This directory contains the operational backup and restore tooling for a
production SnackSales deployment. It is intentionally **not** tied to a backup
provider: the scripts write encrypted, self-verifying run directories to a host
path, and the operator copies that path off the host with whatever tool or
provider they choose (`rclone`, `restic`, `rsync`, an object-storage CLI, a
provider agent...).

Nothing here contacts a cloud provider, creates a bucket, or assumes that a
provider offers Object Lock, versioning or immutable retention. Those are
provider-side decisions the operator must verify separately (see "What the
scripts do not guarantee").

## Design

* **Two artifacts per run, one coherent pair.** A `pg_dump` custom-format
  archive (`pg_restore`-compatible) and a `tar.gz` of the entire media volume
  (product photos and the company logo). They live in the same run directory so
  a restore never pairs a database from one day with media from another.
* **Encryption on the host, before anything leaves it.** `age` (recommended) or
  `gpg`. The private/decryption identity stays on the operator's machine, never
  on the VPS and never in this repository.
* **The application cannot read or delete backups.** `BACKUP_DIR` is a host
  directory outside the Compose stack. No app container mounts it and the app
  has no credential for it.
* **Integrity is per run.** `SHA256SUMS` covers every encrypted artifact;
  `manifest.json` records the run id, database, media volume, encryption and
  file sizes. `restore.sh` refuses to proceed if a checksum does not verify.
* **Retention by directory, not by provider API.** `daily/` keeps the newest
  `RETENTION_DAILY` (7) runs; every Sunday's run is copied to `weekly/<ISO
  week>` and the newest `RETENTION_WEEKLY` (4) weekly snapshots are kept.
* **Publication is atomic and validity is explicit.** Artifacts are built in
  `$BACKUP_DIR/.tmp/`, checksummed and manifested there, and only then renamed
  into `daily/` on the same filesystem. `.last_success` is written last, so an
  interrupted run is never reported as valid; `check.sh` and `restore.sh` verify
  the run's checksums before using it.
* **Retention runs on the host.** The host user executing `backup.sh` owns the
  `rm -rf` that prunes old run directories; the application container has no
  mount or credential for `BACKUP_DIR`.
* **Missed or failed runs are detectable.** `backup.sh` updates
  `.last_success`, writes `.last_failure` on error and appends to `backup.log`;
  `check.sh` fails when the last success is older than `MAX_AGE_HOURS` or when a
  failure is newer than the last success.

## Layout

```
$BACKUP_DIR/
  backup.log
  .last_success            "<epoch> <run-id>"
  .last_failure            "<epoch>"            (only after a failed run)
  .tmp/                    staging only; never a published run
  daily/
    20261211T020000Z/
      database.dump.age    (or .gpg, or plain when ENCRYPTION=none)
      media.tar.gz.age
      SHA256SUMS
      manifest.json
  weekly/
    2026-W50/              (copy of that Sunday's daily run)
```

## Requirements

* Docker with Compose v2, and permission to run `docker compose` and
  `docker run` on the host (on Linux this usually means membership of the
  `docker` group, which is root-equivalent - treat the host accordingly).
* `sha256sum` (coreutils).
* `age` (recommended) or `gpg`.
* The stack's containers and volumes already exist. The scripts read
  `POSTGRES_USER`/`POSTGRES_DB` from the running database container, so the host
  does not need the database password.

The scripts are POSIX `sh` and are tested from Git Bash on Windows as well as
Linux (they set `MSYS_NO_PATHCONV=1` so container paths survive Git Bash).

## Configuration

Copy `ops/backup/.env.backup.example` to a host-only file (for example
`/etc/snacksales/backup.env`, mode `0600`) and export it from the cron job or
systemd unit. Minimum:

| Variable | Meaning |
|---|---|
| `BACKUP_DIR` | absolute host directory for runs (outside the stack) |
| `COMPOSE_FILE` | compose file (default `docker-compose.yml`) |
| `ENCRYPTION` | `age` (default), `gpg`, or `none` (local tests only) |
| `AGE_RECIPIENT` | age public key used to encrypt |
| `AGE_IDENTITY` | age private key file, restore host only |
| `GPG_RECIPIENT` | GPG key id/fingerprint used to encrypt |
| `MEDIA_VOLUME` | media volume name (auto-detected as `<project>_prod_media_data`) |
| `RETENTION_DAILY` / `RETENTION_WEEKLY` | `7` / `4` |
| `QUIESCE` | `1` stops the API during the dump for a coherent pair |
| `MAX_AGE_HOURS` | `check.sh` freshness window (default `26`) |
| `RESTORE_DB_USER` | optional separate PostgreSQL role with `CREATEDB` for restores |
| `RESTORE_ALLOW_PRODUCTION_DB` | `1` allows restoring over the stack's `POSTGRES_DB`; never for a drill |

See the example file for the full list.

## Key handling

* Generate the `age` identity **once**, offline, and keep the private key on
  the restore machine (password manager, hardware token, offline medium). Put
  only the public recipient on the VPS and in `AGE_RECIPIENT`.
* The private key must never be committed, copied onto the VPS, or baked into
  an image. If the restore host is lost, the backups are unrecoverable - that
  is the point of client-side encryption.
* `RESTORE_DB_USER` (optional) lets a restore run as a separate PostgreSQL role
  with `CREATEDB`, instead of the application role. Create it deliberately:

  ```sql
  CREATE ROLE snacksales_restore LOGIN PASSWORD '...' CREATEDB;
  ```

  Grant it read/ownership as needed for `pg_restore --no-owner`; the dump is
  restored without owners and ACLs.
* Unencrypted backups (`ENCRYPTION=none`) are refused unless
  `ALLOW_UNENCRYPTED=1`. Use them only in the local test.

## Running

```sh
set -a; . /etc/snacksales/backup.env; set +a
ops/backup/backup.sh
```

`QUIESCE=1` is the only mode that produces a coherent pair. It stops the API
before `pg_dump` and keeps it stopped until the media archive finishes, so no
new sale or upload can land between the two artifacts. With `QUIESCE=0` the
database dump and the media archive are captured a few seconds apart:
acceptable for a low-traffic deployment, but **not** a transactional snapshot
of both. A file uploaded in that gap can appear in media without its database
row, or a row can reference a file that is not in the archive. `verify.sh`
reports referenced files that are missing, but it cannot detect an orphan
media file added after the dump. The script always restarts the API afterwards,
even on failure.

### Scheduling

Cron (daily at 02:00, check at 06:00):

```cron
0 2 * * *  . /etc/snacksales/backup.env && /opt/snacksales/ops/backup/backup.sh
0 6 * * *  . /etc/snacksales/backup.env && /opt/snacksales/ops/backup/check.sh
```

Or a systemd timer (`OnCalendar=*-*-* 02:00:00`) running the same command. The
run does not need `docker` privileges beyond the stack it already operates.

### Copying off the host (provider-agnostic)

The scripts stop at `$BACKUP_DIR`. Copy it with whatever the deployment uses,
for example:

```sh
rclone sync "$BACKUP_DIR" remote:snacksales-backups
# or
restic -r s3:... backup "$BACKUP_DIR"
```

Copy the whole directory tree so `SHA256SUMS`, `manifest.json` and the
encrypted artifacts stay together. Do this **after** `backup.sh` finishes.

The scripts do not upload anything and hold no provider credential. Configure
the off-host copy with a credential that can create new objects but **cannot
delete or overwrite existing backups**. Verify what the provider actually
enforces (Object Lock, versioning, immutability); none of it is assumed here.
Local retention under `$BACKUP_DIR` is executed by the host user running
`backup.sh`, not by the application and not by the uploader, so the two
permissions are independent by construction. The application container has no
mount or credential for `BACKUP_DIR`.

## Restore

Restore into a temporary database and a scratch media directory first, verify,
then promote. `restore.sh` refuses to run without `--yes`, refuses to overwrite
an existing database unless `RESTORE_ALLOW_OVERWRITE=1`, refuses a non-empty
media target unless `RESTORE_ALLOW_MEDIA_OVERWRITE=1`, and refuses the stack's
own `POSTGRES_DB` unless `RESTORE_ALLOW_PRODUCTION_DB=1`. The last flag is
reserved for a deliberate disaster recovery; a drill must use a new database
name.

```sh
set -a; . /etc/snacksales/backup.env; set +a
export AGE_IDENTITY=/secure/age-identity.txt          # restore host only

ops/backup/restore.sh \
  --backup-dir "$BACKUP_DIR/daily/20261211T020000Z" \
  --target-db snacksales_restore \
  --media-dir /srv/snacksales-restore/media \
  --yes
```

`restore.sh` verifies `SHA256SUMS`, decrypts, checks that the dump is a valid
`pg_restore` archive, creates the target database, runs
`pg_restore --no-owner --no-acl`, extracts media, then calls `verify.sh`. That
smoke check prints row counts (users, sales, sale items, receipt sequence,
inventory movements, stock levels, products with a photo) and proves every
media file referenced by the restored database exists in the restored target.

To restore into the production media volume instead of a directory, pass
`--media-volume <name>` (stop the API first so it does not write while the
volume is being replaced). Choose exactly one of `--media-dir` / `--media-volume`.

## Verification

* `ops/backup/verify.sh --db <db> --media-dir <dir>` (or `--media-volume`) is
  the post-restore smoke check and is called automatically by `restore.sh`;
  set `SKIP_VERIFY=1` to skip it.
* `ops/backup/check.sh` is the monitoring seam. Exit 0 means the newest run is
  recent, its manifest and checksums exist and verify. Wire its non-zero exit
  to the external monitor you already have (alert mail, uptime check, ...); this
  repository does not add an external monitoring system.

## Local proof (no production data)

`ops/backup/tests/local_restore_test.sh` exercises the real scripts against the
development stack:

1. generates a throwaway GPG key in a temporary `GNUPGHOME`;
2. backs up the dev database and `snacksales_dev_media_data`;
3. verifies the encrypted checksums;
4. restores into a temporary database and media directory;
5. compares row counts and the media tree byte for byte;
6. proves a missing artifact, a missing private key and a missing encryption
   recipient all fail, and that a failed backup publishes no run directory;
7. checks `check.sh` accepts a fresh run and flags an expired one.

Prerequisites: `docker compose -f docker-compose.dev.yml up -d db` and the dev
media volume. Run it from Git Bash (or Linux):

```sh
ops/backup/tests/local_restore_test.sh
```

It never touches the source database or the source media volume.

## What the scripts do not guarantee

* **No point-in-time recovery.** This is a logical dump at run time. A crash
  between runs loses changes since the last dump. Continuous archiving (WAL)
  is a separate decision and is not implemented.
* **No provider-side immutability.** The scripts do not assume Object Lock,
  bucket versioning, MFA delete or retention policies. How long an off-host copy
  survives ransomware or operator error depends entirely on the provider
  configuration the operator verifies.
* **No key escrow.** Losing the private identity means losing the data.
* **No automatic restore drills.** Run a restore into a scratch database on a
  schedule (for example monthly) using the procedure above; the local test only
  proves the tooling, not a provider's storage.
* **The host is trusted.** Anyone with `docker`/root on the host can read
  `BACKUP_DIR`, the decryption key material if it is present, and the running
  database.

## Future object-storage migration

The scripts deliberately keep the boundary at a host directory, so moving to
object storage later is a transport change, not a rewrite: point `rclone`/
`restic` (or a provider agent) at `$BACKUP_DIR`, or replace the local `mv` that
publishes a run with an upload step. The database and media artifacts,
encryption, checksums and manifest do not change. Serving media from object
storage at runtime is a separate, larger change (documented as pending in
`AGENTS.md` and `README.md`); it does not affect this backup format.
