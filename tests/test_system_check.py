"""Tests of system-check: python3 -m unittest discover -s tests

They use temporary folders only and change nothing on the computer. The tests of the
root part run in a user namespace (unshare), where the user counts as root; they are
skipped where that is not allowed.
"""
import contextlib
import datetime
import glob
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROGRAM = os.path.join(TOP, 'system-check')
sys.dont_write_bytecode = True


def load():
    loader = importlib.machinery.SourceFileLoader('system_check', PROGRAM)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader('system_check', loader))
    loader.exec_module(module)
    return module


def iso(ts):
    return datetime.datetime.fromtimestamp(ts).astimezone().isoformat(timespec='microseconds')


class AsUser(unittest.TestCase):
    """The user part, also when the tests themselves run as root (containers)."""

    def setUp(self):
        patch = mock.patch('os.geteuid', lambda: 1000)
        patch.start()
        self.addCleanup(patch.stop)


class Base(AsUser):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.umask, os.umask(0o022))      # root refuses folders a group can write to
        self.sc = load()
        self.dir = tempfile.mkdtemp(prefix='system-check-test-')
        self.addCleanup(shutil.rmtree, self.dir)
        sc, d = self.sc, self.dir
        sc.CONF, sc.CONF_DIR = d + '/checks.conf', d + '/checks.d'
        sc.STATE_DIR = d + '/state'
        for name in ('STATE', 'KNOWN', 'NOTIFIED', 'SOLVED', 'RELEASES', 'DKMS_CACHE'):
            setattr(sc, name, os.path.join(sc.STATE_DIR, os.path.basename(getattr(sc, name))))
        sc.BADGE, sc.ROOT_STATE, sc.LOG_STATE = d + '/badge', d + '/root.json', d + '/logs.json'
        sc.CONFIRM = 0
        sc.BUILTIN = ()
        self.sent = []
        sc.send = lambda p: self.sent.append(p['title']) or True
        self.conf('')

    def write(self, name, text, mode='w'):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write(text)
        return path

    def conf(self, text):
        self.write('checks.conf', text)

    def config(self, text):
        self.conf(text)
        return self.sc.Config()

    def root(self, **data):
        base = {'version': 1, 'time': time.time(), 'results': {}, 'logs': {}, 'kernel': {}, 'errors': []}
        self.write('root.json', json.dumps(dict(base, **data)))

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.sc.main(['system-check', *args])
        return code, out.getvalue(), err.getvalue()


class ConfigFile(Base):
    def test_check_and_log(self):
        c = self.config('[a]\ntitle = T\ntest = true\nabout = one\n  two\nfix = Do:\n  $ cmd x\n  then y\n'
                        '[log b]\ntitle = L\nfile = kern\nmatch = a.c\nmore-than = 2\n')
        self.assertEqual(c.errors, [])
        self.assertEqual(c.contracts, [{'id': 'a', 'title': 'T', 'about': 'one two', 'test': 'true',
                                        'fix': 'Do:\ncmd x\nthen y', 'root': False, 'level': 'problem'}])
        self.assertEqual((c.logs[0]['id'], c.logs[0]['more_than']), ('log:b', 2))

    def test_mistakes_are_reported_and_the_rest_still_works(self):
        for text, want in (
                ('[a]\ntitle = T\n', 'missing test'),
                ('[a]\ntitle = T\ntest = true\ntset = x\n', 'unknown key tset'),
                ('[a]\ntitle = T\ntest = true\nroot = maybe\n', 'root must be yes or no'),
                ('[a]\ntitle = T\ntest = true\nlevel = high\n', 'level must be'),
                ('[log a]\ntitle = T\nfile = mail\nmatch = x\n', 'file must be one of'),
                ('[log a]\ntitle = T\nfile = kern\nmatch = (\n', '[log a]'),
                ('[log a]\ntitle = T\nfile = kern\nmatch = x\nmore-than = few\n', '[log a]'),
                ('[settings]\ncolour = red\n', 'unknown key colour'),
                ('[settings]\nlog-source = mail\n', 'log-source must be')):
            with self.subTest(text=text):
                c = self.config(text + '[good]\ntitle = G\ntest = true\n')
                self.assertEqual(len(c.errors), 1, c.errors)
                self.assertIn(want, c.errors[0])
                self.assertEqual([x['id'] for x in c.contracts], ['good'])

    def test_broken_file_is_a_problem_and_not_silence(self):
        for text in ('no section\n', '[a]\ntitle = T\ntest = true\n[a]\ntitle = T\ntest = true\n'):
            self.conf(text)
            problems, _, _ = self.sc.collect()
            self.assertEqual([p['id'] for p in problems], ['checks.conf'])
        os.remove(self.sc.CONF)
        self.assertIn('cannot read', self.sc.Config().errors[0])

    def test_checks_d(self):
        self.write('checks.d/2.conf', '[b]\ntitle = B\ntest = true\n')
        self.write('checks.d/1.conf', '[a]\ntitle = A\ntest = true\n')
        self.write('checks.d/x.conf.dpkg-old', '[c]\ntitle = C\ntest = true\n')
        c = self.config('[m]\ntitle = M\ntest = true\n')
        self.assertEqual(([x['id'] for x in c.contracts], c.errors), (['m', 'a', 'b'], []))
        self.write('checks.d/3.conf', '[a]\ntitle = A\ntest = true\n[settings]\ngroup = x\n')
        c = self.sc.Config()
        self.assertEqual(len(c.contracts), 3)
        self.assertIn('[a] is in', c.errors[0])
        self.assertIn('[settings] belongs in', c.errors[1])


