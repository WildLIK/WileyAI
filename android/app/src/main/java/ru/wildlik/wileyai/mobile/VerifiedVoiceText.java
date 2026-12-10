package ru.wildlik.wileyai.mobile;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;

/** A separate, native grammar-constrained visible answer channel for local voice. */
final class VerifiedVoiceText {
    static final String SETTING="assistant_streaming_tts";
    static final String OPEN="<wiley_answer>",CLOSE="</wiley_answer>";
    private static final String LIMIT_SUFFIX="\n\n[Достигнут лимит ответа для этой модели]";
    static final String GRAMMAR="root ::= \""+OPEN+"\" content \""+CLOSE+"\"\n"
        +"content ::= unit+\n"
        +"unit ::= [^<>{}\\x5b\\x5d\\x60\\x00-\\x1f\\x7f] | \"\\n\"\n";
    private static final int MAX_RAW=8192,MAX_FRAGMENT=320;
    private String previous="",visible="";
    private int offered;
    private boolean rejected;
    record Reply(String visible,List<String> speech,boolean complete,boolean rejected) {}

    Reply accept(String cumulative,boolean finalInput){
        if(rejected)return reject();
        if(cumulative==null||cumulative.length()>MAX_RAW)return reject();
        String packet=cumulative;
        if(finalInput&&packet.endsWith(LIMIT_SUFFIX))packet=packet.substring(0,packet.length()-LIMIT_SUFFIX.length());
        if(!packet.startsWith(previous))return reject();
        previous=packet;
        if(!packet.startsWith(OPEN))return !finalInput&&OPEN.startsWith(packet)?snapshot(List.of(),false):reject();
        String body=packet.substring(OPEN.length());
        int angle=body.indexOf('<');
        boolean complete=false;
        if(angle>=0){
            String closing=body.substring(angle);
            if(closing.startsWith(CLOSE)&&closing.substring(CLOSE.length()).trim().isEmpty())complete=true;
            else if(!CLOSE.startsWith(closing))return reject();
            body=body.substring(0,angle);
        }
        if(!voiceText(body))return reject();
        visible=body;
        List<String> speech=new ArrayList<>();
        if(!finalInput||complete)fragments(body,complete,speech);
        return snapshot(speech,complete);
    }

    private static boolean voiceText(String body){
        String normalized=Normalizer.normalize(body,Normalizer.Form.NFKC);
        return normalized.codePoints().noneMatch(character->"<>{}[]`".indexOf(character)>=0
            ||(Character.isISOControl(character)&&character!='\n')||Character.getType(character)==Character.FORMAT
            ||(character>=0xd800&&character<=0xdfff));
    }

    private void fragments(String body,boolean complete,List<String> speech){
        int start=offered;
        for(int i=start;i<body.length();i++){
            char character=body.charAt(i);
            boolean boundary=character=='\n'||(".!?…".indexOf(character)>=0
                &&(i+1<body.length()?Character.isWhitespace(body.charAt(i+1)):complete));
            if(boundary||(i-start>=MAX_FRAGMENT&&Character.isWhitespace(character))){
                offer(speech,body,start,i+1);
                start=i+1;
            }
        }
        if(complete&&start<body.length())offer(speech,body,start,body.length());
    }

    private void offer(List<String> result,String body,int start,int end){
        offered=end;
        String fragment=body.substring(start,end).trim();
        if(!fragment.isEmpty())result.add(fragment);
    }

    private Reply snapshot(List<String> speech,boolean complete){return new Reply(visible.trim(),List.copyOf(speech),complete,false);}

    private Reply reject(){rejected=true;return new Reply(visible.trim(),List.of(),false,true);}
}
