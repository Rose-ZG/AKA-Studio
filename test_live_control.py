import importlib.util
from pathlib import Path
import sys
import types
import threading
import io
import json
import unittest
from unittest.mock import patch


def load_agent():
    spec=importlib.util.spec_from_file_location('live_probe',Path(__file__).with_name('agent.py'))
    module=importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules,termios=types.ModuleType('termios')):spec.loader.exec_module(module)
    return module


class LatestControl(unittest.TestCase):
    def test_manual_mode_blocks_inference_and_motion_until_ready(self):
        agent=load_agent();controller=agent.LiveControl()
        self.assertTrue(agent.begin_inference())
        with patch.object(agent.threading,'Thread'):
            agent.configure_manual_priority(True,1)
        self.assertFalse(agent.manual_ready.is_set())
        self.assertFalse(agent.begin_inference())
        controller.update(dict(left=25,right=25,joints=[1,0,0]))
        self.assertEqual(controller.snapshot()['left'],0)
        self.assertEqual(controller.snapshot()['joints'],[0,0,0])
        agent.inference_busy.clear()
        agent.configure_manual_priority(True,2)
        self.assertTrue(agent.manual_ready.wait(1))

    def test_manual_mode_defers_model_process_startup(self):
        agent=load_agent();agent.manual_priority.set()
        halt=threading.Event();incoming=agent.queue.Queue();outgoing=agent.queue.Queue()
        with patch.object(agent.subprocess,'Popen') as spawn,patch.object(halt,'wait',side_effect=lambda seconds:halt.set()):
            agent.infer_frames('/example',{},incoming,outgoing,halt,{},1)
        spawn.assert_not_called()

    def test_video_backpressure_uses_bounded_writes_and_yields(self):
        agent=load_agent();payload=bytes(range(256))*40;received=bytearray();sizes=[]
        class Sink:
            attempts=0
            def write(self,chunk):
                self.attempts+=1;sizes.append(len(chunk))
                if self.attempts==1:raise BlockingIOError()
                count=min(1000,len(chunk));received.extend(chunk[:count]);return count
        with patch.object(agent.stream_stop,'wait') as wait:
            agent.write_video_packet(Sink(),payload)
        self.assertEqual(bytes(received),payload)
        self.assertLessEqual(max(sizes),4096)
        self.assertIn(.005,[call.args[0] for call in wait.call_args_list])

    def test_video_only_process_rejects_actuator_commands(self):
        agent=load_agent();responses=[]
        agent.emit=lambda **data:responses.append(data)
        agent.system_identity=lambda:'test'
        requests=[dict(cmd='enable'),dict(cmd='arm_move',id=0,pulse=1550,ms=1000),dict(cmd='ping',seq=5)]
        with patch.object(agent.sys,'argv',['agent.py','worker','--video-only']), \
             patch.object(agent.sys,'stdin',io.StringIO(''.join(json.dumps(x)+'\n' for x in requests))), \
             patch.object(agent,'uart',side_effect=AssertionError('Video process must not open actuator UART')):
            agent.main()
        self.assertEqual(sum(x['type']=='error' for x in responses),2)
        self.assertIn(dict(type='pong',seq=5),responses)
        self.assertFalse(agent.enabled)

    def test_unchanged_drive_sends_status_heartbeat_without_replaying_speed(self):
        agent=load_agent();agent.enabled=True;agent.motor=123;agent.armed=True
        agent.emit=lambda **data:None
        controller=agent.LiveControl();commands=[]
        agent.motor_cmd=lambda cmd,payload=b'':commands.append(cmd) or bytes([3,0,0,0,0,0,0])
        with patch.object(agent.time,'monotonic',return_value=1):
            controller.update(dict(left=25,right=25));controller.drive_once()
        with patch.object(agent.time,'monotonic',return_value=1.21):
            controller.update(dict(left=25,right=25));controller.drive_once()
        self.assertEqual(commands,[16,16,0x32])

    def test_faults_require_release_before_motion_can_resume(self):
        agent=load_agent();controller=agent.LiveControl()
        controller.drive_faulted=controller.arm_faulted=True
        controller.update(dict(left=20,right=20,joints=[1,0,0]))
        self.assertEqual(controller.snapshot()['joints'],[0,0,0])
        self.assertEqual(controller.snapshot()['left'],0)
        controller.update(dict(left=0,right=0,joints=[0,0,0]))
        controller.update(dict(left=20,right=20,joints=[1,0,0]))
        self.assertEqual(controller.snapshot()['joints'],[1,0,0])
        self.assertEqual(controller.snapshot()['left'],20)

    def test_status_reply_is_parsed_separately_from_command_ack(self):
        agent=load_agent();agent.motor=123
        agent.termios.TCIFLUSH=0;agent.termios.tcflush=lambda *args:None
        payload=bytes([3,0,0,0,0,0,0]);frame=bytes([0xaa,0x55,0x91,7])+payload
        frame+=bytes([agent.functools.reduce(int.__xor__,frame[2:],0)])
        with patch.object(agent.os,'write'),patch.object(agent.os,'read',return_value=frame), \
             patch.object(agent.select,'select',return_value=([123],[],[])):
            self.assertEqual(agent.motor_cmd(0x32),payload)

    def test_stop_replaces_pending_moves_and_heartbeat_does_not_repeat_uart(self):
        agent=load_agent();agent.enabled=True;agent.motor=123;agent.armed=True
        agent.emit=lambda **kw:None
        controller=agent.LiveControl();commands=[]
        agent.motor_cmd=lambda cmd,payload=b'':commands.append((cmd,payload))
        for i in range(100):controller.update(dict(left=20,right=20,seq=i))
        controller.drive_once()
        self.assertEqual(len(commands),2)
        for i in range(100):
            controller.update(dict(left=20,right=20,seq=i));controller.drive_once()
        self.assertEqual(len(commands),2,'Heartbeats must not create a UART backlog')
        controller.update(dict(left=-20,right=-20))
        controller.update(dict(left=0,right=0))
        controller.drive_once()
        self.assertEqual(commands[-1],(17,b'\x02'))
        self.assertEqual(len(commands),3,'A released key must cancel the pending reversal')

    def test_release_during_ack_does_not_send_second_stale_motor(self):
        agent=load_agent();agent.enabled=True;agent.motor=123;agent.armed=True
        agent.emit=lambda **kw:None
        controller=agent.LiveControl();commands=[]
        def command(cmd,payload=b''):
            commands.append(cmd)
            if cmd==16:controller.update(dict(left=0,right=0))
        agent.motor_cmd=command
        controller.update(dict(left=25,right=25));controller.drive_once()
        self.assertEqual(commands,[16,17])

    def test_expiry_and_speed_validation(self):
        agent=load_agent();controller=agent.LiveControl()
        with patch.object(agent.time,'monotonic',return_value=1):
            controller.update(dict(left=30,right=30,joints=[-1,1,1],speed=550))
        with patch.object(agent.time,'monotonic',return_value=1.31):
            state=controller.snapshot()
            self.assertEqual((state['left'],state['right'],state['joints']),(0,0,[0,0,0]))
        for req in [dict(speed=551),dict(joints=[0,2,0]),dict(left=61)]:
            with self.assertRaises(ValueError):controller.update(req)

    def test_three_joints_release_to_readback_without_replaying_motion(self):
        agent=load_agent();agent.configure_pinmux=lambda *args:None;agent.uart=lambda path:123
        agent.emit=lambda **data:None
        controller=agent.LiveControl();writes=[]
        controller.position=lambda fd,joint:1500
        controller.update(dict(joints=[-1,1,1],speed=550))
        def write(fd,raw):
            writes.append(raw)
            if sum(b'T0081!' in x for x in writes)==3:
                controller.update(dict(joints=[0,0,0]))
            if sum(b'T0080!' in x for x in writes)==3:controller.closed.set()
            return len(raw)
        with patch.object(agent.os,'write',side_effect=write),patch.object(agent.os,'close'):
            thread=threading.Thread(target=controller.arm_loop);thread.start();thread.join(2)
            controller.closed.set();thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(sum(b'T0081!' in x for x in writes),3)
        self.assertTrue(all(b'P1500T0080!' in x for x in writes if b'T0080!' in x))

    def test_stalled_joint_stops_instead_of_advancing_targets_indefinitely(self):
        agent=load_agent();agent.configure_pinmux=lambda *args:None;agent.uart=lambda path:123
        controller=agent.LiveControl();controller.position=lambda fd,joint:1500
        controller.snapshot=lambda:dict(joints=[1,0,0],speed=550,left=0,right=0,seq=0)
        errors=[];writes=[]
        def emit(**data):
            errors.append(data)
            if data.get('type')=='error':controller.closed.set()
        agent.emit=emit
        with patch.object(agent.os,'write',side_effect=lambda fd,raw:writes.append(raw) or len(raw)),patch.object(agent.os,'close'):
            thread=threading.Thread(target=controller.arm_loop);thread.start();thread.join(2)
            controller.closed.set();thread.join(1)
        self.assertTrue(any('无进展' in x.get('text','') for x in errors))
        self.assertTrue(any(b'P1500T0080!' in x for x in writes))


    def test_rejected_combined_stop_attempts_both_wheels(self):
        agent=load_agent()
        agent.motor=123
        commands=[]
        def command(cmd,payload):
            commands.append(payload)
            if payload!=b'\x01':
                raise agent.MotorRejected(cmd,bytes.fromhex('aa558102110193'))
        agent.motor_cmd=command
        with self.assertRaisesRegex(RuntimeError,'停车未获全部确认'):
            agent.stop()
        self.assertEqual(commands,[b'\x02',b'\x00',b'\x01'])


if __name__=='__main__':unittest.main()