class ShellTests(Base):
    def test_result_and_output(self):
        self.assertEqual(self.sc.run_test('true'), (True, ''))
        self.assertEqual(self.sc.run_test('echo why; echo err >&2; exit 3'), (False, 'why\nerr'))

    def test_environment_is_clean(self):
        with mock.patch.dict(os.environ, {'SECRET': 'x', 'LC_ALL': 'tr_TR.UTF-8', 'PATH': '/evil'}):
            ok, out = self.sc.run_test('echo "$SECRET|$LC_ALL|$PATH|$PWD"; false')
        self.assertEqual(out, f'|C|{self.sc.SBIN}|/')

    def test_timeout_fails(self):
        self.sc.TEST_TIMEOUT = 0.2
        ok, out = self.sc.run_test('sleep 5')
        self.assertFalse(ok)
        self.assertIn('did not finish', out)

    def test_a_short_failure_is_no_problem(self):
        flag = self.dir + '/flag'
        self.conf(f'[a]\ntitle = A\ntest = [ -e {flag} ] || {{ touch {flag}; exit 1; }}\n'
                  '[b]\ntitle = B\ntest = echo no; false\n')
        problems, total, _ = self.sc.collect()
        self.assertEqual([p['id'] for p in problems], ['b'])
        self.assertEqual((problems[0]['detail'], total), ('no', 2))


class LineTimes(Base):
    def test_formats(self):
        lt = self.sc.line_time
        want = datetime.datetime(2026, 12, 23, 8, 29, 9, tzinfo=datetime.timezone.utc).timestamp()
        for line in ('2026-12-23T11:29:09+03:00 h k: x', '2026-12-23T11:29:09+0300 h k: x',
                     '2026-12-23T11:29:09.000000+03:00 h k: x', '2026-12-23T08:29:09Z h k: x'):
            self.assertEqual(lt(line), want, line)
        for line in ('', 'x', '2026-13-45T11:29:09+03:00 x', 'Foo 99 11:29:09 x', '    at 0x1'):
            self.assertIsNone(lt(line), line)

    def test_time_without_a_year(self):
        now = datetime.datetime(2027, 1, 1, 0, 5).timestamp()
        self.assertEqual(self.sc.line_time('Dec 31 23:59:00 h k: x', now),
                         datetime.datetime(2026, 12, 31, 23, 59).timestamp())
        self.assertEqual(self.sc.line_time('Jan  1 00:04:00 h k: x', now),
                         datetime.datetime(2027, 1, 1, 0, 4).timestamp())


class LogFiles(Base):
    CONF = '[log bad]\ntitle = Bad\nfile = kern\nmatch = bad\n[settings]\nlog-source = files\n'

    def setUp(self):
        super().setUp()
        self.log = self.dir + '/kern.log'
        self.sc.LOGS = {'kern': (self.dir + '/missing', self.log), 'syslog': (self.dir + '/missing',)}

    def add(self, *messages, age=60, end='\n', name='kern.log'):
        self.write(name, ''.join(f'{iso(time.time() - age)} host kernel: {m}{end}' for m in messages), 'a')

    def count(self, conf=CONF):
        errors = []
        result = self.sc.scan_logs(self.config(conf), errors)
        self.assertEqual(errors, [])
        return result.get('log:bad', {}).get('count', 0)

    def test_each_line_counts_once(self):
        self.add('bad 1', 'good')
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.count(), 1)
        self.add('bad 2', 'bad 3')
        self.assertEqual(self.count(), 3)

    def test_first_run_counts_only_the_last_day(self):
        self.add('bad old', age=25 * 3600)
        self.add('bad yesterday', age=3600, name='kern.log.1')
        self.add('bad new')
        self.assertEqual(self.count(), 2)

    def test_old_messages_leave_the_window(self):
        self.add('bad', age=23 * 3600)
        self.assertEqual(self.count(), 1)
        later = time.time() + 2 * 3600
        with mock.patch.object(self.sc.time, 'time', lambda: later):
            self.assertEqual(self.count(), 0)

    def test_half_written_line(self):
        self.add('good')
        self.assertEqual(self.count(), 0)
        self.add('ba', end='')
        self.assertEqual(self.count(), 0)
        self.write('kern.log', 'd\n', 'a')
        self.assertEqual(self.count(), 1)

    def test_rotation(self):
        self.add('bad 1')
        self.assertEqual(self.count(), 1)
        self.add('bad 2')
        os.rename(self.log, self.log + '.1')
        self.add('bad 3')
        self.assertEqual(self.count(), 3)
        self.assertEqual(self.count(), 3)

    def test_line_added_while_reading_waits_for_the_next_run(self):
        self.add('bad 1')
        log = self.sc.LogFile(self.log)
        _, pos = log.new(None)
        self.add('bad 2')
        self.assertEqual(len(list(log.last_day(pos, time.time()))), 1)
        self.assertEqual(len(log.new(pos)[0]), 1)

    def test_truncated_log(self):
        self.add('bad 1', 'bad 2')
        self.assertEqual(self.count(), 2)
        self.write('kern.log', '')
        self.add('bad 3')
        self.assertEqual(self.count(), 3)

    def test_changed_pattern_is_counted_again(self):
        self.add('bad 1', 'worse 1', 'worse 2')
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.count(self.CONF.replace('match = bad', 'match = worse')), 2)

    def test_removed_check_is_forgotten(self):
        self.add('bad 1')
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.sc.scan_logs(self.config('[settings]\nlog-source = files\n'), []), {})
        self.assertNotIn('log:bad', self.sc.read_json(self.sc.LOG_STATE, {})['seen'])

    def test_missing_log_is_reported_and_the_other_still_counts(self):
        self.add('bad 1')
        errors = []
        result = self.sc.scan_logs(self.config(self.CONF + '[log s]\ntitle = S\nfile = syslog\nmatch = x\n'), errors)
        self.assertEqual((list(result), len(errors)), (['log:bad'], 1))
        self.assertIn('no log for file = syslog', errors[0])


