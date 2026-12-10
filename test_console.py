import json
import unittest
from app import decode_profile, mix_keys


class KeyboardMix(unittest.TestCase):
    def test_forward_and_turn_combinations(self):
        self.assertEqual(mix_keys({'W'},30),(30,30))
        self.assertEqual(mix_keys({'S'},30),(-30,-30))
        self.assertEqual(mix_keys({'A'},30),(-30,30))
        self.assertEqual(mix_keys({'D'},30),(30,-30))
        self.assertEqual(mix_keys({'W','A'},30),(10,30))
        self.assertEqual(mix_keys({'W','D'},30),(30,10))
        self.assertEqual(mix_keys({'S','A'},30),(-30,-10))
        self.assertEqual(mix_keys({'S','D'},30),(-10,-30))
        self.assertEqual(mix_keys({'W','D'},60),(60,20))

    def test_opposing_keys_and_empty_stop(self):
        self.assertEqual(mix_keys(set(),30),(0,0))
        self.assertEqual(mix_keys({'W','S','A','D'},30),(0,0))


class KeyboardUI(unittest.TestCase):
    def test_video_page_drive_and_three_arm_keys_without_dialog(self):
        from app import QApplication, Window, Qt, QMessageBox
        from PySide6.QtTest import QTest
        from unittest.mock import patch
        app=QApplication.instance() or QApplication([])
        w=Window();calls=[];w.send=lambda **data:calls.append(data) or True
        w.ready=True;w.show();w.activateWindow();w.nav.setCurrentRow(0)
        w.preview_enable.setFocus();app.processEvents()
        try:
            with patch.object(QMessageBox,'question',side_effect=AssertionError('No action dialogs')):
                w.preview_enable.setChecked(True)
                QTest.keyPress(w.preview_enable,Qt.Key_W)
                QTest.keyPress(w.preview_enable,Qt.Key_D)
                self.assertEqual(w.vector,(25,8))
                w.arm_keys.setChecked(True)
                for key in (Qt.Key_I,Qt.Key_K,Qt.Key_O,Qt.Key_L,Qt.Key_U,Qt.Key_J):
                    QTest.keyClick(w.preview_enable,key)
                steps=[(x['id'],x['delta']) for x in calls if x.get('cmd')=='arm_jog']
                self.assertEqual(steps,[(0,40),(0,-40),(1,40),(1,-40),(2,40),(2,-40)])
                self.assertEqual(w.vector,(25,8))
                QTest.keyRelease(w.preview_enable,Qt.Key_D);QTest.keyRelease(w.preview_enable,Qt.Key_W)
                self.assertIsNone(w.vector);self.assertTrue(w.enable.isChecked())
                w.move_arm();self.assertEqual(calls[-1]['cmd'],'arm_move')
                w.arm_keys.setChecked(False);count=len(calls)
                QTest.keyClick(w.preview_enable,Qt.Key_I);self.assertEqual(len(calls),count)
        finally:
            w.ready=False;w.close()

    def test_fragmented_binary_video_keeps_control_messages(self):
        from app import QApplication, Window
        app=QApplication.instance() or QApplication([])
        w=Window(); frames=[]
        w.display_frame=frames.append
        raw=b'\xff\xd8binary\n{not-json}\xff\xd9'
        payload=(json.dumps({'type':'frame','length':len(raw)}).encode()+b'\n'+raw+
                 json.dumps({'type':'hello','text':'StarryOS'}).encode()+b'\n')
        class Reader:
            chunk=b''
            def readAllStandardOutput(self):return self.chunk
        process=Reader();w.proc=process
        try:
            for offset in range(0,len(payload),3):
                process.chunk=payload[offset:offset+3];w.read_agent()
            self.assertEqual(len(frames),1)
            self.assertEqual(frames[0]['jpeg_bytes'],raw)
            self.assertTrue(w.ready)
        finally:
            w.proc=None;w.ready=False;w.close()

    def test_close_when_ssh_finishes_during_shutdown(self):
        import sys
        from app import QApplication, Window, QProcess
        from PySide6.QtGui import QCloseEvent
        app=QApplication.instance() or QApplication([])
        w=Window()
        process=QProcess(w)
        w.proc=process
        process.finished.connect(w.disconnected)
        process.start(sys.executable,['-c','import time; time.sleep(.1)'])
        self.assertTrue(process.waitForStarted(3000))
        w.closeEvent(QCloseEvent())
        self.assertIsNone(w.proc)
        self.assertEqual(process.state(),QProcess.NotRunning)

    def test_release_retains_enable_and_uncheck_disables(self):
        from app import QApplication, Window, Qt
        from PySide6.QtTest import QTest
        app=QApplication.instance() or QApplication([])
        w=Window();calls=[]
        w.send=lambda **data:calls.append(data) or True
        w.ready=True;w.show();w.activateWindow();w.nav.setCurrentRow(2)
        w.enable.setFocus();app.processEvents();w.enable.setChecked(True)
        try:
            QTest.keyPress(w.enable,Qt.Key_W)
            self.assertEqual(w.vector,(25,25))
            QTest.keyPress(w.enable,Qt.Key_A)
            self.assertEqual(w.vector,(8,25))
            QTest.keyRelease(w.enable,Qt.Key_A)
            self.assertEqual(w.vector,(25,25))
            QTest.keyRelease(w.enable,Qt.Key_W)
            self.assertIsNone(w.vector)
            self.assertTrue(w.enable.isChecked())
            QTest.keyPress(w.enable,Qt.Key_S)
            self.assertEqual(w.vector,(-25,-25))
            w.enable.setChecked(False)
            self.assertIsNone(w.vector)
            self.assertEqual(calls[-1],{'cmd':'disable'})
            w.enable.setChecked(True)
            QTest.keyPress(w.enable,Qt.Key_W)
            w.nav.setCurrentRow(3)
            self.assertIsNone(w.vector)
            self.assertFalse(w.keys)
            self.assertTrue(w.enable.isChecked())
            w.command.setFocus();app.processEvents()
            QTest.keyClicks(w.command,'wasd')
            self.assertEqual(w.command.text(),'wasd')
            self.assertIsNone(w.vector)
        finally:
            app.removeEventFilter(w);w.ready=False;w.close()


