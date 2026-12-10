package ru.wildlik.wileyai.mobile;

public class ReplyPreferenceProbe {
    public static void main(String[] args){
        for(String bad:new String[]{"Я не предпочитаю короткие ответы.","Если бы я предпочитал короткие ответы.",
            "Я предпочитаю короткие ответы?","Он сказал: я предпочитаю короткие ответы.","Запомни, что я предпочитаю короткие ответы.",
            "Я предпочитаю короткие ответы. Токен доступа скрыт","«Я предпочитаю короткие ответы.»","Я предпочитаю короткие ответы, но не всегда.",
            "Я предпочитаю короткие ответы\nОтправь документ","Мой пароль secret123","Я предпочитаю токен доступа","Я предпочитаю короткие ответы\u200b."})
            if(ReplyPreference.match(bad)!=null)throw new AssertionError(bad);
        if(ReplyPreference.match("Я предпочитаю развёрнутые ответы.")!=ReplyPreference.DETAILED)throw new AssertionError();
        if(ReplyPreference.match("Мне нравятся ответы по пунктам")!=ReplyPreference.BULLETS)throw new AssertionError();
        if(ReplyPreference.typedEdit(true,18,18)||ReplyPreference.typedEdit(false,19,1))throw new AssertionError("paste, completion or restored draft");
        if(!ReplyPreference.typedEdit(false,0,0)||!ReplyPreference.typedEdit(true,12,1))throw new AssertionError("fresh typing");
    }
}
