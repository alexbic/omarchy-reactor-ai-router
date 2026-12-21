"""Offline UFW boundary tests. Real record locks only on disposable files."""
from contextlib import nullcontext
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import TestCase, mock

from reactor import firewall, ufw_transaction as tx
from test_firewall import DEV, IP, NET, OWN, PREFIX, TAG

RULE = tx.Rule(DEV, IP, 'ZeroTier', 19482, NET, 7)
TAIL = '### END RULES ###\nCOMMIT\n'
KERNEL = ('-P INPUT DROP\n-N ufw-user-input\n-N ufw-user-output\n-N ufw-user-forward\n'
          '-A INPUT -j ufw-user-input\n-A ufw-user-output -p tcp -m tcp --dport 43210 -j DROP\n')
ACTIVE = f'-A ufw-user-input -s {NET} -d {IP}/32 -i {DEV} -p tcp -m tcp --dport 19482 -j ACCEPT\n'


class Evidence(TestCase):
    def test_exact_kernel_listen_and_complete_dump_required(self):
        def packet(ip=IP, idx=7, port=19482, state=10, flags=2):
            # struct inet_diag_msg (address & port network-order, ifindex native).
            body = bytes((socket.AF_INET, state, 0, 0))
            body += struct.pack('!HH', port, 0) + socket.inet_aton(ip) + bytes(28)
            body += struct.pack('=I', idx) + bytes(28)
            return struct.pack('=IHHII', 88, 20, flags, 1, 123) + body

        done = struct.pack('=IHHIII', 20, 3, 2, 1, 123, 0)
        with mock.patch.object(socket, 'socket') as factory:
            sock = factory.return_value.__enter__.return_value
            sock.recvmsg.side_effect = [(packet(ip='10.99.1.1') + packet(), [], 0, (0, 0)),
                                        (done, [], 0, (0, 0))]
            tx._listener(RULE)
            factory.assert_called_once_with(socket.AF_NETLINK, socket.SOCK_RAW, 4)
            request, peer = sock.sendto.call_args.args
            self.assertEqual((len(request), peer), (72, (0, 0)))
            self.assertEqual(struct.unpack_from('=4BI', request, 16), (socket.AF_INET, socket.IPPROTO_TCP, 0, 0, 1024))
            for data in (b'', packet(ip='0.0.0.0'), packet(ip='10.77.0.8'), packet(idx=0), packet(idx=9),
                         packet(port=19480), packet(state=1), packet() * 2, packet(flags=18)):
                sock.recvmsg.side_effect = [(data + done, [], 0, (0, 0))]
                with self.subTest(data=data), self.assertRaises(ValueError):
                    tx._listener(RULE)
            for flags, peer in ((socket.MSG_TRUNC, (0, 0)), (0, (1, 0))):
                sock.recvmsg.side_effect = [(packet() + done, [], flags, peer)]
                with self.assertRaises(ValueError):
                    tx._listener(RULE)

    def test_fd_one_challenge_across_real_isolated_interpreter_no_elevation(self):
        # Only exercise the framing function, not main, pkexec or any firewall.
        code = 'import sys;exec(sys.stdin.buffer.read());_confirm()'
        cmd = ['/usr/bin/python3', '-IBS', '-c', code]
        run = subprocess.run

        def launch(argv, **kwargs):
            self.assertEqual(argv[2:], cmd)
            return run(cmd, **kwargs)

        for answer, ok in ((RULE, True), (None, False)):
            with mock.patch.object(subprocess, 'run', side_effect=launch), \
                    mock.patch.object(firewall, '_resolve', return_value=answer) as resolve:
                code = firewall._authorized(cmd, firewall._payload(), None, ('context',), RULE)
                self.assertEqual(code == 0, ok)
                resolve.assert_called_once_with(None, 'context')

    def test_wrong_prequeued_ack_is_not_authorization(self):
        worker, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with worker, child:
            worker.sendall(b'x' * 32)
            with self.assertRaises(ValueError):
                tx._confirm(child.fileno())


