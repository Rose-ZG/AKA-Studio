# 部署与复现

按“先能登录 → 再能看图 → 最后操作”的顺序验收。除特别注明，本指南不会替你刷 SD 卡或修改 ESP32 固件。

## 1. 硬件与系统

- AKA-00 SG2002 主控、USB UVC MJPEG 摄像头。
- ESP32-C3 底盘；当前协议为 `AA 55 CMD LEN PAYLOAD XOR`。单轮设置 `0x10`、初始化 `0x01`、配置 `0x02`、停止 `0x11`。
- 单总线舵机 ID 0/1/2，UART2；协议位置读取 `#000PRAD!`，目标 `#000P1500T1000!`。
- 主控调试串口 115200 8N1，DTR/RTS 关闭；板上控制台为 UART0。调试 COM 号由 Windows 枚举，不保证总是 COM11。
- 电脑与小车连接同一个可互通的 2.4 GHz WPA2-Personal 网络。`starry_wifi.py --ssid "自己的网络名"` 选择已保存条目；可用 `--config` 指定保存路径，`--check` 只检查配置。

| 路径 | 厂商 Linux | StarryOS |
| --- | --- | --- |
| 摄像头 | `/dev/video0`，板端 FFmpeg | `/dev/cvi-usb-camera0`，原生 ioctl |
| TPU | `/dev/cvi-tpu0` | `/dev/cvi-tpu0` |
| 底盘 | `/dev/ttyS1` | `/dev/ttyS1` |
| 舵机 | `/dev/ttyS2` | `/dev/ttyS2` |
| 引脚配置 | `devmem` | `/dev/pinmux` |

底盘 A19/A18 的 FMUX 偏移 `0x64/0x68`、功能 6；舵机 A28/A29 为 `0x70/0x74`、功能 2。这里是实测接线，不保证适用于其他载板。代理会在首次底盘驱动和机械臂长按控制前配置相应引脚。

## 2. Windows SSH 准备

先确认系统客户端可用：

```powershell
ssh -V
scp
```

`scp` 不带参数打印用法是正常现象。若找不到命令，在 Windows“可选功能”安装 OpenSSH 客户端。

创建专用密钥（已有专用密钥可直接复用，不要覆盖）：

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.aka-studio"
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.aka-studio\id_ed25519"
```

把 `.pub` 一整行通过板端可信终端追加到该用户的 `~/.ssh/authorized_keys`。目录权限 700，文件权限 600。**私钥留在 Windows**。若密钥带口令，先通过系统 `ssh-agent` 解锁；界面不提供 SSH 密码登录或私钥口令弹窗。

在板端串口运行：

```sh
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

首次 Windows SSH 连接时，将提示的主机指纹与串口显示逐一核对后确认。可以使用专用 known_hosts：

```powershell
ssh -o "UserKnownHostsFile=$env:USERPROFILE\.aka-studio\known_hosts" `
  -i "$env:USERPROFILE\.aka-studio\id_ed25519" -p 22 root@172.20.10.2
