"""Serial selection of the next manually powered boot; never saves U-Boot env."""
import base64
import ipaddress
import re
import secrets
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QThread, Signal


class BootCancelled(Exception):
    pass


class BootWorker(QThread):
    message = Signal(str)
    ready = Signal(dict)
    failed = Signal(str)

    def __init__(self, port, target, host, client_ip, resources, parent=None):
        super().__init__(parent)
        self.port, self.target, self.host = port, target, host
        self.client_ip, self.resources = client_ip, Path(resources)
        self.cancel = threading.Event()

    def receive(self, seconds, marker=None):
        result = bytearray()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.cancel.is_set():
                raise BootCancelled()
            chunk = self.serial.read(max(1, min(self.serial.in_waiting, 16384)))
            result.extend(chunk)
            if marker and marker in result:
                break
        return bytes(result)

    def command(self, text, prompt=b'soph#', seconds=15, expected=None):
        self.serial.write((text + '\n').encode())
        result = self.receive(seconds, prompt)
        if prompt not in result or (expected and expected not in result):
            raise RuntimeError('启动命令未通过校验：' + text.split()[0])
        return result

    def run(self):
        import serial
        try:
            ipaddress.ip_address(self.client_ip)
            device = serial.Serial(port=None, baudrate=115200, timeout=.005, write_timeout=2)
            device.dtr = device.rts = False
            device.port = self.port
            with device:
                self.serial = device
                self.message.emit('等待手动断电再上电 · ' + self.target)
                data = bytearray()
                banner = None
                last_space = 0
                end = time.monotonic() + 180
                while time.monotonic() < end:
                    if self.cancel.is_set():
                        raise BootCancelled()
                    data.extend(device.read(max(1, min(device.in_waiting, 16384))))
                    now = time.monotonic()
                    if banner is None and b'U-Boot ' in data:
                        banner = now
                    if self.target == 'StarryOS' and banner is not None:
                        if now-banner < 4 and now-last_space > .015:
                            device.write(b' '); last_space = now
                        if b'soph#' in data:
                            break
                    elif self.target == '厂商 Linux' and banner is not None and b'login:' in data:
                        self.ready.emit(dict(system=self.target, host=self.host, port=22))
                        return
                else:
                    raise RuntimeError('等待启动超时；请重新选择系统后手动上电')
                self.message.emit('已截停 U-Boot，正在校验 StarryOS 镜像')
                base = '/mnt/data/aka00-starry-baseline-20261209/'
                self.command('ext4load mmc 0:2 0x82200000 '+base+'starryos.uimg', expected=b'9759848 bytes read')
                result = self.command('iminfo 0x82200000')
                if (b'6e12f2496fb0f5ff0d9841d6310d78204507dda66a0ab8bdf8fface4afcebb7b' not in result
                        or b'sha256+' not in result):
                    raise RuntimeError('StarryOS FIT 摘要不匹配，停留在 U-Boot')
                self.command('ext4load mmc 0:2 0x83000000 '+base+'aka-00-sg2002.dtb', expected=b'22623 bytes read')
                self.command('fdt addr 0x83000000')
                self.command('fdt resize 0x1000')
                seed = ' '.join('%02x' % x for x in secrets.token_bytes(32))
                self.command('fdt set /chosen rng-seed ['+seed+']')
                self.command('setenv bootargs \'root=/dev/mmcblk0p2 rootwait ro starry_root_ro_test=1 '
                    'console=ttyS0,115200 earlycon=sbi riscv.fwsz=0x80000 release loglevel=0 '
                    'init=/bin/sh HOME=/root USER=root HOSTNAME=starry -- -c '
                    '"export PS1=STARRY_CHECK#; exec /bin/sh -i"\'')
                device.write(b'bootm 0x82200000 - 0x83000000\n')
                self.message.emit('StarryOS 启动中，等待真实 Shell')
                self.receive(75, b'Enter user space:')
                device.write(b'\n')
                if b'STARRY_CHECK#' not in self.receive(5, b'STARRY_CHECK#'):
                    raise RuntimeError('未取得 StarryOS 交互 Shell')
                result = self.command('cat /proc/mounts', b'STARRY_CHECK#')
                if not re.search(rb'[\r\n]/dev/mmcblk0p2 / ext4 ro(?: |\r|\n)', result):
                    raise RuntimeError('根分区只读状态未通过核对')
                self.message.emit('StarryOS 已启动，正在恢复已保存的 Wi-Fi 配置与 SSH')
                directory = '/tmp/aka-studio-boot-'+uuid.uuid4().hex[:12]
                self.command('umask 077; mkdir '+directory, b'STARRY_CHECK#')
                source = base64.b64encode((self.resources/'starry_wifi.py').read_bytes()).decode()
                for i in range(0, len(source), 320):
                    self.command("printf '%s' '"+source[i:i+320]+"' >> "+directory+'/wifi.b64', b'STARRY_CHECK#')
                result = self.command('base64 -d '+directory+'/wifi.b64 > '+directory+'/wifi.py; python3 '+directory+'/wifi.py',
                                      b'STARRY_CHECK#', seconds=25)
                if b'SAVED_WPA2_WEXT_ACCEPTED' not in result:
                    raise RuntimeError('Wi-Fi 配置未成功；请检查已保存网络或设置 starry_wifi.py 的 NETWORK_SSID')
                address = None
                for _ in range(15):
                    result = self.command('ip -4 addr show wlan0', b'STARRY_CHECK#')
                    match = re.search(rb'inet ([0-9.]+)/', result)
                    if match:
                        address = str(ipaddress.ip_address(match[1].decode())); break
                    self.cancel.wait(1)
                if not address:
                    raise RuntimeError('热点 DHCP 未分配地址，请确认所选 Wi-Fi 已开启')
                config = ('Port 2222\nAddressFamily inet\nListenAddress '+address+'\n'
                    'PidFile '+directory+'/sshd.pid\nHostKey /etc/ssh/ssh_host_ed25519_key\n'
                    'AuthorizedKeysFile /root/.ssh/authorized_keys\nPermitRootLogin prohibit-password\n'
                    'AuthenticationMethods publickey\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n'
                    'StrictModes yes\nDisableForwarding yes\nPermitUserRC no\nUseDNS no\n'
                    'AllowUsers root@'+self.client_ip+'\nSubsystem sftp internal-sftp\n')
                encoded = base64.b64encode(config.encode()).decode()
                self.command("printf '%s' '"+encoded+"' | base64 -d > "+directory+'/sshd_config', b'STARRY_CHECK#')
                result = self.command('/sbin/sshd -t -f '+directory+'/sshd_config && /sbin/sshd -f '+directory+
                    '/sshd_config -E '+directory+'/sshd.log && echo AKA_SSH_BOOT_READY', b'STARRY_CHECK#')
                if not re.search(rb'[\r\n]AKA_SSH_BOOT_READY[\r\n]', result):
                    raise RuntimeError('SSH 服务未成功启动')
                self.ready.emit(dict(system=self.target, host=address, port=2222))
        except BootCancelled:
            self.message.emit('已取消启动监听，串口已释放')
        except Exception as error:
            self.failed.emit(str(error))
