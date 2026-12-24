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
    def test_manual_input_waits_for_matching_server_ready_epoch(self):
        from app import QApplication,Window,Qt
        from PySide6.QtTest import QTest
        application=QApplication.instance() or QApplication([])
        window=Window();window.ready=True;window.send=lambda **data:True
        window.show();window.activateWindow();window.enable.setChecked(True)
        window.preview_enable.setFocus();application.processEvents()
        try:
            self.assertFalse(window.manual_ready)
            QTest.keyClick(window.preview_enable,Qt.Key_W)
            self.assertIsNone(window.vector)
            class Pipe:
                def readAllStandardOutput(self):return (json.dumps(dict(type='manual_ready',epoch=window.manual_epoch,active=True))+'\n').encode()
            window.proc=Pipe();window.read_agent()
            self.assertTrue(window.manual_ready)
            QTest.keyPress(window.preview_enable,Qt.Key_W)
            self.assertEqual(window.vector,(25,25))
            QTest.keyRelease(window.preview_enable,Qt.Key_W)
        finally:window.proc=None;window.ready=False;window.close()

    def test_video_parser_and_control_writes_use_separate_processes(self):
        from app import QApplication,Window
        from types import SimpleNamespace
        application=QApplication.instance() or QApplication([])
        window=Window();frames=[];window.display_frame=frames.append
        class Pipe:
            def __init__(self,data=b''):self.data=data;self.writes=[]
            def readAllStandardOutput(self):data=self.data;self.data=b'';return data
            def write(self,data):self.writes.append(data)
        jpeg=b'\xff\xd8sample\xff\xd9'
        video=Pipe(json.dumps(dict(type='hello',text='video')).encode()+b'\n'+
                   json.dumps(dict(type='frame',length=len(jpeg))).encode()+b'\n'+jpeg)
        control=Pipe();window.proc=control;window.video_proc=video
        window.video_state=SimpleNamespace(pending=bytearray(),binary_frame=None)
        window.video_request=dict(cmd='video',root='/example')
        try:
            window.read_agent(video,True)
            self.assertFalse(window.ready,'Video hello cannot mark the control channel connected')
            self.assertEqual(len(frames),1)
            window.ready=True;window.send(cmd='control',left=0,right=0)
            self.assertEqual(json.loads(control.writes[-1])['cmd'],'control')
            self.assertEqual(len(video.writes),1)
            self.assertEqual(json.loads(video.writes[0])['cmd'],'video')
        finally:
            window.proc=window.video_proc=None;window.ready=False;window.close()

    def test_video_page_drive_and_three_arm_keys_without_dialog(self):
        from app import QApplication, Window, Qt, QMessageBox
        from PySide6.QtTest import QTest
        from unittest.mock import patch
        app=QApplication.instance() or QApplication([])
        w=Window();calls=[]
        def fake_send(**data):
            calls.append(data)
            if data.get('cmd')=='manual_priority':w.manual_ready=True
            return True
        w.send=fake_send
        w.ready=True;w.show();w.activateWindow();w.nav.setCurrentRow(0)
        w.preview_enable.setFocus();app.processEvents()
        try:
            with patch.object(QMessageBox,'question',side_effect=AssertionError('No action dialogs')):
                w.preview_enable.setChecked(True)
                QTest.keyPress(w.preview_enable,Qt.Key_W)
                QTest.keyPress(w.preview_enable,Qt.Key_D)
                self.assertEqual(w.vector,(25,8))
                w.arm_keys.setChecked(True)
                QTest.keyPress(w.preview_enable,Qt.Key_W);QTest.keyPress(w.preview_enable,Qt.Key_D)
                for key in (Qt.Key_I,Qt.Key_K,Qt.Key_O,Qt.Key_L,Qt.Key_U,Qt.Key_J):
                    QTest.keyClick(w.preview_enable,key)
                motions=[x['joints'] for x in calls if x.get('cmd')=='control' and any(x['joints'])]
                self.assertEqual(motions,[[0,1,0],[0,-1,0],[0,0,1],[0,0,-1],[-1,0,0],[1,0,0]])
                # Three held joints must coexist with the current chassis vector.
                w.arm_step.setValue(550)
                for key in (Qt.Key_U,Qt.Key_I,Qt.Key_O):QTest.keyPress(w.preview_enable,key)
                self.assertEqual(calls[-1]['joints'],[-1,1,1])
                self.assertEqual((calls[-1]['left'],calls[-1]['right']),(25,8))
                self.assertEqual(calls[-1]['speed'],550)
                QTest.keyRelease(w.preview_enable,Qt.Key_I)
                self.assertEqual(calls[-1]['joints'],[-1,0,1])
                for key in (Qt.Key_U,Qt.Key_O):QTest.keyRelease(w.preview_enable,key)
                self.assertEqual(calls[-1]['joints'],[0,0,0])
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
            def write(self,data):self.request=json.loads(data)
            def readAllStandardOutput(self):return self.chunk
        process=Reader();w.proc=process
        try:
            for offset in range(0,len(payload),3):
                process.chunk=payload[offset:offset+3];w.read_agent()
            self.assertEqual(len(frames),1)
            self.assertEqual(frames[0]['jpeg_bytes'],raw)
            self.assertFalse(w.ready)
            self.assertEqual(process.request['cmd'],'ping')
            process.chunk=json.dumps(dict(type='pong',seq=process.request['seq'])).encode()+b'\n'
            w.read_agent()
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
        def fake_send(**data):
            calls.append(data)
            if data.get('cmd')=='manual_priority':w.manual_ready=True
            return True
        w.send=fake_send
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
            self.assertTrue(any(x.get('cmd')=='disable' for x in calls))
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


