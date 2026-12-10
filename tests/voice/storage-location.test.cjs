const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const os = require("node:os");
const { StorageLocation } = require("../../desktop/storage-location.cjs");

async function temporaryStorage() {
  // Windows runners can hand out an 8.3 alias for TEMP. The storage API
  // expects canonical destinations and must keep rejecting redirected paths.
  return fs.mkdtemp(path.join(await fs.realpath(os.tmpdir()), "wiley-store-"));
}

test("clean defaults beside installation, legacy data stays available, a verified copy survives restart", async () => {
  const root = await temporaryStorage();
  const profile = path.join(root, "profile");
  const install = path.join(root, "program");
  const first = new StorageLocation({ profile, install });
  assert.equal(first.root, path.join(root, "WileyAI-data"));
  const legacy = path.join(profile, "data");
  await fs.mkdir(legacy, { recursive: true });
  await fs.writeFile(path.join(legacy, "wileyai.db"), "test database");
  const upgrade = new StorageLocation({ profile, install });
  assert.equal(upgrade.root, legacy);
  await assert.rejects(upgrade.schedule(install), /каталогом программы/);
  const destination = path.join(root, "new");
  await upgrade.schedule(destination);
  assert.equal(new StorageLocation({ profile, install }).root, legacy);
  await upgrade.finishPending();
  const reopened = new StorageLocation({ profile, install });
  assert.equal(reopened.root, destination);
  assert.equal(await fs.readFile(path.join(destination, "wileyai.db"), "utf8"), "test database");
  assert.equal(await fs.readFile(path.join(legacy, "wileyai.db"), "utf8"), "test database");
  assert.equal(reopened.workerEnvironment().TMP, path.join(destination, "temp"));
});

test("a category override copies with digests, removes the source, and survives restarts", async () => {
  const root = await temporaryStorage();
  const storage = new StorageLocation({ profile: path.join(root, "profile"), install: path.join(root, "program") });
  const model = path.join(storage.categoryRoot("models"), "ollama", "blob.bin");
  await fs.mkdir(path.dirname(model), { recursive: true });
  await fs.writeFile(model, "model weights");

  const destination = path.join(root, "drive-models");
  await storage.setCategory("models", destination);
  assert.equal(await fs.readFile(path.join(destination, "ollama", "blob.bin"), "utf8"), "model weights");
  // The verified copy owns the data: the source directory is emptied away.
  assert.deepEqual(await fs.readdir(path.join(storage.root, "models")).catch(() => []), []);
  assert.equal(new StorageLocation({ profile: path.join(root, "profile"), install: path.join(root, "program") }).categoryRoot("models"), destination);
  const env = storage.workerEnvironment();
  assert.equal(env.WILEYAI_MODELS_DIR, destination);
  assert.equal(env.WILEYAI_COMPONENTS_DIR, path.join(storage.root, "components"));

  // Restoring the default moves the data back and clears the override.
  await storage.setCategory("models", path.join(storage.root, "models"));
  assert.equal(await fs.readFile(path.join(storage.root, "models", "ollama", "blob.bin"), "utf8"), "model weights");
  assert.deepEqual(await fs.readdir(destination).catch(() => []), []);
  assert.equal(storage.categoryRoot("models"), path.join(storage.root, "models"));
});

test("an interrupted category copy resumes instead of restarting", async () => {
  const root = await temporaryStorage();
  const storage = new StorageLocation({ profile: path.join(root, "profile"), install: path.join(root, "program") });
  await fs.mkdir(path.join(storage.root, "models", "cache"), { recursive: true });
  await fs.writeFile(path.join(storage.root, "models", "cache", "a.bin"), "aaaa");
  await fs.writeFile(path.join(storage.root, "models", "cache", "b.bin"), "bbbb");
  const destination = path.join(root, "drive-models");
  // Simulate a crashed first attempt: the pending job was persisted, one
  // verified file already reached the destination.
  await storage.save({ ...storage.state, categoryPending: { name: "models", destination } });
  await fs.mkdir(path.join(destination, "cache"), { recursive: true });
  await fs.writeFile(path.join(destination, "cache", "a.bin"), "aaaa");
  await storage.setCategory("models", destination);
  assert.equal(await fs.readFile(path.join(destination, "cache", "b.bin"), "utf8"), "bbbb");
  assert.equal(await fs.readdir(storage.root).then((names) => names.includes("models")), false);
});

test("category overrides cannot nest the storage, the install dir, or each other", async () => {
  const root = await temporaryStorage();
  const storage = new StorageLocation({ profile: path.join(root, "profile"), install: path.join(root, "program") });
  await fs.mkdir(path.join(storage.root, "models"), { recursive: true });
  await assert.rejects(storage.setCategory("models", path.join(root, "program", "inside")), /с программой/);
  await assert.rejects(storage.setCategory("models", path.join(storage.root, "cache")), /пересекается с текущим хранилищем/);
  await storage.setCategory("models", path.join(root, "drive-models"));
  await assert.rejects(storage.setCategory("cache", path.join(root, "drive-models", "nested")), /другим переопределением/);
  await fs.mkdir(path.join(root, "busy"), { recursive: true });
  await fs.writeFile(path.join(root, "busy", "foreign.txt"), "not ours");
  await assert.rejects(storage.setCategory("models", path.join(root, "busy")), /нужна новая или пустая папка/);
});