```

将地址替换为实际 DHCP 地址；StarryOS 临时服务改成 `-p 2222`。普通终端成功后，再把同一参数填入 AKA Studio。软件连接保留 `StrictHostKeyChecking=yes`，不会自动接受未知主机。

## 3. 准备板端应用

按照 [akars 上游](https://github.com/BattiestStone4/akars) 和 [TGOSKits 上手指南](https://github.com/rcore-os/tgoskits/blob/dev/docs/docs/runtime/proj4/getting-started.md) 准备 `riscv64gc-unknown-linux-musl` 应用、模型与 CVI 动态库。不要将 RK3588 的 RKNN/AArch64 产物用于 SG2002。

用 SSH 将你已准备的应用目录放到 `/mnt/data/aka-studio` 或其他路径，然后验收：

```sh
cd /mnt/data/aka-studio
export LD_LIBRARY_PATH="$PWD/lib"
./akars --help
python3 -V
ls -l /dev/ttyS1 /dev/ttyS2 /dev/cvi-tpu0
```

厂商 Linux：

```sh
command -v ffmpeg
ls -l /dev/video0
```

StarryOS：

```sh
cat /proc/sys/kernel/osrelease
cat /proc/mounts
ls -l /dev/cvi-usb-camera0 /dev/pinmux
```

程序所在目录、模型和动态库不会从本仓库自动下载。保留原有可用的 libc/动态加载器配置，不要为了解决缺库盲目替换 `/lib`。`aka-infer-worker` 使用 `/lib/ld-musl-riscv64.so.1`，其他系统请先用 `readelf -l` 核对加载器，再按 [worker 文档](WORKER.md) 构建。

## 4. StarryOS 启动基线

当前 `boot_control.py` 对应以下已经在本车验证的镜像，不包含镜像文件本身：

| 项目 | 约束 |
| --- | --- |
| 文件目录 | 第二分区 `/mnt/data/aka00-starry-baseline-20261209/` |
| FIT 文件 | `starryos.uimg`，9,759,848 字节 |
| 内核载荷 SHA-256 | `6e12f2496fb0f5ff0d9841d6310d78204507dda66a0ab8bdf8fface4afcebb7b` |
| DTB | `aka-00-sg2002.dtb`，22,623 字节 |
| DTB SHA-256 | `fc3a2a6c6ec447c727aaaaa82286fa8170ea560ed603c9c54f1c272588c79a04` |
| FIT / DTB 加载地址 | `0x82200000` / `0x83000000` |
| 根分区 | `/dev/mmcblk0p2`，实际须显示 `ext4 ro` |
| 临时写入 | `/tmp` 可写 tmpfs |

更换镜像时，先手工核对板卡、DTB、加载地址与只读支持，再更新代码内的基线。**仅传入 `ro` 和 `starry_root_ro_test=1` 不证明实现有效**，必须进入真实 Shell 检查 `/proc/mounts`。旧镜像可能忽略这些参数。

启动前保存 SD 整卡备份。脚本通过 `ext4load mmc 0:2` 读取文件，FDT 随机种子与 bootargs 仅在 RAM 设置，不执行 `saveenv`。检查摘要失败时停留在 U-Boot，不继续 bootm。

进入 StarryOS 后，脚本会：

1. 确认真实提示符与根分区只读。
2. 通过串口分块传送 `starry_wifi.py` 到新建的 `/tmp` 子目录。
3. 从 `/etc/wpa_supplicant.conf` 读取已保存的 WPA2-PSK 配置，在板端派生 PMK，不输出口令。自动启动时，脚本顶部 `NETWORK_SSID` 可设置默认名称；留空则要求恰有一个启用的候选网络，多候选时停止并提示配置。
4. 等待 DHCP，使用已有 `/etc/ssh/ssh_host_ed25519_key` 和 `/root/.ssh/authorized_keys` 启动临时 SSH 2222。
5. SSH 配置只允许选择启动时所检测到的 Windows IPv4 地址。电脑换热点或路由后需重新配置。

镜像不含 Python、OpenSSH、主机密钥或已保存热点时，这一流程无法自动完成。请先依照上游手册配置，或者手工启动 SSH，再在软件中直接连接。首次保存网络仍在厂商 Linux 完成。手工运行脚本可使用 `--ssid`；桌面自动启动前可修改脚本的 `NETWORK_SSID`/`CONFIG_PATH` 并重新打包，已有 EXE 不会自动获得源码修改。

## 5. 验收清单

- [ ] 在独立 PowerShell 里 SSH 登录成功，主机指纹与串口一致。
- [ ] `akars --help` 可执行，模型与运行库路径正确。
- [ ] AKA Studio 连接成功，实际系统名称、端口符合预期。
- [ ] 先关闭识别取得连续原图，再打开识别观察耗时和检测年龄。
- [ ] 逐项核对底盘方向、停车反馈、舵机 ID 映射与真实运动范围。
- [ ] 最后再启用视频页的 WASD / 机械臂键盘，避免让其他程序同时使用相机或控制串口。

复现成功请记录板卡、系统镜像/提交、SDK/模型、应用目录、网络条件与实际帧率。换一个系统或镜像，应作为新环境重新验收。
