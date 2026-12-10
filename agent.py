"""Board-side newline JSON agent. No motion or camera starts on connection."""
import base64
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

write_lock = threading.Lock()
uart_lock = threading.Lock()
stream_stop = threading.Event()
drive_at = 0.0
motor = None
armed = False
enabled = False
arm_lock = threading.Lock()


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
    if data[2] != 128 or data[4:-1] != bytes([c]):
        raise RuntimeError('Motor rejected command: ' + data.hex())


def stop():
    global armed
    if motor is not None:
        try:
            motor_cmd(17, bytes([2]))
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
        if os.path.isfile(worker):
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
        with tempfile.TemporaryDirectory(prefix='aka-detect-') as temp:
            while not halt.is_set():
                try:
                    frame_id, captured_at, jpeg = incoming.get(timeout=.2)
                except queue.Empty:
                    continue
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
                    result['captured_at'] = captured_at
                    put_latest(outgoing, result)
                    halt.wait(max(0, 1.0/inference_hz-(time.monotonic()-inference_started)))
    except Exception as error:
        if not halt.is_set():
            emit(type='error', text='Inference: ' + str(error))
    finally:
        if process and process.poll() is None:
            process.kill(); process.wait()


def video(root, detect, fps=15, binary=False, inference_hz=1):
    processes = {}
    halt = threading.Event()
    incoming, outgoing = queue.Queue(1), queue.Queue(1)
    infer_thread = None
    frames = None
    try:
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
                continue
            if not (jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9')):
                continue
            frame_id += 1; last = now
            if detect:
                put_latest(incoming, (frame_id, now, jpeg))
                try:
                    detection = outgoing.get_nowait()
                except queue.Empty:
                    pass
            age = now-detection['captured_at'] if detection else None
            data = dict(type='frame', frame_id=frame_id,
                 width=width, height=height, boxes=detection['boxes'] if detection and age<2 else [],
                 detect_age=age, infer_ms=detection['ms'] if detection else None,
                 detect_frame_id=detection['frame_id'] if detection else None,
                 text='实时预览 · 识别异步更新' if detect else '实时预览')
            if binary:
                data['length'] = len(jpeg)
                header = (json.dumps(data)+'\n').encode()
                with write_lock:
                    sys.stdout.buffer.write(header+jpeg);sys.stdout.buffer.flush()
            else:
                emit(jpeg=base64.b64encode(jpeg).decode(), **data)
    except Exception as error:
        emit(type='error', text='Video: ' + str(error))
    finally:
        halt.set()
        if frames is not None:
            frames.close()
        for process in list(processes.values()):
            if process.poll() is None:
                process.kill(); process.wait()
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


def main():
    global motor, armed, drive_at, enabled
    worker = None
    threading.Thread(target=watchdog, daemon=True).start()
    emit(type='hello', text=system_identity())
    try:
        for line in sys.stdin:
            try:
                req = json.loads(line)
                cmd = req['cmd']
                if cmd == 'video_stop':
                    stream_stop.set()
                    if worker:
                        worker.join(2)
                elif cmd == 'video':
                    if worker and worker.is_alive():
                        raise RuntimeError('Stop existing video first')
                    stream_stop.clear()
                    worker = threading.Thread(target=video, args=(req['root'], bool(req.get('detect', True)), req.get('fps', 15), req.get('binary', False), req.get('inference_hz', 1)), daemon=True)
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
                    if arm_lock.locked():raise RuntimeError('机械臂单步进行中，请稍后查询')
                    fd = uart('/dev/ttyS2')
                    try:
                        for i in range(3):
                            termios.tcflush(fd, termios.TCIFLUSH)
                            os.write(fd, ('#%03dPRAD!' % i).encode())
                            data = bytearray(); end = time.monotonic() + .5
                            while time.monotonic() < end:
                                if select.select([fd], [], [], .02)[0]:
                                    data.extend(os.read(fd, 256))
                            emit(type='arm', text=data.decode(errors='replace') or 'ID %d 无回包' % i)
                    finally:
                        os.close(fd)
                elif cmd == 'arm_move':
                    if arm_lock.locked():raise RuntimeError('机械臂单步进行中，请稍后操作')
                    i, p, ms = int(req['id']), int(req['pulse']), int(req['ms'])
                    if i not in (0, 1, 2) or not 500 <= p <= 2500 or not 1000 <= ms <= 5000:
                        raise ValueError('Invalid servo parameters')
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
        stream_stop.set()
        if worker and worker.is_alive():
            worker.join(3)
        with uart_lock:
            try:
                stop()
            except Exception:
                pass
        if motor is not None:
            os.close(motor)


if __name__ == '__main__':
    main()
