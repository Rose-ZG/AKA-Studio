import contextlib
import ctypes
import hashlib
import io
from pathlib import Path
import struct
import tempfile
import types
import unittest
from unittest.mock import patch

import starry_wifi


def profile(name='MyRobotWiFi', secret='"example-password"', extra=''):
    return 'network={\nssid="'+name+'"\npsk='+secret+'\n'+extra+'\n}\n'


class WifiProfiles(unittest.TestCase):
    def test_exact_selection_unicode_hex_and_disabled_profiles(self):
        text = profile('Other', extra='disabled=1') + profile('测试 Network')
        name, pmk = starry_wifi.select_profile(text, '测试 Network')
        self.assertEqual(name, '测试 Network'.encode())
        self.assertEqual(pmk, hashlib.pbkdf2_hmac('sha1', b'example-password', name, 4096, 32))
        self.assertEqual(starry_wifi.select_profile(text), (name, pmk))
        encoded = 'network={\nssid='+name.hex()+'\npsk='+pmk.hex()+'\n}\n'
        self.assertEqual(starry_wifi.select_profile(encoded, '测试 Network'), (name, pmk))

    def test_ambiguous_missing_and_non_personal_profiles_fail(self):
        for text, name in [(profile()+profile('Other'), None),
                           (profile(), 'Missing'),
                           (profile(extra='key_mgmt=SAE'), None),
                           (profile(secret='"short"'), None)]:
            with self.subTest(name=name, text_length=len(text)), self.assertRaises(ValueError):
                starry_wifi.select_profile(text, name)

    def test_escaped_values_and_comments(self):
        text = profile(r'My\"WiFi', secret=r'"some\\password"', extra='# Saved network')
        name, pmk = starry_wifi.select_profile(text, 'My"WiFi')
        self.assertEqual(pmk, hashlib.pbkdf2_hmac('sha1', b'some\\password', name, 4096, 32))

    def test_check_does_not_connect_or_print_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'wifi.conf'
            path.write_text(profile(), encoding='utf-8')
            output = io.StringIO()
            with patch.object(starry_wifi, 'connect') as connect, contextlib.redirect_stdout(output):
                starry_wifi.main(['--ssid', 'MyRobotWiFi', '--config', str(path), '--check'])
            connect.assert_not_called()
            self.assertEqual(output.getvalue(), 'WIFI_PROFILE_OK\n')

    def test_wext_layout_and_commit_with_mocked_hardware(self):
        calls = []
        ssid = b'MyRobotWiFi'
        pmk = bytes(range(32))
        def ioctl(fd, command, request):
            calls.append(command)
            self.assertEqual(request[:16], b'wlan0'.ljust(16, b'\0'))
            if command in (0x8b1a, 0x8b34):
                pointer, length, flags = struct.unpack('QHH4x', request[16:])
                if command == 0x8b1a:
                    self.assertEqual(ctypes.string_at(pointer, length), ssid)
                    self.assertEqual(flags, 1)
                else:
                    value = ctypes.string_at(pointer, length)
                    self.assertEqual(length, 72)
                    self.assertEqual(value[36:40], struct.pack('HH', 4, 32))
                    self.assertEqual(value[40:], pmk)
        fake = types.SimpleNamespace(ioctl=ioctl)
        with patch.dict('sys.modules', {'fcntl': fake}):
            starry_wifi.connect(ssid, pmk)
        self.assertEqual(calls, [0x8b06, 0x8b1a, 0x8b34, 0x8b00])


if __name__ == '__main__':
    unittest.main()