class JournalLogs(Base):
    CONF = '[log bad]\ntitle = Bad\nfile = kern\nmatch = bad\n[settings]\nlog-source = journal\n'

    def setUp(self):
        super().setUp()
        self.calls, self.messages = [], []
        self.sc.subprocess = types.SimpleNamespace(run=self.journalctl, SubprocessError=subprocess.SubprocessError)

    def journalctl(self, cmd, **_):
        """Enough of journalctl: a cursor is the number of a message."""
        self.assertEqual(cmd[0], 'journalctl')
        self.assertIn('_TRANSPORT=kernel', cmd)
        self.calls.append(cmd)
        after = [int(a.split('=')[1]) for a in cmd if a.startswith('--after-cursor=')]
        hours = 24 if '--since=-24h' in cmd else 0.25
        shown = [(i, ts, m) for i, (ts, m) in enumerate(self.messages, 1)
                 if (i > after[0] if after else ts > time.time() - hours * 3600)]
        out = ''.join(f'{iso(ts)} host kernel: {m}\n' for _, ts, m in shown)
        if shown:
            out += f'-- cursor: {shown[-1][0]}\n'
        return subprocess.CompletedProcess(cmd, 0, out, '')

    def count(self):
        errors = []
        result = self.sc.scan_logs(self.config(self.CONF), errors)
        self.assertEqual(errors, [])
        return result.get('log:bad', {}).get('count', 0)

    def test_failing_journalctl_is_an_error_and_loses_nothing(self):
        self.messages.append((time.time(), 'bad 1'))
        self.assertEqual(self.count(), 1)
        self.messages.append((time.time(), 'bad 2'))
        errors, run = [], self.sc.subprocess.run
        self.sc.subprocess.run = mock.Mock(side_effect=subprocess.CalledProcessError(1, 'journalctl'))
        self.assertEqual(self.sc.scan_logs(self.config(self.CONF), errors)['log:bad']['count'], 1)
        self.assertIn('cannot read journal:kern', errors[0])
        self.sc.subprocess.run = run
        self.assertEqual(self.count(), 2)

    def test_new_pattern_while_journalctl_fails(self):
        self.messages += [(time.time() - 3600, 'worse'), (time.time(), 'bad')]
        self.assertEqual(self.count(), 1)
        run, self.CONF = self.sc.subprocess.run, self.CONF.replace('match = bad', 'match = worse')
        self.sc.subprocess.run = mock.Mock(side_effect=subprocess.CalledProcessError(1, 'journalctl'))
        self.sc.scan_logs(self.config(self.CONF), [])
        self.sc.subprocess.run = run
        self.assertEqual(self.count(), 1)       # the last day is read as soon as it works again

    def test_each_message_counts_once(self):
        self.messages += [(time.time() - 30 * 3600, 'bad old'), (time.time() - 3600, 'bad 1')]
        self.assertEqual(self.count(), 1)       # nothing in the last 15 minutes: no cursor yet
        self.messages.append((time.time(), 'bad 2'))
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.count(), 2)
        self.messages.append((time.time(), 'bad 3'))
        self.assertEqual(self.count(), 3)
        self.assertIn('--after-cursor=3', self.calls[-1])
        self.assertEqual(self.count(), 3)


    def test_late_run_without_a_cursor(self):
        self.assertEqual(self.count(), 0)
        self.messages.append((time.time() - 20 * 60, 'bad'))    # the timer came late
        self.assertEqual(self.count(), 1)


