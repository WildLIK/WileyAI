const { execFile } = require("node:child_process");
const path = require("node:path");
const { promisify } = require("node:util");

const runPowerShell = promisify(execFile);
const launchScript = Buffer.from(String.raw`
$ErrorActionPreference = 'Stop'
$file = $env:WILEY_UPDATE_FILE
$verified = $false
try {
  # Deny writes and replacement between hashing the file and creating the process.
  $stream = [IO.File]::Open($file, 'Open', 'Read', 'Read')
  $hash = [Security.Cryptography.SHA256]::Create()
  $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '')
  if ($actual -ne $env:WILEY_UPDATE_HASH) {
    $result = @{ status = 'hash' }
  } else {
    $verified = $true
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $file
    $info.WorkingDirectory = [IO.Path]::GetDirectoryName($file)
    $info.UseShellExecute = $true
    $installer = [Diagnostics.Process]::Start($info)
    if ($null -eq $installer) {
      $result = @{ status = 'launch' }
    } elseif ($installer.HasExited) {
      $result = @{ status = 'exited' }
    } else {
      $result = @{ status = 'started'; pid = $installer.Id }
    }
  }
} catch {
  $cause = $_.Exception
  while ($null -ne $cause.InnerException) { $cause = $cause.InnerException }
  $status = 'launch'
  if ($cause -is [IO.FileNotFoundException] -or $cause -is [IO.DirectoryNotFoundException]) {
    $status = 'missing'
  } elseif ($cause -is [UnauthorizedAccessException]) {
    $status = 'access'
  } elseif ($cause -is [IO.IOException] -and ($cause.HResult -band 0xffff) -in @(5, 32, 33)) {
    $status = 'access'
  } elseif ($cause -is [ComponentModel.Win32Exception]) {
    switch ($cause.NativeErrorCode) {
      2 { $status = 'missing' }
      3 { $status = 'missing' }
      5 { $status = 'access' }
      1223 { $status = 'uac' }
    }
  }
  $result = @{ status = $status }
} finally {
  if ($installer) { $installer.Dispose() }
  if ($hash) { $hash.Dispose() }
  if ($stream) { $stream.Dispose() }
}
$result.verified = $verified
$result | ConvertTo-Json -Compress
`, "utf16le").toString("base64");

class InstallerLaunchError extends Error {
  constructor(message, manual = false, redownload = false) {
    super(message);
    this.manual = manual;
    this.redownload = redownload;
  }
}

async function launchWindowsInstaller(dataRoot, sha256, run = runPowerShell) {
  if (typeof sha256 !== "string" || !/^[0-9a-f]{64}$/.test(sha256))
    throw new InstallerLaunchError("Некорректная контрольная сумма. Повторите загрузку.", false, true);

  const file = path.resolve(dataRoot, "updates-cache", "WileyAI-Update.exe");
  const env = Object.fromEntries(Object.entries(process.env).filter(
    ([key]) => !["psmodulepath", "wiley_update_file", "wiley_update_hash"].includes(key.toLowerCase()),
  ));
  let stdout;
  try {
    ({ stdout } = await run(
      path.join(process.env.SystemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
      ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", launchScript],
      {
        cwd: dataRoot,
        env: { ...env, WILEY_UPDATE_FILE: file, WILEY_UPDATE_HASH: sha256 },
        windowsHide: true,
        maxBuffer: 16 * 1024,
      },
    ));
  } catch {
    throw new InstallerLaunchError("Не удалось запустить программу установки. Повторите попытку.");
  }

  let result;
  try { result = JSON.parse(stdout); } catch { /* No valid acknowledgement. */ }
  const verified = result?.verified === true;
  switch (result?.status) {
    case "started":
      if (verified && Number.isSafeInteger(result.pid) && result.pid > 0) return result.pid;
      break;
    case "missing":
      throw new InstallerLaunchError("Установщик не найден. Повторите загрузку.", false, true);
    case "hash":
      throw new InstallerLaunchError("Контрольная сумма установщика изменилась. Повторите загрузку.", false, true);
    case "access":
      throw new InstallerLaunchError("Windows отказала в доступе к установщику. Проверьте права доступа.", verified);
    case "uac":
      throw new InstallerLaunchError("Запрос Windows на повышение прав (UAC) отменён.", verified);
    case "exited":
      throw new InstallerLaunchError("Установщик завершился сразу после запуска. Попробуйте открыть его вручную.", verified);
    case "launch":
      throw new InstallerLaunchError("Windows не смогла запустить установщик. Повторите попытку.", verified);
  }
  throw new InstallerLaunchError("Не удалось подтвердить запуск установщика. Повторите попытку.");
}

function createInstallerHandoff({ available, verify, confirm, launch, quit }) {
  let busy = false;
  return async (owner) => {
    if (busy) throw new Error("Запуск установщика уже выполняется.");
    if (!available()) throw new Error("Установка доступна из установленной WileyAI.");
    busy = true;
    let started = false;
    try {
      const digest = await verify();
      if (!(await confirm(owner))) return {};
      if (!available()) throw new Error("Установка отложена. Откройте WileyAI и повторите попытку.");
      if (await verify() !== digest)
        throw new InstallerLaunchError("Обновление изменилось. Проверьте выпуск и подтвердите установку заново.");
      if (!available()) throw new Error("Установка отложена. Откройте WileyAI и повторите попытку.");
      const pid = await launch(digest);
      if (!Number.isSafeInteger(pid) || pid <= 0)
        throw new InstallerLaunchError("Не удалось подтвердить запуск установщика. Повторите попытку.");
      started = true;
      quit();
      return {};
    } catch (error) {
      if (!(error instanceof InstallerLaunchError)) throw error;
      return { error: error.message, manual: error.manual, redownload: error.redownload };
    } finally {
      if (!started) busy = false;
    }
  };
}

module.exports = { createInstallerHandoff, launchWindowsInstaller };
