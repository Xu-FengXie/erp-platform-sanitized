"""Execute recovery orchestration with task, clock and HTTP boundaries isolated."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

import platform_watchdog


ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("powershell.exe")


@unittest.skipUnless(POWERSHELL, "Windows PowerShell is required")
class PlatformWatchdogScriptTests(unittest.TestCase):
    def run_start(self, ports=None, *, system=False, healthy=False, task_age=300,
                  recover=True, task_error=False, scenario=None):
        # Strip only the external HTTP boundary and environment lookups through
        # the PowerShell AST. All production task selection/control flow runs.
        harness = r'''
param($Source, $Sandbox, $PortsJson, $System, $Healthy, $Recover, $TaskError, $ScenarioJson)
$ErrorActionPreference = 'Stop'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw ($parseErrors -join '; ') }
$edits = @($ast.FindAll({param($node)
    ($node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-Endpoint') -or
    ($node -is [System.Management.Automation.Language.AssignmentStatementAst] -and $node.Left.Extent.Text -in @('$Root', '$IsSystemAccount', '$mutex'))
}, $true) | Sort-Object { $_.Extent.StartOffset } -Descending)
$text = [IO.File]::ReadAllText($Source)
foreach ($edit in $edits) {
    $text = $text.Remove($edit.Extent.StartOffset, $edit.Extent.EndOffset - $edit.Extent.StartOffset)
}
$Root = $Sandbox
$IsSystemAccount = $System -eq 'True'
$mutex = [Threading.Mutex]::new($false, ('Local\MaterialCodeSystemStartup-Test-' + [guid]::NewGuid().ToString('N')))
$script:clock = [datetime]'2026-11-19T10:00:00'
$script:actions = [Collections.Generic.List[string]]::new()
$script:started = [Collections.Generic.HashSet[string]]::new()
$script:probes = [Collections.Generic.List[string]]::new()
$script:scenario = $ScenarioJson | ConvertFrom-Json
$script:stoppedAt = $null
$script:killed = $false
$script:processReads = 0
$script:initialClock = $script:clock
function Get-Date { $script:clock }
function Start-Sleep { param($Seconds) $script:clock = $script:clock.AddSeconds($Seconds) }
function Test-Endpoint {
    param($Url)
    $script:probes.Add($Url)
    return ($Healthy -eq 'True' -or ($Recover -eq 'True' -and $script:started.Count -gt 0))
}
function Get-ScheduledTask {
    param($TaskName, $ErrorAction)
    $script:actions.Add("get:$TaskName")
    if ($TaskError -eq 'True') { throw 'task unavailable' }
    $state = 'Running'
    if ($script:scenario.task_state) { $state = $script:scenario.task_state }
    if ($null -ne $script:stoppedAt -and
        ($script:clock - $script:stoppedAt).TotalSeconds -ge [int]$script:scenario.task_stops_after) {
        $state = 'Ready'
    }
    if ($script:started.Count) { $state = 'Running' }
    [pscustomobject]@{ State = $state }
}
function Get-ScheduledTaskInfo {
    param($TaskName)
    $script:actions.Add("info:$TaskName")
    [pscustomobject]@{ LastRunTime = $script:clock.AddSeconds(-[int]$script:scenario.task_age) }
}
function Stop-ScheduledTask {
    param($TaskName)
    $script:actions.Add("stop:$TaskName")
    $script:stoppedAt = $script:clock
}
function Start-ScheduledTask {
    param($TaskName)
    $script:actions.Add("start:$TaskName")
    $script:actions.Add("start-at:$([int]($script:clock - $script:initialClock).TotalSeconds)")
    $script:started.Add($TaskName) | Out-Null
}
function Register-ScheduledTask { throw 'Task registration is forbidden' }
function Set-ScheduledTask { throw 'Task mutation is forbidden' }
function Get-NetTCPConnection {
    param($State, $LocalPort, $OwningProcess, $ErrorAction)
    $connections = @()
    $port = 8766
    if ($script:scenario.port) { $port = [int]$script:scenario.port }
    $oldAlive = $script:scenario.old_listener -and -not $script:killed
    if ($null -ne $script:stoppedAt -and
        ($script:clock - $script:stoppedAt).TotalSeconds -ge [int]$script:scenario.listener_releases_after) {
        $oldAlive = $false
    }
    if ($oldAlive) {
        $connections += [pscustomobject]@{LocalPort=$port; OwningProcess=26612}
        if ($script:scenario.duplicate_listener) {
            $connections += [pscustomobject]@{LocalPort=$port; OwningProcess=26612}
        }
        if ($script:scenario.other_port_same_pid) {
            $connections += [pscustomobject]@{LocalPort=9999; OwningProcess=26612}
        }
    }
    if ($script:started.Count) {
        $listenerId = 54092
        if ($script:scenario.old_pid_after_start) { $listenerId = 26612 }
        $connections += [pscustomobject]@{LocalPort=$port; OwningProcess=$listenerId}
    }
    if ($script:scenario.unselected_listener) {
        $connections += [pscustomobject]@{LocalPort=8765; OwningProcess=12345}
    }
    $connections | Where-Object {
        ($null -eq $LocalPort -or $_.LocalPort -eq $LocalPort) -and
        ($null -eq $OwningProcess -or $_.OwningProcess -eq $OwningProcess)
    }
}
function Get-CimInstance {
    param($ClassName, $Filter, $ErrorAction)
    $processId = [int]([regex]::Match($Filter, '\d+').Value)
    $script:actions.Add("inspect:$processId")
    if ($processId -eq 12345) { throw 'Unselected process must not be inspected' }
    $script:processReads++
    $port = 8766
    if ($script:scenario.port) { $port = [int]$script:scenario.port }
    $command = '"C:\Python\pythonw.exe" "' + (Join-Path $Root 'platform_service.py') + '" --port ' + $port
    if ($script:scenario.command_line) { $command = $script:scenario.command_line }
    $created = [datetime]'2026-11-19T09:00:00'
    if ($processId -eq 54092 -or ($script:scenario.reused_pid -and $script:processReads -gt 1)) {
        $created = $created.AddMinutes(1)
    }
    [pscustomobject]@{ProcessId=$processId; Name='pythonw.exe'; CommandLine=$command; CreationDate=$created}
}
function Stop-Process {
    param($Id, [switch]$Force, $ErrorAction)
    $script:actions.Add("kill:$Id")
    if ($Id -ne 26612) { throw 'Wrong process targeted' }
    if ($script:scenario.kill_failure) { throw 'termination denied' }
    if (-not $script:scenario.kill_ineffective) { $script:killed = $true }
}
$parameters = @{StartupTimeoutSeconds = 30}
if ($PortsJson -ne 'null') { $parameters.Ports = @($PortsJson | ConvertFrom-Json) }
$failure = $null
$messages = @()
try { $messages = @(& ([scriptblock]::Create($text)) @parameters) } catch { $failure = $_.Exception.Message }
[pscustomobject]@{ actions = @($script:actions); probes = @($script:probes); error = $failure; messages = @($messages) } | ConvertTo-Json -Compress
'''
        with tempfile.TemporaryDirectory(prefix="watchdog recovery ") as directory:
            temporary = Path(directory)
            runner = temporary / "run.ps1"
            runner.write_text(harness, encoding="utf-8")
            case = dict(scenario or {})
            case["task_age"] = task_age
            if "command_line" in case:
                case["command_line"] = case["command_line"].replace("<ROOT>", str(temporary))
            result = subprocess.run([
                POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(runner),
                str(ROOT / "start_platform_services.ps1"), str(temporary),
                json.dumps(ports, separators=(",", ":")), str(system), str(healthy),
                str(recover), str(task_error),
                json.dumps(case),
            ], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip())

    def test_explicit_share_port_never_accesses_main_task(self):
        result = self.run_start([8766])
        self.assertIsNone(result["error"])
        self.assertEqual([action for action in result["actions"] if action.startswith(("stop:", "start:"))], [
            "stop:DemoErpShare", "start:DemoErpShare",
        ])
        self.assertTrue(all(url == "http://127.0.0.1:8766/health/live" for url in result["probes"]))

    def test_default_still_checks_both_ports_for_non_system_user(self):
        result = self.run_start(healthy=True)
        self.assertIsNone(result["error"])
        self.assertEqual(set(result["probes"]), {
            "http://127.0.0.1:8765/health/live", "http://127.0.0.1:8766/health/live",
        })
        self.assertEqual(result["actions"], [])

    def test_system_default_never_accesses_main_task(self):
        result = self.run_start(system=True)
        self.assertIsNone(result["error"])
        self.assertTrue(result["actions"])
        self.assertTrue(all("Main" not in action for action in result["actions"]))

    def test_system_explicit_main_port_is_rejected(self):
        result = self.run_start([8765], system=True)
        self.assertIsNotNone(result["error"])
        self.assertEqual(result["actions"], [])

    def test_new_task_is_given_startup_grace(self):
        result = self.run_start([8766], task_age=119, recover=False)
        self.assertIsNotNone(result["error"])
        self.assertFalse(any(action.startswith(("stop:", "start:")) for action in result["actions"]))

    def test_task_old_enough_can_be_restarted(self):
        result = self.run_start([8766], task_age=120)
        self.assertIsNone(result["error"])
        self.assertIn("start:DemoErpShare", result["actions"])

    def test_future_last_run_time_does_not_suppress_recovery(self):
        result = self.run_start([8766], system=True, task_age=-3600, scenario={
            "old_listener": True, "task_stops_after": 2, "listener_releases_after": 3,
        })
        self.assertIsNone(result["error"])
        self.assertIn("stop:DemoErpShare", result["actions"])
        self.assertIn("start:DemoErpShare", result["actions"])
        self.assertFalse(any("Main" in action or action.startswith("kill:") for action in result["actions"]))

    def test_successful_task_request_without_http_does_not_claim_success(self):
        result = self.run_start([8766], recover=False)
        self.assertIsNotNone(result["error"])
        self.assertFalse(any("healthy" in message.lower() for message in result["messages"]))

    def test_task_failure_is_returned_as_error(self):
        result = self.run_start([8766], task_error=True)
        self.assertIn("task unavailable", result["error"])
        self.assertFalse(any(action.startswith("start:") for action in result["actions"]))

    def test_file_invocation_accepts_comma_separated_ports(self):
        # Matches the argument representation Python passes to powershell -File.
        result = self.run_start(["8765,8766"], healthy=True)
        self.assertIsNone(result["error"])
        self.assertEqual(len(result["probes"]), 2)

    def test_invalid_or_empty_ports_never_touch_tasks(self):
        for ports in ([1234], []):
            with self.subTest(ports=ports):
                result = self.run_start(ports)
                self.assertIsNotNone(result["error"])
                self.assertEqual(result["actions"], [])

    def test_async_task_stop_waits_for_old_listener_to_release_before_start(self):
        for port, task_delay, release_delay in ((8766, 2, 3), (8765, 5, 3)):
            with self.subTest(port=port):
                result = self.run_start([port], scenario={
                    "port": port, "old_listener": True, "task_stops_after": task_delay,
                    "listener_releases_after": release_delay,
                })
                self.assertIsNone(result["error"])
                started_at = [int(action.split(":")[1]) for action in result["actions"] if action.startswith("start-at:")]
                self.assertEqual(len(started_at), 1)
                self.assertGreaterEqual(started_at[0], max(task_delay, release_delay))
                self.assertFalse(any(action.startswith("kill:") for action in result["actions"]))

    def test_task_stopped_but_owned_child_lingers_is_killed_before_start(self):
        result = self.run_start([8766], scenario={
            "old_listener": True, "task_stops_after": 0, "listener_releases_after": 999,
            "unselected_listener": True, "duplicate_listener": True,
        })
        self.assertIsNone(result["error"])
        actions = result["actions"]
        self.assertEqual(actions.count("kill:26612"), 1)
        self.assertLess(actions.index("stop:DemoErpShare"), actions.index("kill:26612"))
        self.assertLess(actions.index("kill:26612"), actions.index("start:DemoErpShare"))
        self.assertNotIn("inspect:12345", actions)

    def test_ready_task_with_orphan_listener_is_cleared_before_start(self):
        result = self.run_start([8766], scenario={
            "task_state": "Ready", "old_listener": True, "listener_releases_after": 999,
        })
        self.assertIsNone(result["error"])
        self.assertIn("kill:26612", result["actions"])

    def test_unowned_or_wrong_port_commands_are_never_killed_or_started_over(self):
        commands = (
            '"C:\\Python\\pythonw.exe" "C:\\other\\platform_service.py" --port 8766',
            '"C:\\Python\\pythonw.exe" "<ROOT>\\platform_service.py" --port 8765',
            '"C:\\Python\\pythonw.exe" "<ROOT>\\platform_service.py.bak" --port 8766',
            '"C:\\Tools\\other.exe" "<ROOT>\\platform_service.py" --port 8766',
            '"C:\\Python\\pythonw.exe" -c "<ROOT>\\platform_service.py" --port 8766',
            '"C:\\Python\\pythonw.exe" "<ROOT>\\platform_service.py" --port 8766 --port 8765',
        )
        for command in commands:
            with self.subTest(command=command):
                result = self.run_start([8766], scenario={
                    "old_listener": True, "listener_releases_after": 999, "command_line": command,
                })
                self.assertIsNotNone(result["error"])
                self.assertFalse(any(action.startswith(("kill:", "start:")) for action in result["actions"]))

    def test_process_listening_on_another_port_is_not_killed(self):
        result = self.run_start([8766], scenario={
            "old_listener": True, "listener_releases_after": 999, "other_port_same_pid": True,
        })
        self.assertIsNotNone(result["error"])
        self.assertFalse(any(action.startswith(("kill:", "start:")) for action in result["actions"]))

    def test_reused_pid_is_not_killed(self):
        result = self.run_start([8766], scenario={
            "old_listener": True, "listener_releases_after": 999, "reused_pid": True,
        })
        self.assertIsNotNone(result["error"])
        self.assertFalse(any(action.startswith(("kill:", "start:")) for action in result["actions"]))

    def test_stop_task_still_running_never_starts_a_second_instance(self):
        result = self.run_start([8766], scenario={"task_stops_after": 999})
        self.assertIsNotNone(result["error"])
        self.assertFalse(any(action.startswith("start:") for action in result["actions"]))

    def test_failed_or_ineffective_kill_never_starts_or_claims_success(self):
        for failure in ("kill_failure", "kill_ineffective"):
            with self.subTest(failure=failure):
                result = self.run_start([8766], scenario={
                    "old_listener": True, "listener_releases_after": 999, failure: True,
                })
                self.assertIsNotNone(result["error"])
                self.assertIn("kill:26612", result["actions"])
                self.assertFalse(any(action.startswith("start:") for action in result["actions"]))

    def test_old_listener_health_after_task_start_is_not_fresh_recovery(self):
        result = self.run_start([8766], scenario={
            "old_listener": True, "listener_releases_after": 0, "old_pid_after_start": True,
        })
        self.assertIsNotNone(result["error"])
        self.assertFalse(any("ports are live" in message for message in result["messages"]))

    def test_system_main_guard_prevents_listener_inspection_and_kill(self):
        result = self.run_start([8765], system=True, scenario={
            "port": 8765, "old_listener": True, "listener_releases_after": 999,
        })
        self.assertIsNotNone(result["error"])
        self.assertEqual(result["actions"], [])

    def test_watch_wrapper_delegates_selected_ports_without_killing_processes(self):
        harness = r'''
param($Source, $Sandbox, $ExitCode)
$ErrorActionPreference = 'Stop'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw ($parseErrors -join '; ') }
$text = [IO.File]::ReadAllText($Source)
$edits = @($ast.FindAll({param($node)
    $node -is [System.Management.Automation.Language.AssignmentStatementAst] -and
    $node.Left.Extent.Text -in @('$Root', '$PythonPath')
}, $true) | Sort-Object { $_.Extent.StartOffset } -Descending)
foreach ($edit in $edits) {
    $text = $text.Remove($edit.Extent.StartOffset, $edit.Extent.EndOffset - $edit.Extent.StartOffset)
}
$Root = $Sandbox
$PythonPath = Join-Path $Sandbox 'fake-python.ps1'
$global:FakeExitCode = [int]$ExitCode
function Stop-Process { throw 'Direct process termination is forbidden' }
function Get-NetTCPConnection { throw 'Production listener enumeration is forbidden' }
function Invoke-WebRequest { throw 'The wrapper must delegate HTTP probing to Python' }
& ([scriptblock]::Create($text)) -Ports 8766 -Once
'''
        shim = r'''
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
ConvertTo-Json -InputObject @($Arguments) -Compress | Set-Content (Join-Path $PSScriptRoot 'calls.json')
$global:LASTEXITCODE = $global:FakeExitCode
'''
        for exit_code in (0, 1):
            with self.subTest(exit_code=exit_code), tempfile.TemporaryDirectory() as directory:
                temporary = Path(directory)
                (temporary / "run.ps1").write_text(harness, encoding="utf-8")
                (temporary / "fake-python.ps1").write_text(shim, encoding="utf-8")
                result = subprocess.run([
                    POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(temporary / "run.ps1"),
                    str(ROOT / "watch_platform_services.ps1"), str(temporary), str(exit_code),
                ], capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads((temporary / "calls.json").read_text(encoding="utf-8-sig")), [
                    str(temporary / "platform_watchdog.py"), "--ports", "8766",
                ])
                log = temporary / "logs" / "platform-watchdog.log"
                if exit_code:
                    self.assertIn("exited with code 1", log.read_text(encoding="utf-8-sig"))
                else:
                    self.assertFalse(log.exists())


class LoopbackHealthProbeTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        requests = self.requests

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append(self.path)
                scenario = self.path.split("/")[1]
                body = {
                    "good": b'{"status":"ok","uptime_seconds":10}',
                    "wrong": b'{"status":"ready"}',
                    "html": b'<html>login</html>',
                    "negative": b'{"status":"ok","uptime_seconds":-1}',
                    "boolean": b'{"status":"ok","uptime_seconds":true}',
                }.get(scenario, b'{}')
                self.send_response(302 if scenario == "redirect" else 503 if scenario == "unready" else 200)
                if scenario == "redirect":
                    self.send_header("Location", "/good/health/live")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def url(self, scenario):
        return f"http://127.0.0.1:{self.server.server_port}/{scenario}/health/live"

    def test_python_probes_validate_json_and_never_follow_redirects(self):
        for scenario in ("good", "wrong", "html", "negative", "boolean", "unready", "redirect"):
            with self.subTest(scenario=scenario):
                self.assertEqual(platform_watchdog.endpoint_is_healthy(self.url(scenario)), scenario == "good")
        self.assertEqual(len(self.requests), 7)

    @unittest.skipUnless(POWERSHELL, "Windows PowerShell is required")
    def test_powershell_probes_validate_json_and_never_follow_redirects(self):
        harness = r'''
param($Source, $BaseUrl)
$ErrorActionPreference = 'Stop'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$tokens, [ref]$parseErrors)
$function = $ast.Find({param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-Endpoint'
}, $true)
. ([scriptblock]::Create($function.Extent.Text))
[Net.WebRequest]::DefaultWebProxy = [Net.WebProxy]::new('http://127.0.0.1:1')
$results = @('good', 'wrong', 'html', 'negative', 'boolean', 'unready', 'redirect') | ForEach-Object {
    Test-Endpoint "$BaseUrl/$_/health/live"
}
ConvertTo-Json -InputObject @($results) -Compress
'''
        with tempfile.TemporaryDirectory() as directory:
            runner = Path(directory) / "probe.ps1"
            runner.write_text(harness, encoding="utf-8")
            result = subprocess.run([
                POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(runner),
                str(ROOT / "start_platform_services.ps1"), f"http://127.0.0.1:{self.server.server_port}",
            ], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [True, False, False, False, False, False, False])
        self.assertEqual(len(self.requests), 7)


if __name__ == "__main__":
    unittest.main()
