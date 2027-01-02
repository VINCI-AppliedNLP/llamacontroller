"""
GPU detection tests.

Tests for GPU detection functionality including mock GPU support.
"""

import json
import os
import platform
import subprocess
import sys
import psutil
import pytest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from llamacontroller.core.config import ConfigManager
from llamacontroller.core.gpu_detector import GpuDetector
from llamacontroller.models.gpu import GpuState

# Captured before the autouse fixture stubs it
_get_user_for_pid = GpuDetector._get_user_for_pid


@pytest.fixture(autouse=True)
def _mock_gpu_only(monkeypatch):
    """Never query the machine's GPUs or processes."""
    monkeypatch.delenv("NVIDIA_SMI_MOCK_FILE", raising=False)
    monkeypatch.setattr(GpuDetector, "_get_user_for_pid", lambda self, pid: None)
    if sys.platform != "win32":
        # The detector only picks up tests/mock/nvidia-smi.bat on Windows.
        output = (Path(__file__).parent / "mock" / "gpu_output.txt").read_text(encoding="utf-8")
        monkeypatch.setattr(GpuDetector, "_run_nvidia_smi", lambda self: output)


class TestGpuDetector:
    """Test GpuDetector core functionality."""
    
    def test_detect_gpus_returns_valid_statuses(self):
        """Test GPU detection returns valid status list with required fields."""
        detector = GpuDetector(memory_threshold_mb=1024, mock_mode=True)
        gpu_statuses = detector.detect_gpus()
        
        # Should return list (may have GPUs or CPU fallback)
        assert isinstance(gpu_statuses, list)
        assert len(gpu_statuses) > 0
        
        # Verify all statuses have required fields
        for status in gpu_statuses:
            assert hasattr(status, 'index')
            assert hasattr(status, 'state')
            assert hasattr(status, 'memory_used')
            assert hasattr(status, 'memory_total')
            assert hasattr(status, 'select_enabled')
            assert isinstance(status.state, GpuState)
            assert status.memory_total >= 0
            assert status.memory_used >= 0
    
    def test_memory_threshold_affects_selection(self):
        """Test that memory threshold correctly determines GPU selectability."""
        detector = GpuDetector(memory_threshold_mb=1024, mock_mode=True)
        gpu_statuses = detector.detect_gpus()
        
        for status in gpu_statuses:
            if status.index >= 0:  # Real GPU
                free_memory = status.memory_total - status.memory_used
                if free_memory >= 1024:
                    assert status.select_enabled, \
                        f"GPU {status.index} with {free_memory}MB free should be selectable"

