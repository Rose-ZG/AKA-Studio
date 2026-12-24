"""Board-side newline JSON agent. No motion or camera starts on connection."""
import base64
import errno
import functools
import json
import os
import queue
import re
import select
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time

from mission import Mission

mission = None
write_lock = threading.Lock()
uart_lock = threading.Lock()
stream_stop = threading.Event()
drive_at = 0.0
motor = None
armed = False
enabled = False
arm_lock = threading.Lock()
arm_priority = threading.Event()
manual_priority = threading.Event()
inference_busy = threading.Event()
inference_gate = threading.Lock()
manual_ready = threading.Event()
manual_ready.set()
manual_epoch = 0

# 与 akars/src/arm.rs 共用的 2 号夹爪实机标定脉宽。
# Current AKA-00 field calibration for the installed ZP10D gripper.
# The historical 1315/870 pair does not describe this assembly's endpoints.
GRIPPER_OPEN_PULSE = 1484
GRIPPER_CLOSE_PULSE = 1051


def begin_inference():
    with inference_gate:
        if manual_priority.is_set() or arm_priority.is_set():return False
        inference_busy.set();return True


def configure_manual_priority(active, epoch):
    global manual_epoch
    with inference_gate:
        manual_epoch = epoch
        if active:manual_priority.set();manual_ready.clear()
        else:manual_priority.clear();manual_ready.set()
    def confirm():
        while active and inference_busy.is_set():time.sleep(.02)
        if manual_epoch == epoch:
            manual_ready.set()
            emit(type='manual_ready', epoch=epoch, active=active)
    threading.Thread(target=confirm, daemon=True).start()