class ConnectionSettings(unittest.TestCase):
    def test_edit_without_connect_and_close_restore_all_fields(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app import QApplication, Window
        from PySide6.QtCore import QSettings
        from PySide6.QtTest import QTest
        application = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            filename = str(Path(folder)/'settings.ini')
            factory = lambda *_: QSettings(filename,QSettings.IniFormat)
            with patch('app.QSettings',side_effect=factory):
                window = Window()
                expected = dict(host='robot.local',user='operator',key='D:/keys/test',
                                root='/mnt/data/robot',known='D:/keys/known_hosts',alias='robot-trusted')
                for name,value in expected.items():getattr(window,name).setText(value)
                window.port.setValue(2222)
                QTest.qWait(350)
                saved = factory()
                for name,value in expected.items():self.assertEqual(saved.value(name),value)
                # Closing must also flush edits made within the debounce interval.
                window.alias.setText('robot-updated');expected['alias']='robot-updated'
                window.close()
                restored = Window()
                try:
                    for name,value in expected.items():self.assertEqual(getattr(restored,name).text(),value)
                    self.assertEqual(restored.port.value(),2222)
                    self.assertIsNone(restored.proc)
                    self.assertIsNone(restored.boot_job)
                finally:restored.close()


class Profiles(unittest.TestCase):
    def test_qr_only_imports_address(self):
        self.assertEqual(decode_profile('aka00://172.20.10.2:22?user=root')['host'], '172.20.10.2')

    def test_rejects_command_injection_host(self):
        with self.assertRaises(ValueError):
            decode_profile(json.dumps({'host': 'localhost; reboot'}))

    def test_rejects_unrelated_url(self):
        with self.assertRaises(ValueError):
            decode_profile('https://example.com')

    def test_discards_unknown_executable_fields(self):
        p = decode_profile(json.dumps({'host': 'robot.local', 'command': 'reboot', 'password': 'secret'}))
        self.assertNotIn('command', p)
        self.assertNotIn('password', p)

    def test_rejects_invalid_port(self):
        with self.assertRaises(ValueError):
            decode_profile('{"host":"robot.local","port":70000}')


if __name__ == '__main__':
    unittest.main()
