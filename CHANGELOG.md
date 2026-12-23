# Changelog

## 1.0.0 (2026-12-23)

The first release. The program ran on one laptop since 2026-12-18; this version runs on other systems too.

- Checks as a few lines of shell, in `checks.conf` and `checks.d/`, with the reason and the repair for each.
- Known failure messages, counted over 24 hours in the systemd journal or in the files of syslog.
- New kernel errors, with `known`, `baseline`, `solved` and `forget`.
- DKMS drivers that are missing for an installed kernel.
- systemd timer or cron; hooks for apt, pacman and new kernels.
- Notifications, a line for status bars, `--json`, and metrics for Prometheus.
- A Debian package.