class LiveControl:
    """One latest intent, independent UART workers, no replay queue."""
    def __init__(self):
        self.lock = threading.Lock()
        self.intent = dict(left=0, right=0, joints=[0, 0, 0], speed=120, seq=0)
        self.updated = 0.0
        self.closed = threading.Event()
        self.last_drive = (0, 0)
        self.last_keepalive = 0.0
        self.drive_faulted = False
        self.arm_faulted = False

    def update(self, req):
        left, right = int(req.get('left', 0)), int(req.get('right', 0))
        joints = req.get('joints', [0, 0, 0])
        speed = int(req.get('speed', 120))
        if not all(-60 <= x <= 60 for x in (left, right)):
            raise ValueError('Drive limit is 60 percent')
        if len(joints) != 3 or any(x not in (-1, 0, 1) for x in joints):
            raise ValueError('Invalid joint directions')
        if not 1 <= speed <= 550:
            raise ValueError('Arm speed must be 1..550 pulse units/s')
        with self.lock:
            if left == right == 0:self.drive_faulted = False
            elif self.drive_faulted:left = right = 0
            if not any(joints):self.arm_faulted = False
            elif self.arm_faulted:joints = [0, 0, 0]
            self.intent = dict(left=left, right=right, joints=list(joints),
                               speed=speed, seq=int(req.get('seq', 0)))
            self.updated = time.monotonic()

    def snapshot(self):
        with self.lock:
            result = dict(self.intent, joints=list(self.intent['joints']))
            if self.closed.is_set() or not manual_ready.is_set() or time.monotonic()-self.updated > .3:
                result.update(left=0, right=0, joints=[0, 0, 0])
            return result

    def start(self):
        self.threads = [threading.Thread(target=fn, daemon=True) for fn in (self.drive_loop, self.arm_supervisor)]
        for thread in self.threads:thread.start()

    def close(self):
        self.closed.set()
        for thread in getattr(self, 'threads', []):thread.join(1.5)

    def drive_once(self):
        global motor, armed, drive_at
        req = self.snapshot()
        target = (req['left'], req['right']) if enabled else (0, 0)
        if target == self.last_drive:
            if target != (0, 0):
                now = time.monotonic()
                if now-self.last_keepalive >= .2:
                    with uart_lock:
                        latest = self.snapshot()
                        if not enabled or (latest['left'], latest['right']) != target:return
                        status = motor_cmd(0x32)
                        if status[0] not in (2, 3):
                            raise RuntimeError('底盘已退出运行状态，请松开按键后重试')
                    self.last_keepalive = time.monotonic()
                drive_at = time.monotonic()
            return
        with uart_lock:
            if target == (0, 0):
                if motor is not None:stop()
                drive_at = 0
            else:
                if motor is None:
                    configure_pinmux((0x64, 0x68), 6)
                    motor = uart('/dev/ttyS1')
                if not armed:
                    motor_cmd(1); motor_cmd(2, bytes.fromhex('12484e20'))
                    armed = True
                for i in (0, 1):
                    latest = self.snapshot()
                    if not enabled or (latest['left'], latest['right']) != target:
                        stop(); self.last_drive = (0, 0)
                        return
                    motor_cmd(16, struct.pack('>Bh', i, target[i]))
                drive_at = time.monotonic()
                self.last_keepalive = drive_at
            self.last_drive = target
        emit(type='control_ack', seq=req['seq'], text='控制器已确认', left=target[0], right=target[1])

    def drive_loop(self):
        while not self.closed.is_set():
            try:self.drive_once()
            except Exception as error:
                self.last_drive = (0, 0)
                with uart_lock:
                    try:stop()
                    except Exception:pass
                emit(type='error', text='底盘控制：'+str(error))
                with self.lock:
                    self.drive_faulted = True
                    self.intent.update(left=0, right=0)
            self.closed.wait(.025)

    @staticmethod
    def shoulder_status(fd):
        termios.tcflush(fd,termios.TCIFLUSH)
        os.write(fd,b'#000PRTV!')
        buf=bytearray()
        end=time.monotonic()+.18
        while time.monotonic()<end:
            if select.select([fd],[],[],.01)[0]:
                buf.extend(os.read(fd,256))
                match=re.search(rb'#000@?(T[0-9]{3}V[0-9]{3})!',buf)
                if match:return match[1].decode()
        return '无状态回包'

    @staticmethod
    def position(fd, joint):
        termios.tcflush(fd, termios.TCIFLUSH)
        os.write(fd, ('#%03dPRAD!' % joint).encode())
        data = bytearray(); deadline = time.monotonic()+.15
        while time.monotonic() < deadline:
            if select.select([fd], [], [], .01)[0]:
                data.extend(os.read(fd, 256))
                match = re.search(('#%03dP([0-9]+)!' % joint).encode(), data)
                if match and 500 <= int(match[1]) <= 2500:return int(match[1])
        raise RuntimeError('ID %d 位置回读失败，已停止该次长按' % joint)

    def arm_loop(self):
        fd = None; targets = {}; previous = [0, 0, 0]
        checkpoints = {}; due = {}; blocked = set()
        try:
            while not self.closed.is_set():
                req = self.snapshot(); directions = req['joints']; now = time.monotonic()
                if not any(directions):blocked.clear()
                if fd is None and any(directions):
                    if not arm_lock.acquire(blocking=False):
                        self.closed.wait(.03);continue
                    try:
                        configure_pinmux((0x70, 0x74), 2);fd = uart('/dev/ttyS2')
                    except Exception:
                        arm_lock.release();raise
                if fd is not None:
                    for i, direction in enumerate(directions):
                        if previous[i] and direction != previous[i]:
                            actual = self.position(fd,i)
                            os.write(fd, ('#%03dP%04dT0080!' % (i,actual)).encode())
                            targets.pop(i,None)
                            due.pop(i,None)
                        if not direction:
                            blocked.discard(i)
                            continue
                        if i in blocked or now < due.get(i,0):continue
                        actual = self.position(fd,i)
                        emit(type='joint_position', id=i, pulse=actual)
                        if self.snapshot()['joints'][i] != direction:continue
                        if i not in targets:
                            targets[i]=float(actual)
                            checkpoints[i]=(now,actual)
                        since,base=checkpoints[i]
                        if now-since>=.8:
                            if direction*(actual-base)<3 and direction*(targets[i]-actual)>20:
                                blocked.add(i)
                                os.write(fd, ('#%03dP%04dT0080!' % (i,actual)).encode())
                                emit(type='error',text='ID %d 无进展 · 起点 %d / 实测 %d / 目标 %d，松键检查供电及负载' % (i,base,actual,targets[i]))
                                continue
                            checkpoints[i]=(now,actual)
                        low,high=(GRIPPER_CLOSE_PULSE,GRIPPER_OPEN_PULSE) if i==2 else (500,2500)
                        # Allow this segment to finish before sending a new target.
                        duration=min(200,45000//req['speed'])
                        lead=min(45, direction*(targets[i]-actual)+req['speed']*duration/1000)
                        targets[i]=max(low,min(high,actual+direction*max(0,lead)))
                        due[i]=time.monotonic()+duration/1000
                        target=round(targets[i])
                        if target==actual:continue
                        cmd=('#%03dP%04dT%04d!' % (i,target,duration)).encode()
                        if os.write(fd,cmd)!=len(cmd):raise RuntimeError('指令写入不完整')
                    previous = list(directions)
                    if not any(directions):
                        os.close(fd);fd = None;arm_lock.release();targets.clear()
                self.closed.wait(.05)
        except Exception as error:
            with self.lock:
                self.arm_faulted = True
                self.intent['joints'] = [0, 0, 0]
            emit(type='error', text='机械臂控制：'+str(error))
        finally:
            if fd is not None:
                for i in range(3):
                    if previous[i]:
                        try:
                            actual = self.position(fd, i)
                            os.write(fd, ('#%03dP%04dT0080!' % (i, actual)).encode())
                        except Exception:pass
                os.close(fd);arm_lock.release()

    def arm_supervisor(self):
        while not self.closed.is_set():
            self.arm_loop()
            while not self.closed.is_set():
                with self.lock:failed = self.arm_faulted
                if not failed:break
                self.closed.wait(.03)


def arm_jog(servo_id, delta):
    """Read the real position before each discrete step; do not queue motion."""
    if not arm_lock.acquire(blocking=False):
        emit(type='status', text='机械臂正在执行上一单步，请稍后再按')
        return
    fd = None
    try:
        configure_pinmux((0x70, 0x74), 2)
        fd = uart('/dev/ttyS2')
        termios.tcflush(fd, termios.TCIFLUSH)
        os.write(fd, ('#%03dPRAD!' % servo_id).encode())
        data = bytearray(); end = time.monotonic() + .6
        while time.monotonic() < end:
            if select.select([fd], [], [], .02)[0]:
                data.extend(os.read(fd, 256))
                if b'!' in data:break
        match = re.search(('#%03dP([0-9]+)!' % servo_id).encode(), data)
        if not match:
            raise RuntimeError('位置回读失败，本次单步未发送')
        current = int(match[1]);target = max(500,min(2500,current+delta))
        if not 500 <= current <= 2500:
            raise RuntimeError('无效的关节位置回读')
        os.write(fd, ('#%03dP%04dT1000!' % (servo_id,target)).encode())
        termios.tcdrain(fd)
        emit(type='arm', text='ID %d：%d → %d（已发送）' % (servo_id,current,target))
        time.sleep(1)
    except Exception as error:
        emit(type='error', text='机械臂：'+str(error))
    finally:
        if fd is not None:os.close(fd)
        arm_lock.release()


def emit(**data):
    with write_lock:
        print(json.dumps(data), flush=True)


def uart(path):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[:4] = [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0]
    a[4] = a[5] = termios.B115200
    a[6][termios.VMIN] = a[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd


def configure_pinmux(offsets, function):
    if os.path.exists('/dev/pinmux'):
        with open('/dev/pinmux', 'wb', buffering=0) as mux:
            for offset in offsets:
                mux.write(('0x%x %d\n' % (offset, function)).encode())
    else:
        for offset in offsets:
            address = hex(0x03001000 + offset)
            old = int(subprocess.check_output(['devmem', address, '32']), 16)
            subprocess.check_call(['devmem', address, '32', hex((old & ~7) | function)])


class MotorRejected(RuntimeError):
    def __init__(self, command, reply):
        self.command = command
        self.reason = reply[5] if reply[:5] == bytes((170,85,129,2,command)) else None
        message = '控制器拒绝当前状态下的指令' if self.reason==1 else '控制器拒绝指令'
        super().__init__(f'{message} 0x{command:02x} · 回包 {reply.hex()}')


def motor_cmd(c, payload=b''):
    termios.tcflush(motor, termios.TCIFLUSH)
    frame = bytes([170, 85, c, len(payload)]) + payload
    os.write(motor, frame + bytes([functools.reduce(int.__xor__, payload, c ^ len(payload))]))
    end = time.monotonic() + .25
    data = bytearray()
    while time.monotonic() < end:
        if select.select([motor], [], [], .01)[0]:
            data.extend(os.read(motor, 256))
            if len(data) >= 5 and len(data) >= data[3] + 5:
                break
    if len(data) < 5 or data[:2] != b'\xaa\x55' or len(data) != data[3] + 5 or functools.reduce(int.__xor__, data[2:], 0):
        raise RuntimeError('Motor reply timeout or invalid checksum')
    if c == 0x22:
        if data[2] != c or data[3] != 8:
            raise RuntimeError('编码器回包格式异常')
        return struct.unpack('>ii', data[4:-1])
    if c in (0x21, 0x32):
        if data[2] != 0x91 or len(data[4:-1]) != 7:
            raise RuntimeError('Motor returned an invalid status frame')
        return bytes(data[4:-1])
    if data[2] != 128 or data[4:-1] != bytes([c]):
        raise MotorRejected(c,data)


def stop():
    global armed
    if motor is not None:
        try:
            try:
                motor_cmd(17, bytes([2]))
            except MotorRejected:
                failures = []
                for wheel in (0,1):
                    try:
                        motor_cmd(17, bytes([wheel]))
                    except RuntimeError as error:
                        failures.append(str(error))
                if failures:
                    raise RuntimeError('底盘停车未获全部确认 · '+' / '.join(failures))
        finally:
            armed = False


def watchdog():
    while True:
        time.sleep(.05)
        with uart_lock:
            if armed and drive_at > 0 and time.monotonic() - drive_at > .4:
                try:
                    stop()
                    emit(type='status', text='Drive deadman stopped')
                except Exception as e:
                    emit(type='error', text=str(e))


def put_latest(channel, item):
    try:
        channel.put_nowait(item)
    except queue.Full:
        try:
            channel.get_nowait()
        except queue.Empty:
            pass
        try:
            channel.put_nowait(item)
        except queue.Full:
            pass


def camera_frames(process_holder):
    if os.path.exists('/dev/cvi-usb-camera0') and not os.path.exists('/dev/video0'):
        import fcntl
        fd = os.open('/dev/cvi-usb-camera0', os.O_RDONLY)
        try:
            fcntl.ioctl(fd, 1, 0)
            info = bytearray(6)
            fcntl.ioctl(fd, 2, info, True)
            width, height, fmt, connected = struct.unpack('<HHBB', info)
            if not connected or fmt != 1:
                raise RuntimeError('Camera is disconnected or is not MJPEG')
            buffer = bytearray(2 * 1024 * 1024)
            warmup = 5
            while not stream_stop.is_set():
                size = fcntl.ioctl(fd, 3, buffer, True)
                if not 4 <= size <= len(buffer):
                    raise RuntimeError('Camera returned an invalid frame size')
                if warmup:
                    warmup -= 1
                    continue
                yield bytes(buffer[:size]), width, height
        finally:
            os.close(fd)
    else:
        process = subprocess.Popen(['ffmpeg', '-nostdin', '-loglevel', 'error', '-f',
            'video4linux2', '-input_format', 'mjpeg', '-video_size', '640x480', '-i',
            '/dev/video0', '-c:v', 'copy', '-f', 'image2pipe', 'pipe:1'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        process_holder['capture'] = process
        buffer = bytearray()
        while not stream_stop.is_set():
            if not select.select([process.stdout], [], [], .2)[0]:
                if process.poll() is not None:
                    raise RuntimeError('Camera stream exited')
                continue
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError('Camera EOF')
            buffer.extend(chunk)
            if len(buffer) > 4 * 1024 * 1024:
                raise RuntimeError('Camera JPEG exceeded size limit')
            while b'\xff\xd9' in buffer:
                end = buffer.index(b'\xff\xd9') + 2
                frame = bytes(buffer[:end]); del buffer[:end]
                start = frame.find(b'\xff\xd8')
                if start >= 0:
                    yield frame[start:], 640, 480


def infer_frames(root, env, incoming, outgoing, halt, processes, inference_hz):
    worker = sys.argv[1] if len(sys.argv) > 1 else '/tmp/aka-infer-worker'
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix='aka-detect-') as temp:
            while not halt.is_set():
                if manual_priority.is_set() or arm_priority.is_set():
                    halt.wait(.05);continue
                try:frame_id, captured_at, jpeg = incoming.get(timeout=.2)
                except queue.Empty:continue
                if mission and mission.active and (mission.moving.is_set() or time.monotonic()-captured_at>.15):
                    continue
                if not begin_inference():continue
                try:
                    if process is None and os.path.isfile(worker):
                        process = subprocess.Popen([worker, root + '/model/yolov8n_tennis_v2.cvimodel'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=env)
                        processes['infer'] = process
                        while not halt.is_set():
                            line = process.stdout.readline()
                            if not line:
                                raise RuntimeError('Inference worker exited during startup')
                            if line.startswith(b'AKADETECT_READY'):
                                break
                    inference_started = time.monotonic()
                    if process:
                        process.stdin.write(struct.pack('<QI', frame_id, len(jpeg)) + jpeg)
                        process.stdin.flush()
                        while not halt.is_set():
                            line = process.stdout.readline()
                            if not line:
                                raise RuntimeError('Inference worker exited')
                            if line.startswith(b'AKADETECT '):
                                result = json.loads(line[len(b'AKADETECT '):])
                                if result['frame_id'] != frame_id:
                                    raise RuntimeError('Inference frame identity mismatch')
                                break
                    else:
                        inp, out = temp + '/in.jpg', temp + '/out.jpg'
                        with open(inp, 'wb') as f:
                            f.write(jpeg)
                        before = time.monotonic()
                        run = subprocess.run([root + '/akars', 'detect',
                            root + '/model/yolov8n_tennis_v2.cvimodel', inp, '--out', out,
                            '--conf', '0.8'], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=20)
                        if run.returncode:
                            raise RuntimeError(run.stdout.decode(errors='replace')[-1000:])
                        boxes = []
                        for score, cx, cy, w, h in re.findall(
                            r'score=([0-9.]+) box=\(cx=([0-9.]+), cy=([0-9.]+), w=([0-9.]+), h=([0-9.]+)\)',
                            run.stdout.decode(errors='replace')):
                            boxes.append(dict(score=float(score), cx=float(cx), cy=float(cy),
                                              w=float(w), h=float(h), **{'class': 0}))
                        result = dict(frame_id=frame_id, boxes=boxes,
                                      ms=round((time.monotonic()-before)*1000))
                    if not halt.is_set():
                        if mission and mission.active and not manual_priority.is_set():
                            mission.latest = (captured_at, result['boxes'], 640, 480)
                        result['captured_at'] = captured_at
                        put_latest(outgoing, result)

                finally:inference_busy.clear()
                halt.wait(max(0, 1.0/inference_hz-(time.monotonic()-inference_started)))
    except Exception as error:
        if not halt.is_set():emit(type='error', text='Inference: '+str(error))
    finally:
        inference_busy.clear()
        if process and process.poll() is None:
            try:
                process.stdin.close()
                process.wait(timeout=2)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                process.kill();process.wait()


def write_video_packet(sink, packet):
    pending = memoryview(packet)
    while pending and not stream_stop.is_set():
        try:
            written = sink.write(pending[:4096])
        except BlockingIOError:
            written = None
        if written == 0:raise RuntimeError('Video pipe closed')
        if written:
            pending = pending[written:]
        stream_stop.wait(.002 if written else .005)


def video(root, detect, fps=15, binary=False, inference_hz=1, fifo=None, stream=None):
    processes = {}
    halt = threading.Event()
    incoming, outgoing = queue.Queue(1), queue.Queue(1)
    infer_thread = None
    frames = None
    sink = None
    try:
        if fifo:
            deadline = time.monotonic()+5
            while not stream_stop.is_set():
                try:
                    fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                    sink = os.fdopen(fd, 'wb', buffering=0)
                    break
                except OSError as error:
                    if error.errno != errno.ENXIO or time.monotonic() >= deadline:raise
                    stream_stop.wait(.05)
            if sink is None:return
        if not os.path.isfile(root + '/akars'):
            raise RuntimeError('Application directory does not contain akars')
        env = dict(os.environ, LD_LIBRARY_PATH=root + '/lib')
        if detect:
            infer_thread = threading.Thread(target=infer_frames,
                args=(root, env, incoming, outgoing, halt, processes, max(1,min(4,int(inference_hz)))), daemon=True)
            infer_thread.start()
        fps = max(1, min(20, int(fps)))
        last = 0.0
        frame_id = 0
        detection = None
        frames = camera_frames(processes)
        for jpeg, width, height in frames:
            if stream_stop.is_set():
                break
            now = time.monotonic()
            if now-last < 1.0/fps:
                stream_stop.wait(min(.02, 1.0/fps-(now-last)))
                continue
            if not (jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9')):
                continue
            frame_id += 1; last = now
            if detect:
                if mission and mission.active and (width,height)!=(640,480):
                    mission.cancel.set()
                put_latest(incoming, (frame_id, now, jpeg))
                try:
                    detection = outgoing.get_nowait()
                except queue.Empty:
                    pass
            age = now-detection['captured_at'] if detection else None
            paused = manual_priority.is_set() or arm_priority.is_set()
            data = dict(type='frame', stream=stream, detect_paused=paused, frame_id=frame_id,
                 width=width, height=height, boxes=detection['boxes'] if detection and age<2 and not paused else [],
                 detect_age=age, infer_ms=detection['ms'] if detection else None,
                 detect_frame_id=detection['frame_id'] if detection else None,
                 text='实时预览 · 识别异步更新' if detect else '实时预览')
            if binary:
                data['length'] = len(jpeg)
                header = (json.dumps(data)+'\n').encode()
                if sink:
                    write_video_packet(sink, header+jpeg)
                else:
                    with write_lock:
                        pending=memoryview(header+jpeg)
                        while pending:
                            n=sys.stdout.buffer.write(pending)
                            if not n:raise BrokenPipeError('SSH video write failed')
                            pending=pending[n:]
                        sys.stdout.buffer.flush()
            else:
                emit(jpeg=base64.b64encode(jpeg).decode(), **data)
            stream_stop.wait(.01)
    except Exception as error:
        emit(type='error', text='Video: ' + str(error))
    finally:
        if mission and mission.active:mission.cancel.set()
        halt.set()
        if sink:sink.close()
        if frames is not None:
            frames.close()
        for role, process in list(processes.items()):
            if process.poll() is None:
                try:
                    if role == 'infer':process.stdin.close()
                    else:process.terminate()
                    process.wait(timeout=2)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    process.kill();process.wait()
        if infer_thread:
            infer_thread.join(2)
        emit(type='status', text='视频已停止')


def system_identity():
    raw = subprocess.check_output(['uname', '-sr']).decode().strip()
    try:
        with open('/proc/sys/kernel/osrelease') as f:
            release = f.read().strip()
    except OSError:
        release = ''
    if 'starry' in release.lower():
        return 'StarryOS · ' + os.uname().machine
    return raw


def read_arm_positions():
    if not arm_lock.acquire(blocking=False):
        emit(type='error', text='机械臂运行中，请松开按键后查询位置');return
    fd = None
    try:
        configure_pinmux((0x70, 0x74), 2);fd = uart('/dev/ttyS2')
        for i in range(3):
            value = LiveControl.position(fd, i)
            emit(type='arm', text='ID %d：位置 %d' % (i, value))
    except Exception as error:emit(type='error', text=str(error))
    finally:
        if fd is not None:os.close(fd)
        arm_lock.release()


def main():
    global mission
    mission = Mission(sys.modules.get(__name__))
    global motor, armed, drive_at, enabled
    worker = None
    video_directory = None
    video_pipe = None
    probe,probe_at=None,0
    video_only = '--video-only' in sys.argv
    live = None if video_only else LiveControl()
    if live:
        live.start()
        threading.Thread(target=watchdog, daemon=True).start()
    emit(type='hello', text=system_identity())
    try:
        for line in sys.stdin:
            try:
                req = json.loads(line)
                cmd = req['cmd']
                if video_only and cmd not in ('video', 'video_stop', 'ping'):
                    raise ValueError('Video channel cannot control actuators')
                if cmd == 'mission_stop':
                    mission.cancel.set()
                    continue
                if cmd == 'mission_beat':
                    mission.beat = time.monotonic()
                    continue
                if mission.active:
                    if cmd in ('stop','disable','video_stop'):
                        mission.cancel.set()
                    if cmd not in ('ping','video_stop'):
                        continue
                if cmd == 'mission':
                    try:
                        if enabled or manual_priority.is_set() or arm_lock.locked() or live.last_drive != (0,0):
                            raise RuntimeError('请先退出手动控制')
                        if req['mode'] in ('follow','grab','cycle') and (not worker or not worker.is_alive()):
                            raise RuntimeError('请先启动识别画面')
                        if req.get('seq') is None or req['seq'] != probe or time.monotonic()-probe_at>2:
                            raise RuntimeError('控制确认已过期，取消任务')
                        probe=None
                        mission.start(req['mode'], int(req['area']), int(req['center']))
                    except Exception as error:
                        emit(type='mission',done=True,text=str(error))
                    continue
                if cmd == 'ping':
                    probe,probe_at=req.get('seq'),time.monotonic()
                    emit(type='pong', seq=req.get('seq', 0))
                    continue
                elif cmd == 'manual_priority':
                    configure_manual_priority(bool(req.get('enabled')), int(req.get('epoch', 0)))
                elif cmd == 'video_channel':
                    if video_directory is None:
                        video_directory = tempfile.mkdtemp(prefix='aka-video-', dir='/tmp')
                        video_pipe = video_directory+'/frames.fifo'
                        os.mkfifo(video_pipe, 0o600)
                    emit(type='video_channel', path=video_pipe, seq=req.get('seq'))
                elif cmd == 'control':
                    live.update(req)
                    continue
                elif cmd == 'video_stop':
                    stream_stop.set()
                    if worker:
                        worker.join(2)
                elif cmd == 'video':
                    if worker and worker.is_alive():
                        raise RuntimeError('Stop existing video first')
                    stream_stop.clear()
                    worker = threading.Thread(target=video, args=(req['root'], bool(req.get('detect', True)), req.get('fps', 15), req.get('binary', False), req.get('inference_hz', 1), video_pipe, req.get('stream')), daemon=True)
                    worker.start()
                elif cmd in ('enable', 'disable', 'drive', 'stop'):
                    with uart_lock:
                        if cmd == 'enable':
                            enabled = True
                        elif cmd == 'disable':
                            enabled = False
                            stop()
                        elif cmd == 'stop':
                            stop()
                        else:
                            if not enabled:
                                raise RuntimeError('Enable drive before moving')
                            left, right = int(req['left']), int(req['right'])
                            if not all(-60 <= x <= 60 for x in (left, right)):
                                raise ValueError('Speed exceeds console limit')
                            if not armed:
                                if motor is None:
                                    configure_pinmux((0x64, 0x68), 6)
                                    motor = uart('/dev/ttyS1')
                                motor_cmd(1); motor_cmd(2, bytes.fromhex('12484e20'))
                                armed = True
                            motor_cmd(16, struct.pack('>Bh', 0, left))
                            motor_cmd(16, struct.pack('>Bh', 1, right))
                            drive_at = time.monotonic()
                elif cmd == 'arm_uart':
                    configure_pinmux((0x70, 0x74), 2)
                    emit(type='status', text='UART2 A28/A29 已临时初始化，重启后需重新设置')
                elif cmd == 'arm_jog':
                    i, delta = int(req['id']),int(req['delta'])
                    if i not in (0,1,2) or not 1<=abs(delta)<=100:
                        raise ValueError('Invalid arm step')
                    threading.Thread(target=arm_jog,args=(i,delta),daemon=True).start()
                elif cmd == 'arm_read':
                    threading.Thread(target=read_arm_positions, daemon=True).start()
                elif cmd == 'arm_move':
                    if arm_lock.locked():raise RuntimeError('机械臂单步进行中，请稍后操作')
                    i, p, ms = int(req['id']), int(req['pulse']), int(req['ms'])
                    if i not in (0, 1, 2) or not 1000 <= ms <= 5000:
                        raise ValueError('Invalid servo parameters')
                    if i == 2 and not GRIPPER_CLOSE_PULSE <= p <= GRIPPER_OPEN_PULSE:
                        raise ValueError('Gripper pulse must be 1051..1484')
                    if i != 2 and not 500 <= p <= 2500:
                        raise ValueError('Servo pulse must be 500..2500')
                    fd = uart('/dev/ttyS2')
                    try:
                        os.write(fd, ('#%03dP%04dT%d!' % (i, p, ms)).encode()); termios.tcdrain(fd)
                    finally:
                        os.close(fd)
                else:
                    raise ValueError('Unknown command')
                emit(type='ack', text=cmd)
            except Exception as e:
                emit(type='error', text=str(e))
    finally:
        mission.cancel.set()
        if mission.thread:mission.thread.join(1.4)
        if live:live.close()
        stream_stop.set()
        if worker and worker.is_alive():
            worker.join(6)
        with uart_lock:
            try:
                stop()
            except Exception:
                pass
        if motor is not None:
            os.close(motor)
        if video_pipe:
            try:os.unlink(video_pipe);os.rmdir(video_directory)
            except OSError:pass


if __name__ == '__main__':
    main()
