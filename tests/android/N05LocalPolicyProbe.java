package ru.wildlik.wileyai.mobile;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;

public final class N05LocalPolicyProbe {
    public static void main(String[] args) throws Exception {
        var reader = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        String raw;
        while ((raw = reader.readLine()) != null) {
            String[] row = raw.split("\\t", -1);
            String input = decode(row[1]);
            switch (row[0]) {
                case "calculate" -> System.out.println(encode(LocalArithmetic.answer(input)));
                case "index" -> System.out.println(encode(MemoryRetriever.indexedText(input)));
                case "query" -> System.out.println(encode(MemoryRetriever.matchExpression(MemoryRetriever.searchKeys(input))));
                case "select" -> {
                    var records = new ArrayList<MemoryRetriever.Candidate>();
                    for (int i = 2; i < row.length; i++) {
                        records.add(new MemoryRetriever.Candidate(decode(row[i]), false, "fact"));
                    }
                    var selected = MemoryRetriever.select(input, records, 3, 600);
                    var output = selected.stream().map(entry -> encode(entry.text())).toList();
                    System.out.println(String.join("\t", output));
                }
                default -> throw new AssertionError("Unexpected probe operation");
            }
        }
    }

    private static String decode(String encoded) {
        return new String(Base64.getDecoder().decode(encoded), StandardCharsets.UTF_8);
    }

    private static String encode(String text) {
        return text == null ? "" : Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }
}
