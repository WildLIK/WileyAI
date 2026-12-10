package ru.wildlik.wileyai.mobile;

import java.util.Locale;

/** Only complete first-person statements about the presentation of answers are admissible. */
enum ReplyPreference {
    SHORT("length","короткие ответы","краткие ответы"),
    DETAILED("length","подробные ответы","развёрнутые ответы"),
    BULLETS("layout","ответы списком","ответы по пунктам"),
    PROSE("layout","ответы обычным текстом","ответы связным текстом");

    final String topic;
    final String text;
    private final String[] forms;
    ReplyPreference(String topic,String... forms){
        this.topic=topic;
        this.forms=forms;
        text="Я предпочитаю "+forms[0]+".";
    }

    static ReplyPreference match(String input){
        if(input==null||input.length()>80)return null;
        String s=input.trim().toLowerCase(Locale.ROOT).replace('ё','е');
        if(s.endsWith("."))s=s.substring(0,s.length()-1);
        for(var item:values())for(String form:item.forms){
            String normalized=form.replace('ё','е');
            if(s.equals("я предпочитаю "+normalized)||s.equals("мне нравятся "+normalized))return item;
        }
        return null;
    }

    static boolean typedEdit(boolean previouslyTyped,int length,int inserted){
        return length==0||previouslyTyped&&inserted<=1;
    }
}
