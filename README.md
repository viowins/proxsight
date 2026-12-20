<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo-light.svg" alt="proxsight" width="380">
  </picture>
</p>

<p align="center"><strong>A security-first, read-only MCP server for Proxmox VE and Proxmox Backup Server.</strong></p>

<p align="center"><a href="https://proxsight.emreyarasir.com/">proxsight.emreyarasir.com</a></p>

<p align="center">
  <a href="https://github.com/viowins/proxsight/actions/workflows/ci.yml"><img src="https://github.com/viowins/proxsight/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/proxsight/"><img src="https://img.shields.io/pypi/v/proxsight?cacheSeconds=3600" alt="PyPI"></a>
  <a href="https://pypi.org/project/proxsight/"><img src="https://img.shields.io/pypi/pyversions/proxsight?cacheSeconds=3600" alt="Python versions"></a>
  <a href="https://github.com/viowins/proxsight/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
</p>

Ask your AI assistant "which VMs missed last night's backup?" or "why is pve2 slow?" and
get an answer from your real cluster, without giving the model a single way to change it.

<p align="center">
  <img src="docs/assets/demo.svg" alt="Terminal demo: list_servers, list_backups, list_tasks and pbs_datastores answering backup questions" width="100%">
</p>
<p align="center"><sub>Real proxsight output against made-up demo data
(<a href="https://github.com/viowins/proxsight/blob/main/scripts/make_demo.py">scripts/make_demo.py</a>).</sub></p>

> Not affiliated with or endorsed by Proxmox Server Solutions GmbH.

## Why proxsight

- **Read-only by construction, not by a switch.** The HTTP client can only send `GET`
  requests, only to API paths from a fixed allow-list, with every path segment validated.
  There is no write code in the package to misconfigure.
- **Proxmox VE and Proxmox Backup Server together.** Backup questions are answered from both
  sides: what PVE sees on its backup storages, and what PBS reports about datastores,
  snapshots, garbage collection and verification.
- **Least privilege.** Works with an API token that only has the `PVEAuditor` and
  `DatastoreAudit` roles. Passwords are not supported.
- **TLS done right.** Certificates are verified by default. Self-signed or expired
  certificates can be pinned by SHA-256 fingerprint instead of turning verification off.
- **Small and LLM-friendly.** 14 focused tools with short, human-readable output
  (`8.2 GiB / 16.0 GiB (51%)`, `2027-01-15 02:00Z (6h 0m ago)`) instead of raw JSON dumps.

## Quickstart

