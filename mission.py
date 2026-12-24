"""Single-cycle AKA-00 routines. The agent supplies exclusive access to the UARTs."""
import os
import struct
import threading
import time


GRIPPER_OPEN_PULSE = 1484
GRIPPER_CLOSE_PULSE = 1051
EMPTY_MARGIN = 30


def grip_state(position):
    if GRIPPER_CLOSE_PULSE-18 <= position <= GRIPPER_CLOSE_PULSE+EMPTY_MARGIN:
        return 'empty'
    if 1250 <= position <= 1370:
        return 'contact'
    return 'uncertain'


# Joint, target, duration. Replay only measured, incremental moves.
APPROACH = ((0,1590,1250),(0,1660,1250),(1,1460,1100),(0,1740,1300),(1,1360,1350),(0,1830,1450))


class Mission:
    def __init__(self, board):
        self.b = board
        self.cancel = threading.Event()
        self.active = False
        self.latest = None
        self.moving = threading.Event()
        self.thread = None
        self.extension = ()
        self.taught = False
        self.contact_pose = None

    def report(self, text, done=False):
        self.b.emit(type='mission', text=text, done=done)

    def start(self, mode, area, center):
        if self.active or mode not in ('follow', 'grab', 'drop', 'fixed', 'lift', 'home', 'lower', 'teach'):
            raise ValueError('任务冲突或模式无效')
        if not 25 <= area <= 60 or not 180 <= center <= 340:
            raise ValueError('标定参数越界')
        self.mode, self.area, self.center = mode, area/100, center
        self.cancel.clear()
        self.latest = None
        self.beat = time.monotonic()
        self.deadline = self.beat + 105
        self.active = True
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def check(self):
        now = time.monotonic()
        if self.cancel.is_set() or now-self.beat > 1.2 or now > self.deadline:
            raise RuntimeError('已停止或控制心跳超时')

    def pulse(self, left, right, duration):
        self.moving.set()
        try:
            self.drive_step(left,right,duration)
        finally:
            self.moving.clear()

    def drive_step(self, left, right, duration):
        b = self.b
        with b.uart_lock:
            self.check()
            if b.motor is None:
                b.configure_pinmux((0x64, 0x68), 6)
                b.motor = b.uart('/dev/ttyS1')
            try:
                b.motor_cmd(1)
                b.motor_cmd(2, bytes.fromhex('12484e20'))
                for i, value in enumerate((left, right)):
                    self.check()
                    b.motor_cmd(16, struct.pack('>Bh', i, value))
                self.cancel.wait(duration)
            finally:
                b.stop()
            self.cancel.wait(.1)
            left_ticks, right_ticks = b.motor_cmd(0x22)
            self.report('停车确认 · 编码器 %d / %d' % (left_ticks,right_ticks))
            if min(abs(left_ticks),abs(right_ticks)) < 3:
                raise RuntimeError('车轮未正常起转，已停车 · %d / %d' % (left_ticks,right_ticks))

    def decision(self, boxes, w, h):
        valid = [x for x in boxes if x['score'] >= .7 and 0 < x['w'] <= w and
                 0 < x['h'] <= h and 0 <= x['cx'] <= w and 0 <= x['cy'] <= h]
        if not valid:
            return 'lost', 0, 0
        box = max(valid, key=lambda x: x['w']*x['h'])
        area = box['w']*box['h']/(w*h)
        x = round(box['cx']*640/w)
        if area >= min(.72, self.area+.14):
            return 'near', x, area
        if abs(x-self.center) > 32:
            return ('left' if x < self.center else 'right'), x, area
        return ('ready' if area >= self.area-.005 else 'forward'), x, area

    def follow(self):
        since = time.monotonic()
        seen = since
        hits = moves = 0
        progress = []
        while True:
            self.check()
            now = time.monotonic()
            if now-seen > 5:
                raise RuntimeError('没有新鲜目标，已停车')
            item = self.latest
            if not item or item[0] <= since or now-item[0] > .95:
                self.cancel.wait(.03)
                continue
            since = item[0]
            action, x, area = self.decision(*item[1:])
            if action == 'lost':
                hits = 0
                continue
            if since-seen > 2.2:
                hits = 0
            seen = since
            self.report('%s · x=%d · 面积 %.1f%%' % (
                dict(left='左转', right='右转', forward='接近', ready='停车确认', near='距离过近')[action], x, area*100))
            if action == 'near':
                raise RuntimeError('球太近，已停车，请重新摆位')
            if action == 'ready':
                hits += 1
                if hits >= 2:
                    return
                continue
            hits = 0
            if progress and abs(progress[-1][1]-x)>145:
                raise RuntimeError('目标横移过大，停车重新瞄准')
            progress.append((action,x,area))
            if len(progress) >= 4:
                old = progress.pop(0)
                if old[0] == action and abs(old[1]-x)<8 and abs(old[2]-area)<.015:
                    raise RuntimeError('目标位置没有改善，已停车')
            if moves >= 16:
                raise RuntimeError('达到单轮步数上限，已停车')
            if action == 'forward':
                self.pulse(30, 30, .065 if area > self.area-.10 else .11)
            else:
                speed = 30 if action == 'right' else -30
                self.pulse(speed, -speed, .065 if abs(x-self.center)>80 else .045)
            moves += 1
            since = time.monotonic()+.08

    def pose(self):
        return [self.b.LiveControl.position(self.fd, j) for j in range(3)]

    def move(self, j, target, ms, label, contact=False):
        self.check()
        base = self.pose()
        self.check()
        if j != 2 and abs(base[j]-target)>145:
            raise RuntimeError('关节步幅过大，已停止 '+str(base))
        opening = j == 2 and target == GRIPPER_OPEN_PULSE
        if contact and (j != 2 or target != GRIPPER_CLOSE_PULSE or abs(base[2]-GRIPPER_OPEN_PULSE)>30):
            raise RuntimeError('未确认夹爪全开，停止夹合')
        if abs(base[j]-target)<=30 and not contact and not opening:
            self.report(label+' · 已在目标范围 '+str(base))
            return base
        cmd = ('#%03dP%04dT%d!' % (j, target, ms)).encode()
        self.report(label+' · '+cmd.decode())
        if os.write(self.fd, cmd) != len(cmd):
            raise RuntimeError('舵机指令写入不完整')
        start = time.monotonic()
        prev, steady = base[j], 0
        limit = ms/1000+1.8
        samples = 0
        while time.monotonic()-start < limit:
            self.cancel.wait(.12)
            self.check()
            pose = self.pose()
            self.check()
            samples += 1
            p = pose[j]
            if any(abs(pose[k]-base[k]) > 18 for k in range(3) if k != j):
                raise RuntimeError('其他关节偏移 '+str(pose))
            if not min(base[j],target)-18 <= p <= max(base[j],target)+18:
                raise RuntimeError('关节越界 '+str(pose))
            if j != 2 and 1250 <= base[2] <= 1370 and not 1250 <= pose[2] <= 1370:
                raise RuntimeError('抬升中夹持位置异常')
            ok = abs(p-target) <= 30 or contact
            # Allow extra feedback samples only after the shoulder entered tolerance.
            if j == 0 and ok and abs(p-base[j]) >= 8:
                limit = ms/1000+4.0
            steady = steady+1 if ok and abs(p-prev)<=5 and time.monotonic()-start>=ms/1000 else 0
            if steady >= (6 if j==0 else 3) and (opening or abs(p-base[j]) >= 8):
                if contact:
                    state = grip_state(p)
                    if state == 'empty':
                        raise RuntimeError('空夹 · 已到最小闭合位置 %d，禁止抬升' % p)
                    if state != 'contact':
                        raise RuntimeError('夹合受阻或状态不明 %d，禁止抬升' % p)
                self.report(label+' · 回读 '+str(pose))
                return pose
            prev = p
        reason = '位置几乎未变，请检查供电、力矩和负载' if abs(prev-base[j]) < 8 else (
            '已进入目标范围，稳定采样不足' if abs(prev-target)<=30 else '未到位')
        raise RuntimeError('%s · %s · 起点 %d / 目标 %d / 实测 %d · 采样 %d 次，连续稳定 %d 次 · %s' %
                           (label,reason,base[j],target,prev,samples,steady,pose))

    def ready_pose(self):
        a = self.pose()
        self.cancel.wait(.18)
        b = self.pose()
        self.check()
        # Only a stationary open-claw descent may resume at the first waypoint.
        resume = (self.mode == 'fixed' and abs(b[0]-APPROACH[0][1])<=30
                  and abs(b[2]-GRIPPER_OPEN_PULSE)<=30 and abs(a[0]-APPROACH[0][1])<=30)
        if any(abs(x-y)>5 for x,y in zip(a,b)) or (abs(b[0]-1517)>30 and not resume) or abs(b[1]-1502)>30:
            raise RuntimeError('请先将机械臂调至预备位 '+str(b))
        if self.mode == 'drop':
            if not 1250 <= b[2] <= 1370:
                raise RuntimeError('未检测到夹持，取消投桶')
        elif self.mode in ('grab','fixed') and grip_state(b[2])=='empty':
            return b
        elif abs(b[2]-1484)>30:
            raise RuntimeError('请先检查夹爪并手动张开')
        return b

    def prioritize_arm(self):
        with self.b.inference_gate:
            self.b.arm_priority.set()
        until = time.monotonic()+3
        while self.b.inference_busy.is_set():
            self.check()
            if time.monotonic() >= until:
                raise RuntimeError('等待识别暂停超时，取消机械臂动作')
            self.cancel.wait(.03)
        self.check()

    def stable_pose(self):
        a=self.pose()
        self.cancel.wait(.22)
        self.check()
        b=self.pose()
        if any(abs(x-y)>5 for x,y in zip(a,b)):
            raise RuntimeError('关节尚未稳定 '+str(b))
        return b

    def home(self):
        pose=self.stable_pose()
        if not (1487<=pose[0]<=2070 and 900<=pose[1]<=1550):
            raise RuntimeError('超出复位范围，请手动调整 '+str(pose))
        empty=grip_state(pose[2])=='empty'
        if not empty and abs(pose[2]-1484)>30:
            raise RuntimeError('夹爪可能持物，取消复位 '+str(pose))
        # Raise the shoulder first to clear the surface. Never lower to an
        # unvisited waypoint when recovering from an interrupted descent.
        for j,goal,sign in ((0,1517,-1),(1,1502,1)):
            for _ in range(9):
                delta=sign*(goal-pose[j])
                if abs(delta)<=30:break
                if delta<0:raise RuntimeError('复位方向异常 '+str(pose))
                previous=pose[j]
                target=previous+sign*min(95,delta)
                pose=self.move(j,target,1450,'大臂回升' if j==0 else '中臂回升')
                if sign*(pose[j]-previous)<8 or (grip_state(pose[2])!='empty' if empty else abs(pose[2]-1484)>30):
                    raise RuntimeError('复位反馈异常 '+str(pose))
            if abs(pose[j]-goal)>30:raise RuntimeError('复位未到位 '+str(pose))
        if abs(pose[0]-1517)>30:raise RuntimeError('大臂偏移，停止复位')
        if empty:pose=self.move(2,1484,1500,'空夹后张开')
        if any(abs(x-y)>30 for x,y in zip(pose,[1517,1502,1484])):
            raise RuntimeError('复位后位置异常 '+str(pose))
        return '复位完成 '+str(pose)

    def calibrate(self):
        pose=self.stable_pose()
        goal=self.down_pose()
        if any(abs(x-y)>30 for x,y in zip(pose,goal)):
            raise RuntimeError('请先原地下探，保持夹爪全开 '+str(pose))
        if self.mode=='teach':
            if not self.extension:raise RuntimeError('短路径仍悬空，请先分步下探')
            self.contact_pose=pose[:2]
            self.taught=True
            return '已记录抓球位，本次连接有效 '+str(pose)
        if self.taught:raise RuntimeError('已有抓球位，重新连接可清除标定')
        # One operator-requested increment only. Do not replay earlier overshoots.
        if goal[1]>970:
            j,target=1,max(970,min(goal[1]-(70 if goal[1]>1110 else 45),pose[1]-36))
            if target-970<32:target=970
        elif goal[0]<2050:
            j,target=0,min(2050,max(goal[0]+40,pose[0]+36))
            if 2050-target<32:target=2050
        else:raise RuntimeError('已到下探标定边界，停止并检查球位')
        if target==goal[j] or abs(target-pose[j])<=30:
            raise RuntimeError('步幅不足，请检查当前落点 '+str(pose))
        result=self.move(j,target,1200,'单步下探')
        if abs(result[2]-1484)>30 or abs(result[1-j]-goal[1-j])>30:
            raise RuntimeError('下探姿态异常 '+str(result))
        self.extension+=((j,target,1200),)
        return '已下探一步，检查指尖和球位 '+str(result)

    def execute(self):
        if self.mode=='home':return self.home()
        if self.mode in ('lower','teach'):return self.calibrate()
        if self.mode == 'lift':
            pose = self.pose()
            if (any(abs(x-y)>30 for x,y in zip(pose[:2],self.down_pose()[:2]))
                    or (abs(pose[2]-GRIPPER_OPEN_PULSE)>30 and grip_state(pose[2])!='empty')):
                raise RuntimeError('请先固定下探并检查姿态 '+str(pose))
            self.move(2,GRIPPER_OPEN_PULSE,1500,'最大张开')
            return self.lift()
        if self.mode=='fixed':
            current=self.stable_pose()
            if grip_state(current[2])=='empty' and all(abs(x-y)<=30 for x,y in zip(current[:2],self.down_pose()[:2])):
                self.move(2,1484,1500,'空夹后张开')
                return '已恢复张开，可继续下探一步'
        self.ready_pose()
        if self.mode == 'drop':
            self.move(2,GRIPPER_OPEN_PULSE,1500,'桶上松爪')
            return '已张开夹爪，请确认球是否入桶'
        if self.mode == 'grab':
            self.move(2,GRIPPER_OPEN_PULSE,1500,'最大张开')
        if self.mode != 'fixed':
            self.report('等待网球 · 请保持场地清空')
            if self.mode == 'grab':
                self.b.arm_priority.clear()
            self.follow()
            if self.mode == 'grab':
                self.prioritize_arm()
        if self.mode == 'follow':
            return '追球完成 · 已停车'
        self.ready_pose()
        if self.mode=='fixed':
            self.move(2,GRIPPER_OPEN_PULSE,1500,'最大张开')
        for joint,target,ms in APPROACH+self.extension:
            pose = self.move(joint,target,ms,'大臂前伸' if joint==0 else '中臂下探')
            if abs(pose[2]-1484)>30:
                raise RuntimeError('夹爪异常，停止下探')
        if any(abs(x-y)>30 for x,y in zip(pose,self.down_pose())):
            raise RuntimeError('抓取姿态异常，取消闭爪')
        if self.mode=='grab' and not self.taught:
            return '尚未记录抓球位，保持张开 · 请继续下探一步并核对球位'
        if self.mode == 'fixed':
            return '已下探 · 请核对球在两指之间，再点夹取抬升'
        if any(abs(x-y)>15 for x,y in zip(pose,self.contact_pose)):
            raise RuntimeError('偏离记录的抓球位，保持张开 '+str(pose))
        return self.lift()

    def down_pose(self):
        pose = [1517,1502,1484]
        for joint,target,_ in APPROACH+self.extension:
            pose[joint] = target
        return pose

    def lift(self):
        self.move(2,GRIPPER_CLOSE_PULSE,1500,'夹合至最小',True)
        targets = [1517,1502]
        reverse = []
        for j,p,ms in APPROACH+self.extension:
            reverse.append((j,targets[j],ms))
            targets[j] = p
        for j,p,ms in reversed(reverse):
            final = self.move(j,p,ms,'中臂回升' if j==1 else '大臂抬升')
            if not 1250<=final[2]<=1370:
                raise RuntimeError('抬升中夹持位置异常')
        if abs(final[0]-1517)>30 or abs(final[1]-1502)>30 or not 1250<=final[2]<=1370:
            raise RuntimeError('抬升后请检查姿态与夹持 '+str(final))
        return '夹持位置稳定 · 请确认持球，手动驶至桶口'

    def run(self):
        b = self.b
        self.fd = None
        try:
            self.report('板端已接收 · 正在检查关节…')
            with b.arm_lock:
                b.configure_pinmux((0x70, 0x74),2)
                self.fd = b.uart('/dev/ttyS2')
                try:
                    if self.mode != 'follow':
                        self.prioritize_arm()
                    result = self.execute()
                finally:
                    os.close(self.fd)
        except Exception as e:
            result = '中止 · '+str(e)
        finally:
            self.b.arm_priority.clear()
            self.active = False
        self.report(result, True)
