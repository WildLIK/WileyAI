// Keep the existing CLI entry point on the same ownership-checked cleanup path.
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const python = resolve(root, process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python");
const child = spawnSync(python, [resolve(root, "scripts/release-qa-emulator.py"), "--cleanup-only"], {
  cwd: root,
  stdio: "inherit",
  windowsHide: true,
});
if (child.error) console.error(child.error.message);
process.exitCode = child.status ?? 1;