You need [uv](https://docs.astral.sh/uv/) and a Proxmox VE 7.4+ or PBS 3+ server.

### 1. Create a read-only API token

On a Proxmox VE node, as root:

```bash
pveum user add proxsight@pve --comment "proxsight read-only"
pveum user token add proxsight@pve mcp --privsep 1
pveum acl modify / --users proxsight@pve --roles PVEAuditor
pveum acl modify / --tokens 'proxsight@pve!mcp' --roles PVEAuditor
```

On a Proxmox Backup Server (optional), as root:

```bash
proxmox-backup-manager user create proxsight@pbs --comment "proxsight read-only"
proxmox-backup-manager user generate-token proxsight@pbs mcp
proxmox-backup-manager acl update /datastore DatastoreAudit --auth-id proxsight@pbs
proxmox-backup-manager acl update /datastore DatastoreAudit --auth-id 'proxsight@pbs!mcp'
```

Each token command prints the secret once (`value`). Keep it for step 2.

> **Why the role is granted twice:** a privilege-separated token (`--privsep 1`, the
> default on PBS) only gets permissions that both the token and its user have. If only the
> token has the role, Proxmox does not fail; it silently returns empty lists.
> `proxsight --check` detects this and reports `LIMITED PERMISSIONS`.
>
> The user has no password, so nobody can log in with it. See
> [Permissions](#permissions) for narrower scopes.

### 2. Write the config file

`~/.config/proxsight/config.toml`:

```toml
[servers.lab]
url = "https://pve.example.com:8006"
token_id = "proxsight@pve!mcp"
token_secret = "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
# fingerprint = "AB:CD:..."   # only for self-signed or expired certificates, see below

[servers.backup]
kind = "pbs"
url = "https://pbs.example.com:8007"
token_id = "proxsight@pbs!mcp"
token_secret = "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
```

```bash
chmod 600 ~/.config/proxsight/config.toml
```

Server names (`lab`, `backup`) are yours to choose. To keep secrets out of the file, use
`token_secret_env = "SOME_ENV_VAR"` instead of `token_secret`, or configure everything
with [environment variables](#configuration).

**Self-signed or expired certificate?** Pin it. Get the fingerprint from the node's
*System → Certificates* page (PBS: *Dashboard → Show Fingerprint*), or with (host and
port only, no `https://`):

```bash
openssl s_client -connect pve.example.com:8006 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```

Then set `fingerprint = "..."` to the part after `=`. A pinned connection accepts exactly
that certificate and nothing else, so you keep protection against interception.

### 3. Check the connection

```bash
uvx proxsight --check
```

```
2 servers configured:
- backup (Proxmox Backup Server) pbs.example.com:8007, TLS verified: OK, version 3.4.1, 48 ms
- lab (Proxmox VE) pve.example.com:8006, TLS pinned: OK, version 8.4.1, 35 ms
```

`--check` exits non-zero if a server is unreachable or its token lacks permissions.

### 4. Add it to Claude Code

```bash
claude mcp add --scope user proxsight -- uvx proxsight
```

Any MCP client that can run a stdio server works the same way. The command is
`uvx proxsight`. For Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "proxsight": { "command": "uvx", "args": ["proxsight"] }
  }
}
```

Until the first PyPI release, use
`uvx --from git+https://github.com/viowins/proxsight proxsight` in place of
`uvx proxsight`.

## Tools

Every tool is annotated `readOnlyHint: true`. Arguments are optional unless marked. Leaving
out `server` queries every configured server of the right kind.

| Tool | What it answers | Arguments |
|---|---|---|
| `list_servers` | Which servers are configured, are they reachable, how is TLS verified, does the token have its role | – |
| `cluster_status` | Cluster name, quorum, nodes, versions | `server` |
| `node_status` | CPU, load, RAM, swap, root disk, uptime, PVE and kernel versions per node | `server`, `node` |
| `node_network` | Bridges, bonds, VLANs and NICs with addresses and state | `server`, `node` |
| `list_vms` | VMs and containers with state, usage, tags and locks | `server`, `node`, `status`, `tag`, `guest_type`, `include_templates` |
| `find_vm` | Find guests by VMID, name, tag or IP address | **`query`**, `server` |
| `vm_status` | Live state, CPU, RAM, I/O, HA, guest agent and IPs of one guest | **`vmid`**, `server` |
| `vm_config` | Configuration of one guest, with passwords, keys and tokens masked | **`vmid`**, `server` |
| `list_storage` | Storages with type, status, usage and content types (shared storage listed once) | `server`, `node` |
| `list_tasks` | Recent tasks newest first; failures, per guest, per time window | `server`, `node`, `limit`, `errors_only`, `vmid`, `since_hours` |
| `list_backups` | Latest backup per guest across vzdump and PBS storages; guests without a backup in N hours | `server`, `vmid`, `max_age_hours`, `include_templates` |
| `pbs_datastores` | Datastore usage, estimated full date, garbage collection and prune jobs | `server` |
| `pbs_snapshots` | Backup groups, stalest first; one guest's snapshots with size and verify state | `server`, `datastore`, `backup_type`, `backup_id`, `namespace`, `limit` |
| `pbs_verify_status` | Verify jobs and ok / failed / unverified snapshot counts | `server`, `datastore` |

All times are UTC and come with a relative age.

## Example conversations

**"Did every VM get backed up last night?"**

The assistant calls `list_backups(max_age_hours=24)`:

```
lab: 2 of 14 guest(s) have no backup in the last 24h (checked 2 backup storage(s); times in UTC)
  102 db-01 [qemu, pve1]: last backup 2027-01-05 08:00Z (10d 0h ago) on local · 18.6 GiB · 1 backup(s) total
  117 build-runner [lxc, pve2]: NO BACKUP FOUND
```

> Two guests are not covered. `db-01` was last backed up 10 days ago and only to local
> storage; `build-runner` has never been backed up. `list_tasks(errors_only=True)` shows
> the nightly vzdump job failing on `db-01` with a lock timeout since January 5.

**"Is the backup server healthy?"**

`pbs_datastores` and `pbs_verify_status`:

```
backup: 1 datastore(s) (times in UTC)
  main: 3.1 TiB / 4.0 TiB (78%), 900.0 GiB free, estimated full 2027-02-20 06:00Z (in 36d) - FILLING UP SOON
    GC: OK, last 2027-01-14 22:00Z (10h 0m ago), removed 12.0 GiB; next 2027-01-15 22:00Z (in 14h 0m)
    Prune job daily: OK, last 2027-01-14 23:00Z (9h 0m ago); keeps daily 7, weekly 4
```

> The datastore will be full in about five weeks at the current rate. GC and pruning
> run fine, so the growth is real. Consider keeping fewer weekly snapshots or adding space.

**"Which VM has 192.0.2.40?"**

`find_vm(query="192.0.2.40")` matches static cloud-init and container addresses, then
addresses reported by running containers and QEMU guest agents:

```
lab: 1 match(es)
  104 mail-01 [qemu, pve2] running - IP 192.0.2.40 reported by guest agent
```

## Permissions

| Scope | Roles | What the assistant can see |
|---|---|---|
| Whole PVE cluster (quickstart) | `PVEAuditor` on `/` | Everything: nodes, guests, storage, network, tasks |
| Some guests only | `PVEAuditor` on `/pool/<pool>` (plus `/nodes` and `/storage` if wanted) | Only guests in that pool |
| PBS | `DatastoreAudit` on `/datastore` or `/datastore/<name>` | Datastore usage and snapshot lists; never backup contents |

Grant each role to both the user and the token, as in the quickstart.

**IP addresses from the QEMU guest agent** need one extra privilege. On PVE 9, add a role
with `VM.GuestAgent.Audit`. On PVE 8 the only option is `VM.Monitor`, which allows much
more than reading interfaces, so proxsight works without it: `find_vm` and `vm_status` then
only use static IPs and container interfaces.

## Configuration

Settings come from a TOML file and from environment variables. For each server, an
environment variable overrides the matching file value.

The file is read from `--config`, else `$PROXSIGHT_CONFIG`, else
`~/.config/proxsight/config.toml`. See [examples/config.toml](https://github.com/viowins/proxsight/blob/main/examples/config.toml).

| File key | Environment variable | Meaning |
|---|---|---|
| `url` | `PROXSIGHT_<NAME>_URL` | `https://host:8006` (PVE) or `https://host:8007` (PBS). HTTPS only |
| `kind` | `PROXSIGHT_<NAME>_KIND` | `pve` (default) or `pbs` |
| `token_id` | `PROXSIGHT_<NAME>_TOKEN_ID` | `user@realm!tokenname` |
| `token_secret` | `PROXSIGHT_<NAME>_TOKEN_SECRET` | The token secret |
| `token_secret_env` | – | Name of an environment variable that holds the secret |
| `fingerprint` | `PROXSIGHT_<NAME>_FINGERPRINT` | SHA-256 certificate fingerprint to pin |
| `ca_file` | `PROXSIGHT_<NAME>_CA_FILE` | CA bundle for a private CA |
| `insecure` | `PROXSIGHT_<NAME>_INSECURE` | `true` disables TLS verification. Logs a warning; prefer `fingerprint` |
| `timeout` | `PROXSIGHT_<NAME>_TIMEOUT` | Request timeout in seconds, 1–300 (default 15) |

`<NAME>` is the server name in upper case: `PROXSIGHT_LAB_URL` defines server `lab`.

Command-line options: `--check`, `--config PATH`, `--log-level LEVEL` (logs go to stderr),
`--version`.

## Security model

- **No write path.** One HTTP method (`GET`), no redirects, and a fixed list of API path
  templates (`/nodes/{node}/status`, `/admin/datastore/{datastore}/snapshots`, ...). Tool
  arguments are validated before they are put into a path, so `../`, `?` and `/`
  tricks are rejected. Endpoints such as `/access`, consoles, shells, `exec` and file
  access are not on the list.
- **Tokens stay secret.** Secrets are wrapped so they never appear in `repr`, logs, error
  messages or tool output. All known secrets are also scrubbed from transport errors.
- **TLS on by default,** with certificate pinning that is checked before the token is
  sent. `insecure` has to be set explicitly and logs a warning.
- **Masked configuration.** `vm_config` masks passwords, SSH keys, tokens and secrets,
  including inline `password=...` values.
- **Your data goes to your model provider.** Anything the token can read can end up in the
  conversation: guest names, IPs, configs, task logs. Scope the token to what the assistant
  should see.

The full threat model and how to report a vulnerability are in [SECURITY.md](https://github.com/viowins/proxsight/blob/main/SECURITY.md).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `LIMITED PERMISSIONS` from `--check`, or tools report "no guests visible" | The token or its user lacks the role. Grant it to both (quickstart step 1) |
| `TLS certificate verification failed` | Self-signed or expired certificate. Pin its `fingerprint`, or set `ca_file` for a private CA |
| `token_secret is missing` | The secret is not in the file and the environment variable is not set in the shell or client that starts proxsight |
| `Timed out requesting ...` | Slow server or very large datastore. Raise `timeout` for that server |
| `unable to load certificate` from `openssl` | Pass `host:port` to `-connect`, without `https://` |
| A backup storage shows `status unknown` in `list_backups` | PVE cannot reach that storage (for example its PBS). Its backups were not checked; `list_backups` says so |

## Development

```bash
git clone https://github.com/viowins/proxsight && cd proxsight
uv sync
uv run pytest
```

See [CONTRIBUTING.md](https://github.com/viowins/proxsight/blob/main/CONTRIBUTING.md) for checks, integration tests against a real server,
and the rules for adding an API endpoint. [docs/prior-art.md](https://github.com/viowins/proxsight/blob/main/docs/prior-art.md) compares
proxsight with other Proxmox MCP servers.

## License

[MIT](https://github.com/viowins/proxsight/blob/main/LICENSE)