class KernelErrors(Base):
    def test_same_error_with_other_numbers(self):
        n = self.sc.normalize
        self.assertEqual(n('pcieport 0000:00:1c.0: AER: error 0x1f at 12'),
                         n('pcieport 0001:03:00.1: AER: error 0xa at 9'))
        self.assertEqual(n('wlan0: 00:11:22:33:44:55 gone'), 'wlan#: MAC gone')
        self.assertNotEqual(n('usb 1-1: reset'), n('usb 1-1: gone'))

    def test_known_baseline_forget(self):
        self.root(kernel={'kernel:1': {'message': 'm#', 'example': 'm1', 'count': 2},
                          'kernel:2': {'message': 'n#', 'example': 'n1', 'count': 1}})
        code, out, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn('m1 (2 times this boot)', out)
        self.assertEqual(self.run_main('known', 'kernel:1', 'harmless')[0], 0)
        self.assertEqual(self.sc.read_json(self.sc.KNOWN, {})['kernel:1']['note'], 'harmless')
        self.assertIn('1 of 1', self.run_main()[1])
        self.assertEqual(self.run_main('baseline')[0], 0)
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main('forget', 'kernel:2')[0], 0)
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.run_main('known', 'kernel:9')[0], 1)
        self.assertEqual(self.run_main('forget', 'kernel:9')[0], 1)

    def test_solved_kernel_error_is_reported_when_it_comes_again(self):
        def errors(*stamps, boot='b1'):
            self.root(boot=boot, kernel={'kernel:1': {'message': 'm#', 'example': 'm1', 'count': len(stamps),
                                                      'stamps': stamps}})
            return self.run_main()
        self.assertEqual(errors(5.5, 6.5)[0], 1)
        self.assertEqual(self.run_main('solved', 'kernel:1')[0], 0)
        self.assertEqual(errors(5.5, 6.5)[0], 0)
        self.assertEqual(errors(6.5)[0], 0)                     # the kernel dropped the oldest message
        code, out, _ = errors(5.5, 6.5, 7.5, 8.5)
        self.assertEqual(code, 1)
        self.assertIn('m1 (2 times this boot)', out)            # only the later ones count
        self.assertEqual(errors(2.5, boot='b2')[0], 1)          # after a restart it is news
        self.assertEqual(self.run_main('solved', 'kernel:9')[0], 1)

    def test_solved_can_be_taken_back(self):
        self.root(boot='b', kernel={'kernel:1': {'message': 'm', 'example': 'm', 'count': 1, 'stamps': [3.5]}})
        self.run_main('solved', 'kernel:1')
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main('forget', 'kernel:1')[0], 0)
        self.assertEqual(self.run_main()[0], 1)

    def test_solved_needs_a_time(self):
        self.root(boot='b', kernel={'kernel:1': {'message': 'm', 'example': 'm', 'count': 1, 'stamps': [0]}})
        self.assertEqual(self.run_main('solved', 'kernel:1')[0], 1)
        self.assertEqual(self.run_main()[0], 1)

    def test_marks_for_logs_and_kernel_errors_live_together(self):
        self.conf('[log m]\ntitle = M\nfile = kern\nmatch = x\n')
        now = time.time()
        self.root(boot='b', kernel={'kernel:1': {'message': 'm', 'example': 'm', 'count': 1, 'stamps': [3.5]}},
                  logs={'log:m': {'count': 1, 'last': now - 5, 'times': [now - 5], 'example': 'x'}})
        for key in ('kernel:1', 'log:m'):
            self.assertEqual(self.run_main('solved', key)[0], 0)
        self.assertEqual(self.run_main()[0], 0)

    def test_error_of_a_log_check_is_shown_once(self):
        self.conf('[log m]\ntitle = M\nfile = kern\nmatch = m1\n')
        now = time.time()
        self.root(kernel={'kernel:1': {'message': 'm#', 'example': 'm1', 'count': 1}},
                  logs={'log:m': {'count': 1, 'last': now, 'times': [now], 'example': 'm1'}})
        self.assertEqual([p['id'] for p in self.sc.collect()[0]], ['log:m'])


