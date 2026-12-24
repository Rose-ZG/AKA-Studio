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
        self.assertEqual([x.args[:3] for x in m.move.call_args_list],list(APPROACH))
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
        m.taught=True
        m.contact_pose=base[:2]
        closed=base[:2]+[1051]
        m.pose=Mock(side_effect=[base]*2+[closed]*6)
        clock=[0.]
        m.cancel.wait=lambda _:clock.__setitem__(0,clock[0]+.5)
        m.check=Mock()
        with patch('mission.os.write',side_effect=lambda fd,cmd:len(cmd)) as write, \
             patch('mission.time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaisesRegex(RuntimeError,'空夹'):
                m.execute()
        self.assertEqual([c.args[1] for c in write.call_args_list],[b'#002P1051T1500!'])

    def test_closed_margin_is_not_contact(self):
        from mission import grip_state
        for p in (1051,1060,1081):self.assertEqual(grip_state(p),'empty')
        for p in (1082,1173,1484):self.assertEqual(grip_state(p),'uncertain')
        self.assertEqual(grip_state(1319),'contact')

    def test_retry_empty_but_never_release_possible_load(self):
        m=self.m
        m.mode='lift'
        m.taught=True
        m.contact_pose=m.down_pose()[:2]
        m.pose=Mock(return_value=m.contact_pose+[1051])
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


    def test_close_range_and_reverse_use_shorter_pulses(self):
        m=self.m
        self.assertLess(m.approach_pulse('forward',220,.38,None)[2],
                        m.approach_pulse('forward',220,.23,None)[2])
        self.assertLess(m.approach_pulse('left',173,.4,'right')[2],
                        m.approach_pulse('left',173,.4,'left')[2])

    def test_lift_cannot_close_at_unrecorded_hover_pose(self):
        m=self.m
        m.mode='lift'
        m.pose=Mock(return_value=m.down_pose())
        m.move=Mock()
        with self.assertRaisesRegex(RuntimeError,'记录抓球位'):m.execute()
        m.move.assert_not_called()

    def test_carry_logged_pose_to_ready_one_joint_per_click(self):
        for claw in (1339,1350):
            pose=[2203,1022,claw]
            m=self.simulate(pose)
            m.mode='raise_step'
            for i in range(25):
                status=m.execute()
                self.assertEqual(m.move.call_count,i+1)
                if not i:self.assertEqual(m.move.call_args.args[:2],(0,2153))
                self.assertEqual(pose[2],claw)
                if '回到预备位' in status:break
            self.assertTrue(m.near_ready(pose))
            m.move.reset_mock()
            m.execute()
            m.move.assert_not_called()

    def test_carry_requires_grip_and_valid_start(self):
        for pose in ([2203,1022,1051],[2203,1022,1465],[2203,1022,1400],[2027,973,1350]):
            m=self.simulate(pose)
            m.mode='raise_step'
            with self.assertRaises(RuntimeError):m.execute()
            m.move.assert_not_called()

    def test_carry_drift_and_supported_release(self):
        pose=[2203,1022,1350]
        m=self.simulate(pose)
        m.mode='raise_step'
        m.execute()
        pose[0]-=22
        with self.assertRaises(RuntimeError):m.execute()
        self.assertEqual(m.move.call_count,1)
        pose[0]+=22
        m.mode='release_here'
        m.execute()
        self.assertEqual(pose,[2153,1022,1484])
        self.assertIsNone(m.carry_pose)

    def test_carry_rechecks_before_write_and_during_motion(self):
        from unittest.mock import patch
        m=self.m
        m.mode='raise_step'
        m.fd=123
        m.cancel.wait=Mock()
        start=[2203,1022,1350]
        lost=[2203,1022,1051]
        for readings,writes in (([start,start,lost],0),([start,start,start,lost],1)):
            m.pose=Mock(side_effect=readings)
            with patch('mission.os.write',side_effect=lambda fd,data:len(data)) as send:
                with self.assertRaises(RuntimeError):m.execute()
                self.assertEqual(send.call_count,writes)
                if writes:send.assert_called_once_with(123,b'#000P2153T1250!')

    def test_trial_then_cycle(self):
        from mission import PICK_ROUTE
        pose=[1517,1502,1465]
        m=self.simulate(pose)
        m.b.arm_priority=threading.Event()
        m.prioritize_arm=Mock()
        m.follow=Mock()
        m.mode='cycle'
        with self.assertRaisesRegex(RuntimeError,'自检'):m.execute()
        m.follow.assert_not_called()
        m.mode='trial'
        self.assertIn('通过',m.execute())
        self.assertEqual(m.move.call_count,2*len(PICK_ROUTE))
        self.assertEqual(pose,[1517,1502,1465])
        m.mode='cycle'
        original=m.move.side_effect
        def loaded(j,t,*args):
            if j==2:
                self.assertEqual(pose[:2],[2201,1014])
                self.assertEqual(t,1051)
                pose[2]=1345
                return pose.copy()
            return original(j,t,*args)
        m.move.side_effect=loaded
        self.assertIn('已回升',m.execute())
        m.follow.assert_called_once()
        self.assertEqual(pose,[1517,1502,1345])
        m.mode='release'
        m.move.side_effect=original
        m.execute()
        self.assertEqual(pose[2],1484)

    def test_cycle_uart_replay(self):
        from unittest.mock import patch
        m=self.m
        m.fd=123
        m.b.arm_priority=threading.Event()
        m.prioritize_arm=Mock()
        m.follow=Mock()
        m.check=Mock()
        pose=[2202,1018,1465]
        m.pose=lambda:pose.copy()
        clock=[0.]
        m.cancel.wait=lambda t:clock.__setitem__(0,clock[0]+t)
        def write(fd,cmd):
            j=int(cmd[1:4])
            target=int(cmd[5:9])
            if j==2:
                self.assertEqual(target,1051)
                self.assertTrue(m.at_manual_contact(pose))
                pose[j]=1345
            else:pose[j]=target
            return len(cmd)
        with patch('mission.os.write',side_effect=write),patch('mission.time.monotonic',side_effect=lambda:clock[0]):
            m.mode='trial'
            m.execute()
            self.assertTrue(m.verified_return)
            m.mode='cycle'
            m.execute()
            self.assertEqual(pose,[1517,1502,1345])

    def test_trial_refuses_loaded_start(self):
        m=self.simulate([2202,1018,1345])
        m.mode='trial'
        with self.assertRaisesRegex(RuntimeError,'松爪'):m.execute()
        m.move.assert_not_called()

    def test_trial_detects_stalled_shoulder_without_retry(self):
        from unittest.mock import patch
        m=self.m
        m.mode='trial'
        m.fd=123
        m.check=Mock()
        m.pose=Mock(side_effect=[[2202,1018,1465]]*5+[[2201,1018,1465]]*50)
        clock=[0.]
        m.cancel.wait=lambda t:clock.__setitem__(0,clock[0]+t)
        with patch('mission.os.write',side_effect=lambda fd,data:len(data)) as send, patch('mission.time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaisesRegex(RuntimeError,'无进展'):m.execute()
            self.assertEqual([x.args[1] for x in send.call_args_list],[b'#000P2136T1800!',b'#000P2201T0300!'])
        self.assertFalse(m.verified_return)

    def test_return_stops_early_and_checks_settled_samples(self):
        from unittest.mock import patch
        m=self.m
        m.mode='trial'
        m.fd=123
        m.check=Mock()
        m.cancel.wait=Mock()
        for final in (2152,2128):
            m.pose=Mock(side_effect=[[p,1016,1481] for p in [2211,2190,2162]+[final]*6])
            with patch('mission.os.write',side_effect=lambda fd,data:len(data)) as send:
                if final==2152:
                    self.assertEqual(m.start_return([2211,1016,1481],2151)[0],2152)
                else:
                    with self.assertRaisesRegex(RuntimeError,'未稳'):m.start_return([2211,1016,1481],2151)
                    m.pose=Mock(return_value=[2128,1016,1481])
                    with self.assertRaisesRegex(RuntimeError,'锁定'):m.execute()
                self.assertEqual([x.args[1] for x in send.call_args_list],[b'#000P2136T1800!',b'#000P2162T0300!'])

    def test_cycle_empty_does_not_lift(self):
        m=self.simulate([1517,1502,1465])
        m.mode='cycle'
        m.verified_return=True
        m.b.arm_priority=threading.Event()
        m.prioritize_arm=Mock()
        m.follow=Mock()
        with self.assertRaisesRegex(RuntimeError,'禁止抬升'):m.execute()
        self.assertEqual(m.move.call_args.args[:2],(2,1051))
        self.assertFalse(m.verified_return)

    def test_default_grip_after_reconnect(self):
        m=self.simulate([2201,1014,1465])
        m.mode='grip_here'
        m.execute()
        m.move.assert_called_once_with(2,1051,1500,'原地夹合至最小',True)
        m.mode='release_here'
        m.execute()
        self.assertEqual(m.move.call_args.args[:2],(2,1484))

    def test_new_teach_is_contact_only(self):
        m=self.simulate([2201,1014,1465])
        m.mode='teach'
        m.taught=True
        m.execute()
        self.assertEqual(m.manual_contact_pose,[2201,1014])
        self.assertFalse(m.taught)
        m.move.assert_not_called()

    def test_default_grip_refuses_drift_or_load(self):
        for pose in ([2185,1014,1465],[2201,1030,1465],[2201,1014,1326]):
            m=self.simulate(pose)
            m.mode='grip_here'
            with self.assertRaises(RuntimeError):m.execute()
            m.move.assert_not_called()

    def test_manual_contact_closes_and_releases_without_moving_arm(self):
        pose=[2182,1019,1465]
        m=self.simulate(pose)
        m.mode='teach'
        self.assertIn('手动抓球位',m.execute())
        self.assertFalse(m.taught)
        self.assertEqual(m.manual_contact_pose,[2182,1019])
        m.move.assert_not_called()
        m.mode='lift'
        self.assertIn('夹持反馈',m.execute())
        m.move.assert_called_once_with(2,1051,1500,'原地夹合至最小',True)
        m.mode='release_here'
        m.execute()
        self.assertEqual(m.move.call_args.args[:2],(2,1484))
        self.assertEqual(pose[:2],[2182,1019])

    def test_manual_contact_rejects_drift_and_does_not_enable_replay(self):
        pose=[2182,1019,1465]
        m=self.simulate(pose)
        m.mode='teach'
        m.execute()
        pose[0]+=25
        m.mode='lift'
        with self.assertRaises(RuntimeError):m.execute()
        m.move.assert_not_called()
        pose[:]=[1517,1502,1484]
        m.mode='grab'
        m.follow=Mock()
        with self.assertRaisesRegex(RuntimeError,'自动抓取'):m.execute()
        m.follow.assert_not_called()
