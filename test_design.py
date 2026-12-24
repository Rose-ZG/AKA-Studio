"""Offline UI regressions. No real ports, credentials, or motion commands."""
import os
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QSettings, QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from app import QApplication, Window


class ConsoleModes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        home=tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.settings=QSettings(str(Path(home.name)/'settings.ini'),QSettings.IniFormat)
        with patch('app.QSettings',return_value=self.settings),patch('app.WORK',Path(home.name)),patch.object(Window,'refresh_ports'):
            self.w=w=Window()
        self.addCleanup(self.shutdown)
        w.send=Mock(return_value=True)
        w.resize(1160,740)
        w.show()
        self.app.processEvents()

    def shutdown(self):
        self.w.ready=False
        self.w.close()

    def test_switch_preserves_geometry_and_does_not_send(self):
        w=self.w
        before=w.size()
        for _ in range(3):
            w.set_round(True)
            self.app.processEvents()
            self.assertFalse(w.mask().contains(QPoint(0,0)))
            self.assertTrue(w.mask().contains(w.rect().center()))
            self.assertEqual(w.width(),w.height())
            self.assertTrue(w.orbit.halt.isVisible())
            w.set_round(False)
            self.app.processEvents()
            self.assertTrue(w.mask().isEmpty())
            self.assertEqual(w.size(),before)
        w.send.assert_not_called()
        self.assertTrue(all(len(caps)==2 for caps in w.caps.values()))

    def test_stop_and_interlocks(self):
        w=self.w
        w.set_round(True)
        w.ready=True
        w.orbit.toggle_manual()
        w.orbit.options[0].click()
        self.assertTrue(w.enable.isChecked())
        w.manual_ready=True
        QTest.mousePress(w.orbit.keys[0],Qt.LeftButton)
        self.assertEqual(w.vector,(25,25))
        w.orbit.halt.click()
        QTest.mouseRelease(w.orbit.keys[0],Qt.LeftButton)
        self.assertFalse(w.keys)
        self.assertFalse(w.enable.isChecked())
        self.assertFalse(w.orbit.options[0].isChecked())
        self.assertIsNone(w.vector)
        for item in w.mission_controls:item.setEnabled(False)
        for b in [w.orbit.cycle,w.orbit.test,w.orbit.release,*w.orbit.options]:
            self.assertFalse(b.isEnabled())
        self.assertTrue(w.orbit.halt.isEnabled())

    def test_monitor_disconnect_and_stale_frame(self):
        w=self.w
        w.set_round(True)
        w.pix=QPixmap(640,480)
        w.paint_frame()
        self.assertIs(w.image.frame,w.orbit.screen_view.frame)
        w.last_frame=time.monotonic()-6
        w.frame_age()
        self.assertIsNone(w.orbit.screen_view.frame)
        self.assertIsNone(w.image.frame)
        w.ready=True
        w.enable.setChecked(True)
        w.disconnected()
        self.assertFalse(w.orbit.options[0].isChecked())
        self.assertFalse(w.serial_timer.isActive())

    def test_model_lazy_loading_and_idle(self):
        w=self.w
        view=w.explorer.view
        self.assertIsNone(view.surface)
        self.assertFalse(view.timer.isActive())
        w.nav.setCurrentRow(3)
        self.app.processEvents()
        view.grab()
        if os.name=='nt':
            self.assertIsNotNone(view.surface)
            self.assertIn(6,set(view.surface.hits))
        w.explorer.modules.setCurrentRow(0)
        self.assertFalse(w.explorer.reference.pixmap().isNull())
        w.explorer.checks[0].click()
        self.assertTrue(view.timer.isActive())
        w.nav.setCurrentRow(0)
        self.assertFalse(view.timer.isActive())
        self.assertFalse(view.finish.isActive())

    @unittest.skipUnless(os.name=='nt','Windows x64 renderer')
    def test_grip_animation_lifts_ball_without_device_io(self):
        from rover import Surface
        surface=Surface()
        heights=[]
        for t in (1.,.325):
            surface.render(480,400,-.78,.23,1,t,0,-1,1.)
            ball=[i//480 for i,part in enumerate(surface.hits) if part==9]
            self.assertTrue(ball)
            heights.append(sum(ball)/len(ball))
        self.assertGreater(heights[0]-heights[1],150)
        self.w.send.assert_not_called()

    def test_theme_and_navigation(self):
        w=self.w
        for n in (0,1,2,3,4,0):
            w.nav.setCurrentRow(n)
            self.app.processEvents()
            self.assertEqual(w.heading.text(),w.nav.item(n).text())
        w.set_round(True)
        w.orbit.theme.click()
        self.assertEqual(self.settings.value('theme'),'极地白')
        self.assertEqual(w.orbit.keys[0].material,'极地白')
        self.assertEqual(w.image.material,'极地白')
        w.orbit.device()
        self.assertFalse(w.round_mode)
        self.assertEqual(w.nav.currentRow(),1)