class Results(Base):
    CONF = '[a]\ntitle = A is gone\nabout = Why.\ntest = echo out; false\nfix = Repair it.\n'

    def test_report_json_and_exit_status(self):
        self.conf(self.CONF)
        self.root()
        code, out, _ = self.run_main('-v')
        self.assertEqual(code, 1)
        self.assertRegex(out, r'(?m)^FAIL  a +A is gone$')
        self.assertIn('Why.\n  \n  out\n  Fix:\n    Repair it.', out)
        code, out, _ = self.run_main('--json')
        data = json.loads(out)
        self.assertEqual((code, data['checks'], data['problems'][0]['id']), (1, 2, 'a'))
        self.conf(self.CONF.replace('false', 'true'))
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn('All 2 checks pass', out)

    def test_badge_and_notifications(self):
        self.conf(self.CONF)
        self.root()
        self.run_main('--now')
        with open(self.sc.BADGE) as f:
            self.assertEqual(f.read(), '1 PROBLEM\n')
        self.run_main('--now')
        self.assertEqual(self.sent, ['A is gone'])      # once, not at every check
        self.conf(self.CONF.replace('false', 'true'))
        self.run_main('--now')
        self.assertFalse(os.path.exists(self.sc.BADGE))
        self.conf(self.CONF)
        self.run_main('--now')
        self.assertEqual(len(self.sent), 2)             # it came back: news again

    def test_new_user_without_a_cache_folder(self):
        self.sc.BADGE = self.dir + '/.cache/system-check'
        self.conf(self.CONF)
        self.assertEqual(self.run_main()[0], 1)
        self.assertTrue(os.path.exists(self.sc.BADGE))

    def test_failed_notification_is_sent_later(self):
        self.conf(self.CONF)
        self.sc.send = lambda p: False
        self.run_main('--now')
        self.sc.send = lambda p: self.sent.append(p['title']) or True
        self.run_main('--now')
        self.assertEqual(self.sent, ['A is gone'])

    def test_note_is_no_problem(self):
        self.conf(self.CONF + 'level = note\n')
        code, out, _ = self.run_main('-v')
        self.assertEqual(code, 0)
        self.assertRegex(out, r'(?m)^note  a ')
        self.assertIn('1 note above', out)
        self.assertFalse(os.path.exists(self.sc.BADGE))

    def test_since_is_kept(self):
        self.conf(self.CONF)
        self.run_main('--now')
        first = self.sc.read_json(self.sc.STATE, {})['problems'][0]['since']
        self.run_main('--now')
        self.assertEqual(self.sc.read_json(self.sc.STATE, {})['problems'][0]['since'], first)

    def test_root_results(self):
        self.conf(self.CONF + 'root = yes\n')
        code, out, _ = self.run_main('-v')
        self.assertIn('the root part has not run yet', out)
        self.assertEqual(code, 0)
        self.root(results={'a': {'ok': False, 'output': 'x'}}, errors=['reading the logs failed'])
        self.assertEqual([p['id'] for p in self.sc.collect()[0]], ['root-error', 'a'])

    def test_stopped_root_part_is_a_problem(self):
        self.root(time=time.time() - 3 * 3600)
        with open('/proc/uptime') as f:
            up = float(f.read().split()[0])
        self.sc.ROOT_LATE = min(self.sc.ROOT_LATE, up / 2)
        self.assertEqual([p['id'] for p in self.sc.collect()[0]], ['root-late'])

    def test_log_threshold_and_solved(self):
        self.conf('[log m]\ntitle = M\nfile = kern\nmatch = x\nmore-than = 1\n')
        now = time.time()
        logs = {'log:m': {'count': 1, 'last': now - 9, 'times': [now - 9], 'example': 'x'}}
        self.root(logs=logs)
        self.assertEqual(self.sc.collect()[0], [])
        logs['log:m'].update(count=2, times=[now - 9, now - 8])
        self.root(logs=logs)
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.run_main('solved', 'log:m')[0], 0)
        self.assertEqual(self.run_main()[0], 0)
        logs['log:m'].update(count=4, times=[now - 9, now - 8, now + 5, now + 6], last=now + 6)
        self.root(logs=logs)
        self.assertIn('Seen 2 times since it was marked solved', self.run_main()[1])
        self.assertEqual(self.run_main('forget', 'log:m')[0], 0)
        self.assertIn('Seen 4 times in the last 24 hours', self.run_main()[1])
        self.assertEqual(self.run_main('solved', 'log:none')[0], 1)

    def test_broken_builtin_check_does_not_stop_the_others(self):
        def check_broken(_config):
            raise RuntimeError('x')
        self.sc.BUILTIN = (check_broken,)
        self.conf(self.CONF)
        self.assertEqual([p['id'] for p in self.sc.collect()[0]], ['a', 'builtin:broken'])

    def test_unknown_command(self):
        code, out, _ = self.run_main('--rot')
        self.assertEqual(code, 2)
        self.assertIn('system-check --root', out)
        self.assertEqual(self.run_main('--help')[0], 0)


