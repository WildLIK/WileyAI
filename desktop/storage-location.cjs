const sync = require("node:fs");
const fs = require("node:fs/promises");
const path = require("node:path");
const { createHash, randomUUID } = require("node:crypto");

const overlap = (a, b) => contains(a, b) || contains(b, a);
function contains(parent, child) {
  const rel = path.relative(parent, child);
  return (
    rel !== ".." && !rel.startsWith(".." + path.sep) && !path.isAbsolute(rel)
  );
}
function read(file) {
  try {
    return JSON.parse(sync.readFileSync(file, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return {};
    throw error;
  }
}
async function digest(file) {
  const hash = createHash("sha256");
  for await (const bytes of sync.createReadStream(file)) hash.update(bytes);
  return hash.digest("hex");
}
async function* entries(
  root,
  folder = "",
  ignoreLinks = false,
  skip = new Set(),
) {
  let children;
  try {
    children = await fs.readdir(path.join(root, folder), {
      withFileTypes: true,
    });
  } catch (error) {
    if (error.code === "ENOENT" && !folder) return;
    throw error;
  }
  for (const child of children) {
    if (!folder && skip.has(child.name)) continue;
    const name = path.join(folder, child.name);
    if (child.isDirectory()) yield* entries(root, name, ignoreLinks);
    else if (child.isFile()) yield name;
    else if (!ignoreLinks)
      throw new Error(
        "Перенос папки со ссылками требует ручной проверки: " + name,
      );
  }
}
const categories = {
  models: ["models"],
  components: ["components", "runtimes"],
  cache: ["cache", "temp", "downloads", "updates-cache"],
};
const categoryNames = new Set(["models", "components", "cache"]);
const marker = ".wileyai-move.json";
const transient = new Set(["cache", "temp", "updates-cache"]);

class StorageLocation {
  constructor({ profile, install, override }) {
    this.config = path.join(profile, "storage-location.json");
    this.install = install;
    this.state = read(this.config);
    this.root = this.state.root || override;
    if (this.root) {
      if (!path.isAbsolute(this.root))
        throw new Error("Некорректный путь хранилища");
      return;
    }
    const legacy = path.join(profile, "data");
    if (sync.existsSync(legacy) && sync.readdirSync(legacy).length) {
      this.root = legacy;
      return;
    }
    const sibling = path.join(path.dirname(install), "WileyAI-data");
    const onVolume = path.join(path.parse(install).root, "WileyAI-data");
    for (const candidate of new Set([sibling, onVolume])) {
      if (overlap(candidate, install)) continue;
      try {
        sync.mkdirSync(candidate, { recursive: true });
        const probe = path.join(candidate, ".write-" + randomUUID());
        sync.closeSync(sync.openSync(probe, "wx"));
        sync.unlinkSync(probe);
        this.root = candidate;
        return;
      } catch (error) {
        if (!["EACCES", "EPERM", "EROFS"].includes(error.code)) throw error;
      }
    }
    this.root = legacy;
    this.notice =
      "Рядом с программой нет доступной папки. Выберите место на нужном диске перед загрузкой.";
  }

  // Category overrides live in storage-location.json next to the root pointer.
  // Invalid or intersecting entries are silently ignored so a broken hand edit
  // can never relocate the app into its own subfolder.
  categoriesState() {
    const declared = this.state.categories || {};
    const result = {};
    for (const name of categoryNames) {
      const dir = declared[name];
      if (!dir || !path.isAbsolute(dir)) continue;
      const resolved = path.resolve(dir);
      if (
        overlap(resolved, this.install) ||
        overlap(this.install, resolved) ||
        overlap(resolved, this.root) ||
        overlap(this.root, resolved)
      )
        continue;
      result[name] = resolved;
    }
    const dirs = Object.values(result);
    for (let i = 0; i < dirs.length; i++)
      for (let j = i + 1; j < dirs.length; j++)
        if (overlap(dirs[i], dirs[j])) return {};
    return result;
  }

  categoryRoot(name) {
    return this.categoriesState()[name] || path.join(this.root, name);
  }

  workerEnvironment() {
    const temp = path.join(this.root, "temp");
    const cache = this.categoryRoot("cache");
    sync.mkdirSync(temp, { recursive: true });
    try {
      sync.mkdirSync(cache, { recursive: true });
    } catch {
      /* An offline override drive must not keep the app from starting. */
    }
    return {
      TEMP: temp,
      TMP: temp,
      TMPDIR: temp,
      HF_HOME: path.join(cache, "huggingface"),
      HF_HUB_CACHE: path.join(cache, "huggingface", "hub"),
      HUGGINGFACE_HUB_CACHE: path.join(cache, "huggingface", "hub"),
      TORCH_HOME: path.join(cache, "torch"),
      UV_CACHE_DIR: path.join(cache, "uv"),
      PIP_CACHE_DIR: path.join(cache, "pip"),
      XDG_CACHE_HOME: cache,
      WILEYAI_MODELS_DIR: this.categoryRoot("models"),
      WILEYAI_COMPONENTS_DIR: this.categoryRoot("components"),
      WILEYAI_CACHE_DIR: cache,
    };
  }

  async pruneEmpty(directory) {
    // Removes the emptied source tree bottom-up. The walk never ascends above
    // `directory` and only deletes empty directories, so nothing unrelated is
    // touched even when the source lived on another drive.
    const walk = async (dir) => {
      let children;
      try {
        children = await fs.readdir(dir, { withFileTypes: true });
      } catch {
        return false;
      }
      let empty = true;
      for (const child of children) {
        if (child.isDirectory()) await walk(path.join(dir, child.name));
        if (sync.existsSync(path.join(dir, child.name))) empty = false;
      }
      if (!empty) return false;
      try {
        await fs.rmdir(dir);
      } catch {
        return false;
      }
      return true;
    };
    await walk(path.resolve(directory));
  }

  async setCategory(name, selected) {
    if (!categoryNames.has(name)) throw new Error("Неизвестная категория");
    if (this.state.pending)
      throw new Error("Сначала завершите перенос хранилища");
    const destination = path.resolve(selected);
    if (!path.isAbsolute(destination))
      throw new Error("Некорректный путь каталога");
    if (
      overlap(destination, this.install) ||
      overlap(this.install, destination)
    )
      throw new Error("Каталог не может пересекаться с программой");
    const others = this.categoriesState();
    delete others[name];
    const isDefault = destination === path.resolve(path.join(this.root, name));
    if (
      !isDefault &&
      (overlap(destination, this.root) || overlap(this.root, destination))
    )
      throw new Error("Каталог пересекается с текущим хранилищем");
    for (const dir of Object.values(others))
      if (overlap(destination, dir) || overlap(dir, destination))
        throw new Error("Каталог пересекается с другим переопределением");
    const source = path.resolve(this.categoryRoot(name));
    if (source === destination) return this.info();
    await fs.mkdir(destination, { recursive: true });
    if ((await fs.realpath(destination)) !== destination)
      throw new Error("Каталог перенаправлен");
    const resume =
      this.state.categoryPending?.name === name &&
      this.state.categoryPending?.destination === destination;
    if (!resume && (await fs.readdir(destination)).length)
      throw new Error("Для переноса нужна новая или пустая папка");
    const manifest = new Map();
    for await (const rel of entries(source, "", false)) {
      manifest.set(rel, (await fs.stat(path.join(source, rel))).size);
    }
    const { bavail, bsize } = await fs.statfs(destination);
    const needed = [...manifest.values()].reduce((sum, size) => sum + size, 0);
    if (needed > bavail * bsize)
      throw new Error(
        "Недостаточно места на диске назначения для проверенной копии",
      );
    if (!resume)
      await this.save({
        ...this.state,
        categoryPending: { name, destination },
      });
    for (const [rel] of manifest) {
      const from = path.join(source, rel);
      const to = path.join(destination, rel);
      const expected = await digest(from);
      const copied = await digest(to).catch((error) => {
        if (error.code !== "ENOENT") throw error;
      });
      if (copied === expected) continue;
      await fs.mkdir(path.dirname(to), { recursive: true });
      await fs.copyFile(from, to);
      if ((await digest(to)) !== expected)
        throw new Error("Контрольная сумма после копирования не совпала");
    }
    const finalNames = new Set();
    for await (const rel of entries(source, "", false)) finalNames.add(rel);
    if (finalNames.size !== manifest.size)
      throw new Error("Состав файлов изменился во время переноса. Повторите операцию.");
    const { categoryPending, ...rest } = this.state;
    await this.save({
      ...rest,
      categories: { ...this.categoriesState(), [name]: destination },
    });
    // The verified copy now owns the data; the source copy is removed so the
    // same bytes never live on two drives.
    for (const rel of manifest.keys())
      await fs.rm(path.join(source, rel), { force: true });
    await this.pruneEmpty(source);
    return this.info();
  }

  async info() {
    const { blocks, bavail, bsize } = await fs.statfs(this.root);
    const layout = {
      models: [["models", this.categoryRoot("models")]],
      components: [
        ["components", this.categoryRoot("components")],
        ["runtimes", path.join(this.root, "runtimes")],
      ],
      cache: [
        ["cache", this.categoryRoot("cache")],
        ["temp", path.join(this.root, "temp")],
        ["downloads", path.join(this.root, "downloads")],
        ["updates-cache", path.join(this.root, "updates-cache")],
      ],
    };
    const sizes = {};
    await Promise.all(
      Object.entries(layout).map(async ([key, folders]) => {
        let size = 0;
        for (const [, base] of folders) {
          for await (const name of entries(base, "", true)) {
            try {
              size += (await fs.stat(path.join(base, name))).size;
            } catch (error) {
              if (error.code !== "ENOENT") throw error;
            }
          }
        }
        sizes[key] = size;
      }),
    );
    return {
      root: this.root,
      drive: path.parse(this.root).root,
      total: blocks * bsize,
      free: bavail * bsize,
      sizes,
      categories: {
        models: this.categoryRoot("models"),
        components: this.categoryRoot("components"),
        cache: this.categoryRoot("cache"),
      },
      pending: this.state.pending?.destination,
      notice: this.state.error || this.notice,
    };
  }

  async save(state) {
    await fs.mkdir(path.dirname(this.config), { recursive: true });
    const temporary = this.config + "." + randomUUID() + ".part";
    await fs.writeFile(temporary, JSON.stringify(state), { flag: "wx" });
    await fs.rename(temporary, this.config);
    this.state = state;
  }

  async schedule(selected) {
    const destination = await fs.realpath(
      await fs.mkdir(selected, { recursive: true }).then(() => selected),
    );
    const root = await fs.realpath(this.root);
    const install = await fs.realpath(this.install).catch(() => this.install);
    if (overlap(destination, install))
      throw new Error("Хранилище не может пересекаться с каталогом программы");
    if (overlap(destination, root))
      throw new Error("Выберите отдельную папку хранилища");
    const previous = this.state.pending;
    if (previous?.destination === destination && previous.source === root)
      return;
    if ((await fs.readdir(destination)).length)
      throw new Error("Для переноса нужна новая или пустая папка");
    await this.save({
      ...this.state,
      root,
      pending: { destination, source: root, id: randomUUID() },
    });
  }

  async finishPending() {
    const operation = this.state.pending;
    if (!operation) return;
    const { source, destination, id } = operation;
    if (
      !/^[a-f0-9-]{36}$/.test(id) ||
      !path.isAbsolute(destination) ||
      path.relative(source, this.root) !== "" ||
      overlap(destination, source) ||
      overlap(destination, this.install)
    )
      throw new Error("Некорректное задание переноса");
    const stage = path.join(path.dirname(destination), ".wileyai-move-" + id);
    if (
      (await fs.realpath(destination)) !== destination ||
      (await fs.realpath(source)) !== source
    )
      throw new Error("Расположение папки изменилось");
    const published = read(path.join(destination, marker)).id === id;
    if (!published && (await fs.readdir(destination)).length)
      throw new Error("Папка назначения перестала быть пустой");
    const folder = published ? destination : stage;
    await fs.mkdir(folder, { recursive: true });
    if ((await fs.realpath(folder)) !== folder)
      throw new Error("Временная папка перенаправлена");
    const manifest = new Map();
    let needed = 0;
    for await (const name of entries(source, "", false, transient)) {
      if (name === marker) continue;
      const size = (await fs.stat(path.join(source, name))).size;
      manifest.set(name, size);
      needed += size;
    }
    for await (const name of entries(folder)) {
      if (name === marker) continue;
      if (!manifest.has(name))
        throw new Error("Список файлов изменился. Выберите новую пустую папку");
      const actual = await fs.stat(path.join(folder, name));
      if (actual.size === manifest.get(name)) needed -= actual.size;
    }
    const { bavail, bsize } = await fs.statfs(folder);
    if (needed > bavail * bsize)
      throw new Error(
        "Недостаточно места на диске назначения для проверенной копии",
      );
    for (const name of manifest.keys()) {
      const current = path.join(source, name),
        target = path.join(folder, name);
      const expected = await digest(current);
      if (
        (await digest(target).catch((error) => {
          if (error.code !== "ENOENT") throw error;
        })) === expected
      )
        continue;
      if (published)
        throw new Error(
          "Ранее перенесённая копия изменилась. Выберите новую пустую папку",
        );
      await fs.mkdir(path.dirname(target), { recursive: true });
      await fs.copyFile(current, target);
      if ((await digest(target)) !== expected)
        throw new Error("Контрольная сумма после копирования не совпала");
    }
    if (!published) {
      await fs.writeFile(path.join(stage, marker), JSON.stringify({ id }));
      await fs.rmdir(destination);
      await fs.rename(stage, destination).catch(async (error) => {
        await fs.mkdir(destination).catch(() => {});
        throw error;
      });
    }
    const { pending, ...rest } = this.state;
    await this.save({ ...rest, root: destination });
  }

  async clearPackageCache() {
    const base = this.categoryRoot("cache");
    for (const name of ["uv", "pip"]) {
      const folder = path.join(base, name);
      let actual;
      try {
        actual = await fs.realpath(folder);
      } catch (error) {
        if (error.code === "ENOENT") continue;
        throw error;
      }
      const expected = await fs.realpath(base);
      if (!contains(expected, actual))
        throw new Error("Кеш перенаправлен. Очистка остановлена");
      await fs.rm(actual, { recursive: true });
    }
  }
}

module.exports = { StorageLocation };