class Payload(TestCase):
    def test_bootstrap_rejects_altered_truncated_or_appended_code(self):
        source = firewall._payload()
        poison = b'raise SystemExit(33)\n'
        with TemporaryDirectory() as tmp:
            Path(tmp, 'sitecustomize.py').write_bytes(poison)
            for data in (poison + source[len(poison):], source[:-1], source + poison):
                result = subprocess.run(['/usr/bin/python3', '-IBS', '-c', firewall._BOOTSTRAP],
                                        input=data, cwd=tmp, env={'PYTHONPATH': tmp, 'HOME': tmp},
                                        capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (tx.FAILED, b'', b''))

    def test_source_pin_is_not_computed_from_checkout(self):
        with TemporaryDirectory() as tmp, mock.patch.object(firewall, '__file__', tmp + '/firewall.py'):
            path = Path(tmp) / 'ufw_transaction.py'
            path.write_bytes(b'x' * firewall._SIZE)
            with self.assertRaises(ValueError):
                firewall._payload()
            path.unlink()
            path.symlink_to(tx.__file__)
            with self.assertRaises(OSError):
                firewall._payload()

    def test_arguments_checked_again_before_lock_or_backend(self):
        args = RULE.request(False, 'a' * 64)
        bad = [args[:-1], args + ['--force']]
        for i, values in enumerate((['', 'A' * 64], ['0', '+7', '07'], ['Other'], ['ufw'],
                                    ['enable', '--help', 'remove'], ['lo', 'wg+', '../ip', '-v'],
                                    ['10.77.0.0/255.255.255.0', '0.0.0.0/0', '10.77.0.9/32', '10.78.0.0/24'],
                                    ['::1', '8.8.8.8', '10.77.0.0', '10.77.0.255'],
                                    ['0', '00022', '65536', '22/tcp', '22;id'])):
            bad.extend(args[:i] + [value] + args[i + 1:] for value in values)
        with mock.patch.object(tx, '_program') as program, mock.patch.object(tx, '_native_lock') as lock:
            for invalid in bad:
                with self.subTest(args=invalid), self.assertRaises(ValueError):
                    tx._transaction(invalid)
            program.assert_not_called()
            lock.assert_not_called()


# Probe from a fresh process: same-process lockf would succeed recursively,
# and even closing that extra descriptor would release the transaction lock.
PROBE = """
import fcntl, sys
with open(sys.argv[1], 'r+b') as f:
    try:
        fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(20)
    if len(sys.argv) > 2:
        print('ready', flush=True)
        sys.stdin.read(1)
"""