class Builtin(Base):
    def kernel(self, have, **release):
        self.sc.kernel_releases = lambda: {'latest_stable': {'version': '7.4.1'}, 'releases': [
            dict({'moniker': 'stable', 'version': '7.3.10', 'iseol': False}, **release)]}
        with mock.patch.object(self.sc.os, 'listdir', lambda _: have):
            return [(p['id'], p['kind']) for p in self.sc.check_kernel(self.config('[settings]\nown-kernel = -my\n'))]

    def test_kernel(self):
        self.assertEqual(self.kernel(['7.3.10-my', '7.3.9-my', '7.4.0-other']), [])
        self.assertEqual(self.kernel(['7.3.9-my']), [('kernel:7.3.10', 'note')])
        self.assertEqual(self.kernel(['7.3.10-my'], iseol=True), [('kernel-eol:7.3.10', 'update')])
        self.assertEqual(self.kernel(['7.2.3-my']), [('kernel-gone:7.2', 'update')])
        self.assertEqual(self.kernel(['7.3.9-other']), [])

    def test_no_network_unless_asked_for(self):
        self.sc.kernel_releases = lambda: self.fail('kernel.org was asked')
        self.assertEqual(self.sc.check_kernel(self.config('')), [])

    def test_disk_warning(self):
        path = self.dir + '/warning'
        config = self.config(f'[settings]\ndisk-warning = {path}\n')
        self.assertEqual(self.sc.check_disk(config), [])
        env = dict(os.environ, SMARTD_MESSAGE='Device: /dev/nvme0,\n\tfailing')
        with open(os.path.join(TOP, 'contrib/smartd-hook')) as f:
            script = f.read().replace('/var/lib/disk-warning', self.dir)
        subprocess.run(['sh', '-c', script], env=env, check=True)
        found = self.sc.check_disk(config)
        self.assertEqual((len(found), found[0]['kind']), (1, 'disk'))
        self.assertIn('Device: /dev/nvme0, failing', found[0]['detail'])

    def test_dkms_missing_driver(self):
        self.write('src/drv-1.0/dkms.conf', 'PACKAGE_NAME=drv\nPACKAGE_VERSION=1.0\nBUILD_EXCLUSIVE_KERNEL="^6"\n')
        listdir, isfile = os.listdir, os.path.isfile
        dirs = {'/lib/modules': ['6.1.0', '6.2.0', '7.0.0'], '/usr/src': listdir(self.dir + '/src')}
        conf = self.sc.dkms_conf
        self.sc.dkms_conf = lambda path, k: conf(path.replace('/usr/src', self.dir + '/src'), k)
        with mock.patch.object(os, 'listdir', lambda d: dirs[d]), \
                mock.patch.object(os.path, 'exists', lambda p: True), \
                mock.patch.object(os.path, 'isfile', lambda p: isfile(p.replace('/usr/src', self.dir + '/src'))):
            for status in ('drv/1.0, 6.1.0, x86_64: installed', 'drv, 1.0, 6.1.0, x86_64: installed (original exists)'):
                tool = self.write('dkms', f'#!/bin/sh\necho "{status}"\n')
                os.chmod(tool, 0o755)
                self.assertEqual([p['id'] for p in self.sc.dkms_findings(tool)], ['dkms:drv:6.2.0'])

    def test_dkms_applies(self):
        def conf(**kw):
            return dict(dict.fromkeys(self.sc.DKMS_VARS, ''), **kw)
        a = self.sc.applies
        self.assertTrue(a(conf(), '6.12.1-amd64'))
        self.assertFalse(a(conf(BUILD_EXCLUSIVE_KERNEL='^7'), '6.12.1-amd64'))
        self.assertFalse(a(conf(BUILD_EXCLUSIVE_KERNEL_MIN='6.13'), '6.12.1-amd64'))
        self.assertTrue(a(conf(BUILD_EXCLUSIVE_KERNEL_MAX='6.13'), '6.12.1-amd64'))
        self.assertFalse(a(conf(BUILD_EXCLUSIVE_ARCH='sparc'), '6.12.1-amd64'))
        self.sc.kernel_config = lambda _: 'CONFIG_A=y\nCONFIG_B=m\n'
        self.assertTrue(a(conf(BUILD_EXCLUSIVE_CONFIG='CONFIG_A !CONFIG_C'), '6'))
        self.assertFalse(a(conf(BUILD_EXCLUSIVE_CONFIG='!CONFIG_B'), '6'))


def namespaces():
    try:
        return subprocess.run(['unshare', '-rm', 'true'], capture_output=True, check=False).returncode == 0
    except OSError:
        return False


