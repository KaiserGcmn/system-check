# Examples

Files to copy to `/etc/system-check/checks.d/` and to adapt. They are parsed and their shell code is checked by the
tests, but the values in them are only examples.

- `server.conf`: SSH, firewall, certificates, backups, waiting reboots, containers, clock.
- `desktop.conf`: settings, drivers and patched programs that an update can undo.
