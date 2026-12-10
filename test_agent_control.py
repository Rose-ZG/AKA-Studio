import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import types
import unittest
from unittest.mock import patch


class DriveBoundary(unittest.TestCase):
    def test_arm_step_uses_readback_and_never_moves_without_reply(self):
        spec=importlib.util.spec_from_file_location('arm_probe',Path(__file__).with_name('agent.py'))
        agent=importlib.util.module_from_spec(spec)
        term=types.SimpleNamespace(TCIFLUSH=0,tcflush=lambda *a:None,tcdrain=lambda *a:None)
        with patch.dict(sys.modules,termios=term):spec.loader.exec_module(agent)
        agent.configure_pinmux=lambda *a:None;agent.uart=lambda path:123
        agent.emit=lambda **data:None
        with patch.object(agent.os,'write') as write,patch.object(agent.os,'close'), \
             patch.object(agent.os,'read',return_value=b'#001P1510!'), \
             patch.object(agent.select,'select',return_value=([123],[],[])), \
             patch.object(agent.time,'sleep'):
            agent.arm_jog(1,40)
            self.assertEqual(write.call_args_list[-1].args[1],b'#001P1550T1000!')
        with patch.object(agent.os,'write') as write,patch.object(agent.os,'close'), \
             patch.object(agent.os,'read',return_value=b'bad!'), \
             patch.object(agent.select,'select',return_value=([123],[],[])):
            agent.arm_jog(0,40)
            self.assertEqual(write.call_count,1)
            self.assertEqual(write.call_args.args[1],b'#000PRAD!')

    def test_sixty_percent_accepted_and_sixty_one_rejected(self):
        spec = importlib.util.spec_from_file_location('agent_probe', Path(__file__).with_name('agent.py'))
        agent = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, termios=types.ModuleType('termios')):
            spec.loader.exec_module(agent)
        replies, commands = [], []
        agent.emit = lambda **data: replies.append(data)
        agent.uart = lambda path: 1234
        agent.configure_pinmux = lambda *args: None
        agent.motor_cmd = lambda cmd, payload=b'': commands.append((cmd, payload))
        agent.system_identity = lambda: 'test'
        requests = [dict(cmd='enable'), dict(cmd='drive', left=60, right=-60),
                    dict(cmd='drive', left=61, right=0), dict(cmd='disable')]
        with patch.object(agent.sys, 'stdin', io.StringIO(''.join(json.dumps(x)+'\n' for x in requests))), \
             patch.object(agent.threading, 'Thread'), patch.object(agent.os, 'close'):
            agent.main()
        speeds = [struct.unpack('>Bh', payload) for cmd, payload in commands if cmd == 16]
        self.assertEqual(speeds, [(0, 60), (1, -60)])
        self.assertEqual(sum(x.get('type') == 'error' for x in replies), 1)
        self.assertFalse(agent.enabled)
        self.assertFalse(agent.armed)


if __name__ == '__main__':
    unittest.main()
