"""
GPU status detection and monitoring module.

This module provides functionality to detect and monitor NVIDIA GPU status,
including memory usage and process information. It supports both real GPU
detection via nvidia-smi and mock mode for testing.
"""

import json
import os
import shutil
import subprocess
import re
from datetime import datetime, timezone
from typing import List, Dict, Optional, Union
from pathlib import Path
from dataclasses import dataclass

import psutil

from ..utils.logging import get_logger
from ..models.gpu import GpuState

logger = get_logger(__name__)

@dataclass
class GpuProcessInfo:
    """Information about a process using GPU."""
    gpu_index: int
    pid: int
    process_name: str
    used_memory: int  # Memory in MiB
    user_id: Optional[str] = None  # User ID running the process

@dataclass
class GpuInfo:
    """Basic GPU information."""
    index: int
    memory_used: int  # Memory in MiB
    memory_total: int  # Memory in MiB
    gpu_utilization: int = 0  # GPU utilization percentage

@dataclass
class GpuStatus:
    """Complete GPU status information."""
    index: int
    state: GpuState
    model_name: Optional[str] = None
    process_info: Optional[List[GpuProcessInfo]] = None
    select_enabled: bool = True
    memory_used: int = 0  # Memory in MiB
    memory_total: int = 0  # Memory in MiB
    gpu_utilization: int = 0  # GPU utilization percentage

