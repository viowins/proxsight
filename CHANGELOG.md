# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.1] - 2026-12-20

### Security

- The certificate pin (`fingerprint`) is now also enforced when the connection goes through a
  proxy set in the environment, such as `HTTPS_PROXY`. In 0.1.0 it was silently skipped there,
  so the token could be sent to a server with any certificate. Direct connections were not
  affected.

## [0.1.0] - 2026-12-15

First public version: a read-only MCP server for Proxmox VE and Proxmox Backup Server.

### Added

- 14 read-only tools:
  - Common: `list_servers`.
  - Proxmox VE: `cluster_status`, `node_status`, `node_network`, `list_vms`, `find_vm`,
    `vm_status`, `vm_config`, `list_storage`, `list_tasks`, `list_backups`.
  - Proxmox Backup Server: `pbs_datastores`, `pbs_snapshots`, `pbs_verify_status`.
- `list_backups` with `max_age_hours`, to list guests without a recent backup across vzdump
  and PBS storages.
- Configuration from environment variables (`PROXSIGHT_<NAME>_*`) and an optional TOML
  file; multiple PVE and PBS servers at once.
- `proxsight --check`: tests every server's connection, TLS and token permissions.
- Security:
  - A GET-only HTTP client, limited to a fixed allow-list of API paths with validated path
    segments.
  - TLS verification on by default, with SHA-256 certificate pinning and custom CA support.
  - Token secrets kept out of logs, errors and output.
  - Secrets masked in `vm_config`.
- Detection of tokens that authenticate but lack their role, which makes Proxmox return
  empty lists; reported as `LIMITED PERMISSIONS` and in empty tool results.
- Documentation: README with quickstart and permissions guide, `SECURITY.md` with threat
  model, `CONTRIBUTING.md`, and a comparison with other Proxmox MCP servers
  (`docs/prior-art.md`).
- Logo, an animated README demo generated from real tool output against mocked demo data
  (`scripts/make_demo.py`), and a social preview image.

[Unreleased]: https://github.com/viowins/proxsight/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/viowins/proxsight/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/viowins/proxsight/releases/tag/v0.1.0
