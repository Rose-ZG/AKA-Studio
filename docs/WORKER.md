# 常驻推理组件构建

`worker/aka-infer-worker.rs` 是本项目新增的常驻输入循环。它调用 `akars` 的模型接口，不启动机械臂或底盘。JPEG 经过标准输入进入，模型只加载一次，检测结果经标准输出返回。

## 固定来源

- akars：`https://github.com/BattiestStone4/akars.git`
- 已核对的基线：`fc15c583849a84126a24660e97e983fbf327ff69`
- 实测 SDK：`milkv-duo/tpu-sdk-sg200x`，提交 `6fa0d80a635db13b6b9dc061d68b8da0593b79f3`
- 实测交叉工具链：Xuantie V3.4.0 musl，Rust stable，目标 `riscv64gc-unknown-linux-musl`
- 当前发布组件使用标准 musl 动态加载器 `/lib/ld-musl-riscv64.so.1`，请核对你的板端是否提供它。

## Ubuntu 构建步骤

在 Linux/Ubuntu 开发环境中执行，不是在机器人 Shell 或 Windows PowerShell 中执行：

```bash
git clone https://github.com/Rose-ZG/AKA-Studio.git
git clone https://github.com/BattiestStone4/akars.git
git -C akars checkout fc15c583849a84126a24660e97e983fbf327ff69
git -C akars submodule update --init --recursive
git -C akars/toolchains/tpu-sdk-sg200x checkout 6fa0d80a635db13b6b9dc061d68b8da0593b79f3
```

按照 akars 的 `scripts/setup.sh` / README 准备工具链与 SDK；这些上游脚本可能下载较大的工具链。先阅读源码并核对下载与校验配置，然后执行其环境准备步骤。已有工具链时可通过 `AKARS_TOOLCHAIN_DIR` 指向现有目录，避免重复下载。

```bash
rustup target add riscv64gc-unknown-linux-musl
export PATH="$HOME/.cargo/bin:$PATH"
# 如需覆盖工具链路径，使用绝对路径：
# export AKARS_TOOLCHAIN_DIR=/path/to/xuantie-v3.4.0
bash AKA-Studio/scripts/build-worker.sh "$PWD/akars"
```

产物写到 `AKA-Studio/aka-infer-worker`。将其复制到 Windows 项目根目录，再重新构建 EXE。脚本不会自动覆盖已有的不同 worker 源文件，也不会修改上游提交历史。

首次构建需要取得 Cargo 依赖。上游版本、编译器与依赖变化会影响摘要，不能要求另一个环境生成逐字节相同的二进制。仓库附带二进制在实机完成过常驻推理测试；这里的固定源码构建入口仍应在你的工具链环境独立复跑。

## 协议

输入为重复的：

```text
u64 little-endian frame_id
u32 little-endian jpeg_length
jpeg_length bytes of JPEG
```

帧长范围 4 字节至 2 MiB，校验 JPEG 首尾。输出含上游运行库启动信息，代理只消费以下前缀：

```text
AKADETECT_READY
AKADETECT {"frame_id":1,"ms":535,"boxes":[...]}
```

检测框使用中心点 `cx/cy`、尺寸 `w/h`、类别和置信度。桌面预览不会等待推理；近期结果可以叠加到更新的预览帧上，界面显示采样年龄，并隐藏超过 2 秒的结果。