class TestMockGpuDetection:
    """Test mock GPU detection for CI."""
    
    def test_mock_files_exist(self):
        """Test that mock GPU detection files exist for CI."""
        mock_dir = Path(__file__).parent / "mock"
        mock_nvidia_smi = mock_dir / "nvidia-smi.bat"
        
        # Verify mock files exist for CI testing
        assert mock_dir.exists(), "Mock directory should exist"
        assert mock_nvidia_smi.exists(), "Mock nvidia-smi.bat should exist"
    
    def test_stateful_mock_reports_live_server_memory(self, tmp_path, monkeypatch):
        """Memory held by live fake servers is added on top; dead ones are ignored."""
        mock_dir = Path(__file__).parent / "mock"
        monkeypatch.syspath_prepend(str(mock_dir))
        import mock_nvidia_smi

        (tmp_path / "live.json").write_text(
            json.dumps({"pid": os.getpid(), "gpus": {"0": 4000, "2": 4000}}))
        (tmp_path / "dead.json").write_text(
            json.dumps({"pid": 99999999, "gpus": {"0": 9000}}))
        output = mock_nvidia_smi.render(
            (mock_dir / "gpu_output.txt").read_text(encoding="utf-8"),
            mock_nvidia_smi.read_allocations(tmp_path),
        )

        detector = GpuDetector()
        used = {g.index: g.memory_used for g in detector.parse_gpu_info(output)}
        assert used == {0: 4001, 1: 363, 2: 4003, 3: 163}
        processes = detector.parse_gpu_processes(output)
        assert [(p.gpu_index, p.pid, p.used_memory) for p in processes] == [
            (0, os.getpid(), 4000), (2, os.getpid(), 4000)]

    def test_detection_with_config(self, config_dir):
        """Test GPU detection works with configuration."""
        config_manager = ConfigManager(config_dir=config_dir)
        llama_config = config_manager.load_llama_cpp_config()
        
        detector = GpuDetector(
            memory_threshold_mb=llama_config.gpu_detection.memory_threshold_mb,
            mock_mode=True,
        )
        
        gpu_statuses = detector.detect_gpus()
        
        # Should get some results (real GPUs or CPU fallback)
        assert len(gpu_statuses) > 0
        
        # All detected GPUs should have valid properties
        for gpu in gpu_statuses:
            assert gpu.memory_total > 0
            assert gpu.memory_used >= 0
            assert gpu.state in [GpuState.IDLE, GpuState.MODEL_LOADED, GpuState.OCCUPIED_BY_OTHERS]

    @pytest.mark.skipif(sys.platform != "win32", reason="the fake nvidia-smi is a .bat")
    def test_csv_queries_reach_fake_nvidia_smi_on_path(self, tmp_path, monkeypatch):
        """With mock_mode off, a .bat fake on PATH must answer the CSV queries too."""
        fake_dir = Path(__file__).parent.parent / "scripts" / "fake_nvidia_smi"
        monkeypatch.setenv("PATH", f"{fake_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("MOCK_LLAMA_PYTHON", sys.executable)
        monkeypatch.setenv("MOCK_GPU_STATE_DIR", str(tmp_path))
        (tmp_path / "server.json").write_text(
            json.dumps({"pid": os.getpid(), "gpus": {"1": 4000}}))
        detector = GpuDetector(mock_mode=False)

        gpus = detector._run_smi_query(
            ["--query-gpu=index,uuid", "--format=csv,noheader,nounits"])
        processes = detector._query_gpu_processes()

        assert gpus.splitlines()[1] == "1, GPU-00000000-0000-0000-0000-000000000001"
        assert len(gpus.splitlines()) == 3
        assert [(p.gpu_index, p.pid, p.process_name, p.used_memory) for p in processes] == [
            (1, os.getpid(), "llama-server.exe", 4000)]

    def test_parse_compute_apps_csv_maps_uuid_to_index(self):
        detector = GpuDetector(mock_mode=True)
        apps = "GPU-aaa, 4242, C:\\tools\\python.exe, 20480\nGPU-bbb, 99, x.exe, [N/A]\nGPU-zzz, 1, y.exe, 5\n"
        gpus = "0, GPU-aaa\n1, GPU-bbb\n"

        procs = detector.parse_compute_apps_csv(apps, gpus)

        assert [(p.gpu_index, p.pid, p.used_memory) for p in procs] == [(0, 4242, 20480), (1, 99, 0)]
        assert procs[0].process_name == "C:\\tools\\python.exe"

    def test_unreadable_process_name_is_resolved_locally(self):
        apps = f"GPU-aaa, {os.getpid()}, [Insufficient Permissions], [N/A]\n"

        procs = GpuDetector().parse_compute_apps_csv(apps, "0, GPU-aaa\n")

        assert procs[0].process_name == psutil.Process().name()

    @pytest.mark.parametrize("session_id, expected", [("2", "DOM\\other"), ("0", None)])
    def test_hidden_owner_falls_back_to_session_user(self, monkeypatch, session_id, expected):
        row = f'"x.exe","42","","{session_id}","1 K","Unknown","N/A","0:00:00","N/A"'
        monkeypatch.setattr(platform, "system", lambda: "Windows")
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
            a, 0, stdout=f'"header"\n{row}\n', stderr=""))
        monkeypatch.setattr(GpuDetector, "_get_session_user", staticmethod(lambda sid: "DOM\\other"))

        assert _get_user_for_pid(GpuDetector(), 42) == expected

SCRIPTS_DIR = Path(__file__).parent.parent / "scripts"

def _write_snapshot(path, processes, age_seconds=0, version=1):
    updated_at = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    path.write_text(json.dumps(
        {"version": version, "updated_at": updated_at.isoformat(), "processes": processes}))
    return path