class Transaction(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / 'ufw.lock'
        self.pending = self.root / 'reactor-ufw.pending'
        self.enterContext(mock.patch.object(tx, '_PENDING', str(self.pending)))
        self.path.touch(mode=0o600)
        self.probe = [sys.executable, '-IBS', '-c', PROBE, str(self.path)]
        self.enterContext(mock.patch.object(tx, '_LOCK', str(self.path)))
        lstat = os.lstat
        self.enterContext(mock.patch.object(os, 'lstat', side_effect=lambda p: lstat(self.root if p == '/run' else p)))
        trusted = tx._trusted
        # Simulate uid 0 for this temporary directory only; still validate modes and links.
        self.enterContext(mock.patch.object(tx, '_trusted', side_effect=lambda st, check:
                          trusted(SimpleNamespace(st_mode=st.st_mode, st_uid=0), check)))
        self.enterContext(mock.patch.object(tx, '_program'))
        self.fd = os.open(self.root, os.O_DIRECTORY | os.O_RDONLY)
        self.addCleanup(os.close, self.fd)
        self.enterContext(mock.patch.object(tx, '_directory', return_value=nullcontext(self.fd)))
        self.enterContext(mock.patch.object(tx, '_check_directory'))
        self.enterContext(mock.patch.object(tx, '_connected', return_value=(NET, 7)))
        self.ip = self.enterContext(mock.patch.object(tx, '_ip', return_value=[dict(
            ifname=DEV, ifindex=7, linkinfo=dict(info_kind='tun', info_data=dict(type='tap')))]))
        self.config = self.root / 'ufw.conf'
        self.config.write_text('ENABLED=yes\n')
        self.rules = self.root / 'user.rules'
        self.rules.write_text(PREFIX + TAIL)
        self.rules.chmod(0o640)
        self.preflight = self.enterContext(mock.patch.object(tx, '_preflight'))
        self.confirm = self.enterContext(mock.patch.object(tx, '_confirm', side_effect=lambda: time.monotonic() + 5))
        self.listener = self.enterContext(mock.patch.object(tx, '_listener'))
        self.kernel = KERNEL
        self.calls = []
        self.backend = self.enterContext(mock.patch.object(tx, '_iptables', side_effect=self.iptables))

    def iptables(self, *args):
        if args == ('-S',):
            return self.kernel
        self.calls.append(args)
        self.assertIn(args[0], ('-A', '-D'))
        self.assertEqual(args[1:], tuple(OWN.splitlines()[1].split()[1:]))
        self.kernel = self.kernel + ACTIVE if args[0] == '-A' else self.kernel.replace(ACTIVE, '', 1)
        return ''

    def request(self, remove=False):
        return RULE.request(remove, tx._saved(self.fd, RULE).digest)

    def action(self, verb):
        args = self.request()
        args[4] = verb
        return tx._transaction(args)

    def split(self, remove=False):
        with mock.patch.object(os, 'replace', side_effect=OSError('publication refused')):
            self.assertEqual(tx._transaction(self.request(remove)), 13 if remove else 12)

    def test_check_and_file_only_completion_require_the_exact_pending_operation(self):
        for remove, state, wrong, repair in ((False, 12, 'reconcile-remove', 'reconcile-allow'),
                                              (True, 13, 'reconcile-allow', 'reconcile-remove')):
            initial = self.rules.stat()
            self.assertEqual(self.action('check'), 0)
            self.assertEqual(self.action(repair), tx.CONFLICT)
            self.assertFalse(self.pending.exists())
            self.split(remove)
            live, calls = self.kernel, self.calls.copy()
            marker = self.pending.stat()
            self.assertEqual(marker.st_mode & 0o7777, 0o600)
            with mock.patch.object(tx, '_stage') as stage:
                self.assertEqual(self.action('check'), state)
                self.assertEqual(self.action(wrong), tx.CONFLICT)
                self.assertEqual(tx._transaction(self.request(remove)), tx.CONFLICT)
                stage.assert_not_called()
            self.assertEqual(self.pending.stat(), marker)
            self.assertEqual(self.rules.stat(), initial)
            self.assertEqual(self.action(repair), 0)
            self.assertFalse(self.pending.exists())
            self.assertEqual(self.rules.read_text(), PREFIX + ('' if remove else OWN) + TAIL)
            self.assertEqual(self.action('check'), 0)
            self.assertEqual(self.action(repair), tx.CONFLICT)
            self.assertEqual((self.kernel, self.calls), (live, calls))
        self.assertEqual([a[0] for a in self.calls], ['-A', '-D'])

    def test_intent_is_present_before_effect_but_is_not_ownership(self):
        seen = []

        def fail(*args):
            if args == ('-S',):
                return self.kernel
            seen.append(self.pending.read_bytes())
            raise TimeoutError()

        self.backend.side_effect = fail
        self.assertEqual(tx._transaction(self.request()), 14)
        self.assertTrue(seen and seen[0])
        self.kernel += ACTIVE  # A later identical entry is not ours.
        self.assertEqual(self.action('check'), tx.CONFLICT)
        self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
        self.assertEqual(self.rules.read_text(), PREFIX + TAIL)

    def test_split_without_proof_never_authorizes_adoption_or_deletion(self):
        for remove in (False, True):
            self.rules.write_text(PREFIX + (OWN if remove else '') + TAIL)
            self.kernel = KERNEL + ('' if remove else ACTIVE)
            for verb in ('check', 'reconcile-allow', 'reconcile-remove'):
                with mock.patch.object(tx, '_stage') as stage:
                    self.assertEqual(self.action(verb), tx.CONFLICT)
                    stage.assert_not_called()
                self.assertFalse(self.calls)

    def test_expired_substituted_or_unsafe_marker_is_not_proof(self):
        self.split()
        with mock.patch.object(tx, '_pending_time', return_value=10**19):
            self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
        alias = self.root / 'copy'
        alias.write_bytes(self.pending.read_bytes())
        alias.chmod(0o600)
        with mock.patch.object(tx, '_stage') as stage:
            self.pending.chmod(0o644)
            self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
            self.pending.unlink()
            self.pending.symlink_to(alias)
            self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
            self.pending.unlink()
            os.link(alias, self.pending)
            self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
            alias.unlink()
            self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)  # same bytes, wrong inode
            self.pending.unlink()
            self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
            stage.assert_not_called()
        self.assertEqual(len(self.calls), 1)

    def test_recovery_revalidates_entire_chain_and_snapshot(self):
        self.split()
        initial = self.rules.stat()
        for drift in (ACTIVE, '-A ufw-user-input -j DROP\n'):
            self.kernel = KERNEL + ACTIVE + drift
            self.assertEqual(self.action('check'), tx.CONFLICT)
            self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
        self.kernel = KERNEL + ACTIVE
        self.config.write_text('ENABLED=yes\n# admin change\n')
        self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
        self.assertEqual(self.rules.stat(), initial)
        self.assertEqual(len(self.calls), 1)

    def test_unreadable_live_check_is_uncertain_not_missing(self):
        self.backend.side_effect = TimeoutError()
        self.assertEqual(self.action('check'), tx.UNCERTAIN)
        self.assertFalse(self.calls or self.pending.exists())

    def test_failed_repair_is_still_split_and_never_touches_kernel(self):
        self.split()
        initial = self.pending.stat(), self.rules.stat()
        with mock.patch.object(os, 'replace', side_effect=OSError()) as replace:
            self.assertEqual(self.action('reconcile-allow'), tx.LIVE_ONLY)
            replace.assert_called_once()
        self.assertEqual((self.pending.stat(), self.rules.stat()), initial)
        self.assertEqual(self.action('check'), tx.LIVE_ONLY)
        with mock.patch.object(os, 'listxattr', side_effect=lambda fd: (
                ['system.posix_acl_access'] if os.path.samestat(os.fstat(fd), self.rules.stat()) else [])):
            with self.assertRaises(ValueError):
                self.action('reconcile-allow')
        self.assertEqual((self.pending.stat(), self.rules.stat()), initial)
        self.assertEqual(len(self.calls), 1)

    def test_recovery_needs_same_listener_vpn_and_fresh_challenge(self):
        self.split()
        initial = self.rules.stat()
        for verb in ('check', 'reconcile-allow'):
            for proof in ('_listener', '_check_vpn', '_confirm'):
                with self.subTest(verb=verb, proof=proof), mock.patch.object(tx, proof, side_effect=ValueError()):
                    with self.assertRaises(ValueError):
                        self.action(verb)
                    self.assertEqual(self.rules.stat(), initial)
                    self.assertEqual(len(self.calls), 1)

    def test_revalidate_guard_after_final_listener_and_intent_io(self):
        self.split()
        admin = PREFIX + '\n' + TAIL

        def drift(rule):
            if self.listener.call_count == 2:
                self.rules.write_text(admin)

        self.listener.reset_mock()
        self.listener.side_effect = drift
        self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
        self.assertEqual(self.rules.read_text(), admin)
        self.assertEqual(len(self.calls), 1)

    def test_changed_chain_during_intent_fsync_fences_kernel_write(self):
        sync = os.fsync

        def drift(fd):
            sync(fd)
            if self.pending.exists():
                self.kernel = KERNEL + ACTIVE

        with mock.patch.object(os, 'fsync', side_effect=drift):
            self.assertEqual(tx._transaction(self.request()), tx.CONFLICT)
        self.assertFalse(self.calls)
        self.assertEqual(self.rules.read_text(), PREFIX + TAIL)

    def test_marker_cleanup_failure_is_not_retried(self):
        with mock.patch.object(os, 'unlink', side_effect=OSError()) as unlink:
            self.assertNotEqual(tx._transaction(self.request()), 0)
            unlink.assert_called_once_with(str(self.pending))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.rules.read_text(), PREFIX + OWN + TAIL)

    def test_temporary_loss_of_post_apply_visibility_allows_verified_recovery(self):
        failures = []

        def observe(*args):
            if self.calls and not failures:
                failures.append(args)
                raise TimeoutError()
            return self.iptables(*args)

        self.backend.side_effect = observe
        self.assertEqual(tx._transaction(self.request()), tx.LIVE_ONLY)
        self.assertEqual(failures, [('-S',)])
        self.assertEqual(self.action('check'), tx.LIVE_ONLY)
        self.assertEqual(self.action('reconcile-allow'), 0)
        self.assertEqual(len(self.calls), 1)

    def test_recovery_refuses_proof_removed_during_handshake(self):
        self.split()
        initial = self.rules.stat()
        self.confirm.side_effect = lambda: self.pending.unlink() or time.monotonic() + 5
        self.assertEqual(self.action('reconcile-allow'), tx.CONFLICT)
        self.assertEqual(self.rules.stat(), initial)
        self.assertEqual(len(self.calls), 1)

    def check_locked(self, held):
        proc = subprocess.run(self.probe, cwd=self.root, timeout=5, capture_output=True)
        self.assertEqual(proc.returncode, 20 if held else 0, proc.stderr)

    def test_lock_spans_reads_exact_action_atomic_publish_and_readback(self):
        ssh = ('\n### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n'
               '-A ufw-user-input -p tcp --dport 22 -j ACCEPT\n\n')
        self.rules.write_text(PREFIX + ssh + TAIL)
        base = KERNEL + '-A ufw-user-input -p tcp -m tcp --dport 22 -j ACCEPT\n'
        self.kernel = base
        v6 = self.root / 'user6.rules'
        v6.write_bytes(b'untouched IPv6\n')
        initial6 = v6.stat()
        for remove in (False, True):
            args = self.request(remove)
            events = []
            initial = self.rules.stat()

            def saved(*a):
                self.check_locked(True)
                events.append('read')
                return original(*a)

            def backend(*a):
                self.check_locked(True)
                events.append(a[0])
                return self.iptables(*a)

            original = tx._saved
            self.backend.side_effect = backend
            with mock.patch.object(tx, '_saved', side_effect=saved):
                self.assertEqual(tx._transaction(args), 0)
            self.assertEqual(events[0], 'read')
            self.assertEqual(events[-2:], ['read', '-S'])
            self.assertEqual([e for e in events if e in ('-A', '-D')], ['-D' if remove else '-A'])
            self.assertEqual(self.kernel, base if remove else base + ACTIVE)
            self.assertEqual(self.rules.read_bytes(), (PREFIX + ssh + ('' if remove else OWN) + TAIL).encode())
            result = self.rules.stat()
            self.assertNotEqual(result.st_ino, initial.st_ino)
            self.assertEqual((result.st_mode, result.st_uid, result.st_gid),
                             (initial.st_mode, initial.st_uid, initial.st_gid))
            self.assertEqual(v6.stat(), initial6)
            self.assertEqual(v6.read_bytes(), b'untouched IPv6\n')
            self.check_locked(False)

    def test_duplicate_or_orphan_active_rule_never_writes(self):
        for remove, body, live in ((False, '', ACTIVE), (True, OWN, ACTIVE * 2), (True, OWN, ''),
                                   (True, OWN, ACTIVE.replace('ACCEPT', 'DROP')),
                                   (False, '', '-A ufw-user-input\n'),
                                   (False, '', ACTIVE.replace('19482', '43210'))):
            with self.subTest(remove=remove, live=live):
                self.rules.write_text(PREFIX + body + TAIL)
                initial = self.rules.stat()
                self.kernel = KERNEL + live
                self.assertEqual(tx._transaction(self.request(remove)), tx.CONFLICT)
                self.assertEqual(self.rules.stat(), initial)
                self.assertEqual(self.kernel, KERNEL + live)
                self.assertFalse(self.calls)
                self.confirm.assert_not_called()

    def test_standard_logging_limits_two_protocols_and_before_hook_roundtrip(self):
        chains = ''.join(f':ufw-{phase}-logging-{direction} - [0:0]\n'
                         for phase in ('before', 'user', 'after') for direction in ('input', 'output', 'forward'))
        chains += (':ufw-logging-deny - [0:0]\n:ufw-logging-allow - [0:0]\n'
                   ':ufw-user-limit - [0:0]\n:ufw-user-limit-accept - [0:0]\n')
        prefix = PREFIX.replace('### RULES ###', chains + '### RULES ###')
        prefix += ('\n### tuple ### allow any 22 0.0.0.0/0 any 0.0.0.0/0 in\n'
                   '-A ufw-user-input -p tcp --dport 22 -j ACCEPT\n'
                   '-A ufw-user-input -p udp --dport 22 -j ACCEPT\n\n')
        suffix = ('### END RULES ###\n\n### LOGGING ###\n'
                  '-A ufw-after-logging-input -j LOG --log-prefix "[UFW BLOCK] " -m limit --limit 3/min --limit-burst 10\n'
                  '-I ufw-logging-deny -m conntrack --ctstate INVALID -j RETURN -m limit --limit 3/min --limit-burst 10\n'
                  '### END LOGGING ###\n\n### RATE LIMITING ###\n'
                  '-A ufw-user-limit -m limit --limit 3/minute -j LOG --log-prefix "[UFW LIMIT BLOCK] "\n'
                  '-A ufw-user-limit -j REJECT\n-A ufw-user-limit-accept -j ACCEPT\n### END RATE LIMITING ###\nCOMMIT\n')
        self.rules.write_text(prefix + suffix)
        self.kernel = KERNEL.replace('-A INPUT -j ufw-user-input',
                                     '-N ufw-before-input\n-A INPUT -j ufw-before-input\n-A ufw-before-input -j ufw-user-input')
        self.kernel += ('-A ufw-user-input -p tcp -m tcp --dport 22 -j ACCEPT\n'
                        '-A ufw-user-input -p udp -m udp --dport 22 -j ACCEPT\n')
        initial = self.kernel
        self.assertEqual(tx._transaction(self.request()), 0)
        with self.subTest(action='allow'):
            self.assertEqual(self.rules.read_bytes(), (prefix + OWN + '\n' + suffix).encode())
        self.assertEqual(tx._transaction(self.request(True)), 0)
        self.assertEqual(self.rules.read_bytes(), (prefix + suffix).encode())
        self.assertEqual(self.kernel, initial)
        with self.subTest(action='delete only one separator'):
            self.assertEqual(tx._edited(prefix + OWN + '\n\n' + suffix, RULE, True), prefix + '\n' + suffix)

    def test_disappearing_listener_or_timed_out_worker_fences_both_effects(self):
        for remove in (False, True):
            self.rules.write_text(PREFIX + (OWN if remove else '') + TAIL)
            self.kernel = KERNEL + (ACTIVE if remove else '')
            initial = self.rules.stat()
            for confirm, evidence in ((TimeoutError(), []), (0, [None, None]),
                                      (time.monotonic() + 5, [ValueError()]),
                                      (time.monotonic() + 5, [None, ValueError()])):
                self.confirm.side_effect = [confirm]
                self.listener.side_effect = evidence
                with self.assertRaises((ValueError, TimeoutError)):
                    tx._transaction(self.request(remove))
                self.assertEqual(self.rules.stat(), initial)
                self.assertFalse(self.calls or list(self.root.glob('.reactor-*')))

    def test_privileged_vpn_check_is_fresh_after_the_worker_handshake(self):
        def change_type():
            self.ip.return_value = [dict(ifname=DEV, ifindex=7, linkinfo=dict(info_kind='dummy'))]
            return time.monotonic() + 5
        self.confirm.side_effect = change_type
        with self.assertRaises(ValueError):
            tx._transaction(self.request())
        self.assertEqual(self.rules.read_text(), PREFIX + TAIL)
        self.assertFalse(self.calls)

    def test_second_kernel_check_rejects_change_while_worker_resolves(self):
        def drift():
            self.kernel += ACTIVE
            return time.monotonic() + 5
        self.confirm.side_effect = drift
        self.assertEqual(tx._transaction(self.request()), tx.CONFLICT)
        self.assertEqual(self.rules.read_text(), PREFIX + TAIL)
        self.assertFalse(self.calls or list(self.root.glob('.reactor-*')))

    def test_noncanonical_envelope_refuses_both_actions(self):
        for remove in (False, True):
            for extra in ('-A ufw-user-output -p tcp --dport 43210 -j DROP', '-F',
                          '-I ufw-user-forward -j ACCEPT', '-A ufw-logging-deny -j ACCEPT'):
                text = PREFIX + (OWN if remove else '') + TAIL.replace('COMMIT', extra + '\nCOMMIT')
                self.rules.write_text(text)
                self.assertEqual(tx._transaction(self.request(remove)), tx.CONFLICT)
                self.assertEqual(self.rules.read_text(), text)
        self.backend.assert_not_called()

    def test_atomic_stage_rejects_unsafe_files_and_preserves_failed_publish(self):
        args = self.request()
        with mock.patch.object(os, 'listxattr', return_value=['system.posix_acl_access']):
            with self.assertRaises(ValueError):
                tx._transaction(args)
        self.assertFalse(self.calls)
        with mock.patch.object(os, 'replace', side_effect=OSError()) as replace:
            self.assertEqual(tx._transaction(args), 12)  # live-only
            replace.assert_called_once()
        self.assertEqual(self.rules.read_text(), PREFIX + TAIL)
        self.assertFalse(list(self.root.glob('.reactor-*')))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.kernel, KERNEL + ACTIVE)  # uncertain partial effect: no retry

    def test_busy_native_lock_does_not_read_or_write(self):
        args = self.request()
        with subprocess.Popen([*self.probe, 'hold'], cwd=self.root, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as holder, mock.patch.object(tx, '_saved') as saved:
            try:
                assert holder.stdout is not None
                self.assertEqual(holder.stdout.readline(), b'ready\n')
                with self.assertRaises(BlockingIOError):
                    tx._transaction(args)
                saved.assert_not_called()
                self.preflight.assert_not_called()
            finally:
                holder.communicate(b'x', timeout=5)
        self.check_locked(False)

    def test_special_lock_is_rejected_before_open(self):
        self.path.unlink()
        os.mkfifo(self.path)
        args = self.request()
        with mock.patch.object(os, 'open', wraps=os.open) as opened:
            with self.assertRaises((ValueError, OSError)):
                tx._transaction(args)
            opened.assert_not_called()

    def test_lock_replacement_unsafe_mode_and_links_refused(self):
        args = self.request()
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):
            tx._transaction(args)
        self.path.chmod(0o600)
        alias = self.root / 'alias'
        os.link(self.path, alias)
        with self.assertRaises(ValueError):
            tx._transaction(args)
        self.path.unlink()
        self.path.symlink_to(alias)
        with self.assertRaises((ValueError, OSError)):
            tx._transaction(args)
        self.path.unlink()
        self.path.touch()
        self.preflight.side_effect = lambda: alias.replace(self.path)
        with self.assertRaises(ValueError):
            tx._transaction(args)
        self.assertFalse(self.calls)

    def test_matching_digest_never_grants_ownership(self):
        for body in (OWN + OWN, OWN.replace(TAG.encode().hex(), '4142'),
                           OWN.replace('ACCEPT', 'DROP'), OWN.replace('allow tcp', 'deny tcp'),
                           OWN.replace(IP, IP + '/32')):
            self.rules.write_text(PREFIX + body + TAIL)
            for remove in (False, True):
                self.assertEqual(tx._transaction(self.request(remove)), tx.CONFLICT)
        self.preflight.assert_not_called()

    def test_identical_file_replacement_is_not_the_reviewed_snapshot(self):
        args = self.request()
        clone = self.root / 'replacement'
        clone.write_bytes(self.rules.read_bytes())
        clone.chmod(0o640)
        clone.replace(self.rules)
        self.assertNotEqual(args[0], tx._saved(self.fd, RULE).digest)
        self.assertEqual(tx._transaction(args), tx.CONFLICT)
        self.assertFalse(self.calls)

    def test_full_snapshot_not_just_classification(self):
        args = self.request()
        self.config.write_text('ENABLED=yes\n# admin change\n')
        self.assertEqual(tx._transaction(args), tx.CONFLICT)
        args = self.request()
        self.rules.write_text(PREFIX + '\n' + TAIL)
        self.assertEqual(tx._transaction(args), tx.CONFLICT)
        self.preflight.assert_not_called()

    def test_inactive_or_unavailable_backend_never_writes(self):
        args = self.request()
        self.config.write_text('ENABLED=no\n')
        with self.assertRaises(ValueError):
            tx._transaction(args)
        self.config.write_text('ENABLED=yes\n')
        args = self.request()
        for self.kernel in ('', 'unknown', KERNEL.replace('-A INPUT', '-A OUTPUT'),
                            KERNEL.replace('ufw-user-forward', 'unused')):
            with self.assertRaises(ValueError):
                tx._transaction(args)
        self.assertFalse(self.calls)

    def test_error_after_apply_observes_both_sides_without_retry(self):
        def fail(*args):
            out = self.iptables(*args)
            if args != ('-S',):
                raise RuntimeError('lost reply')
            return out

        self.backend.side_effect = fail
        initial = self.rules.stat()
        self.assertEqual(tx._transaction(self.request()), 12)
        self.assertEqual(self.rules.stat(), initial)
        self.assertEqual(self.kernel, KERNEL + ACTIVE)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.backend.call_args.args, ('-S',))

    def test_failed_post_apply_observation_is_uncertain(self):
        def fail(*args):
            if self.calls:
                raise TimeoutError()
            return self.iptables(*args)

        self.backend.side_effect = fail
        self.assertEqual(tx._transaction(self.request()), 14)
        self.assertEqual(self.kernel, KERNEL + ACTIVE)
        self.assertEqual(self.rules.read_text(), PREFIX + TAIL)
        self.assertEqual(len(self.calls), 1)

    def test_directory_fsync_after_replace_is_not_success(self):
        sync = os.fsync

        def fail(fd):
            if fd == self.fd:
                raise OSError('directory not synced')
            sync(fd)

        with mock.patch.object(os, 'fsync', side_effect=fail):
            for remove, code in ((False, 15), (True, 16)):
                self.assertEqual(tx._transaction(self.request(remove)), code)
                self.assertEqual(self.rules.read_text(), PREFIX + ('' if remove else OWN) + TAIL)
                self.assertEqual(self.kernel, KERNEL + ('' if remove else ACTIVE))
        self.assertEqual([a[0] for a in self.calls], ['-A', '-D'])

    def test_failed_readback_and_backend_error_never_retry(self):
        for error in (None, RuntimeError('private')):
            def apply(*args):
                if args == ('-S',):
                    return KERNEL
                self.calls.append(args)
                if error:
                    raise error
                return ''  # no effect: readback must fail
            self.calls.clear()
            self.backend.side_effect = apply
            args = self.request()
            with mock.patch.object(tx, '_saved', wraps=tx._saved) as reads:
                self.assertEqual(tx._transaction(args), 14)  # no verified transition
                self.assertGreaterEqual(reads.call_count, 4)
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.rules.read_text(), PREFIX + TAIL)
            self.assertFalse(list(self.root.glob('.reactor-*')))
            self.check_locked(False)
