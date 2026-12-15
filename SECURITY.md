# Security policy

proxsight gives an AI model a view into Proxmox infrastructure. Security issues are taken
seriously and are fixed before any feature work.

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately through GitHub:
[Security → Report a vulnerability](https://github.com/viowins/proxsight/security/advisories/new).

Include the proxsight version, your Proxmox VE / PBS versions, what an attacker can achieve,
and steps to reproduce. Do not include real tokens, hostnames or customer data. Use
`example.com` and the documentation IP ranges (`192.0.2.0/24`, `198.51.100.0/24`,
`203.0.113.0/24`).

What to expect:

- an acknowledgement within 7 days;
- an assessment and a fix or mitigation plan within 30 days for confirmed issues;
- credit in the release notes, unless you prefer to stay anonymous.

## Supported versions

proxsight is pre-1.0. Only the latest release receives security fixes.

## Threat model

### What proxsight protects

1. **The Proxmox servers.** No input from the model, the MCP client or a Proxmox API
   response should be able to change anything on a server.
2. **The API token secrets.** They must not leak through logs, errors, tool output or the
   network.
3. **The integrity of what the model is told.** Answers should come from the real server
   over an authenticated connection, not from someone in between.

### Trust boundaries and assumptions

| Component | Trust |
|---|---|
| The user's machine, the proxsight process and its config file | Trusted |
| The MCP client and the model | **Not trusted with control.** The model may be steered by prompt injection; proxsight assumes any tool call can be hostile |
| Data inside Proxmox (guest names, descriptions, tags, task logs) | **Not trusted.** Anyone who can rename a VM can write text the model will read |
| The network between proxsight and Proxmox | Not trusted |
| The Proxmox API itself | Trusted to enforce its own permissions |

### Threats and mitigations

| Threat | Mitigation |
|---|---|
| A prompt-injected model tries to start, stop, delete or reconfigure something | There is no write path. `ProxmoxClient` exposes only `get()`, an event hook rejects any non-`GET` request, redirects are not followed, and the token should only hold audit roles. Defence in depth: code, then permissions |
| A tool argument is crafted to reach another endpoint (`../`, `?`, encoded `/`) | API paths are built only from a fixed template list (`paths.TEMPLATES`). Every placeholder has a strict validator (node, VMID, storage, datastore, guest type). Unknown templates and missing or extra parts are rejected. Consoles, shells, `exec`, file access, `/access` and `/firewall` are not on the list, and tests assert that |
| The token leaks into logs, error messages or tool output | Secrets are wrapped in a type whose `repr`/`str` are masked; only the `Authorization` header builder reveals them. Every known secret is scrubbed from transport error text, and messages are truncated. HTTP library logging stays at `WARNING`. Tests check output, logs and MCP errors for leaks |
| Man-in-the-middle reads the token or forges answers | HTTPS only; certificates are verified by default. With `fingerprint`, the server certificate's SHA-256 is checked right after the TLS handshake and the connection is closed **before the request (and token) is sent** if it does not match. `insecure` must be set explicitly and logs a warning. `insecure` and `fingerprint` cannot be combined |
| Secrets in guest configuration reach the model | `vm_config` masks keys such as `cipassword`, `sshkeys`, `*password*`, `*secret*`, `*token*`, `*api_key*`, `*private_key*`, and inline `password=...` style values |
| A token without its role makes the model believe "nothing is wrong" | Proxmox returns empty lists instead of errors for objects a token may not see. `list_servers` and `--check` probe for this (`LIMITED PERMISSIONS`), and empty results say that permissions may be missing. `list_backups` reports backup storages it could not check instead of calling their guests unprotected |
| Large responses exhaust the client or the model context | Listings are capped (search matches, failed snapshots, snapshot groups, tasks) and long values are truncated |

### Out of scope / residual risk

- **Data disclosure to the model provider.** Everything the token can read may be sent to
  the model and its provider. Scope the token (pools, single datastores) to what the
  assistant should see.
- **Prompt injection through Proxmox data.** A guest description or task log can contain
  instructions aimed at the model. proxsight cannot remove that risk, but it limits the
  impact to reading what the token can already read. Be careful with *other* tools the same
  model can call.
- **A compromised local machine or config file.** Protect the config with `chmod 600` or
  use `token_secret_env`.
- **Guest agent queries.** `network-get-interfaces` runs a read-only command inside the
  guest through the QEMU guest agent, and only when the token holds the extra privilege.
- **Write operations.** None exist. A future opt-in write mode will come with its own
  section in this document.
