import { useState, type FormEvent } from "react";
import { binaryRequest, scoped, scopedRequest } from "./api";

const portableCategories = {
  fact: "Факты",
  preference: "Предпочтения",
  project: "Проекты",
  event: "События",
  person_relation: "Люди и связи",
};
const maxPackageBytes = 4 * 1024 * 1024;
type Preview = {
  ticket: string;
  additions: number;
  deletions: number;
  conflicts: number;
  blocked: number;
  duplicates: number;
};

export function MemoryTransfer({
  conversationId,
  onChanged,
  onError,
}: {
  conversationId: string;
  onChanged: () => Promise<void>;
  onError: (error: unknown) => void;
}) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"export" | "import">("export");
  const [all, setAll] = useState(true);
  const [pending, setPending] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [deletions, setDeletions] = useState(false);
  const [notice, setNotice] = useState("");

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const password = data.get("password");
    const field = form.elements.namedItem("password");
    if (field instanceof HTMLInputElement) field.value = "";
    setPending(true);
    clearPreview();
    try {
      if (mode === "export") {
        const categories = data.getAll("category");
        if (!all && !categories.length)
          throw new Error("Выберите хотя бы одну категорию.");
        const response = await binaryRequest(
          scoped("/memory-transfer/export", conversationId),
          "POST",
          {
            password,
            ...(all ? {} : { categories }),
          },
        );
        const url = URL.createObjectURL(response.blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = "WileyAI-Memory.wiley-memory";
        document.body.append(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        const exported = response.headers.get("X-Wiley-Exported");
        const skipped = response.headers.get("X-Wiley-Skipped");
        setNotice(
          exported !== null && skipped !== null
            ? `Пакет подготовлен. Записей ${exported}, пропущено ${skipped}.`
            : "Зашифрованный пакет подготовлен.",
        );
      } else {
        const file = data.get("file");
        if (
          !(file instanceof File) ||
          !file.size ||
          file.size > maxPackageBytes
        ) {
          throw new Error("Выберите пакет памяти размером до 4 МиБ.");
        }
        setPreview(
          await scopedRequest(conversationId)<Preview>(
            "/memory-transfer/preview",
            "POST",
            data,
          ),
        );
      }
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }

  async function apply() {
    if (!preview || pending) return;
    setPending(true);
    setNotice("");
    setPreview(undefined);
    try {
      const result = await scopedRequest(conversationId)<{
        added: number;
        deleted: number;
        saved_tombstones: number;
      }>("/memory-transfer/apply", "POST", {
        ticket: preview.ticket,
        apply_deletions: deletions,
      });
      setNotice(
        `Добавлено ${result.added}, удалено ${result.deleted}, сохранено отметок удаления ${result.saved_tombstones}.`,
      );
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }

  function clearPreview() {
    if (preview) {
      void scopedRequest(conversationId)(
        "/memory-transfer/preview/" + encodeURIComponent(preview.ticket),
        "DELETE",
      ).catch(onError);
    }
    setPreview(undefined);
    setNotice("");
    setDeletions(false);
  }

  return (
    <details
      className="card memory-transfer"
      onToggle={(event) => {
        const visible = event.currentTarget.open;
        setOpen(visible);
        if (!visible) clearPreview();
      }}
    >
      <summary>Перенос памяти</summary>
      {open && (
        <>
          <p className="help">
            Зашифрованный пакет содержит переносимые активные записи текущей
            области. Сохраните пароль отдельно от файла.
          </p>
          <label>
            Действие с пакетом
            <select
              value={mode}
              disabled={pending}
              onChange={(event) => {
                setMode(
                  event.currentTarget.value === "import" ? "import" : "export",
                );
                clearPreview();
              }}
            >
              <option value="export">Экспорт</option>
              <option value="import">Импорт</option>
            </select>
          </label>
          <form key={mode} onSubmit={(event) => void prepare(event)}>
            {mode === "export" ? (
              <fieldset
                className="memory-sharing-categories"
                disabled={pending}
              >
                <legend>Записи для экспорта</legend>
                <label>
                  <input
                    type="checkbox"
                    checked={all}
                    onChange={(event) => setAll(event.currentTarget.checked)}
                  />
                  Все переносимые категории
                </label>
                {!all &&
                  Object.entries(portableCategories).map(([id, label]) => (
                    <label key={id}>
                      <input type="checkbox" name="category" value={id} />
                      {label}
                    </label>
                  ))}
              </fieldset>
            ) : (
              <label>
                Файл пакета
                <input
                  name="file"
                  type="file"
                  accept=".wiley-memory,application/octet-stream"
                  required
                  disabled={pending}
                  onChange={clearPreview}
                />
              </label>
            )}
            <label>
              Пароль пакета
              <input
                name="password"
                type="password"
                autoComplete="off"
                required
                minLength={8}
                maxLength={1024}
                disabled={pending}
              />
            </label>
            <button type="submit" className="outline" disabled={pending}>
              {mode === "export"
                ? "Сохранить зашифрованный пакет"
                : "Предпросмотр импорта"}
            </button>
          </form>
          {preview && (
            <section aria-label="Результат предпросмотра">
              <p>
                Новых записей {preview.additions}, дубликатов{" "}
                {preview.duplicates}, конфликтов {preview.conflicts}, ранее
                удалённых {preview.blocked}.
              </p>
              {preview.deletions > 0 && (
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={deletions}
                    onChange={(event) =>
                      setDeletions(event.currentTarget.checked)
                    }
                  />
                  Применить отмеченные в пакете удаления ({preview.deletions})
                </label>
              )}
              <div className="button-row">
                <button
                  type="button"
                  className="outline"
                  disabled={pending}
                  onClick={() => void apply()}
                >
                  Применить импорт
                </button>
                <button
                  type="button"
                  className="subtle"
                  disabled={pending}
                  onClick={clearPreview}
                >
                  Отмена
                </button>
              </div>
            </section>
          )}
          {notice && <p role="status">{notice}</p>}
        </>
      )}
    </details>
  );
}