class StartupTimeouts(unittest.TestCase):
    def setUp(self):
        from app import QApplication, Window
        self.application=QApplication.instance() or QApplication([])
        self.w=Window()
        self.w.ready=True
        self.sent=[]
        self.w.send=lambda **kw:self.sent.append(kw)

    def tearDown(self):
        self.w.ready=False
        self.w.close()

    def test_no_pipe_response_allows_retry(self):
        w=self.w
        w.start_video()
        first=w.video_token
        w.video_since-=7
        w.frame_age()
        self.assertFalse(w.video_starting)
        self.assertIsNone(w.video_token)
        self.assertIn('未响应',w.frame_status.text())
        w.start_video()
        self.assertNotEqual(first,w.video_token)

    def test_no_confirm_no_motion_even_after_late_pong(self):
        from unittest.mock import Mock
        w=self.w
        w.begin_mission('fixed')
        seq=w.mission_probe
        self.assertEqual(self.sent,[dict(cmd='ping',seq=seq)])
        w.mission_dispatch_time-=5
        w.mission_tick()
        self.assertIsNone(w.mission_mode)
        pipe=Mock()
        pipe.readAllStandardOutput.return_value=json.dumps(dict(type='pong',seq=seq)).encode()+b'\n'
        w.read_agent(pipe)
        self.assertEqual(len(self.sent),1)

    def test_no_mission_ack_cancels(self):
        from unittest.mock import Mock
        w=self.w
        w.begin_mission('fixed')
        pipe=Mock()
        pipe.readAllStandardOutput.return_value=json.dumps(dict(type='pong',seq=w.mission_probe)).encode()+b'\n'
        w.read_agent(pipe)
        self.assertEqual(self.sent[-1]['cmd'],'mission')
        w.mission_dispatch_time-=5
        w.mission_tick()
        self.assertEqual(self.sent[-1]['cmd'],'mission_stop')
        self.assertIsNone(w.mission_mode)

    def test_starry_direct_stream_retry_and_late_frame(self):
        from unittest.mock import Mock
        w=self.w
        w.direct_video=True
        w.start_video()
        first=w.direct_stream
        self.assertEqual(self.sent[-1]['cmd'],'video')
        self.assertLessEqual(self.sent[-1]['fps'],5)
        w.video_since-=13
        w.frame_age()
        self.assertEqual(self.sent[-1]['cmd'],'video_stop')
        w.start_video()
        self.assertNotEqual(w.direct_stream,first)
        pipe=Mock()
        pipe.readAllStandardOutput.return_value=json.dumps(dict(type='frame',stream=first,length=4)).encode()+b'\n1234'
        w.display_frame=Mock()
        w.read_agent(pipe)
        w.display_frame.assert_not_called()

    def test_hung_joint_check(self):
        import time
        w=self.w
        w.begin_mission('fixed')
        w.mission_probe=None
        w.mission_sent=w.mission_ack=True
        w.mission_progress=time.monotonic()-13
        w.mission_tick()
        self.assertEqual(self.sent[-1]['cmd'],'mission_stop')
        self.assertIsNone(w.mission_mode)
