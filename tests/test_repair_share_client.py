"""Run the client repair in PowerShell with all system boundaries isolated."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("powershell.exe")
BEGIN = b"# MATERIAL PLATFORM HOST BEGIN"
END = b"# MATERIAL PLATFORM HOST END"
ORIGINAL = (
    b"# retained comment \xe9\r\n"
    b"127.0.0.1 localhost\r\n"
    b"198.51.100.4 materials.demo.invalid alias-a alias-b # keep inline\r\n"
    b"198.51.100.5 materials.demo.invalid # keep comment-only\r\n"
)


HARNESS = r'''
param($Source, $Sandbox, $Scenario)
$ErrorActionPreference = 'Stop'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw ($parseErrors -join '; ') }
$text = [IO.File]::ReadAllText($Source)
$assignments = @{
    '$hostsFile' = '$hostsFile = Join-Path $Sandbox "hosts"'
    '$backupRoot' = '$backupRoot = Join-Path $Sandbox "backups"'
    '$principal' = '$principal = $null'
    '$resolved' = if ($Scenario -eq 'dns_failure') { '$resolved = @("192.0.2.11")' } else { '$resolved = @("192.0.2.10")' }
}
$edits = @($ast.FindAll({param($node)
    $node -is [System.Management.Automation.Language.AssignmentStatementAst] -and
    $assignments.ContainsKey($node.Left.Extent.Text)
}, $true))
foreach ($name in $assignments.Keys) {
    if (@($edits | Where-Object { $_.Left.Extent.Text -eq $name }).Count -ne 1) {
        throw "The isolation boundary is missing or ambiguous: $name"
    }
}
$guards = @($ast.EndBlock.Statements | Where-Object {
    $_ -is [System.Management.Automation.Language.IfStatementAst] -and
    ($_.Extent.Text.Contains('$env:COMPUTERNAME -ieq') -or $_.Extent.Text.Contains('$principal.IsInRole'))
})
if ($guards.Count -ne 2) { throw 'Expected both device and elevation guards before isolating the script.' }
$edits += $guards
foreach ($edit in @($edits | Sort-Object { $_.Extent.StartOffset } -Descending)) {
    $replacement = if ($edit -is [System.Management.Automation.Language.AssignmentStatementAst]) {
        $assignments[$edit.Left.Extent.Text]
    } else { '' }
    $text = $text.Remove($edit.Extent.StartOffset, $edit.Extent.EndOffset - $edit.Extent.StartOffset).Insert($edit.Extent.StartOffset, $replacement)
}
$safeScript = Join-Path $Sandbox 'isolated-repair.ps1'
[IO.File]::WriteAllText($safeScript, $text, [Text.UTF8Encoding]::new($true))
$script:dnsClears = 0
function Clear-DnsClientCache { $script:dnsClears++ }
function Start-Process { throw 'Real process elevation is forbidden in this test.' }
function curl.exe {
    $global:LASTEXITCODE = 0
    if ($Scenario -eq 'http_failure') { '503' } else { '200' }
}
$failure = $null
$restoreFailure = $null
try { $null = & $safeScript -ServerIPv4 '192.0.2.10' } catch { $failure = $_.Exception.Message }
if ($Scenario -in @('restore', 'changed_after_repair', 'tampered_backup')) {
    $backup = @(Get-ChildItem -LiteralPath (Join-Path $Sandbox 'backups') -Directory)[0]
    if ($Scenario -eq 'changed_after_repair') {
        [IO.File]::AppendAllText((Join-Path $Sandbox 'hosts'), "198.51.100.7 later-alias`r`n")
    } elseif ($Scenario -eq 'tampered_backup') {
        [IO.File]::AppendAllText((Join-Path $backup.FullName 'hosts.before'), 'tampered')
    }
    try { $null = & $safeScript -RestoreBackup $backup.FullName } catch { $restoreFailure = $_.Exception.Message }
}
[pscustomobject]@{ error=$failure; restore_error=$restoreFailure; dns_clears=$script:dnsClears } | ConvertTo-Json -Compress
'''


@unittest.skipUnless(POWERSHELL, "Windows PowerShell is required")
class RepairShareClientTests(unittest.TestCase):
    def run_repair(self, original=ORIGINAL, scenario="success"):
        with tempfile.TemporaryDirectory() as directory:
            sandbox = Path(directory)
            hosts = sandbox / "hosts"
            hosts.write_bytes(original)
            runner = sandbox / "run.ps1"
            runner.write_text(HARNESS, encoding="utf-8-sig")
            result = subprocess.run(
                [
                    POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(runner),
                    str(ROOT / "tools" / "repair_share_client.ps1"), str(sandbox), scenario,
                ],
                capture_output=True, text=True, timeout=20,
                # PowerShell 7 module paths inherited through Python can hide
                # Windows PowerShell 5.1's own Get-FileHash implementation.
                env={key: value for key, value in os.environ.items() if key.casefold() != "psmodulepath"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            details = json.loads(result.stdout.strip())
            details["hosts"] = hosts.read_bytes()
            details["backups"] = []
            for before in sorted(sandbox.glob("backups/*/hosts.before")):
                record = before.with_name("result.json")
                details["backups"].append({
                    "bytes": before.read_bytes(),
                    "record": json.loads(record.read_text(encoding="utf-8-sig")) if record.exists() else None,
                })
        return details

    def assert_rejected_without_changes(self, original):
        result = self.run_repair(original)
        self.assertIsNotNone(result["error"], "Malformed markers were accepted")
        self.assertEqual(result["hosts"], original)
        self.assertEqual(result["backups"], [])
        self.assertEqual(result["dns_clears"], 0)

    def test_reversed_markers_are_rejected_before_any_write(self):
        self.assert_rejected_without_changes(
            END + b"\r\n" + BEGIN + b"\r\n198.51.100.4 unrelated # retain\r\n"
        )

    def test_duplicate_nested_or_unclosed_markers_are_rejected_before_any_write(self):
        cases = {
            "orphan_end": END + b"\r\n",
            "orphan_begin": BEGIN + b"\r\n198.51.100.4 unrelated\r\n",
            "nested_begin": BEGIN + b"\r\n" + BEGIN + b"\r\n" + END + b"\r\n",
            "duplicate_end": BEGIN + b"\r\n" + END + b"\r\n" + END + b"\r\n",
            "two_blocks": (BEGIN + b"\r\n" + END + b"\r\n") * 2,
            "unclosed_second_block": BEGIN + b"\r\n" + END + b"\r\n" + BEGIN + b"\r\n",
        }
        for name, markers in cases.items():
            with self.subTest(name=name):
                self.assert_rejected_without_changes(ORIGINAL + markers + b"198.51.100.6 other-alias\r\n")

    def test_success_preserves_unrelated_aliases_comments_and_exact_backup_bytes(self):
        result = self.run_repair()
        self.assertIsNone(result["error"])
        self.assertIn(b"# retained comment \xe9\r\n", result["hosts"])
        self.assertIn(b"127.0.0.1 localhost\r\n", result["hosts"])
        self.assertIn(b"198.51.100.4\talias-a alias-b # keep inline\r\n", result["hosts"])
        self.assertIn(b"# keep comment-only\r\n", result["hosts"])
        self.assertIn(BEGIN + b"\r\n192.0.2.10\tmaterials.demo.invalid\r\n" + END, result["hosts"])
        self.assertEqual(len(result["backups"]), 1)
        backup = result["backups"][0]
        self.assertEqual(backup["bytes"], ORIGINAL)
        self.assertEqual(backup["record"]["before_sha256"].lower(), hashlib.sha256(ORIGINAL).hexdigest())
        self.assertEqual(backup["record"]["after_sha256"].lower(), hashlib.sha256(result["hosts"]).hexdigest())
        self.assertTrue(backup["record"]["success"])

    def test_single_valid_block_is_replaced_and_surrounding_entries_are_preserved(self):
        original = (
            ORIGINAL + b"  " + BEGIN + b"\t\r\n192.0.2.12 materials.demo.invalid\r\n\t" + END +
            b"  \r\n198.51.100.6 outside-alias # after block\r\n"
        )
        result = self.run_repair(original)
        self.assertIsNone(result["error"])
        self.assertEqual(result["hosts"].count(BEGIN), 1)
        self.assertEqual(result["hosts"].count(END), 1)
        self.assertNotIn(b"192.0.2.12", result["hosts"])
        self.assertIn(b"198.51.100.6 outside-alias # after block\r\n", result["hosts"])
        self.assertEqual(result["backups"][0]["bytes"], original)

    def test_marker_words_inside_ordinary_comments_are_not_delimiters(self):
        original = ORIGINAL + b"# documentation mentions " + BEGIN + b" only\r\n"
        result = self.run_repair(original)
        self.assertIsNone(result["error"])
        self.assertIn(b"# documentation mentions " + BEGIN + b" only\r\n", result["hosts"])
        self.assertEqual(result["backups"][0]["bytes"], original)

    def test_failed_dns_or_http_verification_restores_original_bytes(self):
        for scenario in ("dns_failure", "http_failure"):
            with self.subTest(scenario=scenario):
                result = self.run_repair(scenario=scenario)
                self.assertIsNotNone(result["error"])
                self.assertEqual(result["hosts"], ORIGINAL)
                self.assertEqual(result["backups"][0]["bytes"], ORIGINAL)
                record = result["backups"][0]["record"]
                self.assertFalse(record["success"])
                self.assertTrue(record["rolled_back"])
                self.assertEqual(record["before_sha256"], record["after_sha256"])

    def test_verified_manual_restore_recovers_exact_original_bytes(self):
        result = self.run_repair(scenario="restore")
        self.assertIsNone(result["error"])
        self.assertIsNone(result["restore_error"])
        self.assertEqual(result["hosts"], ORIGINAL)

    def test_manual_restore_refuses_later_hosts_changes(self):
        result = self.run_repair(scenario="changed_after_repair")
        self.assertIsNone(result["error"])
        self.assertIsNotNone(result["restore_error"])
        self.assertIn(b"198.51.100.7 later-alias\r\n", result["hosts"])
        self.assertIn(b"192.0.2.10\tmaterials.demo.invalid", result["hosts"])

    def test_manual_restore_refuses_tampered_backup(self):
        result = self.run_repair(scenario="tampered_backup")
        self.assertIsNone(result["error"])
        self.assertIsNotNone(result["restore_error"])
        self.assertIn(b"192.0.2.10\tmaterials.demo.invalid", result["hosts"])


if __name__ == "__main__":
    unittest.main()
