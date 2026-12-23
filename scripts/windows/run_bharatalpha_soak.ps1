<#
.SYNOPSIS
    BharatAlpha Unattended Long-Only Forward Paper-Trading Session Wrapper (Windows).

.DESCRIPTION
    Safely runs a single NSE forward paper-trading session on Windows (e.g., Lenovo Yoga 7i Gen 10):
      1. Prevents Windows sleep cleanly via reversible SetThreadExecutionState
         (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) and ALWAYS restores normal sleep in `finally`.
      2. Checks NSE trading day & Asia/Kolkata (IST) clock directly via Python `zoneinfo`
         (never hard-codes Melbourne UTC+10/+11 offsets so AEDT/AEST DST changes never shift NSE times).
      3. Loads broker read-only credentials from Windows DPAPI encrypted XML or User env vars
         into process-only environment variables without ever printing or logging secrets.
      4. Runs `scripts/run_live_paper_session.py --preflight-only` first and aborts on non-zero exit.
      5. Runs `scripts/run_live_paper_session.py --autonomous-long-only --lock-file ...`.
      6. Runs `scripts/evaluate_forward_paper_soak.py` post-session to refresh evidence reports.

    HARD SAFETY INVARIANTS:
      - Strictly READ-ONLY market data (`LIVE_TRADING_ENABLED=False`, `READ_ONLY_MODE=True`).
      - Standing long-only permission scope; zero real-money or broker order placement.
#>

[CmdletBinding()]
param(
    [Parameter()]
    [string]$RepoRoot = "",

    [Parameter()]
    [ValidateSet("zerodha", "angel_one", "upstox")]
    [string]$Provider = "zerodha",

    [Parameter()]
    [string[]]$Symbols = @("RELIANCE", "TCS", "ITC"),

    [Parameter()]
    [string]$TokenMapPath = "",

    [Parameter()]
    [ValidateSet("BALANCED_ALL", "ORB_BREAKOUT", "SUPERTREND_ADX", "LIQUIDITY_REVERSAL")]
    [string]$Profile = "ORB_BREAKOUT",

    [Parameter()]
    [double]$Capital = 50000.0,

    [Parameter()]
    [string]$SoakRoot = "",

    [Parameter()]
    [string]$PythonExe = "",

    [Parameter()]
    [string]$LockFile = "",

    [Parameter()]
    [string]$SecretsXmlPath = (Join-Path $env:LOCALAPPDATA "BharatAlpha\secrets.xml"),

    [Parameter()]
    [string]$MlModel = "",

    [Parameter()]
    [string]$CandidateMlModel = "models\setup_scorer_5m_candidate.json",

    [Parameter()]
    [Nullable[double]]$MinMlProb = $null,

    [Parameter()]
    [switch]$RequirePreOpenWindow,

    [Parameter()]
    [switch]$ObservationOnly,

    [Parameter()]
    [switch]$AllowShortUntil1400,

    [Parameter()]
    [switch]$EnableExplorationAgent,

    [Parameter()]
    [int]$ExplorationMaxEntries = 6,

    [Parameter()]
    [double]$ExplorationSizeScale = 0.5,

    [Parameter()]
    [double]$ExplorationMinMlProb = 0.30,

    [Parameter()]
    [switch]$DryRun,

    [Parameter()]
    [switch]$SkipPostEval,

    [Parameter()]
    [switch]$EnableGitStatusSync,

    [Parameter()]
    [string]$TelemetryBranch = "telemetry/yoga7i-status",

    [Parameter()]
    [int]$StatusIntervalMinutes = 30,

    [Parameter()]
    [string]$JobName = "BharatAlpha-ForwardPaperSoak-LongOnly"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Resolve RepoRoot and default PythonExe after param() so Windows PowerShell 5.1 ($PSScriptRoot) works reliably
if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) {
        $PythonExe = $venvPython
    }
    else {
        $PythonExe = "python"
    }
}

