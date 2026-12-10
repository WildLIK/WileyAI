package ru.wildlik.wileyai.mobile;

import java.util.regex.Pattern;

/** Speak the clock's verified display form with Russian units. Other text stays verbatim. */
final class VoicePronunciation {
    private static final Pattern PHONE_TIME=Pattern.compile("Сейчас ([01][0-9]|2[0-3]):([0-5][0-9]) по времени телефона\\.");
    private static final String[] SMALL={"ноль","один","два","три","четыре","пять","шесть","семь","восемь","девять",
        "десять","одиннадцать","двенадцать","тринадцать","четырнадцать","пятнадцать","шестнадцать","семнадцать","восемнадцать","девятнадцать"};
    private static final String[] TENS={"","","двадцать","тридцать","сорок","пятьдесят"};

    static String forSpeech(String text){
        var clock=PHONE_TIME.matcher(text);
        if(!clock.matches())return text;
        int hours=Integer.parseInt(clock.group(1)),minutes=Integer.parseInt(clock.group(2));
        if(hours==0&&minutes==0)return "Сейчас полночь по времени телефона.";
        String time=number(hours,false)+" "+unit(hours,"час","часа","часов");
        time+=minutes==0?" ровно":" "+number(minutes,true)+" "+unit(minutes,"минута","минуты","минут");
        return "Сейчас "+time+" по времени телефона.";
    }

    private static String number(int value,boolean feminine){
        if(value==1&&feminine)return "одна";
        if(value==2&&feminine)return "две";
        if(value<SMALL.length)return SMALL[value];
        return TENS[value/10]+(value%10==0?"":" "+number(value%10,feminine));
    }

    private static String unit(int value,String singular,String few,String plural){
        if(value>=11&&value<=14)return plural;
        int last=value%10;
        if(last==1)return singular;
        return last>=2&&last<=4?few:plural;
    }

    private VoicePronunciation(){}
}
