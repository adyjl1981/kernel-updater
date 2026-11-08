"""Pause only owned test processes; never launch a kernel build."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock
import test_kernel_manager as existing

gui = existing.gui

class PauseTests(unittest.TestCase):
    def setUp(self):
        self.app = gui.KernelManagerApp.__new__(gui.KernelManagerApp)
        self.app.busy = 'build'
        self.app.build_cancellable = True
        self.app.build_paused = False
        self.app.build_pausable = True
        self.app.build_proc = mock.Mock(pid=123456)
        self.app.build_proc.poll.return_value = None
        self.app.pause_btn = mock.Mock()
        self.app.build_status_label = mock.Mock()
        self.app._append_log = mock.Mock()

    def test_toggle_targets_entire_group_and_restores_status(self):
        self.app._show_build_status('Compiling')
        with mock.patch.object(gui.os, 'killpg') as kill:
            self.app.toggle_build_pause()
            self.assertTrue(self.app.build_paused)
            self.app.pause_btn.configure.assert_called_with(text='Resume')
            self.app._show_build_status('Linking')
            self.assertIn('paused', self.app.build_status_label.configure.call_args.kwargs['text'])
            self.app.toggle_build_pause()
            self.assertFalse(self.app.build_paused)
            self.app.build_status_label.configure.assert_called_with(text='Linking')
            self.assertEqual(kill.call_args_list, [mock.call(123456, signal.SIGSTOP), mock.call(123456, signal.SIGCONT)])

    def test_disallowed_phases_never_signal(self):
        for busy, cancellable in [('install', True), ('build', False), (None, True)]:
            self.app.busy, self.app.build_cancellable = busy, cancellable
            with mock.patch.object(gui.os, 'killpg') as kill:
                self.app.toggle_build_pause()
                kill.assert_not_called()

    def test_stopping_paused_build_disables_resume(self):
        self.app.build_paused = True
        self.app.stop_btn = mock.Mock()
        with mock.patch.object(gui.threading, 'Thread') as thread:
            self.app.stop_build()
            thread.assert_called_once_with(target=gui.terminate_build_group, args=(self.app.build_proc,), daemon=True)
            thread.return_value.start.assert_called_once()
        self.assertFalse(self.app.build_pausable)
        self.assertFalse(self.app.build_cancellable)
        self.app.pause_btn.configure.assert_called_with(state='disabled')

    def test_finish_resets_paused_state_and_button(self):
        self.app.build_paused = True
        self.app.operation_lock = None
        self.app.built_kernel_dir = None
        for name in ('start_btn', 'stop_btn', 'install_btn', 'refresh_installed', 'refresh_maintenance_tab', 'refresh_logs_tab'):
            setattr(self.app, name, mock.Mock())
        self.app._finish_operation()
        self.assertFalse(self.app.build_paused)
        self.assertFalse(self.app.build_pausable)
        self.app.pause_btn.configure.assert_called_with(text='Pause', state='disabled')
        self.assertIsNone(self.app.busy)

    def test_download_and_configuration_are_not_pausable(self):
        self.app.build_pausable = False
        with mock.patch.object(gui.os, 'killpg') as kill:
            self.app.toggle_build_pause()
            kill.assert_not_called()
        self.app._allow_build_pause()
        self.assertTrue(self.app.build_pausable)
        self.app.pause_btn.configure.assert_called_with(state='normal')

    def test_exit_race_and_signal_error_do_not_change_state(self):
        for error in (ProcessLookupError(), PermissionError('denied')):
            with mock.patch.object(gui.os, 'killpg', side_effect=error), mock.patch.object(gui.messagebox, 'showerror'):
                self.app.toggle_build_pause()
            self.assertFalse(self.app.build_paused)
        self.app.build_proc.poll.return_value = 0
        with mock.patch.object(gui.os, 'killpg') as kill:
            self.app.toggle_build_pause()
            kill.assert_not_called()

    @unittest.skipUnless(sys.platform == 'linux', 'Linux process group validation')
    def test_real_parent_and_child_pause_resume_and_stop(self):
        code = "import subprocess,time; p=subprocess.Popen(['sleep','60']); print(p.pid,flush=True); time.sleep(60)"
        proc = subprocess.Popen([sys.executable, '-u', '-c', code], start_new_session=True, stdout=subprocess.PIPE, text=True)
        try:
            child = int(proc.stdout.readline())
            self.app.build_proc = proc
            self.app.toggle_build_pause()
            def state(pid):
                return Path(f'/proc/{pid}/stat').read_text().split(') ', 1)[1].split()[0]
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not all(state(pid) == 'T' for pid in (proc.pid, child)):
                time.sleep(.01)
            self.assertEqual([state(pid) for pid in (proc.pid, child)], ['T', 'T'])
            self.app.toggle_build_pause()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and any(state(pid) == 'T' for pid in (proc.pid, child)):
                time.sleep(.01)
            self.assertNotEqual(state(proc.pid), 'T')
            self.assertNotEqual(state(child), 'T')
            self.app.toggle_build_pause()
            gui.terminate_build_group(proc)
            self.assertIsNotNone(proc.poll())
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=5)
            proc.stdout.close()
