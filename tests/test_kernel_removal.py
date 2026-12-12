"""Removal regressions using command doubles only; never modify host kernels."""
import contextlib
import unittest
from unittest import mock
from test_kernel_manager import gui, result


class KernelRemovalTests(unittest.TestCase):
    def test_exact_release_zfs_packages_including_multiarch(self):
        data = '\n'.join([
            'linux-image-7.0.0-38-generic\tinstalled',
            'linux-main-modules-zfs-7.0.0-38-generic:amd64\tinstalled',
            'linux-main-modules-zfs-7.0.0-38-generic-extra\tinstalled',
            'linux-main-modules-zfs-7.0.0-43-generic\tinstalled',
            'linux-image-7.0.0-31-generic\tconfig-files',
            'linux-image-generic\tinstalled'])
        with mock.patch.object(gui, 'run_command', return_value=result(data)):
            self.assertEqual(gui.installed_kernel_packages('7.0.0-38-generic'), [
                'linux-image-7.0.0-38-generic',
                'linux-main-modules-zfs-7.0.0-38-generic:amd64'])

    def test_matching_zfs_dependency_is_allowed_with_mock_commands(self):
        packages = ['linux-image-6.1', 'linux-modules-6.1', 'linux-main-modules-zfs-6.1']
        data = ''.join(p + '\tinstalled\n' for p in packages)
        def command(args, *unused):
            if args[0] == 'dpkg-query':
                return result(data)
            return result(''.join('Purg ' + p + '\n' for p in packages))
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(gui, 'running_kernel', return_value='6.2'))
            stack.enter_context(mock.patch.object(gui, 'package_manager_for_kernel', return_value='apt'))
            stack.enter_context(mock.patch.object(gui.Path, 'is_file', return_value=True))
            stack.enter_context(mock.patch.object(gui, 'grub_update_command', return_value=['update-grub']))
            stack.enter_context(mock.patch.object(gui, 'read_grub_config', return_value=''))
            run = stack.enter_context(mock.patch.object(gui, 'run_command', side_effect=command))
            gui.delete_kernel(gui.KernelInfo('6.1', True, False, '?'), {}, lambda text: None)
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn(['apt-get', '-s', 'purge', *packages], commands)
        self.assertIn(['sudo', '-A', 'apt-get', 'purge', '-y', *packages], commands)

    def test_residual_distro_entry_explains_block(self):
        kernel = gui.KernelInfo('6.1', True, False, '?')
        with mock.patch.object(gui.Path, 'is_file', return_value=True), mock.patch.object(
                gui, 'installed_kernel_packages', return_value=[]):
            self.assertIn('Residual', gui.kernel_removal_reason(kernel, '6.2'))

    def test_fallback_and_running_kernel_protection(self):
        kernel = gui.KernelInfo('6.1', False, False, '?')
        self.assertIn('running', gui.kernel_removal_reason(kernel, '6.1'))
        with mock.patch.object(gui.Path, 'is_file', return_value=False), mock.patch.object(
                gui, 'running_kernel', return_value='6.2'), mock.patch.object(
                gui, 'package_manager_for_kernel', return_value='custom'), mock.patch.object(gui, 'run_command') as run:
            self.assertIn('fallback', gui.kernel_removal_reason(kernel, '6.2'))
            with self.assertRaisesRegex(RuntimeError, 'fallback'):
                gui.delete_kernel(kernel, {}, lambda text: None)
            run.assert_not_called()

    def test_first_two_rows_map_by_release_and_show_disabled_reasons(self):
        app = gui.KernelManagerApp.__new__(gui.KernelManagerApp)
        app.tree, app.delete_kernel_btn, app.removal_label = mock.Mock(), mock.Mock(), mock.Mock()
        app._run_operation = mock.Mock()
        app.kernels = [gui.KernelInfo('6.1', True, False, '?', removal_reason='Residual records'),
                       gui.KernelInfo('6.2', True, False, '?')]
        for kernel in app.kernels:
            app.tree.selection.return_value = (kernel.version,)
            app._kernel_selection_changed()
            app.delete_kernel_btn.configure.assert_called_with(
                state='disabled' if kernel.removal_reason else 'normal')
            with mock.patch.object(gui.messagebox, 'showinfo') as info, mock.patch.object(
                    gui.messagebox, 'askyesno', return_value=True):
                app.on_delete_selected()
                if kernel.removal_reason:
                    info.assert_called_once_with('Delete kernel', kernel.removal_reason)
                else:
                    action = app._run_operation.call_args.args[1]
                    with mock.patch.object(gui, 'delete_kernel') as delete, mock.patch.object(gui, 'gui_env', return_value={}):
                        action(mock.Mock())
                    self.assertIs(delete.call_args.args[0], kernel)

    def test_refresh_keeps_release_ids_and_displays_reasons(self):
        app = gui.KernelManagerApp.__new__(gui.KernelManagerApp)
        app.tree, app.delete_kernel_btn, app.removal_label = mock.Mock(), mock.Mock(), mock.Mock()
        app.tree.get_children.return_value = ['stale-row']
        app.tree.selection.return_value = ()
        app.refresh_mok_tab = mock.Mock()
        kernels = [gui.KernelInfo('6.1', True, False, '?', removal_reason='Residual records'),
                   gui.KernelInfo('6.2', True, True, '?', removal_reason='Protected: currently running kernel.')]
        app._read_async = lambda name, work, done: done(kernels)
        app.refresh_installed()
        self.assertEqual([c.kwargs['iid'] for c in app.tree.insert.call_args_list], ['6.1', '6.2'])
        self.assertEqual([c.kwargs['values'][-1] for c in app.tree.insert.call_args_list],
                         [k.removal_reason for k in kernels])
        app.delete_kernel_btn.configure.assert_called_with(state='disabled')

    def test_unknown_ownership_and_failed_package_query_explain_block(self):
        with mock.patch.object(gui.Path, 'is_file', return_value=True):
            for manager in ('unknown', 'rpm', 'pacman'):
                kernel = gui.KernelInfo('6.1', False, False, '?', manager=manager)
                self.assertIn(manager, gui.kernel_removal_reason(kernel, '6.2'))
            with mock.patch.object(gui, 'installed_kernel_packages', side_effect=RuntimeError('query failed')):
                self.assertIn('cannot inspect', gui.kernel_removal_reason(
                    gui.KernelInfo('6.1', True, False, '?'), '6.2'))


    def test_v4l2loopback_package_mapping_is_exact_and_installed_only(self):
        prefix = 'linux-main-modules-v4l2loopback-'
        package = prefix + '7.0.0-43-generic:amd64'
        data = '\n'.join([
            package + '\tinstalled',
            prefix + '7.0.0-42-generic\tinstalled',
            prefix + '7.0.0-43-generic-extra\tinstalled',
            prefix + '7.0.0-43-generic:arm64\tconfig-files',
            'v4l2loopback-dkms\tinstalled',
            'linux-generic\tinstalled'])
        with mock.patch.object(gui, 'run_command', return_value=result(data)):
            self.assertEqual(gui.installed_kernel_packages('7.0.0-43-generic'), [package])

    def test_screenshot_v4l2loopback_removal_and_unrelated_package_guard(self):
        release = '7.0.0-43-generic'
        packages = [prefix + release for prefix in (
            'linux-headers-', 'linux-image-', 'linux-main-modules-zfs-',
            'linux-modules-', 'linux-main-modules-v4l2loopback-')]
        data = ''.join(p + '\tinstalled\n' for p in packages)
        for extra in ('', 'Remv unrelated-app\n', 'Remv linux-image-generic\n',
                      'Remv linux-main-modules-v4l2loopback-7.0.0-42-generic\n'):
            with self.subTest(extra=extra), contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(gui, 'running_kernel', return_value='7.3.3-custom'))
                stack.enter_context(mock.patch.object(gui, 'package_manager_for_kernel', return_value='apt'))
                stack.enter_context(mock.patch.object(gui.Path, 'is_file', return_value=True))
                stack.enter_context(mock.patch.object(gui, 'grub_update_command', return_value=['update-grub']))
                stack.enter_context(mock.patch.object(gui, 'read_grub_config', return_value=''))
                def command(args, *unused):
                    if args[0] == 'dpkg-query':
                        return result(data)
                    return result(''.join('Purg ' + p + '\n' for p in packages) + extra)
                run = stack.enter_context(mock.patch.object(gui, 'run_command', side_effect=command))
                kernel = gui.KernelInfo(release, True, False, '?')
                if extra:
                    with self.assertRaisesRegex(RuntimeError, 'other packages'):
                        gui.delete_kernel(kernel, {}, lambda text: None)
                    self.assertFalse(any(c.args[0][0] == 'sudo' for c in run.call_args_list))
                else:
                    gui.delete_kernel(kernel, {}, lambda text: None)
                    self.assertIn(mock.call(['sudo', '-A', 'apt-get', 'purge', '-y', *packages],
                                            {}, mock.ANY), run.call_args_list)