# Enforce all four paper-only / read-only environment invariants in this process
[Environment]::SetEnvironmentVariable("TRADING_MODE", "PAPER", "Process")
[Environment]::SetEnvironmentVariable("LIVE_ORDERS_ENABLED", "false", "Process")
[Environment]::SetEnvironmentVariable("LIVE_TRADING_ENABLED", "false", "Process")
[Environment]::SetEnvironmentVariable("READ_ONLY_MODE", "true", "Process")

$script:CurrentLogFile = $null
$script:HeartbeatProc = $null
$script:TerminalStatusPublished = $false
$script:StartedAtIst = $null
$script:IstDate = $null
$script:SessionDir = $null
$script:PreflightJsonPath = $null
$script:StatusScript = Join-Path $RepoRoot "scripts\publish_soak_status.py"

# Normalize $Symbols so both PowerShell array syntax and comma-separated CLI strings (-Symbols RELIANCE,TCS,ITC) work identically
$Symbols = @(
    $Symbols |
    ForEach-Object { $_ -split '[,\s]+' } |
    Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
    ForEach-Object { $_.Trim().ToUpper() }
)
$script:SymbolsCsv = ($Symbols -join ",")

# ---------------------------------------------------------------------------
# 1. Reversible Sleep Prevention via Win32 SetThreadExecutionState
# ---------------------------------------------------------------------------
$sleepGuardCode = @"
using System;
using System.Runtime.InteropServices;

public static class BharatAlphaSleepGuard
{
    public const uint ES_CONTINUOUS      = 0x80000000;
    public const uint ES_SYSTEM_REQUIRED = 0x00000001;

