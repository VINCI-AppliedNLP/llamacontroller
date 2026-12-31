# GPU Mock Testing Guide

本指南说明如何在没有真实 GPU 的机器上测试 GPU 状态检测功能。

> **重要**：`gpu_detection.mock_mode` / `mock_data_path` 配置项目前**不会**被检测器读取。Mock 仅在 `tests/mock/nvidia-smi.bat` 存在时生效——`GpuDetector` 会把 `tests/mock/` 加到 `PATH` 前面，从而调用模拟的 `nvidia-smi`。要测试真实 GPU，请移走/重命名该文件。切换场景请使用环境变量 `NVIDIA_SMI_MOCK_FILE`（指向 `tests/mock/scenarios/` 下的文件），详见 `tests/mock/README.md`。下文中通过 `mock_mode` 配置启用的步骤已过时。

## 有状态 Mock（模拟 llama-server 占用显存）

`tests/mock/fake_llama_server.py` 与 `tests/mock/llama-server.bat` 提供模拟的 llama-server。设置 `MOCK_GPU_STATE_DIR` 后，模拟的 `nvidia-smi` 会在基础输出（`gpu_output.txt`：四个 48GB GPU）上叠加正在运行的模拟 llama-server 占用的显存，并在进程表中列出它们，这样在 Web UI 加载/卸载模型时能看到 GPU 状态随之变化：

```powershell
$env:MOCK_GPU_STATE_DIR = "$env:TEMP\mock_gpu"   # 启动应用前设置
$env:MOCK_LLAMA_MEMORY_MB = "22528"              # 每个模型占用的显存 (MiB，默认 22528)
```

单个模型可在 `cli_params` 中设置 `mock-memory-mb`（仅限模拟服务器）。多 GPU 加载时显存平均分配；进程退出后显存自动释放。

`scripts/check_gpu_process_ids.py` 可用于检查检测到的 GPU 进程 ID。nvidia-smi 解析已兼容 `N/A` 的 GI/CI 列（非 MIG 模式）和 `C+G` 类型。

## 配置说明

### 启用 Mock 模式

在 `config/llamacpp-config.yaml` 中设置：

```yaml
gpu_detection:
  enabled: true
  memory_threshold_mb: 30  # GPU 被视为占用的内存阈值（MB）
  mock_mode: true  # 启用 mock 模式，使用模拟数据而不是真实的 nvidia-smi
  mock_data_path: "tests/mock/gpu_output.txt"  # mock 数据文件路径
```

### Mock 数据文件

系统使用 `tests/mock/gpu_output.txt` 作为默认的 mock 数据。该文件包含模拟的 nvidia-smi 输出：

- **GPU 0**: 1MiB 内存使用（低于阈值 30MB）→ 显示为 **Idle**
- **GPU 1**: 363MiB 内存使用（高于阈值 30MB）→ 显示为 **Occupied**

## 不同场景测试

`tests/mock/scenarios/` 目录包含不同的测试场景：

### 1. mixed_status.txt
- GPU 0: Idle (1MiB)
- GPU 1: Occupied (363MiB)

### 2. all_idle.txt
- GPU 0: Idle (1MiB)
- GPU 1: Idle (2MiB)

### 3. all_occupied.txt
- GPU 0: Occupied (20480MiB)
- GPU 1: Occupied (18432MiB)

### 4. single_gpu.txt
- GPU 0: Idle (1MiB)
- 仅一个 GPU

## 切换测试场景

要使用不同的场景，修改 `config/llamacpp-config.yaml`：

```yaml
mock_data_path: "tests/mock/scenarios/all_occupied.txt"
```

然后重启服务器。

## 启动服务器

### 方法 1: 直接启动（推荐用于 mock 模式）
```powershell
python run.py
```

### 方法 2: 使用 PowerShell 启动脚本（推荐用于 Windows）
```powershell
.\start_with_mock_gpu.ps1
```

这个脚本会自动将 mock 目录添加到 PATH 并启动应用。

### 方法 3: 手动添加 Mock 到 PATH（高级用户）

如果你想手动控制 PATH 设置，可以这样做：

**Windows Command Prompt:**
```cmd
set PATH=%cd%\tests\mock;%PATH%
python run.py
```

**PowerShell:**
```powershell
$env:PATH = "$(Get-Location)\tests\mock;$env:PATH"
python run.py
```

**Linux/macOS:**
```bash
export PATH="$(pwd)/tests/mock:$PATH"
python run.py
```

这种方法会在运行期间临时修改 PATH，让系统找到 mock 的 `nvidia-smi.bat` 而不是真实的 nvidia-smi。

## 验证 GPU 状态

1. 启动服务器后，访问 http://localhost:3000
2. 登录到仪表板
3. 查看 "GPU Status" 部分

### 预期显示（使用默认 gpu_output.txt）

- **GPU 0**: 
  - 状态: 灰色背景
  - 标签: "Idle"
  - 内存: 1MiB / 46068MiB

- **GPU 1**: 
  - 状态: 黄色背景 ⚠️
  - 标签: "Occupied"
  - 信息: "Occupied by someone else"
  - 内存: 363MiB / 46068MiB

## 日志验证

启动时应看到以下日志：

```
GPU Detector initialized: threshold=30MB, mock_mode=True
ModelLifecycleManager initialized with multi-GPU support
```

访问仪表板时，不应再看到 "nvidia-smi not found" 错误。

## 切换回真实 GPU 模式

在有真实 GPU 的机器上，将配置改回：

```yaml
gpu_detection:
  enabled: true
  memory_threshold_mb: 30
  mock_mode: false  # 禁用 mock 模式
  mock_data_path: "tests/mock/gpu_output.txt"
```

## 故障排查

### 问题: 仍然显示 "nvidia-smi not found"

**原因**: `mock_mode: false` 时系统会尝试运行真实的 nvidia-smi

**解决**: 确保 `mock_mode: true` 在配置文件中

### 问题: GPU 1 没有显示为 Occupied

**原因**: 可能使用了错误的 mock 数据文件

**解决**: 
1. 检查 `mock_data_path` 路径是否正确
2. 检查文件内容是否包含 GPU 1 的高内存使用数据
3. 确认 `memory_threshold_mb` 设置（默认 30MB）

### 问题: 所有 GPU 都显示为 Idle

**原因**: `memory_threshold_mb` 设置过高

**解决**: 降低阈值，例如改为 30MB
