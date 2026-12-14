package ru.wildlik.wileyai.mobile;

import java.text.Normalizer;
import java.util.*;
import java.util.regex.Pattern;

/** Small lexical retrieval. A result must share a meaningful term with the query. */
final class MemoryRetriever {
    record Candidate(String text, boolean important, String category) {}
    private static final Set<String> STOP=Set.of("что","как","какой","какая","какое","какие","меня","мне","мои","моя","моей","мое","мой","помнишь","помнишься","расскажи","предпочитаю","предпочитаешь","люблю","любимый","любимая","пользуюсь","какого","этот","это","the","what","about","my","you","and","are");
    private static final Pattern RUSSIAN = Pattern.compile("[а-я]+");
    private static final Pattern ENDING = Pattern.compile("(иями|ами|ями|ого|ему|ыми|ими|ах|ях|ом|ем|ий|ый|ой|ая|ое|ие|ую|ые|а|я|ы|и|у|е)$");
    private static final Pattern CREDENTIAL = Pattern.compile(
        "(?iu)(?:\\b(?:парол\\p{L}*|секретн\\p{L}*\\s+ключ\\p{L}*|токен\\p{L}*|password|api[ _-]?(?:key|ключ\\p{L}*)|access[ _-]?token|bearer)\\s*(?:[:=]|\\bмой\\b)|(?:sk-[a-z0-9_-]{16,}|AIza[a-z0-9_-]{30,}|gh[pousr]_[a-z0-9_]{20,}|github_pat_[a-z0-9_]{20,}|eyJ[a-z0-9_-]{8,}\\.[a-z0-9_-]{8,}\\.[a-z0-9_-]{8,}|-----BEGIN [^-]+ PRIVATE KEY-----|\\bbearer\\s+[a-z0-9._~+/-]{8,}))");
    private static final Pattern SECRET_LABEL=Pattern.compile("(?iu)\\b(?:пароль|password|api[ _-]?(?:key|ключ)|токен (?:доступа|авторизации))\\b");

    static String normalized(String text){
        return Normalizer.normalize(text,Normalizer.Form.NFKC).toLowerCase(Locale.ROOT).replace('ё','е');
    }

    static boolean safeToRemember(String text){
        if(text==null)return false;
        String normalized=normalized(text);
        return !SECRET_LABEL.matcher(normalized).find()&&!CREDENTIAL.matcher(normalized).find();
    }

    private static Set<String> terms(String value){
        Set<String> terms=new LinkedHashSet<>();
        for(String word:normalized(value).split("[^\\p{L}\\p{N}]+")){
            if(word.length()<3||STOP.contains(word))continue;
            String stem=word;
            if(RUSSIAN.matcher(word).matches()&&word.length()>4){
                stem=ENDING.matcher(word).replaceFirst("");
                if(stem.length()<3)stem=word;
            }
            terms.add(stem);
        }
        return terms;
    }

    static String indexedText(String value){
        return " "+String.join(" ",terms(value))+" ";
    }

    static List<String> searchKeys(String request){
        return terms(request).stream().map(term -> prefixMatch(term) ? term.substring(0, 5) : term)
            .distinct().limit(12).collect(java.util.stream.Collectors.toList());
    }

    static boolean prefixMatch(String term) {
        return term.length() >= 5 && RUSSIAN.matcher(term).matches();
    }

    static String matchExpression(List<String> terms){
        List<String> tokens=new ArrayList<>();
        for(String term:terms)tokens.add("\""+term+(prefixMatch(term)?"*":"")+"\"");
        return String.join(" OR ",tokens);
    }

    static List<Candidate> select(String request,List<Candidate> entries,int limit,int maxChars){
        if(limit<=0||maxChars<=0)return List.of();
        Set<String> query=terms(request);if(query.isEmpty())return List.of();
        record Scored(Candidate item,int score,int index){}
        List<Scored> scored=new ArrayList<>();int index=0;
        for(Candidate entry:entries){
            Set<String> tokens=terms(entry.text());int overlap=0;
            for(String term:query){
                boolean match=tokens.contains(term);
                if (!match && prefixMatch(term)) {
                    String prefix = term.substring(0, 5);
                    match = tokens.stream().anyMatch(token -> prefixMatch(token) && token.startsWith(prefix));
                }
                if(match)overlap++;
            }
            if(overlap>0)scored.add(new Scored(entry,overlap*10+(entry.important()?2:0),index));
            index++;
        }
        scored.sort(Comparator.comparingInt(Scored::score).reversed().thenComparingInt(Scored::index));
        List<Candidate> result=new ArrayList<>();Set<String> seen=new HashSet<>();int used=0;
        for(Scored item:scored){String text=item.item().text().trim();String key=normalized(text).replaceAll("\\s+"," ");
            if(!seen.add(key)||text.length()>maxChars-used)continue;
            result.add(item.item());used+=text.length();if(result.size()>=limit)break;
        }
        return result;
    }
    private MemoryRetriever(){}
}