    [DllImport("kernel32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    public static extern uint SetThreadExecutionState(uint esFlags);
}
"@

if (-not ("BharatAlphaSleepGuard" -as [type])) {
    Add-Type -TypeDefinition $sleepGuardCode -Language CSharp
}

if ([string]::IsNullOrWhiteSpace($SoakRoot)) {
    $SoakRoot = Join-Path $RepoRoot "data\forward_soak"
}
if ([string]::IsNullOrWhiteSpace($LockFile)) {
    $LockFile = Join-Path $SoakRoot "bharatalpha_soak.lock"
}
if ([string]::IsNullOrWhiteSpace($TokenMapPath)) {
    $TokenMapPath = Join-Path $RepoRoot "config\token_map.json"
}

$LogsDir = Join-Path $SoakRoot "logs"
New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null

function Write-SoakLog {
    param([string]$Message, [string]$Level = "INFO")
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz")
    $line = "[$ts] [$Level] $Message"
    Write-Output $line
    if ($script:CurrentLogFile) {
        Add-Content -Path $script:CurrentLogFile -Value $line -Encoding UTF8
    }
}

function Invoke-PythonLogged {
    param(
        [string[]]$Arguments,
        [string]$Level = "SESSION"
    )
    # In Windows PowerShell 5.1, $ErrorActionPreference='Stop' turns any native stderr line
    # redirected via 2>&1 (e.g. Python logging) into a terminating NativeCommandError.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $PythonExe @Arguments 2>&1 | ForEach-Object {
            if ($_ -is [System.Management.Automation.ErrorRecord]) {
                $null = Write-SoakLog $_.ToString() $Level
            }
            else {
                $null = Write-SoakLog ([string]$_) $Level
            }
        }
        return [int]$LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
}

function Publish-SoakStatus {
    param(
        [string]$Phase,
        [Nullable[int]]$ExitCode = $null,
        [string]$Note = ""
    )
    if (-not (Test-Path -LiteralPath $script:StatusScript)) { return }
    if ([string]::IsNullOrWhiteSpace($script:IstDate)) { return }

    try {
        $statusArgs = @(
            $script:StatusScript,
            "--repo-root", $RepoRoot,
            "--branch", $TelemetryBranch,
            "--job-name", $JobName,
            "--session-date", $script:IstDate,
            "--phase", $Phase,
            "--provider", $Provider,
            "--profile", $Profile,
            "--symbols", $script:SymbolsCsv,
            "--capital", ([string]$Capital),
            "--soak-root", $SoakRoot,
            "--pid", ([string]$PID),
            "--wrapper-pid", ([string]$PID),
            "--best-effort"
        )
        if ($EnableGitStatusSync) {
            $statusArgs += "--push"
        }
        else {
            $statusArgs += "--local-only"
        }
        if ($script:SessionDir) { $statusArgs += @("--session-dir", $script:SessionDir) }
        if (-not [string]::IsNullOrWhiteSpace($MlModel)) { $statusArgs += @("--ml-model", $MlModel) }
        if ($script:CurrentLogFile) { $statusArgs += @("--log-file", $script:CurrentLogFile) }
        if ($script:PreflightJsonPath -and (Test-Path -LiteralPath $script:PreflightJsonPath)) {
            $statusArgs += @("--preflight-json", $script:PreflightJsonPath)
        }
        if ($script:StartedAtIst) { $statusArgs += @("--started-at-ist", $script:StartedAtIst) }
        if ($null -ne $ExitCode) { $statusArgs += @("--exit-code", ([string]$ExitCode)) }
        if (-not [string]::IsNullOrWhiteSpace($Note)) { $statusArgs += @("--note", $Note) }
        if ($ObservationOnly) { $statusArgs += "--observation-only" }
        if ($DryRun) { $statusArgs += "--dry-run" }

        $out = @(& $PythonExe @statusArgs 2>&1 | ForEach-Object { [string]$_ })
        $modeLabel = if ($EnableGitStatusSync) { "local+$TelemetryBranch" } else { "local-only" }
        Write-SoakLog ("Status report [$Phase -> $modeLabel]: " + ($out -join " ")) "STATUS"
    }
    catch {
        Write-SoakLog "Status report warning [$Phase]: $($_.Exception.Message)" "WARN"
    }
}

function Start-SoakStatusHeartbeat {
    if ($StatusIntervalMinutes -le 0) { return }
    if (-not (Test-Path -LiteralPath $script:StatusScript)) { return }

    try {
        $loopSeconds = $StatusIntervalMinutes * 60
        $argList = @(
            "`"$($script:StatusScript)`"",
            "--repo-root", "`"$RepoRoot`"",
            "--branch", "`"$TelemetryBranch`"",
            "--job-name", "`"$JobName`"",
            "--session-date", "`"$($script:IstDate)`"",
            "--phase", "RUNNING",
            "--provider", "`"$Provider`"",
            "--profile", "`"$Profile`"",
            "--symbols", "`"$($script:SymbolsCsv)`"",
            "--capital", ([string]$Capital),
            "--soak-root", "`"$SoakRoot`"",
            "--session-dir", "`"$($script:SessionDir)`"",
            "--log-file", "`"$($script:CurrentLogFile)`"",
            "--pid", ([string]$PID),
            "--wrapper-pid", ([string]$PID),
            "--watch-pid", ([string]$PID),
            "--loop-seconds", ([string]$loopSeconds),
            "--note", "`"Periodic $StatusIntervalMinutes-minute local status heartbeat`"",
            "--best-effort"
        )
        if ($EnableGitStatusSync) {
            $argList += "--push"
        }
        else {
            $argList += "--local-only"
        }
        if (-not [string]::IsNullOrWhiteSpace($MlModel)) {
            $argList += @("--ml-model", "`"$MlModel`"")
        }
        if ($script:PreflightJsonPath) {
            $argList += @("--preflight-json", "`"$($script:PreflightJsonPath)`"")
        }
        if ($script:StartedAtIst) {
            $argList += @("--started-at-ist", "`"$($script:StartedAtIst)`"")
        }
        if ($ObservationOnly) { $argList += "--observation-only" }

        $script:HeartbeatProc = Start-Process -FilePath $PythonExe -ArgumentList ($argList -join " ") -NoNewWindow -PassThru
        $modeLabel = if ($EnableGitStatusSync) { "local+$TelemetryBranch" } else { "local-only" }
        Write-SoakLog "Started background $StatusIntervalMinutes-min status monitor (PID=$($script:HeartbeatProc.Id), mode=$modeLabel)." "STATUS"
    }
    catch {
        Write-SoakLog "Failed to start background status monitor: $($_.Exception.Message)" "WARN"
    }
}

function Stop-SoakStatusHeartbeat {
    if ($null -ne $script:HeartbeatProc) {
        try {
            if (-not $script:HeartbeatProc.HasExited) {
                Stop-Process -Id $script:HeartbeatProc.Id -Force -ErrorAction SilentlyContinue
            }
        }
        catch {
            # Best-effort cleanup
        }
        finally {
            $script:HeartbeatProc = $null
        }
    }
}

function Import-BharatAlphaSecrets {
    param([string]$XmlPath)
    if (Test-Path -LiteralPath $XmlPath) {
        $secureDict = Import-Clixml -Path $XmlPath
        if ($secureDict -is [hashtable]) {
            foreach ($key in $secureDict.Keys) {
                $val = $secureDict[$key]
                if ($val -is [System.Security.SecureString]) {
                    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($val)
                    try {
                        $plain = [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
                        [Environment]::SetEnvironmentVariable($key, $plain, "Process")
                    }
                    finally {
                        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
                    }
                }
            }
            Write-SoakLog "Loaded encrypted DPAPI broker credentials into process environment (values redacted)."
        }
    }
    else {
        Write-SoakLog "No DPAPI secrets.xml at '$XmlPath'; relying on existing User/Process environment variables."
    }
}

$sleepAcquired = $false
try {
    # Acquire reversible sleep-prevention flag (system stays awake; display may dim normally)
    $prevState = [BharatAlphaSleepGuard]::SetThreadExecutionState(
        [BharatAlphaSleepGuard]::ES_CONTINUOUS -bor [BharatAlphaSleepGuard]::ES_SYSTEM_REQUIRED
    )
    if ($prevState -ne 0) {
        $sleepAcquired = $true
    }

    # -----------------------------------------------------------------------
    # 2. Check NSE Trading Day & Asia/Kolkata Clock via Python zoneinfo
    # -----------------------------------------------------------------------
    $pyCalendarCheck = @"
import json, sys
from datetime import datetime, time
from pathlib import Path
sys.path.insert(0, str(Path(r'$RepoRoot')))
from trader.config import IST_TZ, is_nse_trading_day

now_ist = datetime.now(IST_TZ)
today = now_ist.date()
trading_day = is_nse_trading_day(today)
in_preopen_window = time(8, 30) <= now_ist.time() <= time(9, 25)
print(json.dumps({
    'ist_now': now_ist.isoformat(),
    'ist_date': today.isoformat(),
    'is_nse_trading_day': trading_day,
    'in_preopen_window': in_preopen_window
}))
"@

    $calJsonRaw = $pyCalendarCheck | & $PythonExe -
    if ($LASTEXITCODE -ne 0) {
        throw "Python Asia/Kolkata calendar check failed (exit code $LASTEXITCODE)."
    }
    $calInfo = $calJsonRaw | ConvertFrom-Json
    $istDate = [string]$calInfo.ist_date
    $script:IstDate = $istDate
    $script:StartedAtIst = [string]$calInfo.ist_now
    $script:CurrentLogFile = Join-Path $LogsDir ("soak_{0}.log" -f $istDate)

    Write-SoakLog "BharatAlpha Forward Soak Wrapper started. IST=$($calInfo.ist_now) Date=$istDate Provider=$Provider Profile=$Profile ObservationOnly=$ObservationOnly"
    if ($sleepAcquired) {
        Write-SoakLog "Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED)."
    }

    if (-not $calInfo.is_nse_trading_day -and -not $DryRun) {
        Write-SoakLog "IST date $istDate is NOT an NSE trading day (weekend or official NSE holiday). Exiting cleanly."
        exit 0
    }

    if ($RequirePreOpenWindow -and -not $calInfo.in_preopen_window -and -not $DryRun) {
        Write-SoakLog "Current IST time ($($calInfo.ist_now)) is outside the 08:30-09:25 IST launch window (DST-safe dual-trigger guard). Exiting cleanly."
        exit 0
    }

    # -----------------------------------------------------------------------
    # 3. Load Secrets Safely (Zero Echoing)
    # -----------------------------------------------------------------------
    Import-BharatAlphaSecrets -XmlPath $SecretsXmlPath

    $sessionDir = Join-Path $SoakRoot $istDate
    New-Item -ItemType Directory -Path $sessionDir -Force | Out-Null
    $script:SessionDir = $sessionDir
    $script:PreflightJsonPath = Join-Path $sessionDir "preflight_latest.json"

    Publish-SoakStatus -Phase "STARTING" -Note "Wrapper initialized; starting Stage A preflight"

    $runnerScript = Join-Path $RepoRoot "scripts\run_live_paper_session.py"
    $evalScript   = Join-Path $RepoRoot "scripts\evaluate_forward_paper_soak.py"

    # Build common runner arguments (never pass credentials on the CLI)
    $baseArgs = @(
        $runnerScript,
        "--provider", $Provider,
        "--symbols"
    ) + $Symbols
    if ($Provider -ne "upstox" -or (Test-Path -LiteralPath $TokenMapPath)) {
        $baseArgs += @("--token-map", $TokenMapPath)
    }
    $baseArgs += @(
        "--profile", $Profile,
        "--capital", ([string]$Capital),
        "--output-dir", $sessionDir,
        "--lock-file", $LockFile
    )

    if (-not [string]::IsNullOrWhiteSpace($MlModel)) {
        $baseArgs += @("--ml-model", $MlModel)
    }
    if (-not [string]::IsNullOrWhiteSpace($CandidateMlModel)) {
        $resolvedCandModel = if ([System.IO.Path]::IsPathRooted($CandidateMlModel)) {
            $CandidateMlModel
        } else {
            Join-Path $RepoRoot $CandidateMlModel
        }
        if (Test-Path -LiteralPath $resolvedCandModel) {
            $baseArgs += @("--candidate-ml-model-path", $resolvedCandModel)
        }
    }
    if ($null -ne $MinMlProb) {
        $baseArgs += @("--min-ml-prob", ([string]$MinMlProb))
    }
    if ($EnableExplorationAgent -and -not $ObservationOnly) {
        $baseArgs += @(
            "--enable-exploration-agent",
            "--exploration-max-entries", ([string]$ExplorationMaxEntries),
            "--exploration-size-scale", ([string]$ExplorationSizeScale),
            "--exploration-min-ml-prob", ([string]$ExplorationMinMlProb)
        )
    }

    # -----------------------------------------------------------------------
    # 4. Stage A: Mandatory Preflight Check (Abort if Non-Zero)
    # -----------------------------------------------------------------------
    Write-SoakLog "Running Stage A preflight check (--preflight-only)..."
    $preflightArgs = $baseArgs + @("--preflight-only")
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $rawPreflightLines = @(& $PythonExe @preflightArgs 2>&1 | ForEach-Object { [string]$_ })
        $preflightExit = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
    foreach ($line in $rawPreflightLines) {
        Write-SoakLog $line "PREFLIGHT"
    }
    try {
        ($rawPreflightLines -join "`n") | Set-Content -Path $script:PreflightJsonPath -Encoding UTF8
    }
    catch {
        # Best-effort preflight snapshot save
    }
    if ($preflightExit -ne 0) {
        $dryRunWeekendOnly = $false
        if ($DryRun -and -not $calInfo.is_nse_trading_day) {
            try {
                $pfObj = ($rawPreflightLines -join "`n") | ConvertFrom-Json
                $reasons = @($pfObj.failure_reasons)
                if ($reasons.Count -eq 1 -and $reasons[0] -eq "PREFLIGHT_FAILED:nse_trading_day") {
                    $dryRunWeekendOnly = $true
                }
            }
            catch {
                $dryRunWeekendOnly = $false
            }
        }
        if ($dryRunWeekendOnly) {
            Write-SoakLog "Stage A preflight: all non-calendar checks PASSED; only nse_trading_day=false on weekend/holiday ($istDate). Continuing to --dry-run." "WARN"
        }
        else {
            Write-SoakLog "Preflight FAILED with exit code $preflightExit. Aborting session (fail-closed)." "ERROR"
            Publish-SoakStatus -Phase "PREFLIGHT_FAIL" -ExitCode $preflightExit -Note "Stage A preflight failed; aborted fail-closed"
            $script:TerminalStatusPublished = $true
            exit $preflightExit
        }
    }
    else {
        Write-SoakLog "Stage A preflight PASSED."
        Publish-SoakStatus -Phase "PREFLIGHT_PASS" -Note "Stage A preflight passed"
    }

    # -----------------------------------------------------------------------
    # 5. Stage B-E: Dry-Run, Observation-Only Soak, OR Autonomous Long-Only
    # -----------------------------------------------------------------------
    if ($DryRun) {
        Write-SoakLog "Running --dry-run validation..."
        $dryArgs = $baseArgs + @("--dry-run")
        $dryExit = Invoke-PythonLogged -Arguments $dryArgs -Level "DRYRUN"
        Write-SoakLog "Dry-run finished with exit code $dryExit."
        $dryPhase = if ($dryExit -eq 0) { "DRY_RUN_OK" } else { "DRY_RUN_FAILED" }
        Publish-SoakStatus -Phase $dryPhase -ExitCode $dryExit -Note "Dry-run validation finished"
        $script:TerminalStatusPublished = $true
        exit $dryExit
    }

    Start-SoakStatusHeartbeat

    if ($ObservationOnly) {
        Write-SoakLog "Launching observation-only live-feed soak (--observation-only; NO_NEW_ENTRIES held throughout)..."
        $liveArgs = $baseArgs + @("--observation-only")
    }
    elseif ($AllowShortUntil1400) {
        Write-SoakLog "Launching autonomous paper session (LONG 09:30-14:45 IST, SHORT 09:30-14:00 IST)..."
        $liveArgs = $baseArgs + @("--autonomous-long-only", "--allow-short-until-1400")
    }
    else {
        Write-SoakLog "Launching autonomous long-only forward paper session (--autonomous-long-only)..."
        $liveArgs = $baseArgs + @("--autonomous-long-only")
    }
    $sessionExit = Invoke-PythonLogged -Arguments $liveArgs -Level "SESSION"
    Write-SoakLog "Live paper session exited with code $sessionExit."

    # -----------------------------------------------------------------------
    # 6. Post-Session Forward Soak Evidence Evaluator
    # -----------------------------------------------------------------------
    if (-not $SkipPostEval) {
        Write-SoakLog "Running post-session forward evidence evaluator..."
        $evalExit = Invoke-PythonLogged -Arguments @($evalScript, "--soak-dir", $SoakRoot, "--output-dir", $SoakRoot) -Level "EVAL"
        Write-SoakLog "Post-session evaluator exited with code $evalExit."

        $learnScript = Join-Path $RepoRoot "scripts\run_post_session_learning.py"
        if (Test-Path -LiteralPath $learnScript) {
            Write-SoakLog "Running post-session AI/ML learning & outcome ledger update..."
            $learnExit = Invoke-PythonLogged -Arguments @($learnScript, "--soak-dir", $SoakRoot, "--output-dir", $SoakRoot) -Level "LEARN"
            Write-SoakLog "Post-session AI/ML learning exited with code $learnExit."
        }
    }

    Stop-SoakStatusHeartbeat
    $finalPhase = if ($sessionExit -eq 0) { "COMPLETED" } else { "FAILED" }
    Publish-SoakStatus -Phase $finalPhase -ExitCode $sessionExit -Note "Session finished (exit=$sessionExit)"
    $script:TerminalStatusPublished = $true

    exit $sessionExit
}
finally {
    Stop-SoakStatusHeartbeat
    if (-not $script:TerminalStatusPublished -and $script:SessionDir) {
        Publish-SoakStatus -Phase "FAILED" -ExitCode 1 -Note "Wrapper exited unexpectedly before terminal status"
    }
    if ($sleepAcquired) {
        # ALWAYS restore normal Windows sleep policy on exit or error
        [void][BharatAlphaSleepGuard]::SetThreadExecutionState([BharatAlphaSleepGuard]::ES_CONTINUOUS)
        if ($script:CurrentLogFile) {
            Write-SoakLog "Restored normal Windows sleep state (ES_CONTINUOUS)."
        }
    }
}
