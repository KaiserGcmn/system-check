# system-check

Tells you when an update undoes a change that you made on a Linux computer.

Settings changed by hand, patched drivers and workarounds disappear quietly: a package replaces the file, a new kernel
comes without the driver, a service starts again. system-check keeps a list of these changes, tests each one all the
time and says what is wrong, why it matters and how to repair it.

    $ system-check
    PROBLEM  The patched driver is not loaded  [patched-driver]
      The version is set with MODULE_VERSION in the patched source, so the driver of the
      distribution cannot be mistaken for it.

      xyz version '' on 6.12.63+deb13-amd64
      Fix:
        sudo dkms autoinstall -k $(uname -r)

    1 of 14 checks found a problem (root part 11:30).

- **Checks** are a few lines of shell in a text file: exit status 0 means that the change is still in place.
- **Log messages** that you already know as a sign of trouble are counted over the last 24 hours, in the systemd
  journal or in the files of syslog.
- **Kernel errors** never seen before are reported once; the harmless ones can be marked as known.
- **DKMS drivers** that are missing for an installed kernel are found before you restart into it.
- It only reads. It repairs nothing by itself and hides nothing.
- One Python file without dependencies, no service that listens to anything, no network access (except the optional
  comparison of a self-built kernel with kernel.org).

## Install

**Debian, Ubuntu, Devuan and relatives:** a package without dependencies except Python.

    wget https://github.com/KaiserGcmn/system-check/releases/latest/download/system-check.deb
    sudo apt install ./system-check.deb

GitHub builds and tests the package from the tagged source. This proves it for the file you have
(gh 2.49 or newer):

    gh attestation verify system-check.deb --repo KaiserGcmn/system-check

**Everywhere, from the source** (Python 3.9 or newer):

    git clone https://github.com/KaiserGcmn/system-check
    cd system-check
    make check            # the tests; they change nothing
    sudo make install

Both ways install the program, the checks in `/etc/system-check`, a systemd timer or a cron file for the root part, and
hooks that check again after every package update (apt, pacman) and after a kernel is installed. An existing
`checks.conf` is kept. From the source the program goes to `/usr/local/bin`; `SCHEDULER=cron` or `systemd` chooses the
timer by hand, and `sudo make uninstall` removes everything but your checks. Do that before you change to the package.

After about half a minute, look at the first result, and mark the kernel errors that were there from the start as known:

    system-check -v
    system-check baseline

## Commands

| Command | |
|---|---|
| `system-check` | check now and print the problems; exit status 1 with a problem. `-v` prints every check, `--json` the results for programs |
| `system-check list` | the checks |
| `system-check known ID [NOTE]` | a new kernel error is harmless: stop reporting it |
| `system-check baseline` | mark every kernel error of this boot as known |
| `system-check solved ID` | the cause of a log message or kernel error is gone: only later ones count |
| `system-check forget ID` | take back `known` or `solved` |
| `system-check --now` | check now and update the results for the desktop |
| `system-check --watch` | stay in a desktop session, check every 10 minutes and after updates, and show a notification for each new problem |
| `system-check --root` | the root part; the timer runs it every 15 minutes |
| `system-check --hook` | the package manager calls it |
| `system-check --version` | the version |

## Write a check

In `/etc/system-check/checks.conf`, or in any `*.conf` file in `/etc/system-check/checks.d/`:

    [ssh-hardening]
    title = The SSH server allows passwords
    about = sshd -T prints the settings that count in the end, with every included file.
    root = yes
    test = sshd -T | grep -x 'passwordauthentication no' || { sshd -T | grep passwordauth; exit 1; }
    fix = Check /etc/ssh/sshd_config.d, then:
        $ sudo systemctl reload ssh

    [log nvme-timeout]
    title = The NVMe disk did not answer in time
    file = kern
    match = nvme.*: I/O .*timeout
    more-than = 0
    fix = Look for a firmware update of the SSD.

The top of [checks.conf](checks.conf) explains every key. [examples](examples) has more: certificates, age of the last
backup, containers, firewall, patched programs. To try a file before you install it:

    SYSTEM_CHECK_CONF=my.conf system-check -v

Some habits that make a check worth having:

- Test the effect, not only the file: `sshd -T`, `/proc/cmdline`, `/sys/module/NAME/version`.
- Print what is there instead. It is shown with the problem.
- Break the thing once on purpose and see that the check fails. A check that cannot fail is worse than none.

## How it works

    timer or cron ─► system-check --root ─► /var/lib/system-check/root.json
    apt, pacman ───► system-check --hook ─┘             │
                                                        ▼
    your session ──► system-check, --watch ─► report, notifications, state.json, status bar

The logs and some tests need root, notifications and your own programs need your session. So the root part writes its
results to a file, and the part that runs as you adds its own.

- A check that fails is run again after 15 seconds and counts only if it fails again. A service that is restarting
  raises no alarm.
- Log positions are remembered (journal cursor, or inode and offset), so each message counts once, also when the log is
  rotated. A new or changed pattern is counted over the last day at once.
- Numbers and addresses in kernel errors are removed before they are compared: the same error at another address is not
  a new one.
- If the root part stops running, that is a problem too, and so is a mistake in the checks file.

One round of the user part takes about 0.7 s of processor time with 60 checks on a laptop, every 10 minutes.

## Security

The tests in `/etc/system-check` run as root. The program refuses these files if anyone but root can write to them or to
their folder. Tests run with a fixed `PATH` and an almost empty environment. `root.json` holds kernel messages, so only
root and one group can read it (the first of `sudo`, `wheel`, `adm` that exists; `group` in `[settings]` changes it).

## Desktop, status bar, server

- **Notifications:** copy `/usr/share/doc/system-check/examples/system-check.desktop` to `~/.config/autostart/`, or use
  `sudo make install-autostart` for all users; desktops then start `--watch` with the session. In a window manager, start `system-check --watch &` with the session. Needs `notify-send`.
- **Status bar:** `$XDG_RUNTIME_DIR/system-check` holds a line such as `2 PROBLEMS`, and exists only while there are any.
  `~/.local/state/system-check/state.json` has all the details.
- **Server:** as root, `system-check` runs both parts and prints one report. For Prometheus, set `metrics` in
  `[settings]` to a file in the folder of node_exporter's textfile collector:

      system_check_ok{check="certificates"} 1
      system_check_log_messages{check="log:nvme-timeout"} 0
      system_check_kernel_errors 0
      system_check_last_run_timestamp_seconds 1798014600

- **Disk warnings:** [contrib/smartd-hook](contrib/smartd-hook) passes the warnings of smartd on, for computers without a
  mail program.

## Where it runs

| | |
|---|---|
| Devuan 6 (sysvinit, cron, log files) | in daily use |
| Debian 13 (systemd, journal only) | tested in a virtual machine: install, journal, apt hook, restart, uninstall |
| Ubuntu 24.04 (systemd) | on every push: install from the source and from the package, journal, uninstall |
| Debian 12 and 13, Ubuntu 22.04 and 24.04 (cron) | on every push: install and purge the package |
| Fedora, Arch Linux | on every push: the test suite |

## Tests

`make check` runs them, without root and in temporary folders. The root part is tested as a whole in a user namespace.
On every push GitHub also builds the package, checks it with lintian, and installs and removes it on each supported
Debian and Ubuntu. `make deb` builds it here (needs debhelper).

A release is a tag: the version in `system-check`, `debian/changelog` and `CHANGELOG.md` is raised, and `git push origin
v1.0.0` makes GitHub test, build and publish it.

## License

MIT
