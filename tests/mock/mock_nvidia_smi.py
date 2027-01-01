"""
Stateful mock nvidia-smi, used by nvidia-smi.bat when MOCK_GPU_STATE_DIR is set.

Prints the baseline output (NVIDIA_SMI_MOCK_FILE, else gpu_output.txt) plus the
memory held by every running fake llama-server. Each server keeps a
<pid>.json file in the state directory: {"pid": 123, "gpus": {"0": 8000}}.
"""
import json
import os
import re
import sys
from pathlib import Path

from fake_llama_server import process_alive


def read_allocations(state_dir: Path) -> list:
    """Return (gpu, pid, memory_mb) for every live fake server."""
    allocations = []
    for path in sorted(state_dir.glob("*.json")):
        try:
            state = json.loads(path.read_text())
            pid = int(state["pid"])
            gpus = {int(gpu): int(mb) for gpu, mb in state["gpus"].items()}
        except (OSError, ValueError, KeyError):
            continue
        # A killed server cannot remove its own file, so its memory is freed here
        if process_alive(pid):
            allocations.extend((gpu, pid, mb) for gpu, mb in gpus.items())
        else:
            path.unlink(missing_ok=True)
    return allocations


def render(baseline: str, allocations: list) -> str:
    extra = {}
    for gpu, _pid, mb in allocations:
        extra[gpu] = extra.get(gpu, 0) + mb

    lines = baseline.rstrip().split("\n")
    gpu = None
    for i, line in enumerate(lines):
        header = re.match(r"\|\s+(\d+)\s+.+?\s+(TCC|WDDM)", line)
        if header:
            gpu = int(header.group(1))
        usage = re.search(r"(\d+)MiB\s*/\s*(\d+)MiB", line)
        if usage and gpu is not None:
            if gpu in extra:
                total = int(usage.group(2))
                used = min(int(usage.group(1)) + extra[gpu], total)
                line = line[:usage.start()] + f"{used}MiB / {total}MiB" + line[usage.end():]
                lines[i] = re.sub(r"\d+%(\s+Default)", r"35%\1", line)
            gpu = None

    rows = [
        f"|  {gpu:>3}   N/A  N/A    {pid:>8}      C   llama-server.exe{mb:>30}MiB |"
        for gpu, pid, mb in allocations
    ]
    # Process rows go just above the closing border of the process table
    lines[-1:-1] = rows
    return "\n".join(lines) + "\n"


def fake_uuid(gpu: int) -> str:
    return f"GPU-00000000-0000-0000-0000-{gpu:012d}"


def query(table: str, args: list) -> str:
    """Answer the CSV queries (noheader,nounits) from the rendered table."""
    if "--query-gpu=index,uuid" in args:
        gpus = re.findall(r"^\|\s+(\d+)\s+.+?\s+(?:TCC|WDDM)", table, re.M)
        return "".join(f"{gpu}, {fake_uuid(int(gpu))}\n" for gpu in gpus)
    if "--query-compute-apps=gpu_uuid,pid,process_name,used_memory" in args:
        rows = re.findall(
            r"^\|\s+(\d+)\s+\S+\s+\S+\s+(\d+)\s+[\w+]+\s+(.+?)\s+(\d+)MiB", table, re.M
        )
        return "".join(
            f"{fake_uuid(int(gpu))}, {pid}, {name}, {mb}\n" for gpu, pid, name, mb in rows
        )
    raise ValueError(f"unsupported arguments: {' '.join(args)}")


def main() -> int:
    baseline = os.environ.get("NVIDIA_SMI_MOCK_FILE") or ""
    if not os.path.isfile(baseline):
        baseline = str(Path(__file__).with_name("gpu_output.txt"))
    state_dir = os.environ.get("MOCK_GPU_STATE_DIR")
    allocations = read_allocations(Path(state_dir)) if state_dir else []
    output = render(Path(baseline).read_text(encoding="utf-8"), allocations)
    if sys.argv[1:]:
        try:
            output = query(output, sys.argv[1:])
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
