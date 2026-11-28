#Requires -Version 7.2

[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[A-Za-z0-9_.:\[\]-]+$')]
    [string] $Serial,

    [ValidateSet('Check', 'Apply', 'Rollback')]
    [string] $Action = 'Check',

    [string] $AdbPath = 'adb'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$timeoutMs = 15000
$adb = (Get-Command -Name $AdbPath -CommandType Application | Select-Object -First 1).Path

function Start-AdbProcess([string[]] $Arguments) {
    $info = [System.Diagnostics.ProcessStartInfo]::new($adb)
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    foreach ($argument in (@('-s', $Serial) + $Arguments)) {
        $info.ArgumentList.Add($argument)
    }
    return [System.Diagnostics.Process]::Start($info)
}

function Stop-AdbProcess([System.Diagnostics.Process] $Process) {
    try {
        if (-not $Process.HasExited) { $Process.Kill() }
    }
    finally {
        $Process.Dispose()
    }
}

function Invoke-Adb([string[]] $Arguments, [string] $Operation) {
    $process = Start-AdbProcess $Arguments
    try {
        $output = $process.StandardOutput.ReadToEndAsync()
        $errorOutput = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($timeoutMs) -or -not $output.Wait($timeoutMs) -or -not $errorOutput.Wait($timeoutMs)) {
            throw "$Operation timed out."
        }
        $diagnostics = $errorOutput.Result.Trim()
        if ($Arguments.Count -ge 2 -and $Arguments[0] -ceq 'shell' -and $Arguments[1] -ceq 'cli_shell') {
            # This shell warning does not prevent commands or MTK_KL responses.
            $diagnostics = ($diagnostics -split '\r?\n' | Where-Object {
                $_.Trim() -cne "sh: can't create /proc/sys/kernel/printk: Permission denied"
            }) -join "`n"
        }
        if ($process.ExitCode -ne 0 -or $diagnostics.Trim()) {
            throw "$Operation failed (ADB exit code $($process.ExitCode))."
        }
        return $output.Result.Trim()
    }
    finally {
        Stop-AdbProcess $process
    }
}

function Wait-LogMatch([string] $Pattern, [string] $Operation) {
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    while ($clock.ElapsedMilliseconds -lt $timeoutMs) {
        if ($null -eq $capture.Pending) {
            $capture.Pending = $capture.Process.StandardOutput.ReadLineAsync()
        }
        $remaining = [Math]::Max(0, $timeoutMs - [int] $clock.ElapsedMilliseconds)
        if (-not $capture.Pending.Wait($remaining)) { break }

        $line = $capture.Pending.Result
        $capture.Pending = $null
        if ($null -eq $line) { throw 'The ADB logcat stream closed.' }
        $match = [regex]::Match($line, $Pattern)
        if ($match.Success) { return $match }
    }
    throw "Timed out waiting for $Operation."
}

function Set-ReadBoundary {
    # A unique marker discards buffered lines before each pair of queries.
    $marker = [guid]::NewGuid().ToString('N')
    $null = Invoke-Adb @('shell', 'log', '-t', 'PhilipsArcFix', $marker) 'Log marker'
    $null = Wait-LogMatch "\bPhilipsArcFix\s*:\s*$marker\s*$" 'the log marker'
}

function Read-AudioSample([ValidateSet(1, 3)][int] $WordCount) {
    Set-ReadBoundary
    # The firmware can flush the rr response together with the outsel usage line.
    $null = Invoke-Adb @('shell', 'cli_shell', 'aud.aproc.rr', '0x28a', [string] $WordCount) 'Register read'
    $null = Invoke-Adb @('shell', 'cli_shell', 'aud.uop.ms12.outsel') 'Output selector query'
    $register = Wait-LogMatch '\bMTK_KL\s*:.*\(0x028a\)\s*\|\s*([0-9a-fA-F]{8}(?:[ \t]+[0-9a-fA-F]{8})*)(?=[ \t]*(?:DTV>|$))' 'a fresh 0x28A readback'
    $words = $register.Groups[1].Value -split '[ \t]+'
    if ($words.Count -ne $WordCount) {
        throw "Unexpected 0x28A readback width. Requested $WordCount word(s), received $($words.Count)."
    }

    # Fail if another register or selector response interrupts the expected pair.
    $selector = Wait-LogMatch '\bMTK_KL\s*:.*(?:\bcurrent u4Sel:\s*([0-9]+)\s*$|\(0x028a\)\s*\|)' 'a fresh outsel response'
    if (-not $selector.Groups[1].Success) { throw 'An extra 0x28A row arrived before the selector.' }
    $completion = Wait-LogMatch '\bMTK_KL\s*:.*(?:\bCLI Command Return Value \((-?\d+)\)|\(0x028a\)\s*\||\bcurrent u4Sel:)' 'the outsel completion line'
    if ($completion.Groups[1].Value -cne '-1') { throw 'Unexpected completion after the outsel response.' }

    [pscustomobject] @{
        Register = [Convert]::ToUInt32($words[0], 16)
        Selector = $selector.Groups[1].Value
    }
}

