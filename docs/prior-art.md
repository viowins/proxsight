# Prior art: Proxmox MCP servers

Snapshot taken 2026-12-15 from GitHub and PyPI. Star counts and versions change; treat them as rough.

## The landscape

| Project | Stars | Lang / license | PyPI name | Scope | Safety approach |
|---|---|---|---|---|---|
| im-xiangda-li/ProxmoxMCP-Plus | ~700 | Python / MIT | `proxmox-mcp-plus` | Broad PVE management, OpenAPI bridge, job tracking, SSH exec | Tool allow/deny lists, approval tokens, command policy, TLS validation, HTTP auth / OAuth |
| canvrno/ProxmoxMCP | ~300 | Python / MIT | – | Original small server: nodes, VMs, storage, guest-agent exec | Token auth only; README examples set `verify_ssl: false`. Unmaintained since 2025-02 |
| GethosTheWalrus/proxmox-mcp | ~250 | Python | `proxmox-mcp-server` | Very wide: VMs, cloud-init, users, roles, ACLs, tokens, guest file writes | `PROXMOX_READ_ONLY` switch; otherwise full write surface incl. ACL and password changes |
| ry-ops/proxmox-mcp-server | ~160 | Python / MIT | (not on PyPI; name collision) | 370+ tools, Ceph, SDN, OS deploys, PDM toolset (89 tools) | Read-only mode, dry runs, protected guests, audit log, TLS on + fingerprint pinning, signed releases |
| lidless-labs/proxmox-mcp | ~12 | TypeScript / MIT | – | ~100 tools, SSH into guests | Tiered: reads free, `confirm: true` for writes, extra env flag for destructive ops. TLS on by default |
| akmalovaa/proxmox-mcp | ~8 | Python / MIT | – | 32 read tools by default | `PROXMOX_RISK_LEVEL`, tool allow-list, masks `cipassword`/`sshkeys`. TLS verification **off** by default |
| matousfiser/pvewarden | ~26 | Python / Apache-2.0 | – | Narrow: patching guests (apt updates, snapshot, rollback) | Pool-scoped token and role, MCP elicitation for confirmation, audit log |
| PyPI `pve-mcp`, `mcp-proxmox`, `proxmox-mcp` | small | Python | taken | General PVE management | Dry-run / audit in `pve-mcp`; others basic |

## Observations

1. **"Read-only mode" alone is no longer a differentiator.** At least four projects have one. Most of them,
   however, are large management servers with a read-only switch bolted on: the write code paths, password
   auth and guest-exec tools still ship in the same process.
2. **TLS defaults are inconsistent.** Several popular projects document `verify_ssl: false` or default to it.
   Only ry-ops and lidless-labs default to verification; ry-ops is the only one with fingerprint pinning.
3. **Proxmox Backup Server is almost uncovered.** No project talks to the PBS API directly. ry-ops reaches
   PBS data only through Proxmox Datacenter Manager; GethosTheWalrus touches PBS only for file restore.
   Nobody answers "which VMs have no good backup?" across PVE and PBS.
4. **Tool counts are exploding** (100–470 tools). That costs context tokens, makes tool choice harder for
   the model and makes security review of the server impractical.
5. **Least-privilege setup is rarely documented.** Most READMEs tell users to create a token without privilege
   separation, i.e. with their full user rights. pvewarden is the exception (pool-scoped role).

## Where proxsight fits

- **Read-only by construction, not by switch.** The v1 HTTP client can only issue GET requests to paths built
  from a fixed allow-list; there is no write code to misconfigure. Writes (v2) are a separate, opt-in module
  whose tools are not even registered without `--allow-write`.
- **PVE + PBS together.** Backup-health questions ("no backup in 24h", "last verify failed") answered by
  correlating both APIs — the gap no other project fills.
- **Small and auditable.** ~13 carefully shaped tools with compact, human-readable output instead of raw
  API dumps.
- **Secure defaults end to end.** Token-only auth (no passwords), TLS verification on, optional SHA-256
  fingerprint pinning, secret masking in configs, tokens never logged, PVEAuditor / DatastoreAudit setup
  documented step by step.
