"""Use a saved WPA2 profile through the verified StarryOS WEXT ABI.

Run on the board. Credentials stay in memory and are never printed.
"""
import ctypes
import fcntl
import hashlib
import re
import socket
import struct

text = open('/etc/wpa_supplicant.conf').read()
profiles = re.findall(r'network\s*=\s*\{([^}]+)\}', text)
for profile in profiles:
    ssid = re.search(r'^\s*ssid="([^"\n]+)"', profile, re.M)
    psk = re.search(r'^\s*psk=("[^"\n]+"|[0-9a-fA-F]{64})\s*$', profile, re.M)
    if ssid and ssid[1] == 'ROSE' and psk:
        break
else:
    raise SystemExit('SAVED_ROSE_PROFILE_MISSING')
ssid_bytes = ssid[1].encode()
secret = psk[1]
pmk = (hashlib.pbkdf2_hmac('sha1', secret[1:-1].encode(), ssid_bytes, 4096, 32)
       if secret.startswith('"') else bytes.fromhex(secret))
iface = b'wlan0'.ljust(16, b'\0')
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    fcntl.ioctl(sock.fileno(), 0x8b06, iface + struct.pack('I', 2) + bytes(12))
    ssid_buffer = ctypes.create_string_buffer(ssid_bytes)
    request = iface + struct.pack('QHH4x', ctypes.addressof(ssid_buffer), len(ssid_bytes), 1)
    fcntl.ioctl(sock.fileno(), 0x8b1a, request)
    key_buffer = ctypes.create_string_buffer(bytes(36) + struct.pack('HH', 4, 32) + pmk)
    request = iface + struct.pack('QHH4x', ctypes.addressof(key_buffer), 72, 0)
    fcntl.ioctl(sock.fileno(), 0x8b34, request)
    fcntl.ioctl(sock.fileno(), 0x8b00, iface + bytes(16))
    ctypes.memset(ctypes.addressof(key_buffer), 0, ctypes.sizeof(key_buffer))
print('SAVED_ROSE_WEXT_ACCEPTED')
