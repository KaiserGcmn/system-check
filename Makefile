# sudo make install           SCHEDULER=systemd or cron (found out if not given)
# The timers and hooks call /usr/local/bin/system-check, so the place is fixed.
SCHEDULER ?= $(shell [ -d /run/systemd/system ] && echo systemd || echo cron)
BIN   = $(DESTDIR)/usr/local/bin
DOC   = $(DESTDIR)/usr/local/share/doc/system-check
COMP  = $(DESTDIR)/usr/local/share/bash-completion/completions
CONF  = $(DESTDIR)/etc/system-check
UNITS = $(DESTDIR)/etc/systemd/system

install:
	install -D -m 755 system-check $(BIN)/system-check
	install -d -m 755 $(CONF)/checks.d
	[ -e $(CONF)/checks.conf ] || install -m 644 checks.conf $(CONF)/checks.conf
	install -d -m 755 $(DOC)/examples
	install -m 644 README.md checks.conf $(DOC)
	install -m 644 examples/* $(DOC)/examples
	install -D -m 755 contrib/smartd-hook $(DOC)/smartd-hook
	install -D -m 644 contrib/completion.bash $(COMP)/system-check
	$(MAKE) --no-print-directory install-$(SCHEDULER)
	if [ -d $(DESTDIR)/etc/apt/apt.conf.d ]; then install -m 644 contrib/apt-hook $(DESTDIR)/etc/apt/apt.conf.d/80system-check; fi
	if [ -d $(DESTDIR)/etc/kernel/postinst.d ]; then install -m 755 contrib/kernel-hook $(DESTDIR)/etc/kernel/postinst.d/zz-system-check; fi
	if [ -e $(DESTDIR)/etc/pacman.conf ]; then install -D -m 644 contrib/pacman-hook $(DESTDIR)/etc/pacman.d/hooks/system-check.hook; fi

install-systemd:
	install -d -m 755 $(UNITS)
	install -m 644 contrib/systemd/* $(UNITS)
	if [ -z "$(DESTDIR)" ]; then \
		systemctl daemon-reload && systemctl enable --now system-check.timer && systemctl start system-check.service; fi

install-cron:
	install -D -m 644 contrib/cron $(DESTDIR)/etc/cron.d/system-check
	if [ -z "$(DESTDIR)" ]; then $(BIN)/system-check --root; fi

# Notifications in desktops that start the programs of /etc/xdg/autostart
install-autostart:
	install -D -m 644 contrib/system-check.desktop $(DESTDIR)/etc/xdg/autostart/system-check.desktop

uninstall:
	if [ -z "$(DESTDIR)" ] && [ -e $(UNITS)/system-check.timer ]; then systemctl disable --now system-check.timer; fi
	rm -f $(BIN)/system-check $(COMP)/system-check $(UNITS)/system-check.service $(UNITS)/system-check.timer
	rm -f $(DESTDIR)/etc/cron.d/system-check $(DESTDIR)/etc/xdg/autostart/system-check.desktop
	rm -f $(DESTDIR)/etc/apt/apt.conf.d/80system-check $(DESTDIR)/etc/kernel/postinst.d/zz-system-check
	rm -f $(DESTDIR)/etc/pacman.d/hooks/system-check.hook
	rm -rf $(DOC) $(DESTDIR)/var/lib/system-check
	@echo "Kept: $(CONF) (your checks) and ~/.local/state/system-check"

check:
	python3 -m unittest discover -s tests

.PHONY: install install-systemd install-cron install-autostart uninstall check
