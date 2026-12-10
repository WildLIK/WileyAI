import type { ResponseStyle } from "./api";

const options: ReadonlyArray<readonly [ResponseStyle, string]> = [
  ["default", "Обычный"],
  ["concise", "Кратко"],
  ["stepwise", "По шагам"],
  ["detailed", "Подробно"],
];

export function PersonalityStyle({
  value,
  onChange,
}: {
  value: ResponseStyle;
  onChange: (style: ResponseStyle) => void;
}) {
  return (
    <label>
      Стиль ответа
      <select
        value={value}
        onChange={(event) => {
          const option = options.find(([key]) => key === event.target.value);
          if (option) onChange(option[0]);
        }}
      >
        {options.map(([key, title]) => (
          <option value={key} key={key}>
            {title}
          </option>
        ))}
      </select>
    </label>
  );
}
