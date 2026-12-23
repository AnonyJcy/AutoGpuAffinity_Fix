import csv
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'AutoGpuAffinity'))
from presentation import audit, PresentMon, refresh_paced


class PresentationTests(unittest.TestCase):
    def capture(self, directory, frames, mode='Hardware: Independent Flip', pid=100, tearing='0'):
        path = Path(directory) / 'capture.csv'
        with path.open('w', newline='', encoding='utf-8-sig') as file:
            writer = csv.writer(file)
            writer.writerow(['ProcessID', 'msBetweenPresents', 'PresentMode', 'SyncInterval', 'AllowsTearing'])
            writer.writerows([pid, frame, mode, '0', tearing] for frame in frames)
        return path

    def test_unicode_directory_and_retry_without_stale_data(self):
        def record(args, cwd, **kwargs):
            name = args[args.index('-output_file') + 1]
            self.assertTrue(name.isascii())
            self.assertEqual(Path(name).name, name)
            self.assertTrue(cwd.parent.samefile(path.parent))
            if run.call_count >= 2:
                (cwd / name).write_text('ProcessID,msBetweenPresents\n100,5\n100,5\n')

        with tempfile.TemporaryDirectory() as directory, patch('presentation.subprocess.run', side_effect=record) as run:
            path = Path(directory) / '懿 测试' / 'direct.csv'
            path.parent.mkdir()
            path.write_text('ProcessID,msBetweenPresents\n100,10\n100,10\n')
            collector = PresentMon('PresentMon-1.10.0-x64.exe')
            process = Mock(pid=100, **{'poll.return_value': None})
            stats = collector.capture(process, 3, path)
            self.assertEqual(stats['average_fps'], 200)
            self.assertEqual(audit(path, 100)['average_fps'], 200)
            self.assertEqual(stats['presentmon'], 'PresentMon-1.6.0-x64.exe')
            self.assertEqual(run.call_count, 2)
            self.assertTrue(path.with_suffix('.presentmon.log').exists())
            self.assertTrue(path.with_suffix('.retry.presentmon.log').exists())

            collector.capture(process, 3, path.parent / 'CPU-0.csv')
            self.assertEqual([Path(call.args[0][0]).name for call in run.call_args_list],
                             ['PresentMon-1.10.0-x64.exe', 'PresentMon-1.6.0-x64.exe', 'PresentMon-1.6.0-x64.exe'])

    def test_successful_primary_is_kept_and_invalid_pid_never_retried(self):
        def record(args, cwd, **kwargs):
            pid = 99 if run.call_count == 2 else 100
            (cwd / args[args.index('-output_file') + 1]).write_text(
                f'ProcessID,msBetweenPresents\n{pid},5\n{pid},5\n')

        with tempfile.TemporaryDirectory() as directory, patch('presentation.subprocess.run', side_effect=record) as run:
            collector = PresentMon('PresentMon-1.10.0-x64.exe')
            process = Mock(pid=100, **{'poll.return_value': None})
            stats = collector.capture(process, 3, Path(directory) / 'direct.csv')
            self.assertEqual(stats['presentmon'], 'PresentMon-1.10.0-x64.exe')
            with self.assertRaisesRegex(RuntimeError, 'another process'):
                collector.capture(process, 3, Path(directory) / 'CPU-0.csv')
            self.assertEqual(run.call_count, 2)

    def test_missing_or_header_only_csv_reports_logs_after_one_retry(self):
        for data in (None, '', 'ProcessID,msBetweenPresents\n'):
            def record(args, cwd, **kwargs):
                if data is not None:
                    (cwd / args[args.index('-output_file') + 1]).write_text(data)

            with tempfile.TemporaryDirectory() as directory, patch('presentation.subprocess.run', side_effect=record) as run:
                path = Path(directory) / 'direct.csv'
                with self.assertRaisesRegex(RuntimeError, 'PresentMon.*PID 100.*direct.retry.presentmon.log'):
                    PresentMon('PresentMon.exe').capture(Mock(pid=100, **{'poll.return_value': None}), 3, path)
                self.assertEqual(run.call_count, 2)

    def test_renderer_exit_does_not_retry(self):
        with tempfile.TemporaryDirectory() as directory, patch('presentation.subprocess.run') as run:
            with self.assertRaisesRegex(RuntimeError, 'Renderer exited'):
                PresentMon('PresentMon.exe').capture(Mock(pid=100, **{'poll.return_value': 1}), 3, Path(directory) / 'direct.csv')
            run.assert_called_once()

    def test_refresh_pacing_detected_at_different_monitor_rates(self):
        with tempfile.TemporaryDirectory() as directory:
            for refresh in (60, 120, 144, 165, 240):
                stats = audit(self.capture(directory, [1000 / refresh] * 100), 100)
                self.assertTrue(refresh_paced(stats, refresh))
                self.assertFalse(refresh_paced(stats, None))

    def test_uncapped_or_naturally_slow_capture_not_mistaken_for_cap(self):
        with tempfile.TemporaryDirectory() as directory:
            for intervals in ([4.4] * 100, [12] * 100, [2, 10.12] * 50):
                self.assertFalse(refresh_paced(audit(self.capture(directory, intervals), 100), 165))
            for mode, tearing in [('Composed: Flip', '0'), ('Hardware: Independent Flip', '1')]:
                self.assertFalse(refresh_paced(audit(self.capture(directory, [1000/165]*100, mode=mode, tearing=tearing), 100), 165))

    def test_wrong_pid_empty_and_invalid_frame_times_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, 'another process'):
                audit(self.capture(directory, [6, 6], pid=99), 100)
            for frames in ([], [0, 1], ['nan', 6], ['inf', 6], [-1, 6]):
                with self.assertRaises(RuntimeError):
                    audit(self.capture(directory, frames), 100)


if __name__ == '__main__':
    unittest.main()
