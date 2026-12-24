import unittest
import time
from types import SimpleNamespace
from unittest.mock import Mock
import threading
from mission import Mission


class MissionTests(unittest.TestCase):
    def setUp(self):
        self.m = Mission(SimpleNamespace(emit=Mock()))
        self.m.area = .4
        self.m.center = 220
        self.m.beat = time.monotonic()
        self.m.deadline = self.m.beat + 10

    def test_alignment_and_stop(self):
        for x, area, score, expected in [(320,.22,.95,'right'),(145,.25,.9,'left'),
                (220,.32,.94,'forward'),(225,.475,.89,'ready'),(220,.69,.95,'near'),
                (220,.41,.3,'lost')]:
            box = dict(cx=x,cy=240,w=640*area,h=480,score=score)
            self.assertEqual(self.m.decision([box],640,480)[0],expected)
        self.assertEqual(self.m.decision([],640,480)[0],'lost')

    def test_timeout_and_cancel(self):
        self.m.beat -= 2
        with self.assertRaises(RuntimeError):self.m.check()
        self.m.beat = time.monotonic()
        self.m.cancel.set()
        with self.assertRaises(RuntimeError):self.m.check()

    def test_stop_if_second_wheel_fails(self):
        b = SimpleNamespace(uart_lock=threading.Lock(), motor=1,
            motor_cmd=Mock(side_effect=[None,None,None,RuntimeError('timeout')]),stop=Mock())
        self.m.b=b
        with self.assertRaises(RuntimeError):self.m.pulse(30,30,.1)
        b.stop.assert_called_once()

    def test_release_only_after_pose_check(self):
        self.m.mode='drop'
        self.m.pose=Mock(return_value=[1517,1502,1484])
        self.m.move=Mock()
        with self.assertRaises(RuntimeError):self.m.execute()
        self.m.move.assert_not_called()
        self.m.pose.return_value=[1517,1502,1318]
        self.m.execute()
        self.assertEqual(self.m.move.call_args.args[:2],(2,1484))

    def test_follow_only_never_closes(self):
        self.m.mode='follow'
        self.m.ready_pose=Mock()
        self.m.follow=Mock()
        self.m.move=Mock()
        self.m.execute()
        self.m.move.assert_not_called()

    def test_fixed_descent_never_drives_or_closes(self):
        from mission import APPROACH
        m = self.m
        m.mode='fixed'
        m.stable_pose=Mock(return_value=[1517,1502,1484])
        m.ready_pose=Mock()
        m.follow=Mock()
        m.move=Mock(return_value=m.down_pose())
        m.execute()
        m.follow.assert_not_called()
        self.assertEqual([x.args[:3] for x in m.move.call_args_list],[(2,1484,1500)]+list(APPROACH))
        self.assertLess(m.down_pose()[1],1502)
        self.assertTrue(all(j!=2 for j,_,_ in APPROACH))

    def test_wrong_start_blocks_closure(self):
        self.m.mode='lift'
        self.m.pose=Mock(return_value=[1517,1502,1484])
        self.m.move=Mock()
        with self.assertRaises(RuntimeError):self.m.execute()
        self.m.move.assert_not_called()

    def test_no_motion_on_stale_frame(self):
        self.m.latest=(time.monotonic()-5,[],640,480)
        self.m.pulse=Mock()
        self.m.cancel.set()
        with self.assertRaises(RuntimeError):self.m.follow()
        self.m.pulse.assert_not_called()

    def test_encoder_stall(self):
        b=SimpleNamespace(uart_lock=threading.Lock(),motor=1,
            motor_cmd=Mock(side_effect=[None,None,None,None,(0,1)]),stop=Mock(),emit=Mock())
        self.m.b=b
        with self.assertRaisesRegex(RuntimeError,'车轮'):self.m.pulse(20,20,.001)
        b.stop.assert_called_once()

    def test_full_stroke_and_no_lift_empty(self):
        from unittest.mock import patch
        m = self.m
        m.mode='lift'
        m.fd=123
        base=m.down_pose()
        closed=base[:2]+[1051]
        m.pose=Mock(side_effect=[base]*6+[closed]*5)
        m.cancel.wait=Mock()
        m.check=Mock()
        with patch('mission.os.write',side_effect=lambda fd,cmd:len(cmd)) as write, \
             patch('mission.time.monotonic',side_effect=[0,1.5,1.5,1.7,1.7,1.9,1.9, 2,3.5,3.6,3.6,3.8,3.8,4,4,4.2]):
            with self.assertRaisesRegex(RuntimeError,'空夹'):
                m.execute()
        self.assertEqual([c.args[1] for c in write.call_args_list],
                         [b'#002P1484T1500!', b'#002P1051T1500!'])

    def test_closed_margin_is_not_contact(self):
        from mission import grip_state
        for p in (1051,1060,1081):self.assertEqual(grip_state(p),'empty')
        for p in (1082,1173,1484):self.assertEqual(grip_state(p),'uncertain')
        self.assertEqual(grip_state(1319),'contact')

    def test_retry_empty_but_never_release_possible_load(self):
        m=self.m
        m.mode='lift'
        m.pose=Mock(return_value=m.down_pose()[:2]+[1051])
        m.move=Mock()
        m.lift=Mock()
        m.execute()
        self.assertEqual(m.move.call_args.args[:2],(2,1484))
        m.pose.return_value=m.down_pose()[:2]+[1319]
        with self.assertRaises(RuntimeError):m.execute()
        m.move.assert_called_once()

    def shoulder_replay(self, initial, actual):
        from unittest.mock import patch
        m = self.m
        m.fd = 123
        m.check = Mock()
        m.pose = Mock(side_effect=[[initial,1479,1485]]+[[actual,1479,1485]]*25)
        clock = [0.]
        m.cancel.wait = lambda _: clock.__setitem__(0,clock[0]+.48)
        with patch('mission.os.write',side_effect=lambda fd,cmd:len(cmd)) as write, patch(
                'mission.time.monotonic',side_effect=lambda:clock[0]):
            try:
                return m.move(0,1590,2100,'大臂前伸')
            finally:
                write.assert_called_once_with(123,b'#000P1590T2100!')

    def test_slow_feedback_settles(self):
        self.assertEqual(self.shoulder_replay(1515,1568)[0],1568)

    def test_first_two_stalls_are_not_empty_grips(self):
        for start,end in [(1508,1512),(1512,1515)]:
            with self.assertRaisesRegex(RuntimeError,'位置几乎未变'):
                self.shoulder_replay(start,end)

    def test_resume_first_waypoint_fixed_only(self):
        m = self.m
        m.cancel.wait = Mock()
        m.pose = Mock(return_value=[1571,1479,1485])
        m.mode = 'fixed'
        m.move = Mock(return_value=m.down_pose())
        m.follow = Mock()
        m.execute()
        m.follow.assert_not_called()
        for mode in ('grab','follow','drop'):
            m.mode = mode
            with self.assertRaises(RuntimeError):m.ready_pose()
        m.mode = 'fixed'
        for pose in ([1571,1479,1319],[1571,1479,1051],[1571,1400,1485],[2024,956,1486]):
            m.pose.return_value = pose
            with self.assertRaises(RuntimeError):m.ready_pose()

    def test_release_inference_on_cancel(self):
        from unittest.mock import patch
        m = self.m
        m.mode = 'fixed'
        b = m.b
        b.arm_priority = threading.Event()
        b.inference_gate = b.arm_lock = threading.RLock()
        b.inference_busy = threading.Event()
        b.inference_busy.set()
        b.configure_pinmux = Mock()
        b.uart = Mock(return_value=123)
        m.execute = Mock()
        m.cancel.set()
        with patch('mission.os.close'):
            m.run()
        self.assertFalse(b.arm_priority.is_set())
        m.execute.assert_not_called()

    def simulate(self,pose):
        m=self.m
        m.pose=lambda:list(pose)
        m.cancel.wait=Mock()
        m.check=Mock()
        def move(j,t,ms,label,*rest):
            if j!=2:self.assertLessEqual(abs(t-pose[j]),145)
            pose[j]=t
            return list(pose)
        m.move=Mock(side_effect=move)
        return m

    def test_home_after_logged_empty(self):
        pose=[1846,1366,1071]
        m=self.simulate(pose)
        m.mode='home'
        self.assertIn('复位完成',m.execute())
        self.assertEqual(m.move.call_args_list[-1].args[:2],(2,1484))
        self.assertLessEqual(abs(pose[0]-1517),30)
        self.assertLessEqual(abs(pose[1]-1502),30)

    def test_home_refuses_load_or_bad_pose(self):
        for pose in ([1846,1366,1300],[2200,1300,1484]):
            m=self.simulate(pose)
            m.mode='home'
            with self.assertRaises(RuntimeError):m.execute()
            m.move.assert_not_called()

    def test_one_step_then_remember(self):
        pose=[1846,1366,1483]
        m=self.simulate(pose)
        m.mode='lower'
        m.execute()
        m.move.assert_called_once()
        self.assertEqual(pose[1],1290)
        m.mode='teach'
        m.execute()
        self.assertEqual(m.contact_pose,[1846,1290])
        self.assertTrue(m.taught)
        m.mode='lower'
        with self.assertRaises(RuntimeError):m.calibrate()

    def test_no_auto_close_until_taught(self):
        m=self.simulate([1517,1480,1483])
        m.b.arm_priority=threading.Event()
        m.prioritize_arm=Mock()
        m.follow=Mock()
        m.mode='grab'
        m.lift=Mock()
        self.assertIn('保持张开',m.execute())
        m.lift.assert_not_called()
        self.assertEqual(m.decision([dict(cx=223,cy=240,w=640*.399,h=480,score=.9)],640,480)[0],'ready')
