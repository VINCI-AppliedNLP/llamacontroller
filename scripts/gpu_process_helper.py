"""
Write a JSON snapshot of the processes using the GPUs, including their owners.

Meant to run as SYSTEM (Windows) so a non-admin LlamaController can show other
users' processes; see docs/gpu-status-detection.md. Standard library only, and
it must stay runnable as a single copied file.
"""

import argparse
import csv
import ctypes
import io
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SNAPSHOT_VERSION = 1
REPLACE_RETRIES = 3

def run_smi(args: List[str]) -> str:
    return subprocess.run(
        [shutil.which("nvidia-smi") or "nvidia-smi"] + args + ["--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    ).stdout

def query_wts_processes() -> Dict[int, Tuple[str, Optional[str]]]:
    """Return {pid: (process_name, "DOMAIN\\user" or None)} for all Windows processes."""
    from ctypes import wintypes

    class WtsProcessInfo(ctypes.Structure):
        _fields_ = [
            ("SessionId", wintypes.DWORD),
            ("ProcessId", wintypes.DWORD),
            ("pProcessName", wintypes.LPWSTR),
            ("pUserSid", ctypes.c_void_p),
        ]

    wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    wts.WTSEnumerateProcessesW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(WtsProcessInfo)),
        ctypes.POINTER(wintypes.DWORD),
    ]
    wts.WTSQuerySessionInformationW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(wintypes.DWORD),
    ]
    wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    advapi.LookupAccountSidW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]

    def account(domain: str, user: str) -> Optional[str]:
        if not user:
            return None
        return f"{domain}\\{user}" if domain else user

    def sid_owner(sid: int) -> Optional[str]:
        name = ctypes.create_unicode_buffer(512)
        domain = ctypes.create_unicode_buffer(512)
        name_size = wintypes.DWORD(len(name))
        domain_size = wintypes.DWORD(len(domain))
        use = wintypes.DWORD()
        if not advapi.LookupAccountSidW(
            None, sid, name, ctypes.byref(name_size),
            domain, ctypes.byref(domain_size), ctypes.byref(use),
        ):
            return None
        return account(domain.value, name.value)

    def session_value(session_id: int, info_class: int) -> str:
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

    info = ctypes.POINTER(WtsProcessInfo)()
    count = wintypes.DWORD()
    if not wts.WTSEnumerateProcessesW(None, 0, 1, ctypes.byref(info), ctypes.byref(count)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        processes: Dict[int, Tuple[str, Optional[str]]] = {}
        for i in range(count.value):
            entry = info[i]
            owner = None
            if entry.pUserSid:
                owner = sid_owner(entry.pUserSid)
            elif entry.SessionId > 0:
                # 7 = WTSDomainName, 5 = WTSUserName
                owner = account(
                    session_value(entry.SessionId, 7), session_value(entry.SessionId, 5)
                )
            processes[entry.ProcessId] = (entry.pProcessName or "", owner)
        return processes
    finally:
        wts.WTSFreeMemory(info)

def collect_processes() -> List[dict]:
    uuid_to_index = {}
    for row in csv.reader(
        io.StringIO(run_smi(["--query-gpu=index,uuid"])), skipinitialspace=True
    ):
        if len(row) >= 2 and row[0].strip().isdigit():
            uuid_to_index[row[1].strip()] = int(row[0])

    apps = run_smi(["--query-compute-apps=gpu_uuid,pid,process_name,used_memory"])
    windows_processes = query_wts_processes()

    processes = []
    for row in csv.reader(io.StringIO(apps), skipinitialspace=True):
        if len(row) < 4 or not row[1].strip().isdigit():
            continue
        gpu_index = uuid_to_index.get(row[0].strip())
        if gpu_index is None:
            continue
        pid = int(row[1])
        wts_name, owner = windows_processes.get(pid, ("", None))
        name = ",".join(row[2:-1]).strip()
        if not name or "Insufficient Permissions" in name or name in ("N/A", "[N/A]"):
            name = wts_name or name
        memory = row[-1].strip()
        processes.append(
            {
                "gpu_index": gpu_index,
                "pid": pid,
                "process_name": name,
                "used_memory": int(memory) if memory.isdigit() else 0,
                "user_id": owner,
            }
        )
    return processes

def write_snapshot(output: Path, processes: List[dict]) -> None:
    snapshot = {
        "version": SNAPSHOT_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "processes": processes,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(output.name + ".tmp")
    # Never write through an existing file or link: this may be running as SYSTEM
    try:
        tmp.unlink()
    except FileNotFoundError:
        pass
    with open(tmp, "x", encoding="utf-8") as handle:
        json.dump(snapshot, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())

    for attempt in range(REPLACE_RETRIES + 1):
        try:
            os.replace(tmp, output)
            return
        except PermissionError:
            # Windows refuses the swap while a reader has the file open
            if attempt == REPLACE_RETRIES:
                raise
            time.sleep(0.05)

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Write GPU process snapshots to a JSON file.")
    parser.add_argument("--output", required=True, type=Path, help="destination JSON file")
    parser.add_argument("--interval", type=float, default=5, help="seconds between polls")
    parser.add_argument("--once", action="store_true", help="write one snapshot and exit")
    args = parser.parse_args(argv)
    if args.interval <= 0:
        parser.error("--interval must be greater than 0")

    while True:
        try:
            write_snapshot(args.output, collect_processes())
            failed = False
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            print(f"GPU process snapshot failed: {exc}", file=sys.stderr, flush=True)
            failed = True
        if args.once:
            return 1 if failed else 0
        time.sleep(args.interval)

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