function Read-AudioState {
    # Different row widths distinguish adjacent reads if an old response arrives late.
    $single = Read-AudioSample 1
    $triple = Read-AudioSample 3
    if ($single.Register -ne $triple.Register -or $single.Selector -ne $triple.Selector) {
        throw 'The two 0x28A and outsel samples disagree.'
    }
    return $single
}

$capture = @{ Process = $null; Pending = $null }
$modeAttempted = $false
$writeAttempted = $false
$failure = $null
$result = $null
$mutex = [System.Threading.Mutex]::new($false, 'PhilipsArcDownmixFix')
$locked = $false

try {
    try { $locked = $mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'Another copy of this script is running.' }

    # The tested /60 unit reports the internal /RU set type.
    $properties = [ordered] @{
        'persist.sys.set_type'         = '50PUS7303/RU'
        'ro.product.model'            = 'TPM171E'
        'ro.board.platform'           = 'mt5891'
        'ro.tpvision.product.swversion' = 'TPM171E_R.107.001.143.000'
    }
    foreach ($property in $properties.Keys) {
        $actual = Invoke-Adb @('shell', 'getprop', $property) "Device check for $property"
        if ($actual -cne $properties[$property]) {
            throw "Device check failed for $property. Expected $($properties[$property])."
        }
    }

    $capture.Process = Start-AdbProcess @('logcat', '-T', '1', '-v', 'threadtime', '-s', 'MTK_KL:V', 'PhilipsArcFix:V')
    $null = $capture.Process.StandardError.ReadToEndAsync()
    Set-ReadBoundary
    $modeAttempted = $true
    $null = Invoke-Adb @('shell', 'cli_shell', 'b.scm', '0') 'Entering CLI mode 0'
    $null = Wait-LogMatch '\bMTK_KL\s*:.*Set system cli mode\s*:\s*0\s*$' 'CLI mode 0 confirmation'

    $before = Read-AudioState
    $initialValue = '0x{0:X8}' -f $before.Register
    if ($before.Register -notin @(0x100, 0)) {
        throw "Unknown 0x28A value $initialValue. No register write was attempted."
    }
    if ($Action -eq 'Check') {
        $result = "0x28A = $initialValue, outsel = $($before.Selector)."
    }
    else {
        if ($before.Selector -ne '0') { throw 'Expected outsel = 0 for a register write.' }
        $target = if ($Action -eq 'Apply') { '0x0' } else { '0x100' }
        $expected = if ($Action -eq 'Apply') { 0 } else { 0x100 }
        if ($before.Register -eq $expected) {
            $result = "Already at $initialValue with outsel = 0. No register write was needed."
        }
        else {
            $writeAttempted = $true
            $null = Invoke-Adb @('shell', 'cli_shell', 'aud.aproc.rw', '0x28a', $target) 'Register write'
            $after = Read-AudioState
            if ($after.Register -ne $expected -or $after.Selector -ne '0') {
                throw ('Verification failed. Read 0x28A = 0x{0:X8}, outsel = {1}.' -f $after.Register, $after.Selector)
            }
            $result = "Verified 0x28A $initialValue -> $target with outsel = 0."
        }
    }
}
catch {
    $failure = $_.Exception.Message
}
finally {
    if ($modeAttempted) {
        try {
            # Attempt restoration even if entering mode 0 or the log stream failed.
            $null = Invoke-Adb @('shell', 'cli_shell', 'b.scm', '2') 'Restoring supervisor mode 2'
            $null = Wait-LogMatch '\bMTK_KL\s*:.*Set system cli mode\s*:\s*2\s*$' 'supervisor mode 2 confirmation'
        }
        catch {
            Write-Warning 'Supervisor mode 2 could not be confirmed. Reconnect and follow the README recovery steps.'
            if (-not $failure) { $failure = $_.Exception.Message }
        }
    }
    try {
        if ($null -ne $capture.Process) { Stop-AdbProcess $capture.Process }
    }
    finally {
        if ($locked) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

if ($failure) {
    if ($writeAttempted) {
        Write-Warning 'A register write was attempted. Run Check after recovery before deciding whether to roll back.'
    }
    throw $failure
}
Write-Output "$result Supervisor mode 2 confirmed."