class TestProcessSnapshot:
    """Snapshot written by scripts/gpu_process_helper.py."""

    ENTRY = {"gpu_index": 0, "pid": 17956, "process_name": "D:\\envs\\python.exe",
             "used_memory": 1244, "user_id": "DOM\\someone"}

    @pytest.mark.parametrize("entries", [[ENTRY], []])
    def test_fresh_snapshot_replaces_live_query(self, tmp_path, monkeypatch, entries):
        path = _write_snapshot(tmp_path / "gpu.json", entries)
        monkeypatch.setattr(GpuDetector, "_run_smi_query", staticmethod(
            lambda args: pytest.fail("nvidia-smi should not be queried")))

        processes = GpuDetector(process_snapshot_path=path)._query_gpu_processes()

        assert [asdict(p) for p in processes] == entries

    def test_stale_snapshot_falls_back_to_live_query(self, tmp_path, monkeypatch):
        path = _write_snapshot(tmp_path / "gpu.json", [self.ENTRY], age_seconds=60)
        monkeypatch.setattr(GpuDetector, "_run_smi_query", staticmethod(
            lambda args: "0, GPU-a\n" if "--query-gpu=index,uuid" in args
            else "GPU-a, 1, live.exe, 5\n"))
        detector = GpuDetector(process_snapshot_path=path, process_snapshot_max_age_seconds=30)

        assert detector._read_process_snapshot() is None
        assert [p.process_name for p in detector._query_gpu_processes()] == ["live.exe"]

    @pytest.mark.parametrize("content", [
        None,
        "{not json",
        "[]",
        '{"version": 2, "updated_at": "2027-01-01T00:00:00+00:00", "processes": []}',
        '{"version": 1, "updated_at": "2027-01-01T00:00:00", "processes": []}',
    ])
    def test_unusable_snapshot_is_ignored(self, tmp_path, content):
        path = tmp_path / "gpu.json"
        if content is not None:
            path.write_text(content)

        assert GpuDetector(process_snapshot_path=path)._read_process_snapshot() is None

    def test_mock_mode_ignores_snapshot(self, tmp_path):
        path = _write_snapshot(tmp_path / "gpu.json", [self.ENTRY])

        detector = GpuDetector(mock_mode=True, process_snapshot_path=path)

        assert detector._query_gpu_processes() is None

    def test_helper_writes_snapshot_once(self, tmp_path, monkeypatch):
        monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
        import gpu_process_helper as helper

        monkeypatch.setattr(helper, "run_smi", lambda args: (
            "0, GPU-a\n" if "--query-gpu=index,uuid" in args
            else "GPU-a, 10, [Insufficient Permissions], [N/A]\nGPU-a, 11, C:\\a,b.exe, 7\n"))
        monkeypatch.setattr(helper, "query_wts_processes",
                            lambda: {10: ("python.exe", "DOM\\someone")})
        output = tmp_path / "out" / "gpu.json"

        assert helper.main(["--output", str(output), "--once"]) == 0

        processes = GpuDetector(process_snapshot_path=output)._read_process_snapshot()
        assert [(p.pid, p.process_name, p.used_memory, p.user_id) for p in processes] == [
            (10, "python.exe", 0, "DOM\\someone"), (11, "C:\\a,b.exe", 7, None)]
        assert list(output.parent.iterdir()) == [output]

    @pytest.mark.parametrize("locked_attempts, succeeds", [(3, True), (4, False)])
    def test_helper_retries_while_reader_holds_file(
        self, tmp_path, monkeypatch, locked_attempts, succeeds
    ):
        monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
        import gpu_process_helper as helper

        replace, calls = os.replace, []

        def locked_replace(src, dst):
            calls.append(src)
            if len(calls) <= locked_attempts:
                raise PermissionError("in use")
            replace(src, dst)

        monkeypatch.setattr(helper.os, "replace", locked_replace)
        monkeypatch.setattr(helper, "collect_processes", lambda: [])
        output = tmp_path / "gpu.json"

        assert helper.main(["--output", str(output), "--once"]) == (0 if succeeds else 1)
        assert output.exists() == succeeds

    @pytest.mark.skipif(sys.platform != "win32", reason="needs WTS and the .bat nvidia-smi")
    def test_helper_to_detector_end_to_end(self, tmp_path, monkeypatch):
        monkeypatch.setenv(
            "PATH", f"{SCRIPTS_DIR / 'fake_nvidia_smi'}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("MOCK_LLAMA_PYTHON", sys.executable)
        monkeypatch.setenv("MOCK_GPU_STATE_DIR", str(tmp_path))
        (tmp_path / "server.json").write_text(
            json.dumps({"pid": os.getpid(), "gpus": {"1": 4000}}))
        output = tmp_path / "snapshot" / "gpu_processes.json"

        subprocess.run(
            [sys.executable, "-I", str(SCRIPTS_DIR / "gpu_process_helper.py"),
             "--output", str(output), "--once"],
            check=True, timeout=60)
        gpus = GpuDetector(mock_mode=False, process_snapshot_path=output).detect_gpus()

        [process] = [p for g in gpus for p in g.process_info or [] if p.pid == os.getpid()]
        assert (process.gpu_index, process.process_name, process.used_memory) == (
            1, "llama-server.exe", 4000)
        assert process.user_id.split("\\")[-1].lower() == os.environ["USERNAME"].lower()

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
