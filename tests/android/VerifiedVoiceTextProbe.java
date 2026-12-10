package ru.wildlik.wileyai.mobile;

import java.util.List;

public final class VerifiedVoiceTextProbe {
    public static void main(String[] args) {
        if(args.length>0&&args[0].equals("grammar")){System.out.print(VerifiedVoiceText.GRAMMAR);return;}
        VerifiedVoiceText input=new VerifiedVoiceText();
        check(input.accept("<wiley_ans",false).speech().isEmpty());
        var partial=input.accept("<wiley_answer>Первое предложение готово. Следующ",false);
        check(partial.speech().equals(List.of("Первое предложение готово."))&&!partial.complete());
        var repeated=input.accept("<wiley_answer>Первое предложение готово. Следующ",false);
        check(repeated.speech().isEmpty());
        var complete=input.accept("<wiley_answer>Первое предложение готово. Следующее тоже.</wiley_answer>",true);
        check(complete.complete()&&complete.speech().equals(List.of("Следующее тоже.")));
        check(!complete.visible().contains("wiley_answer"));

        check(new VerifiedVoiceText().accept("<think>Скрытые данные</think>",true).rejected());
        check(new VerifiedVoiceText().accept("<wiley_answer>Видимая часть. <tool_call>",false).speech().isEmpty());
        check(new VerifiedVoiceText().accept("<wiley_answer>＜think＞Скрыто",false).rejected());
        check(new VerifiedVoiceText().accept("<wiley_answer>{\"tool\":1}</wiley_answer>",true).rejected());
        check(new VerifiedVoiceText().accept("<wiley_answer>Строка. </wiley_answer> хвост",true).rejected());
        check(new VerifiedVoiceText().accept("<wiley_answer>Недописанная строка",true).speech().isEmpty());

        var cut=new VerifiedVoiceText();
        check(cut.accept("<wiley_answer>Готовое предложение. Дальше",false).speech().size()==1);
        var incomplete=cut.accept("<wiley_answer>Готовое предложение. Дальше",true);
        check(!incomplete.complete()&&incomplete.speech().isEmpty());
        check(incomplete.visible().equals("Готовое предложение. Дальше"));

        var rewound=new VerifiedVoiceText();
        rewound.accept("<wiley_answer>Первый вариант. ",false);
        check(rewound.accept("<wiley_answer>Перезаписано. </wiley_answer>",true).rejected());
    }

    private static void check(boolean value){if(!value)throw new AssertionError("voice output invariant");}
}
