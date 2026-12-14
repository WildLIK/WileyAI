package ru.wildlik.wileyai.mobile;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/** Bounded, read-only calculation for a whole, explicitly phrased request. */
final class LocalArithmetic {
    private static final List<String> WORDS = List.of(
            "ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять", "десять");
    private static final String NUMBER = "(?:[-−]?[0-9]{1,10}(?:[.,][0-9]{1,6})?|" + String.join("|", WORDS) + ")";
    private static final Pattern REQUEST = Pattern.compile(
            "(?:сколько будет|посчитай) (" + NUMBER + ")\\s*"
            + "(\\+|[-−]|[×*]|[÷/]|плюс|минус|умножить на|(?:раз)?делить на)\\s*(" + NUMBER + ")[?!.]?");
    private static final Pattern WHITESPACE = Pattern.compile("(?U)\\s+");

    static String answer(String text) {
        if (text.length() > 128) return null;
        var match = REQUEST.matcher(WHITESPACE.matcher(text.toLowerCase(Locale.ROOT)).replaceAll(" ").trim());
        if (!match.matches()) return null;

        BigDecimal left = number(match.group(1)), right = number(match.group(3));
        BigDecimal result;
        boolean approximate = false;
        switch (match.group(2)) {
            case "+", "плюс" -> result = left.add(right);
            case "-", "−", "минус" -> result = left.subtract(right);
            case "*", "×", "умножить на" -> result = left.multiply(right);
            default -> {
                if (right.signum() == 0) return "Деление на ноль не определено.";
                result = left.divide(right, 12, RoundingMode.HALF_EVEN);
                approximate = result.multiply(right).compareTo(left) != 0;
            }
        }
        String formatted = result.stripTrailingZeros().toPlainString().replace('.', ',');
        return approximate ? "Приблизительно " + formatted + "." : formatted;
    }

    private static BigDecimal number(String text) {
        int index = WORDS.indexOf(text);
        return index >= 0 ? BigDecimal.valueOf(index)
                : new BigDecimal(text.replace(',', '.').replace('−', '-'));
    }

    private LocalArithmetic() {}
}
