// Stage exactly the locked x64 worker and the notices for its Cargo inputs.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFile, mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const cargo = join(root, "experiments", "rust-core", "mcp");
const manifest = join(cargo, "Cargo.toml");
const target = "x86_64-pc-windows-msvc";

export async function prepareMcpWorker(staging, application) {
  // Use the Windows system DLLs without a separately installed VC runtime.
  execFileSync("cargo", ["rustc", "--release", "--locked", "--target", target,
    "--manifest-path", manifest, "--", "-C", "target-feature=+crt-static"], {
    cwd: root,
    stdio: "inherit",
    windowsHide: true,
  });
  const metadata = JSON.parse(execFileSync("cargo", [
    "metadata", "--locked", "--format-version", "1", "--filter-platform", target, "--manifest-path", manifest,
  ], { cwd: root, encoding: "utf8", windowsHide: true }));
  const main = metadata.packages.find(({ id }) => id === metadata.resolve.root);
  const notices = [];
  for (const dependency of metadata.packages.filter(({ source }) => source)) {
    const directory = dirname(dependency.manifest_path);
    const files = (await readdir(directory)).filter((name) => /^(?:LICENSE|LICENCE|COPYING|NOTICE)(?:$|[-_.])/i.test(name));
    if (!files.length) throw new Error("Missing Rust notices for " + dependency.name);
    notices.push(dependency.name + " " + dependency.version + " · " + dependency.license);
    for (const file of files.sort()) {
      notices.push(file, await readFile(join(directory, file), "utf8"));
    }
  }

  const worker = "wiley-mcp-research.exe";
  const executable = join(metadata.target_directory, target, "release", worker);
  const data = await readFile(executable);
  if (!data.length || data.length > 8 * 1024 ** 2) throw new Error("Unexpected MCP worker size");
  const directory = join(staging, "mcp-worker");
  await mkdir(directory, { recursive: true });
  await copyFile(executable, join(directory, worker));
  await writeFile(join(directory, "worker.json"), JSON.stringify({
    schema: 1,
    worker: main.version,
    application,
    platform: "win32-x64",
    protocol: "2026-07-28",
    bytes: data.length,
    sha256: createHash("sha256").update(data).digest("hex"),
  }) + "\n");
  await writeFile(join(directory, "RUST-NOTICES.txt"), notices.join("\n\n") + "\n");
}
