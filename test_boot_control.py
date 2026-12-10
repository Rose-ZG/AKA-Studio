import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from boot_control import BootWorker


class SerialFixture:
    def __init__(self, linux=False, bad_hash=False):
        self.incoming = [b'U-Boot test\n' + (b'Welcome to Linux\nlogin:' if linux else b'soph#')]
        self.writes = []
        self.bad_hash = bad_hash

    @property
    def in_waiting(self):
        return len(self.incoming[0]) if self.incoming else 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, length):
        return self.incoming.pop(0) if self.incoming else b''

    def write(self, raw):
        self.writes.append(raw)
        text = raw.decode()
        if text == ' ':
            return
        if text.startswith('ext4load'):
            reply = b'9759848 bytes read' if 'starryos.uimg' in text else b'22623 bytes read'
        elif text.startswith('iminfo'):
            reply = b'wrong hash' if self.bad_hash else b'6e12f2496fb0f5ff0d9841d6310d78204507dda66a0ab8bdf8fface4afcebb7b sha256+'
        elif text.startswith('bootm'):
            self.incoming.append(b'Enter user space:\n')
            return
        elif text == '\n':
            self.incoming.append(b'\nSTARRY_CHECK#')
            return
        elif text.startswith('cat /proc/mounts'):
            reply = b'\n/dev/mmcblk0p2 / ext4 ro 0 0\n'
        elif '; python3 ' in text:
            reply = b'\nSAVED_ROSE_WEXT_ACCEPTED\n'
        elif text.startswith('ip -4'):
            reply = b'inet 172.20.10.2/28'
        elif text.startswith('/sbin/sshd'):
            reply = b'\nAKA_SSH_BOOT_READY\n'
        else:
            reply = b''
        self.incoming.append(reply+b'\n'+(b'STARRY_CHECK#' if '/tmp/' in text or text.startswith(('cat /proc', 'ip -4', '/sbin/sshd')) else b'soph#'))


class BootSelection(unittest.TestCase):
    def execute(self, target, device):
        worker = BootWorker('TEST', target, '172.20.10.2', '172.20.10.3', Path(__file__).parent)
        ready, failed = [], []
        worker.ready.connect(ready.append)
        worker.failed.connect(failed.append)
        with patch.dict(sys.modules, serial=types.SimpleNamespace(Serial=lambda **kw: device)):
            worker.run()
        return ready, failed

    def test_vendor_boot_does_not_write_serial(self):
        device = SerialFixture(linux=True)
        ready, failed = self.execute('厂商 Linux', device)
        self.assertFalse(failed)
        self.assertEqual(ready[0]['port'], 22)
        self.assertEqual(device.writes, [])

    def test_starry_boot_checks_image_and_restores_connection(self):
        device = SerialFixture()
        ready, failed = self.execute('StarryOS', device)
        self.assertFalse(failed)
        self.assertEqual(ready[0]['port'], 2222)
        self.assertFalse(any(b'saveenv' in command for command in device.writes))
        self.assertTrue(any(command.startswith(b'bootm ') for command in device.writes))

    def test_bad_image_never_boots(self):
        device = SerialFixture(bad_hash=True)
        ready, failed = self.execute('StarryOS', device)
        self.assertFalse(ready)
        self.assertTrue(failed)
        self.assertFalse(any(command.startswith(b'bootm ') for command in device.writes))


if __name__ == '__main__':
    unittest.main()
