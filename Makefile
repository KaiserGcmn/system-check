# sudo make install           SCHEDULER=systemd or cron (found out if not given)
# make check                  the tests
# make deb                    build/system-check_VERSION_all.deb (needs debhelper)
PREFIX ?= /usr/local
SCHEDULER ?= $(shell [ -d /run/systemd/system ] && echo systemd || echo cron)
BIN   = $(DESTDIR)$(PREFIX)/bin
DOC   = $(DESTDIR)$(PREFIX)/share/doc/system-check
MAN   = $(DESTDIR)$(PREFIX)/share/man/man1
COMP  = $(DESTDIR)$(PREFIX)/share/bash-completion/completions
CONF  = $(DESTDIR)/etc/system-check
UNITS = $(DESTDIR)/etc/systemd/system
# The files in contrib call /usr/local/bin/system-check
PLACE = sed 's,/usr/local/bin/,$(PREFIX)/bin/,g'

all:
	@echo 'Nothing to build. sudo make install, or see the top of the Makefile.'

install: install-files install-$(SCHEDULER)
	if [ -d $(DESTDIR)/etc/apt/apt.conf.d ]; then $(PLACE) contrib/apt-hook > $(DESTDIR)/etc/apt/apt.conf.d/80system-check; fi
	if [ -d $(DESTDIR)/etc/kernel/postinst.d ]; then \
		$(PLACE) contrib/kernel-hook > $(DESTDIR)/etc/kernel/postinst.d/zz-system-check && \
		chmod 755 $(DESTDIR)/etc/kernel/postinst.d/zz-system-check; fi
	if [ -e $(DESTDIR)/etc/pacman.conf ]; then install -d -m 755 $(DESTDIR)/etc/pacman.d/hooks && \
		$(PLACE) contrib/pacman-hook > $(DESTDIR)/etc/pacman.d/hooks/system-check.hook; fi

install-files:
	install -D -m 755 system-check $(BIN)/system-check
	install -d -m 755 $(CONF)/checks.d
	[ -e $(CONF)/checks.conf ] || install -m 644 checks.conf $(CONF)/checks.conf
	install -d -m 755 $(DOC)/examples
	install -m 644 README.md CHANGELOG.md $(DOC)
	install -m 644 examples/* checks.conf $(DOC)/examples
	install -m 755 contrib/smartd-hook $(DOC)/examples
	$(PLACE) contrib/system-check.desktop > $(DOC)/examples/system-check.desktop
	install -D -m 644 contrib/completion.bash $(COMP)/system-check
	install -D -m 644 contrib/system-check.1 $(MAN)/system-check.1

install-systemd:
	install -d -m 755 $(UNITS)
	$(PLACE) contrib/systemd/system-check.service > $(UNITS)/system-check.service
	install -m 644 contrib/systemd/system-check.timer $(UNITS)
	if [ -z "$(DESTDIR)" ]; then \
		systemctl daemon-reload && systemctl enable --now system-check.timer && systemctl start system-check.service; fi

install-cron:
	install -d -m 755 $(DESTDIR)/etc/cron.d
	$(PLACE) contrib/cron > $(DESTDIR)/etc/cron.d/system-check
	if [ -z "$(DESTDIR)" ]; then $(BIN)/system-check --root; fi

# Notifications in desktops that start the programs of /etc/xdg/autostart
install-autostart:
	install -d -m 755 $(DESTDIR)/etc/xdg/autostart
	$(PLACE) contrib/system-check.desktop > $(DESTDIR)/etc/xdg/autostart/system-check.desktop

uninstall:
	if [ -z "$(DESTDIR)" ] && [ -e $(UNITS)/system-check.timer ]; then systemctl disable --now system-check.timer; fi
	rm -f $(BIN)/system-check $(COMP)/system-check $(MAN)/system-check.1
	rm -f $(UNITS)/system-check.service $(UNITS)/system-check.timer
	rm -f $(DESTDIR)/etc/cron.d/system-check $(DESTDIR)/etc/xdg/autostart/system-check.desktop
	rm -f $(DESTDIR)/etc/apt/apt.conf.d/80system-check $(DESTDIR)/etc/kernel/postinst.d/zz-system-check
	rm -f $(DESTDIR)/etc/pacman.d/hooks/system-check.hook
	rm -rf $(DOC) $(DESTDIR)/var/lib/system-check $(DESTDIR)/run/system-check.lock $(DESTDIR)/run/system-check.trigger
	@echo "Kept: $(CONF) (your checks) and ~/.local/state/system-check"

check:
	python3 -m unittest discover -s tests

deb:
	rm -rf build
	mkdir -p build/source
	cp -r $(filter-out build,$(wildcard *)) build/source
	cd build/source && dpkg-buildpackage -us -uc -b
	rm -rf build/source

.PHONY: all install install-files install-systemd install-cron install-autostart uninstall check deb