@unittest.skipUnless(os.geteuid() != 0 and namespaces(), 'needs user namespaces')
class RootPart(Base):
    """The whole program as root, with its own /etc/system-check, /var/lib and /run."""

    def as_root(self, *args, before='true'):
        for d in ('etc', 'lib', 'run', 'bin', 'log'):
            os.makedirs(f'{self.dir}/{d}', exist_ok=True)
        self.write('bin/dmesg', '#!/bin/sh\necho "[    1.5] foo 12: failed"\necho "[    2.5] foo 13: failed"\n')
        self.write('bin/logger', f'#!/bin/sh\necho "$@" >> {self.dir}/logger\n')
        for tool in ('dmesg', 'logger'):
            os.chmod(f'{self.dir}/bin/{tool}', 0o755)
        script = ('set -e; d=$1; shift; mount -t tmpfs t /var/lib; mkdir /var/lib/system-check; '
                  'mount --bind $d/lib /var/lib/system-check; mount -t tmpfs t /etc; mkdir /etc/system-check; '
                  'mount --bind $d/etc /etc/system-check; echo root:x:0: > /etc/group; '
                  'mount --bind $d/log /var/log; mount --bind $d/run /run; ' + before +
                  '; PATH=$d/bin:$PATH; exec "$@"')
        cmd = ['unshare', '-rm', 'sh', '-c', script, '_', self.dir, sys.executable, '-I', PROGRAM, *args]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    def test_root_run(self):
        self.write('etc/checks.conf', f'[settings]\nlog-source = files\nmetrics = {self.dir}/m.prom\n'
                   '[a]\ntitle = A\nroot = yes\ntest = [ "$(id -u)" = 0 ]\n'
                   '[u]\ntitle = U\ntest = false\n'
                   '[log bad]\ntitle = Bad\nfile = kern\nmatch = bad\n'
                   '[log one]\ntitle = One\nfile = kern\nmatch = bad\nmore-than = 1\n')
        self.write('log/kern.log', f'{iso(time.time())} host kernel: bad "x"\n')
        p = self.as_root('--root', before='umask 077')
        self.assertEqual((p.returncode, p.stderr), (0, ''))
        with open(self.dir + '/lib/root.json') as f:
            data = json.load(f)
        self.assertEqual(data['results'], {'a': {'ok': True, 'output': ''}})
        self.assertEqual(data['logs']['log:bad']['count'], 1)
        self.assertEqual([(e['message'], e['count'], e['stamps']) for e in data['kernel'].values()],
                         [('foo #: failed', 2, [1.5, 2.5])])
        self.assertEqual(data['errors'], [])
        self.assertEqual(os.stat(self.dir + '/lib/root.json').st_mode & 0o777, 0o640)
        self.assertEqual(os.stat(self.dir + '/lib/logs.json').st_mode & 0o777, 0o600)
        with open(self.dir + '/m.prom') as f:
            metrics = f.read()
        self.assertIn('system_check_ok{check="a"} 1\n', metrics)
        self.assertIn('system_check_ok{check="log:bad"} 0\n', metrics)
        self.assertIn('system_check_ok{check="log:one"} 1\n', metrics)
        self.assertIn('system_check_kernel_errors 1\n', metrics)
        self.assertEqual(os.stat(self.dir + '/m.prom').st_mode & 0o777, 0o644)
        for line in metrics.splitlines():
            self.assertRegex(line, r'^# (HELP|TYPE) system_check_\w+ .+|^system_check_\w+(\{check="[^"]+"\})? \d+$')

    def test_root_refuses_a_file_others_can_change(self):
        path = self.write('etc/checks.conf', f'[a]\ntitle = A\nroot = yes\ntest = touch {self.dir}/ran\n')
        for change in ('chmod 666 /etc/system-check/checks.conf', 'chmod 777 /etc/system-check'):
            with self.subTest(change):
                self.as_root('--root', before=change)
                os.chmod(path, 0o644)
                os.chmod(self.dir + '/etc', 0o755)
                with open(self.dir + '/lib/root.json') as f:
                    self.assertIn('writable only by root', json.load(f)['errors'][0])
                self.assertFalse(os.path.exists(self.dir + '/ran'))
        self.as_root('--root')
        self.assertTrue(os.path.exists(self.dir + '/ran'))

    def test_missing_logs_are_reported_to_syslog(self):
        self.write('etc/checks.conf', '[settings]\nlog-source = files\n[log b]\ntitle = B\nfile = kern\nmatch = b\n')
        self.as_root('--root')
        with open(self.dir + '/logger') as f:
            self.assertIn('no log for file = kern', f.read())