class GpuDetector:
    """
    GPU detection and status monitoring.
    
    This class provides methods to detect NVIDIA GPUs using nvidia-smi
    and determine their status based on memory usage.
    """
    
    def __init__(
        self,
        memory_threshold_mb: int = 30,
        mock_mode: bool = False,
        process_snapshot_path: Optional[Union[str, Path]] = None,
        process_snapshot_max_age_seconds: int = 30,
    ):
        """
        Initialize GPU detector.

        Args:
            memory_threshold_mb: Memory threshold in MB to consider GPU occupied
            mock_mode: Use the fake nvidia-smi in tests/mock instead of the real one
            process_snapshot_path: JSON snapshot written by scripts/gpu_process_helper.py
            process_snapshot_max_age_seconds: Older snapshots are ignored
        """
        self.memory_threshold_mb = memory_threshold_mb
        self.mock_mode = mock_mode
        self.process_snapshot_path = Path(process_snapshot_path) if process_snapshot_path else None
        self.process_snapshot_max_age_seconds = process_snapshot_max_age_seconds
        self._gpu_model_mapping: Dict[Union[int, str], str] = {}

        logger.info(f"GPU Detector initialized: threshold={memory_threshold_mb}MB")
    
    def set_model_mapping(self, gpu_id: Union[int, str], model_name: str) -> None:
        """
        Set model name for a GPU.
        
        Args:
            gpu_id: GPU ID (0, 1, or "0,1" for both)
            model_name: Name of the model loaded on this GPU
        """
        self._gpu_model_mapping[gpu_id] = model_name
        logger.debug(f"Model mapping set: GPU {gpu_id} -> {model_name}")
    
    def remove_model_mapping(self, gpu_id: Union[int, str]) -> None:
        """
        Remove model mapping for a GPU.
        
        Args:
            gpu_id: GPU ID to remove mapping for
        """
        if gpu_id in self._gpu_model_mapping:
            del self._gpu_model_mapping[gpu_id]
            logger.debug(f"Model mapping removed for GPU {gpu_id}")
    
    def clear_model_mapping(self, gpu_id: Union[int, str]) -> None:
        """
        Clear model mapping for a GPU (alias for remove_model_mapping).
        
        Args:
            gpu_id: GPU ID to clear mapping for
        """
        self.remove_model_mapping(gpu_id)
    
    def get_model_for_gpu(self, gpu_id: Union[int, str]) -> Optional[str]:
        """
        Get model name loaded on a GPU.
        
        Args:
            gpu_id: GPU ID
            
        Returns:
            Model name if loaded, None otherwise
        """
        return self._gpu_model_mapping.get(gpu_id)
    
    def _run_nvidia_smi(self) -> str:
        """
        Run nvidia-smi command and get output.

        Returns:
            nvidia-smi output as string

        Raises:
            RuntimeError: If nvidia-smi fails
        """
        # Create a copy of environment variables to ensure subprocess inherits them
        env = os.environ.copy()
        
        # Check if we're in test/mock mode by looking for mock directory
        # This allows tests to work without requiring external PATH setup
        project_root = Path(__file__).parent.parent.parent.parent
        mock_dir = project_root / "tests" / "mock"
        
        import platform
        current_path = env.get('PATH', '')
        
        try:
            print(f"[DEBUG] _run_nvidia_smi called")
            print(f"[DEBUG] Current PATH (first 200 chars): {current_path[:200]}")
            logger.debug(f"Current PATH: {current_path[:200]}...")
            
            # On Windows, use cmd /c to set PATH and run nvidia-smi in the same subprocess
            if platform.system() == "Windows":
                if self.mock_mode and (mock_dir / "nvidia-smi.bat").exists():
                    # Set PATH and run nvidia-smi in the same subprocess command
                    # This ensures the PATH change is effective for the nvidia-smi call
                    command = f'set "PATH={mock_dir};%PATH%" && nvidia-smi'
                    print(f"[DEBUG] Mock mode detected, using command: {command}")
                    logger.debug(f"Mock mode: using command with PATH prepend")
                else:
                    command = "nvidia-smi"
                
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=True,
                    shell=True  # Required for command chaining with &&
                )
            else:
                # On Linux/Unix, use standard approach
                command = "nvidia-smi"
                result = subprocess.run(
                    [command],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=True,
                    env=env
                )
            print(f"[DEBUG] nvidia-smi executed successfully")
            print(f"[DEBUG] nvidia-smi output:\n{result.stdout}")
            logger.debug(f"nvidia-smi executed successfully")
            return result.stdout
        except subprocess.CalledProcessError as e:
            print(f"[ERROR] nvidia-smi failed: {e}")
            logger.error(f"nvidia-smi failed: {e}")
            raise RuntimeError(f"nvidia-smi command failed: {e}")
        except subprocess.TimeoutExpired:
            print(f"[ERROR] nvidia-smi timeout")
            logger.error("nvidia-smi timeout")
            raise RuntimeError("nvidia-smi command timed out")
        except FileNotFoundError:
            print(f"[ERROR] nvidia-smi not found in PATH")
            print(f"[ERROR] PATH was: {current_path[:200]}")
            logger.error(f"nvidia-smi not found. PATH: {current_path[:200]}")
            raise RuntimeError("nvidia-smi not found. NVIDIA drivers may not be installed.")
    
    def parse_gpu_info(self, nvidia_smi_output: str) -> List[GpuInfo]:
        """
        Parse GPU information from nvidia-smi output.
        
        Args:
            nvidia_smi_output: Output from nvidia-smi command
            
        Returns:
            List of GpuInfo objects
        """
        gpu_list = []
        
        # Parse the table section with GPU information
        # Look for lines like: |   0  NVIDIA A40                   TCC   | ...
        # Then parse memory from: |  0%   24C    P8              11W / 300W |      1MiB / 46068MiB |
        
        lines = nvidia_smi_output.split('\n')
        current_gpu = None
        
        for i, line in enumerate(lines):
            # Match GPU index line
            gpu_match = re.match(r'\|\s+(\d+)\s+(.+?)\s+(TCC|WDDM)', line)
            if gpu_match:
                current_gpu = int(gpu_match.group(1))
            
            # Match memory line (appears after GPU index line)
            if current_gpu is not None:
                memory_match = re.search(r'(\d+)MiB\s*/\s*(\d+)MiB', line)
                if memory_match:
                    memory_used = int(memory_match.group(1))
                    memory_total = int(memory_match.group(2))
                    
                    # Extract GPU utilization - appears after memory section as "X%" before "Default"
                    # Format: |  0%   24C    P8   11W / 300W |      1MiB / 46068MiB |      30%      Default |
                    # We need to find the percentage AFTER the memory section (third column)
                    gpu_util = 0
                    # Look for pattern: MiB | followed by spaces and a percentage
                    util_match = re.search(r'MiB\s*\|\s*(\d+)%\s+\w+', line)
                    if util_match:
                        gpu_util = int(util_match.group(1))
                    
                    gpu_list.append(GpuInfo(
                        index=current_gpu,
                        memory_used=memory_used,
                        memory_total=memory_total,
                        gpu_utilization=gpu_util
                    ))
                    
                    logger.debug(
                        f"Parsed GPU {current_gpu}: "
                        f"{memory_used}MiB / {memory_total}MiB, "
                        f"GPU-Util: {gpu_util}%"
                    )
                    
                    current_gpu = None  # Reset for next GPU
        
        return gpu_list
    
    def _get_user_for_pid(self, pid: int) -> Optional[str]:
        """
        Get the user ID running a process by PID using tasklist command.
        
        On Windows, this uses `tasklist /FI "PID eq {pid}" /V` to get the user.
        Without elevation tasklist hides other users' names, so fall back to the
        user logged on to the process's Windows session.
        
        Args:
            pid: Process ID to look up
            
        Returns:
            User ID string if found, None otherwise
        """
        import platform
        
        if platform.system() != "Windows":
            # On Linux/Unix, we could use `ps -o user= -p {pid}` but for now return None
            try:
                result = subprocess.run(
                    ["ps", "-o", "user=", "-p", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip()
            except Exception as e:
                logger.debug(f"Failed to get user for PID {pid} on Linux: {e}")
            return None
        
        try:
            # Use tasklist with /V (verbose) flag to get user information
            command = f'tasklist /FI "PID eq {pid}" /V /FO CSV'
            
            logger.debug(f"Running tasklist command for PID {pid}")
            
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=10,
                shell=True
            )
            
            if result.returncode != 0:
                logger.debug(f"tasklist command failed for PID {pid}: {result.stderr}")
                return None
            
            # Parse CSV output
            # Format: "Image Name","PID","Session Name","Session#","Mem Usage","Status","User Name","CPU Time","Window Title"
            lines = result.stdout.strip().split('\n')
            
            if len(lines) < 2:
                logger.debug(f"No process found for PID {pid}")
                return None
            
            # Parse the data line (skip header)
            import csv
            from io import StringIO
            
            reader = csv.reader(StringIO(lines[1]))
            row = next(reader, None)
            
            if row and len(row) >= 7:
                user_name = row[6]  # User Name is the 7th column (index 6)
                if user_name and user_name != "N/A":
                    logger.debug(f"Found user '{user_name}' for PID {pid}")
                    return user_name
            
            # Session 0 hosts services under various accounts, with no logged-on user
            if row and len(row) >= 4 and row[3].isdigit() and int(row[3]) > 0:
                return self._get_session_user(int(row[3]))
            
            logger.debug(f"Could not extract user from tasklist output for PID {pid}")
            return None
            
        except subprocess.TimeoutExpired:
            logger.warning(f"tasklist command timed out for PID {pid}")
            return None
        except Exception as e:
            logger.debug(f"Failed to get user for PID {pid}: {e}")
            return None

    @staticmethod
    def _get_session_user(session_id: int) -> Optional[str]:
        """Get the user logged on to a Windows session; does not need elevation."""
        import ctypes
        from ctypes import wintypes

        wts = ctypes.WinDLL("wtsapi32")
        wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]

        def query(info_class: int) -> str:
            buf = wintypes.LPWSTR()
            size = wintypes.DWORD()
            if not wts.WTSQuerySessionInformationW(
                None, session_id, info_class, ctypes.byref(buf), ctypes.byref(size)
            ):
                return ""
            try:
                return buf.value or ""
            finally:
                wts.WTSFreeMemory(buf)

        user = query(5)  # WTSUserName
        if not user:
            return None
        domain = query(7)  # WTSDomainName
        return f"{domain}\\{user}" if domain else user

    @staticmethod
    def _resolve_process_name(pid: int, name: str) -> str:
        """
        Replace the name nvidia-smi could not read (e.g. "[Insufficient Permissions]").
        psutil can read image names of other users' processes without elevation.
        """
        if name and "Insufficient Permissions" not in name and name not in ("N/A", "[N/A]"):
            return name
        try:
            return psutil.Process(pid).name() or name
        except psutil.Error:
            return name

    @staticmethod
    def _run_smi_query(args: List[str]) -> str:
        """Run nvidia-smi with explicit query arguments and return stdout."""
        # Without a shell, Windows only finds .exe; which() matches the table call's PATH lookup
        result = subprocess.run(
            [shutil.which("nvidia-smi") or "nvidia-smi"] + args,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return result.stdout

    def parse_compute_apps_csv(self, apps_csv: str, gpus_csv: str) -> List[GpuProcessInfo]:
        """
        Parse `--query-compute-apps=gpu_uuid,pid,process_name,used_memory` and
        `--query-gpu=index,uuid` CSV output (noheader,nounits) into process info.
        Rows whose memory is not reported (e.g. "[N/A]") are kept with 0 MiB.
        """
        import csv
        from io import StringIO

        uuid_to_index: Dict[str, int] = {}
        for row in csv.reader(StringIO(gpus_csv), skipinitialspace=True):
            if len(row) >= 2 and row[0].strip().isdigit():
                uuid_to_index[row[1].strip()] = int(row[0])

        processes: List[GpuProcessInfo] = []
        for row in csv.reader(StringIO(apps_csv), skipinitialspace=True):
            if len(row) < 4 or not row[1].strip().isdigit():
                continue
            gpu_index = uuid_to_index.get(row[0].strip())
            if gpu_index is None:
                continue
            pid = int(row[1])
            mem = row[-1].strip()
            processes.append(GpuProcessInfo(
                gpu_index=gpu_index,
                pid=pid,
                process_name=self._resolve_process_name(pid, ",".join(row[2:-1]).strip()),
                used_memory=int(mem) if mem.isdigit() else 0,
                user_id=self._get_user_for_pid(pid),
            ))
        return processes

    def _read_process_snapshot(self) -> Optional[List[GpuProcessInfo]]:
        """Processes from the helper's snapshot; None if not configured, invalid or stale."""
        path = self.process_snapshot_path
        if path is None:
            return None
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            if snapshot["version"] != 1:
                raise ValueError(f"unsupported version {snapshot['version']!r}")
            updated_at = datetime.fromisoformat(snapshot["updated_at"])
            age = (datetime.now(timezone.utc) - updated_at).total_seconds()
            if age > self.process_snapshot_max_age_seconds:
                logger.warning(
                    f"GPU process snapshot {path} is stale ({age:.0f}s old); "
                    "is the GPU process helper running?"
                )
                return None
            return [
                GpuProcessInfo(
                    gpu_index=int(p["gpu_index"]),
                    pid=int(p["pid"]),
                    process_name=str(p["process_name"]),
                    used_memory=int(p["used_memory"]),
                    user_id=p.get("user_id"),
                )
                for p in snapshot["processes"]
            ]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logger.warning(f"Cannot read GPU process snapshot {path}: {e}")
            return None

    def _query_gpu_processes(self) -> Optional[List[GpuProcessInfo]]:
        """
        Per-process GPU memory from the helper snapshot, else nvidia-smi CSV;
        None if unavailable.
        """
        if self.mock_mode:
            return None
        processes = self._read_process_snapshot()
        if processes is not None:
            return processes
        try:
            apps = self._run_smi_query([
                "--query-compute-apps=gpu_uuid,pid,process_name,used_memory",
                "--format=csv,noheader,nounits",
            ])
            gpus = self._run_smi_query([
                "--query-gpu=index,uuid", "--format=csv,noheader,nounits",
            ])
            return self.parse_compute_apps_csv(apps, gpus)
        except Exception as e:
            logger.debug(f"nvidia-smi process query failed, using table parsing: {e}")
            return None

    def parse_gpu_processes(self, nvidia_smi_output: str) -> List[GpuProcessInfo]:
        """
        Parse GPU process information from nvidia-smi output.
        
        Args:
            nvidia_smi_output: Output from nvidia-smi command
            
        Returns:
            List of GpuProcessInfo objects
        """
        process_list = []
        
        # Look for process table section
        # Format: |  GPU   GI   CI        PID   Type   Process name                            GPU Memory |
        #         |        ID   ID                                                             Usage      |
        #         |  0      -    -      12345      C   python.exe                                  256MiB |
        
        in_process_section = False
        lines = nvidia_smi_output.split('\n')
        
        for line in lines:
            if 'Processes:' in line:
                in_process_section = True
                continue
            
            if not in_process_section:
                continue
            
            # Match process line
            # Format: |  0      -    -      12345      C   python.exe                                  256MiB |
            # GI/CI are "N/A" outside MIG mode, and Type can be "C+G"
            process_match = re.match(
                r'\|\s+(\d+)\s+(?:N/A|[\-\d]+)\s+(?:N/A|[\-\d]+)\s+(\d+)\s+[\w+]+\s+(.+?)\s+(\d+)MiB',
                line
            )
            
            if process_match:
                gpu_index = int(process_match.group(1))
                pid = int(process_match.group(2))
                process_name = self._resolve_process_name(pid, process_match.group(3).strip())
                used_memory = int(process_match.group(4))
                
                # Get user ID for this process
                user_id = self._get_user_for_pid(pid)
                
                process_list.append(GpuProcessInfo(
                    gpu_index=gpu_index,
                    pid=pid,
                    process_name=process_name,
                    used_memory=used_memory,
                    user_id=user_id
                ))
                
                logger.debug(
                    f"Parsed process: GPU {gpu_index}, PID {pid}, "
                    f"{process_name}, {used_memory}MiB, User: {user_id}"
                )
        
        return process_list
    
    def detect_gpus(self) -> List[GpuStatus]:
        """
        Detect GPUs and determine their status.
        
        Returns:
            List of GpuStatus objects, or list with CPU fallback if no GPUs
        """
        print(f"[DEBUG] detect_gpus() called", flush=True)
        try:
            # Get nvidia-smi output
            print(f"[DEBUG] Calling _run_nvidia_smi()...", flush=True)
            nvidia_smi_output = self._run_nvidia_smi()
            print(f'[DEBUG] Got nvidia_smi_output (length: {len(nvidia_smi_output)} chars)', flush=True)
            
            # Parse GPU info and processes
            gpu_info_list = self.parse_gpu_info(nvidia_smi_output)
            process_info_list = self._query_gpu_processes()
            if process_info_list is None:
                process_info_list = self.parse_gpu_processes(nvidia_smi_output)
            
            if not gpu_info_list:
                logger.warning("No GPUs detected, falling back to CPU")
                return self._get_cpu_fallback()
            
            # Build status for each GPU
            gpu_status_list = []
            
            for gpu in gpu_info_list:
                # Always report processes, regardless of whether a model is loaded
                gpu_processes = [
                    p for p in process_info_list
                    if p.gpu_index == gpu.index
                ]

                # Check if memory usage exceeds threshold
                if gpu.memory_used > self.memory_threshold_mb:
                    # Get model name if we know about it
                    model_name = self.get_model_for_gpu(gpu.index)
                    
                    if model_name:
                        # Model loaded by controller
                        status = GpuStatus(
                            index=gpu.index,
                            state=GpuState.MODEL_LOADED,
                            model_name=model_name,
                            process_info=gpu_processes if gpu_processes else None,
                            select_enabled=True,
                            memory_used=gpu.memory_used,
                            memory_total=gpu.memory_total,
                            gpu_utilization=gpu.gpu_utilization
                        )
                    else:
                        # Occupied by others
                        status = GpuStatus(
                            index=gpu.index,
                            state=GpuState.OCCUPIED_BY_OTHERS,
                            model_name="Occupied by someone else",
                            process_info=gpu_processes if gpu_processes else None,
                            select_enabled=False,
                            memory_used=gpu.memory_used,
                            memory_total=gpu.memory_total,
                            gpu_utilization=gpu.gpu_utilization
                        )
                else:
                    # GPU is idle (memory usage below threshold)
                    # Still check for model mapping in case model was loaded but memory dropped
                    model_name = self.get_model_for_gpu(gpu.index)
                    
                    status = GpuStatus(
                        index=gpu.index,
                        state=GpuState.IDLE,
                        model_name=model_name,
                        process_info=gpu_processes if gpu_processes else None,
                        select_enabled=True,
                        memory_used=gpu.memory_used,
                        memory_total=gpu.memory_total,
                        gpu_utilization=gpu.gpu_utilization
                    )
                
                gpu_status_list.append(status)
                
                logger.debug(
                    f"GPU {gpu.index} status: {status.state.value}, "
                    f"memory: {status.memory_used}/{status.memory_total}MiB"
                )
            
            return gpu_status_list
            
        except RuntimeError as e:
            logger.warning(f"GPU detection failed: {e}, falling back to CPU")
            return self._get_cpu_fallback()
        except Exception as e:
            logger.error(f"Unexpected error in GPU detection: {e}", exc_info=True)
            return self._get_cpu_fallback()
    
    def _get_cpu_fallback(self) -> List[GpuStatus]:
        """
        Get CPU fallback status.
        
        Returns:
            List with single CPU status
        """
        return [
            GpuStatus(
                index=-1,  # Use -1 to indicate CPU
                state=GpuState.IDLE,
                model_name=None,
                select_enabled=True,
                memory_used=0,
                memory_total=0
            )
        ]
    
    def get_gpu_count(self) -> int:
        """
        Get number of available GPUs.
        
        Returns:
            Number of GPUs, or 0 if none available
        """
        try:
            statuses = self.detect_gpus()
            # Filter out CPU fallback (index -1)
            gpu_count = len([s for s in statuses if s.index >= 0])
            return gpu_count
        except Exception as e:
            logger.error(f"Failed to get GPU count: {e}")
            return 0
