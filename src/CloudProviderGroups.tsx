import { useEffect, useState } from "react";
import { request, type Settings } from "./api";

type Account = {
  id: string;
  name: string;
  base_url: string;
  model: string;
  has_key: boolean;
  key?: string;
  code: string;
  retry_after?: number | null;
};
type Group = { id: string; name: string; accounts: Account[] };
type Preferences = {
  revision: number;
  groups: Group[];
  active_group: string | null;
  switch_accounts: boolean;
  fallback_groups: string[];
  local_fallback_model: string;
  templates: { name: string; base_url: string }[];
};

const healthLabels: Record<string, string> = {
  unchecked: "Не проверялось",
  ready: "Доступно",
  authorization: "Проверьте ключ и разрешения",
  quota: "Квота исчерпана",
  rate_limit: "Ограничение частоты",
  model_missing: "Модель недоступна",
  configuration: "Проверьте конфигурацию",
  connection: "Ошибка соединения",
  offline: "Сеть недоступна",
  connect_timeout: "Сервер долго отвечает",
  first_timeout: "Истекло ожидание первого фрагмента",
  server: "Сбой сервера",
};

const newAccount = (): Account => ({
  id: crypto.randomUUID(),
  name: "Подключение",
  base_url: "",
  model: "",
  has_key: false,
  code: "unchecked",
});

function reorder<T>(items: T[], index: number, step: number) {
  const changed = [...items];
  [changed[index], changed[index + step]] = [
    changed[index + step],
    changed[index],
  ];
  return changed;
}

