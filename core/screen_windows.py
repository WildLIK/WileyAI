"""Bounded read-only UI Automation for the foreground Windows application."""

import asyncio
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess

import psutil

from .memory import contains_secret
from .window_text import _inspect_window, _still_same


DENY_APPS = frozenset({
    "credentialuibroker.exe", "logonui.exe", "consent.exe", "lockapp.exe",
    "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe",
})
MAX_TEXT = 4000
MAX_ELEMENTS = 48
MAX_OUTPUT = 48 * 1024

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$source = [Console]::In.ReadToEnd() | ConvertFrom-Json
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr][Int64]$source.handle)
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$pending = [System.Collections.Generic.Queue[object]]::new()
$pending.Enqueue(@{node=$root;depth=0})
$rows = [System.Collections.Generic.List[object]]::new()
$pieces = [System.Collections.Generic.List[string]]::new()
$left = 4000
$selection = ''
function Read-VisibleRange($range, [int]$limit) {
    if ($limit -lt 1) { return '' }
    $owner = $range.GetEnclosingElement()
    if (!$owner -or $owner.Current.ProcessId -ne $source.process -or $owner.Current.IsPassword -or $owner.Current.IsOffscreen) { return '' }
    $hidden = $range.GetAttributeValue([System.Windows.Automation.TextPattern]::IsHiddenAttribute)
    if ($hidden -isnot [bool] -or $hidden) { return '' }
    return $range.GetText($limit).Trim()
}
for ($i = 0; $pending.Count -and $i -lt 130; ++$i) {
    $entry = $pending.Dequeue()
    $node = $entry.node
    $info = $node.Current
    if ($info.ProcessId -ne $source.process -or $info.IsOffscreen) { continue }
    # Withhold the entire result if the provider exposes a visible password field.
    if ($info.IsPassword) { exit 3 }
    $kind = $info.ControlType.ProgrammaticName.Replace('ControlType.','')
    if ($kind -in @('Window','Pane','Text','Button','CheckBox','RadioButton','ComboBox','MenuItem','TabItem','Hyperlink','Edit','Document','ListItem') -and $rows.Count -lt 48) {
        $name = ''
        if ($kind -notin @('Edit','Document','Pane')) {
            $name = ([string]$info.Name).Trim()
            if ($name.Length -gt 120) { $name = $name.Substring(0,120) }
        }
        $state = ''
        $toggle = $null
        if ($kind -in @('CheckBox','Button','MenuItem') -and $node.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$toggle)) {
            $state = [string]$toggle.Current.ToggleState
        }
        $item = $null
        if ($kind -in @('RadioButton','TabItem','ListItem') -and $node.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$item)) {
            $state = if ($item.Current.IsSelected) { 'Selected' } else { 'Unselected' }
        }
        $rows.Add(@{kind=$kind;name=$name;enabled=[bool]$info.IsEnabled;state=$state})
        if ($kind -eq 'Text' -and $name -and $left -gt 0) {
            $part = $name.Substring(0,[Math]::Min($left,$name.Length))
            $pieces.Add($part)
            $left -= ($part.Length + 1)
        }
    }
    $pattern = $null
    if ($kind -in @('Edit','Document','Text') -and $node.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern,[ref]$pattern)) {
        # The visible text range of a document may include unrelated embedded controls.
        # Limit the text-range read to a focused edit or a single text control.
        if ($kind -eq 'Text' -or ($kind -eq 'Edit' -and $info.HasKeyboardFocus)) {
            foreach ($range in ($pattern.GetVisibleRanges() | Select-Object -First 4)) {
                $part = Read-VisibleRange $range ([Math]::Min($left,1000))
                if ($part) { $pieces.Add($part); $left -= ($part.Length + 1) }
            }
        }
        if ($info.HasKeyboardFocus -and !$selection) {
            foreach ($range in ($pattern.GetSelection() | Select-Object -First 1)) {
                $selection = Read-VisibleRange $range 1200
            }
        }
    }
    if ($entry.depth -lt 6) {
        $child = $walker.GetFirstChild($node)
        while ($child -and ($pending.Count + $i) -lt 129) {
            $pending.Enqueue(@{node=$child;depth=($entry.depth+1)})
            $child = $walker.GetNextSibling($child)
        }
    }
}
$check = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr][Int64]$source.handle)
if (!$check -or ![System.Windows.Automation.Automation]::Compare($root,$check)) { exit 3 }
[Console]::Write((@{elements=$rows.ToArray();text=($pieces -join [Environment]::NewLine);selection=$selection} | ConvertTo-Json -Compress -Depth 4))
"""


def _foreground_handle():
    if os.name != "nt":
        return 0
    from ctypes import WinDLL

    user = WinDLL("user32", use_last_error=True)
    user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    user.GetForegroundWindow.restype = wintypes.HWND
    desk = user.OpenInputDesktop(0, False, 0x0001)
    if not desk:
        return 0
    try:
        name = ctypes.create_unicode_buffer(80)
        size = wintypes.DWORD()
        if not user.GetUserObjectInformationW(desk, 2, name, ctypes.sizeof(name), ctypes.byref(size)):
            return 0
        return int(user.GetForegroundWindow() or 0) if name.value.casefold() == "default" else 0
    finally:
        user.CloseDesktop(desk)


def foreground():
    handle = _foreground_handle()
    return _inspect_window(handle) if handle else None


def own_processes():
    own = {os.getpid(), os.getppid()}
    try:
        # Electron starts Core through the Windows process guard. Its PID is
        # supplied at launch and must belong to this process's ancestry.
        desktop = int(os.environ.get("WILEYAI_DESKTOP_PID", "0"))
        if desktop > 0 and desktop not in own and any(parent.pid == desktop for parent in psutil.Process().parents()):
            own.add(desktop)
    except (ValueError, OSError, psutil.Error):
        pass
    return own


def application(reference, excluded=()):
    if reference.process in own_processes():
        raise ValueError("Перейдите в другое приложение.")
    try:
        name = Path(psutil.Process(reference.process).exe()).name
        cloaked = wintypes.DWORD()
        code = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(reference.handle), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked),
        )
        if code != 0 or cloaked.value or not _still_same(reference):
            raise ValueError("Окно скрыто или изменилось.")
    except (OSError, psutil.Error):
        raise ValueError("Приложение недоступно.") from None
    if not name or name.casefold() in DENY_APPS or name.casefold() in excluded or contains_secret(name):
        raise ValueError("Приложение исключено из доступа к экрану.")
    return name[:120]


async def inspect(reference):
    if foreground() != reference:
        raise ValueError("Активное окно изменилось.")
    power = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    code = base64.b64encode(_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        process = await asyncio.create_subprocess_exec(
            str(power), "-NoProfile", "-NonInteractive", "-MTA", "-EncodedCommand", code,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        )
        try:
            async with asyncio.timeout(4):
                process.stdin.write(json.dumps({"handle": reference.handle, "process": reference.process}).encode())
                await process.stdin.drain()
                process.stdin.close()
                result = bytearray()
                while block := await process.stdout.read(4096):
                    if len(result) + len(block) > MAX_OUTPUT:
                        raise ValueError("Контекст окна превышает допустимый размер.")
                    result.extend(block)
                await process.wait()
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        if process.returncode or foreground() != reference:
            raise ValueError("Доступный контекст окна не получен или окно изменилось.")
        return json.loads(result)
    except (OSError, TimeoutError, UnicodeError, json.JSONDecodeError):
        raise ValueError("UI Automation не ответила или окно недоступно.") from None


def activate(target, confirmer, excluded):
    if foreground() != confirmer:
        raise ValueError("Активное окно изменилось после предпросмотра.")
    application(target, excluded)
    # Respect Win32 foreground restrictions. Never attach input queues.
    ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(target.handle))
    return foreground() == target
