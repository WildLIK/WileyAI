package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

public final class StreamingLocalVoiceProbe {
    public static void main(String[] args) {
        Context context=new Context();
        var audio=context.getSystemService(android.media.AudioManager.class);
        List<String> errors=new ArrayList<>();
        LocalVoice voice=new LocalVoice(context,new LocalVoiceProbe.Prefs(),errors::add);
        AtomicInteger done=new AtomicInteger();
        var stream=voice.beginStream(done::incrementAndGet,null);
        Looper.drain();
        check(audio.focusRequests==0);
        stream.offer("Первое предложение.");
        Looper.drain();
        var engine=TextToSpeech.last;
        check(engine.submissions.equals(List.of("Первое предложение."))&&audio.focusRequests==1);
        String early=engine.id;
        stream.offer("Второе предложение.");
        stream.offer("Третье предложение.");
        stream.finish();
        check(engine.submissions.size()==1&&done.get()==0);
        engine.listener.onDone(early);Looper.drain();
        check(engine.submissions.size()==2&&audio.focusRequests==1&&done.get()==0);
        engine.listener.onDone(early);Looper.drain();
        check(engine.submissions.size()==2);
        engine.listener.onDone(engine.id);Looper.drain();
        check(engine.submissions.size()==3&&audio.focusRequests==1&&done.get()==0);
        engine.listener.onDone(engine.id);Looper.drain();
        check(done.get()==1&&audio.abandons==1&&!voice.speaking());

        stream=voice.beginStream(done::incrementAndGet,null);
        stream.offer("Будет отменено.");Looper.drain();
        var stale=engine.id;
        voice.stop();
        stream.offer("Это не должно звучать.");
        engine.listener.onDone(stale);Looper.drain();
        check(engine.submissions.size()==4&&done.get()==1&&audio.abandons==2);

        stream=voice.beginStream(done::incrementAndGet,null);
        stream.offer("После паузы поток завершается.");Looper.drain();
        engine.listener.onDone(engine.id);Looper.drain();
        check(done.get()==1);
        Handler.fireDelayed(2500);Looper.drain();
        check(done.get()==2&&audio.abandons==3&&!voice.speaking());
        stream.offer("Поздняя реплика не открывает фокус.");Looper.drain();
        check(audio.focusRequests==3);

        stream=voice.beginStream(done::incrementAndGet,null);
        stream.offer("Тест отказа воспроизведения.");Looper.drain();
        engine.listener.onError(engine.id);Looper.drain();
        check(done.get()==3&&audio.abandons==4&&errors.size()==1);

        int before=engine.submissions.size();
        stream=voice.beginStream(done::incrementAndGet,null);
        stream.offer("Первый сегмент длинного ответа.");Looper.drain();
        for(int i=0;i<10;i++)stream.offer("Следующий сегмент номер "+i+".");
        stream.finish();
        check(engine.submissions.size()==before+1);
        for(int i=0;i<8&&voice.speaking();i++){engine.listener.onDone(engine.id);Looper.drain();}
        check(engine.submissions.size()==before+5&&!voice.speaking()&&done.get()==4&&audio.focusRequests==5);

        stream=voice.beginStream(done::incrementAndGet,null);
        audio.result=android.media.AudioManager.AUDIOFOCUS_REQUEST_FAILED;
        stream.offer("Этот сегмент нельзя произносить без фокуса.");Looper.drain();
        check(engine.submissions.size()==before+5&&done.get()==5&&!voice.speaking()&&errors.size()==2);
        voice.close();
    }

    private static void check(boolean value){if(!value)throw new AssertionError("stream playback invariant");}
}
