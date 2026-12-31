# Build a UUID -> {Index, Name} lookup for all GPUs
$gpuMap = @{}
nvidia-smi --query-gpu=index,name,uuid --format=csv,noheader |
    ForEach-Object {
        $parts = $_ -split ',\s*'
        $gpuMap[$parts[2]] = [PSCustomObject]@{
            Index = $parts[0]
            Name  = $parts[1]
        }
    }

# Query processes with their GPU UUID and memory
$procs = nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory --format=csv,noheader |
    ForEach-Object {
        $parts      = $_ -split ',\s*'
        $gpuUuid    = $parts[0]
        $processId  = [int]$parts[1]
        $procName   = $parts[2]
        $usedMem    = $parts[3]

        # Resolve owner via Invoke-CimMethod
        $p = Get-CimInstance Win32_Process -Filter "ProcessId = $processId"
        $user = 'N/A'
        if ($p) {
            try {
                $o = Invoke-CimMethod -InputObject $p -MethodName GetOwner
                if ($o.ReturnValue -eq 0) {
                    $user = "$($o.Domain)\$($o.User)"
                }
            } catch { }
        }

        [PSCustomObject]@{
            GPUIndex = $gpuMap[$gpuUuid].Index
            GPUName  = $gpuMap[$gpuUuid].Name
            PID      = $processId
            Name     = $procName
            Memory   = $usedMem
            User     = $user
        }
    }

# Display grouped by GPU (showing all GPUs, even idle ones)
$gpuMap.GetEnumerator() | Sort-Object { [int]$_.Value.Index } | ForEach-Object {
    $idx  = $_.Value.Index
    $name = $_.Value.Name
    Write-Host ""
    Write-Host "==== GPU ${idx}: $name ====" -ForegroundColor Cyan

    $rows = $procs | Where-Object { $_.GPUIndex -eq $idx }
    if ($rows) {
        $rows | Format-Table PID, Name, Memory, User -AutoSize
    } else {
        Write-Host "  (no processes)" -ForegroundColor DarkGray
    }
}