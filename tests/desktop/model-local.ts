import { writeFile } from "node:fs/promises";
import { delimiter, join } from "node:path";

// Model process identity is the OS boundary. Only the exact disposable
// listener is marked owned. Production provider and catalog checks still run.
export async function localModelEnvironment(directory: string, modelUrl: string) {
  await writeFile(join(directory, "sitecustomize.py"), [
    "import os",
    "from pathlib import Path",
    "from core import memory_privacy",
    "owned_listener = memory_privacy.owned_listener",
    "def fixture_listener(url, root):",
    "    if url == os.environ['WILEY_TEST_MODEL_URL'] and Path(root).resolve() == Path(os.environ['WILEYAI_DATA_DIR']).resolve():",
    "        return True",
    "    return owned_listener(url, root)",
    "memory_privacy.owned_listener = fixture_listener",
  ].join("\n"));
  return {
    WILEY_TEST_MODEL_URL: modelUrl,
    PYTHONPATH: [directory, process.cwd(), process.env.PYTHONPATH].filter(Boolean).join(delimiter),
  };
}
