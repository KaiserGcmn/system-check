# system-check, root part, where systemd does not run (its timer does the same).
*/15 * * * * root [ -d /run/systemd/system ] || [ ! -x /usr/bin/system-check ] || /usr/bin/system-check --root
@reboot root [ -d /run/systemd/system ] || [ ! -x /usr/bin/system-check ] || { sleep 90; /usr/bin/system-check --root; }