export function CloudProviderGroups({
  provider,
  busy,
  onChanged,
  onError,
}: {
  provider: Settings["provider"];
  busy: boolean;
  onChanged: () => Promise<unknown>;
  onError: (error: unknown) => void;
}) {
  const [data, setData] = useState<Preferences>();
  const [dirty, setDirty] = useState(false);
  const [working, setWorking] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    request<Preferences>(
      "/provider-groups",
      "GET",
      undefined,
      controller.signal,
    )
      .then((value) => {
        if (!controller.signal.aborted) setData(value);
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setMessage("Не удалось загрузить облачные группы.");
          onError(error);
        }
      });
    return () => controller.abort();
  }, [onError]);

  function edit(update: Partial<Preferences>) {
    setData((value) => value && { ...value, ...update });
    setDirty(true);
    setMessage("");
  }
  function editGroup(group: Group) {
    if (data)
      edit({
        groups: data.groups.map((item) =>
          item.id === group.id ? group : item,
        ),
      });
  }
  function editAccount(group: Group, id: string, update: Partial<Account>) {
    editGroup({
      ...group,
      accounts: group.accounts.map((item) =>
        item.id === id ? { ...item, ...update } : item,
      ),
    });
  }
  async function save() {
    if (!data || working || busy) return;
    if (
      data.groups.some(
        (group) =>
          !group.name.trim() ||
          group.accounts.some(
            (account) =>
              !account.name.trim() ||
              !account.base_url.trim() ||
              !account.model.trim(),
          ),
      )
    ) {
      setMessage(
        "Укажите название каждой группы, адрес и модель каждого подключения.",
      );
      return;
    }
    setWorking(true);
    try {
      const {
        revision,
        active_group,
        switch_accounts,
        fallback_groups,
        groups,
      } = data;
      const saved = await request<Preferences>("/provider-groups", "PUT", {
        revision,
        active_group,
        switch_accounts,
        fallback_groups,
        local_fallback_model: data.local_fallback_model,
        groups: groups.map((group) => ({
          id: group.id,
          name: group.name,
          accounts: group.accounts.map(
            ({ id, name, base_url, model, key }) => ({
              id,
              name,
              base_url,
              model,
              key,
            }),
          ),
        })),
      });
      setData(saved);
      setDirty(false);
      setMessage("Облачные группы сохранены.");
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setWorking(false);
    }
  }
  async function readBack() {
    setWorking(true);
    try {
      setData(await request<Preferences>("/provider-groups"));
      setDirty(false);
      setMessage("");
    } catch (error) {
      onError(error);
    } finally {
      setWorking(false);
    }
  }
  async function check(group: Group, account: Account) {
    setWorking(true);
    try {
      const health = await request<Pick<Account, "code" | "retry_after">>(
        "/provider-groups/" + account.id + "/check",
        "POST",
      );
      setData(
        (value) =>
          value && {
            ...value,
            groups: value.groups.map((item) =>
              item.id === group.id
                ? {
                    ...item,
                    accounts: item.accounts.map((entry) =>
                      entry.id === account.id ? { ...entry, ...health } : entry,
                    ),
                  }
                : item,
            ),
          },
      );
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setWorking(false);
    }
  }

  const disabled = working || busy;
  const active = data?.groups.find((item) => item.id === data.active_group);
  const primary = active?.accounts[0];
  return (
    <details className="card provider-groups">
      <summary>Облачные группы</summary>
      <p className="help">
        Работают с сохранённым движком «Совместимый API» для обычных ответов.
        Группе передаётся текущий запрос, история и память остаются на
        устройстве.
      </p>
      {provider === "compatible" && primary && !dirty && (
        <p>
          Основное подключение · {active?.name} / {primary.name} /{" "}
          {primary.model}
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {!data && !message && <p role="status">Загрузка настроек…</p>}
      {data && (
        <form
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <label>
            Основная группа
            <select
              value={data.active_group || ""}
              disabled={disabled}
              onChange={(event) => {
                const next = event.currentTarget.value || null;
                edit({
                  active_group: next,
                  fallback_groups: next
                    ? data.fallback_groups.filter((id) => id !== next)
                    : [],
                });
              }}
            >
              <option value="">Группы выключены</option>
              {data.groups.map((group) => (
                <option key={group.id} value={group.id}>
                  {group.name}
                </option>
              ))}
            </select>
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={data.switch_accounts}
              disabled={disabled}
              onChange={(event) =>
                edit({ switch_accounts: event.currentTarget.checked })
              }
            />
            Переключать аккаунты внутри группы по порядку
          </label>
          {data.active_group && (
            <label>
              Локальная модель на случай сбоя
              <input
                maxLength={200}
                disabled={disabled}
                value={data.local_fallback_model}
                placeholder="Не использовать"
                onChange={(event) =>
                  edit({ local_fallback_model: event.currentTarget.value })
                }
              />
              <small>
                Укажите тег модели в локальном Ollama WileyAI. Лимит на весь
                запрос — три попытки, включая локальный резерв.
              </small>
            </label>
          )}
          {data.groups.some((group) => group.id !== data.active_group) &&
            data.active_group && (
              <fieldset className="provider-group" disabled={disabled}>
                <legend>Резервные группы</legend>
                {data.groups
                  .filter((group) => group.id !== data.active_group)
                  .map((group) => (
                    <label key={group.id} className="checkbox">
                      <input
                        type="checkbox"
                        checked={data.fallback_groups.includes(group.id)}
                        onChange={(event) =>
                          edit({
                            fallback_groups: event.currentTarget.checked
                              ? [...data.fallback_groups, group.id]
                              : data.fallback_groups.filter(
                                  (id) => group.id !== id,
                                ),
                          })
                        }
                      />
                      {group.name}
                    </label>
                  ))}
                {data.fallback_groups.map((id, index) => {
                  const name = data.groups.find(
                    (group) => group.id === id,
                  )?.name;
                  return (
                    <div key={id} className="button-row">
                      <span>
                        {index + 1}. {name}
                      </span>
                      {index > 0 && (
                        <button
                          type="button"
                          className="subtle"
                          aria-label={`Поднять группу ${name}`}
                          onClick={() =>
                            edit({
                              fallback_groups: reorder(
                                data.fallback_groups,
                                index,
                                -1,
                              ),
                            })
                          }
                        >
                          ↑
                        </button>
                      )}
                    </div>
                  );
                })}
              </fieldset>
            )}
          {data.groups.map((group) => (
            <details key={group.id} className="provider-group">
              <summary>
                {group.name} · {group.accounts.length}
              </summary>
              <label>
                Имя группы
                <input
                  value={group.name}
                  maxLength={70}
                  required
                  disabled={disabled}
                  onChange={(event) =>
                    editGroup({ ...group, name: event.currentTarget.value })
                  }
                />
              </label>
              {group.accounts.map((account, index) => (
                <details key={account.id} className="provider-account">
                  <summary>
                    {index + 1}. {account.name} ·{" "}
                    {healthLabels[account.code] || "Проверка не прошла"}
                  </summary>
                  <div className="two-columns">
                    <label>
                      Имя подключения
                      <input
                        value={account.name}
                        maxLength={70}
                        required
                        disabled={disabled}
                        onChange={(event) =>
                          editAccount(group, account.id, {
                            name: event.currentTarget.value,
                          })
                        }
                      />
                    </label>
                    <label>
                      Шаблон адреса
                      <select
                        value={
                          data.templates.some(
                            (item) => item.base_url === account.base_url,
                          )
                            ? account.base_url
                            : ""
                        }
                        disabled={disabled}
                        onChange={(event) => {
                          const address = event.currentTarget.value;
                          editAccount(group, account.id, {
                            base_url: address,
                            key: "",
                            has_key: false,
                            code: "unchecked",
                          });
                        }}
                      >
                        <option value="">Свой HTTPS API</option>
                        {data.templates.map((item) => (
                          <option key={item.base_url} value={item.base_url}>
                            {item.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Корневой адрес API
                      <input
                        type="url"
                        maxLength={600}
                        required
                        placeholder="https://сервер/v1"
                        value={account.base_url}
                        disabled={disabled}
                        onChange={(event) =>
                          editAccount(group, account.id, {
                            base_url: event.currentTarget.value,
                            key: "",
                            has_key: false,
                            code: "unchecked",
                          })
                        }
                      />
                    </label>
                    <label>
                      Идентификатор модели
                      <input
                        value={account.model}
                        maxLength={200}
                        required
                        disabled={disabled}
                        onChange={(event) =>
                          editAccount(group, account.id, {
                            model: event.currentTarget.value,
                            code: "unchecked",
                          })
                        }
                      />
                    </label>
                  </div>
                  <label>
                    Ключ API подключения
                    <input
                      type="password"
                      autoComplete="off"
                      maxLength={1024}
                      value={account.key || ""}
                      disabled={disabled}
                      placeholder={
                        account.has_key
                          ? "Сохранён в Windows"
                          : "Оставьте пустым, если доступ открытый"
                      }
                      onChange={(event) =>
                        editAccount(group, account.id, {
                          key: event.currentTarget.value || (account.has_key ? undefined : ""),
                          code: "unchecked",
                        })
                      }
                    />
                  </label>
                  {!!account.retry_after && (
                    <small>Повтор через {account.retry_after} с.</small>
                  )}
                  <div className="button-row">
                    <button
                      type="button"
                      className="subtle"
                      disabled={disabled || dirty}
                      onClick={() => void check(group, account)}
                    >
                      Проверить модель
                    </button>
                    {account.has_key && (
                      <button
                        type="button"
                        className="subtle"
                        disabled={disabled}
                        onClick={() =>
                          editAccount(group, account.id, {
                            key: "",
                            has_key: false,
                            code: "unchecked",
                          })
                        }
                      >
                        Убрать ключ
                      </button>
                    )}
                    {index > 0 && (
                      <button
                        type="button"
                        className="subtle"
                        disabled={disabled}
                        aria-label={`Поднять подключение ${account.name}`}
                        onClick={() =>
                          editGroup({
                            ...group,
                            accounts: reorder(group.accounts, index, -1),
                          })
                        }
                      >
                        ↑
                      </button>
                    )}
                    {group.accounts.length > 1 && (
                      <button
                        type="button"
                        className="subtle danger"
                        disabled={disabled}
                        onClick={() =>
                          editGroup({
                            ...group,
                            accounts: group.accounts.filter(
                              (item) => item.id !== account.id,
                            ),
                          })
                        }
                      >
                        Удалить подключение
                      </button>
                    )}
                  </div>
                </details>
              ))}
              <div className="button-row">
                <button
                  type="button"
                  className="subtle"
                  disabled={disabled}
                  onClick={() =>
                    editGroup({
                      ...group,
                      accounts: [...group.accounts, newAccount()],
                    })
                  }
                >
                  Добавить подключение
                </button>
                <button
                  type="button"
                  className="subtle danger"
                  disabled={disabled}
                  onClick={() =>
                    edit({
                      groups: data.groups.filter(
                        (item) => item.id !== group.id,
                      ),
                      active_group:
                        data.active_group === group.id
                          ? null
                          : data.active_group,
                      fallback_groups: data.fallback_groups.filter(
                        (id) => id !== group.id,
                      ),
                    })
                  }
                >
                  Удалить группу
                </button>
              </div>
            </details>
          ))}
          <div className="button-row">
            <button
              type="button"
              className="subtle"
              disabled={disabled}
              onClick={() =>
                edit({
                  groups: [
                    ...data.groups,
                    {
                      id: crypto.randomUUID(),
                      name: "Новая группа",
                      accounts: [newAccount()],
                    },
                  ],
                })
              }
            >
              Добавить группу
            </button>
            <button
              type="submit"
              className="outline"
              disabled={disabled || !dirty}
            >
              Сохранить облачные группы
            </button>
            {dirty && (
              <button
                type="button"
                className="subtle"
                disabled={disabled}
                onClick={() => void readBack()}
              >
                Отменить правки
              </button>
            )}
          </div>
        </form>
      )}
    </details>
  );
}