class Files(AsUser):
    """The files that come with the program."""

    def configs(self):
        return [TOP + '/checks.conf', *glob.glob(TOP + '/examples/*.conf')]

    def test_checks_are_valid(self):
        sc = load()
        sc.CONF_DIR = '/nonexistent'
        for path in self.configs():
            with self.subTest(path):
                sc.CONF = path
                c = sc.Config()
                self.assertEqual(c.errors, [])
                self.assertGreater(len(c.contracts), 3)
                for check in c.contracts:
                    p = subprocess.run(['sh', '-n', '-c', check['test']], capture_output=True, text=True, check=False)
                    self.assertEqual((p.returncode, p.stderr), (0, ''), check['id'])
                    self.assertTrue(check['fix'], check['id'])

    def test_read_only_check(self):
        sc = load()
        sc.CONF, sc.CONF_DIR = TOP + '/checks.conf', '/nonexistent'
        test = next(c['test'] for c in sc.Config().contracts if c['id'] == 'read-only')
        self.assertTrue(sc.run_test(test)[0])
        for line, ok in (
                ('25 1 259:2 / / rw,relatime shared:1 - ext4 /dev/sda2 rw,errors=remount-ro', True),
                ('25 1 259:2 / / rw,relatime shared:1 - ext4 /dev/sda2 ro,errors=remount-ro', False),   # after errors
                ('25 1 259:2 / / rw,relatime - ext4 /dev/sda2 rw,emergency_ro,errors=remount-ro', False),   # newer
                ('25 1 0:30 /@ /data rw,relatime shared:1 master:2 - btrfs /dev/sdb1 ro,ssd,subvol=/@', False),
                ('90 25 259:2 /x /y ro,relatime - ext4 /dev/sda2 rw,errors=remount-ro', True),          # bind mount
                ('90 25 259:3 / /mnt ro,relatime - ext4 /dev/sda3 ro,errors=remount-ro', True),         # on purpose
                ('91 25 7:1 / /snap/x rw,nodev - squashfs /dev/loop1 ro', True)):
            with self.subTest(line), tempfile.NamedTemporaryFile('w') as f:
                f.write(line + '\n')
                f.flush()
                self.assertEqual(sc.run_test(test.replace('/proc/self/mountinfo', f.name))[0], ok)

    def test_log_patterns(self):
        sc = load()
        sc.CONF, sc.CONF_DIR = TOP + '/checks.conf', '/nonexistent'
        logs = {s['id'][4:]: s['match'] for s in sc.Config().logs}
        for name, bad, good in (
                ('disk-error', ['EXT4-fs error (device nvme0n1p2): ext4_find_entry:1455: inode #2',
                                'BTRFS error (device nvme0n1p2 state EA): bdev /dev/x errs',
                                'XFS (dm-0): Metadata CRC error detected at xfs_agi_read_verify',
                                'XFS (sda1): Corruption of in-memory data detected. Shutting down filesystem',
                                'I/O error, dev sda, sector 2048 op 0x0:(READ)',
                                'critical medium error, dev nvme0n1, sector 1',
                                'Buffer I/O error on dev sdb1, logical block 0'],
                               ['I/O error, dev fd0, sector 0 op 0x0:(READ)', 'Buffer I/O error on dev sr0, logical',
                                'EXT4-fs (nvme0n1p2): mounted filesystem', 'XFS (dm-0): Ending clean mount',
                                'XFS (dm-0): Unmounting Filesystem', 'BTRFS info (device sda1): using crc32c']),
                ('nvme-timeout', ['nvme nvme0: I/O tag 5 (1005) opcode 0x1 (I/O Cmd) QID 3 timeout, completion polled',
                                  'nvme nvme0: I/O 5 QID 3 timeout, aborting',
                                  'nvme nvme0: I/O 12 QID 1 timeout, reset controller'],
                                 ['nvme nvme0: 8/0/0 default/read/poll queues',
                                  'Command line: nvme_core.io_timeout=30']),
                ('out-of-memory', ['Out of memory: Killed process 812 (x)', 'oom-kill:constraint=CONSTRAINT_NONE'],
                                  ['Memory: 16G available']),
                ('kernel-warning', ['WARNING: CPU: 3 PID: 81 at net/core/dev.c:12 x',
                                    'WARNING: net/core/dev.c:12 at x'],
                                   ['usb 1-1: WARNING ignored'])):
            for line in bad:
                self.assertTrue(logs[name].search('host kernel: ' + line), line)
            for line in good:
                self.assertFalse(logs[name].search('host kernel: ' + line), line)

    def test_install_and_uninstall(self):
        with tempfile.TemporaryDirectory() as d:
            for sub in ('etc/apt/apt.conf.d', 'etc/kernel/postinst.d'):
                os.makedirs(f'{d}/{sub}')
            for scheduler, timer in (('cron', 'etc/cron.d/system-check'),
                                     ('systemd', 'etc/systemd/system/system-check.timer')):
                make = ['make', '-s', '-C', TOP, 'DESTDIR=' + d, 'SCHEDULER=' + scheduler]
                conf = d + '/etc/system-check/checks.conf'
                subprocess.run([*make, 'install', 'install-autostart'], check=True, capture_output=True)
                for path in (timer, 'usr/local/bin/system-check', 'etc/apt/apt.conf.d/80system-check',
                             'usr/local/share/man/man1/system-check.1'):
                    self.assertTrue(os.path.exists(f'{d}/{path}'), path)
                with open(conf, 'a') as f:
                    f.write('# mine\n')
                subprocess.run([*make, 'install'], check=True, capture_output=True)
                with open(conf) as f:
                    self.assertIn('# mine', f.read())       # an update keeps the checks
                subprocess.run([*make, 'uninstall'], check=True, capture_output=True)
                left = [os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs]
                self.assertEqual(left, [conf])
                os.remove(conf)

    def text(self, name):
        with open(os.path.join(TOP, name)) as f:
            return f.read()

    def test_documentation_names_every_command(self):
        commands = [c for c in re.findall(r'(?m)^  system-check (\S+)', load().__doc__)]
        self.assertGreater(len(commands), 8)
        manual = self.text('contrib/system-check.1').replace('\\-', '-')
        for command in commands:
            self.assertIn(command, self.text('README.md'), command)
            self.assertIn(command, manual, command)
            if command != '--hook':         # nobody types it
                self.assertIn(command, self.text('contrib/completion.bash'), command)

    def test_one_version_everywhere(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(load().main(['system-check', '--version']), 0)
        version = out.getvalue().split()[1]
        self.assertEqual(re.match(r'system-check \((.+?)\)', self.text('debian/changelog'))[1], version)
        self.assertEqual(re.search(r'(?m)^## (\S+)', self.text('CHANGELOG.md'))[1], version)
        self.assertIn(f'"system-check {version}"', self.text('contrib/system-check.1').splitlines()[0])

    def test_another_prefix_is_used_everywhere(self):
        with tempfile.TemporaryDirectory() as d:
            for sub in ('etc/apt/apt.conf.d', 'etc/kernel/postinst.d', 'etc/pacman.conf'):
                os.makedirs(f'{d}/{sub}')
            subprocess.run(['make', '-s', '-C', TOP, 'DESTDIR=' + d, 'PREFIX=/usr', 'install-autostart', 'install-cron',
                            'SCHEDULER=systemd', 'install'], check=True, capture_output=True)
            files = [os.path.join(r, f) for r, _, fs in os.walk(d + '/etc') for f in fs]
            self.assertEqual(len(files), 8)
            for path in files:
                with open(path) as f:
                    self.assertNotIn('/usr/local/bin', f.read(), path)


if __name__ == '__main__':
    unittest.main()
