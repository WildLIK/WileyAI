package ru.wildlik.wileyai.mobile;

import android.app.NotificationManager;
import android.content.*;
import android.media.*;
import android.media.session.*;
import android.os.*;
import android.util.Log;
import android.view.KeyEvent;
import java.util.*;
import java.util.function.Consumer;

/** Routes media commands and confirms state changes without repeating transport commands. */
final class PlayerControl {
    private static final Handler main=new Handler(Looper.getMainLooper());
    private static boolean changing;
    private static Job activeJob;
    static void cancelPending(){if(activeJob!=null)activeJob.cancel();}
    static ComponentName listener(Context context) { return new ComponentName(context,MediaAccessService.class); }
    static boolean permitted(Context context) {
        if(Build.VERSION.SDK_INT>=27)return ((NotificationManager)context.getSystemService(Context.NOTIFICATION_SERVICE)).isNotificationListenerAccessGranted(listener(context));
        String enabled=android.provider.Settings.Secure.getString(context.getContentResolver(),"enabled_notification_listeners");
        if(enabled!=null)for(String name:enabled.split(":"))if(listener(context).equals(ComponentName.unflattenFromString(name)))return true;
        return false;
    }
    static List<MediaController> sessions(Context context) {
        if(!permitted(context)) return Collections.emptyList();
        Set<String> allowed=PlayerTargets.allowed(context); List<MediaController> result=new ArrayList<>();
        for(MediaController controller:((MediaSessionManager)context.getSystemService(Context.MEDIA_SESSION_SERVICE)).getActiveSessions(listener(context))) if(allowed.contains(controller.getPackageName())) result.add(controller);
        return result;
    }
    static void execute(Context context,PhoneCommands.Action action,Consumer<String> reply) {
        execute(context,action,"",(display,spoken)->reply.accept(display));
    }
    static void execute(Context context,PhoneCommands.Action action,String request,PhoneActionReply reply) {
        execute(context,action,request,intent->context.startActivity(intent),()->true,reply);
    }
    static void execute(Context context,PhoneCommands.Action action,String request,Consumer<Intent> launch,java.util.function.BooleanSupplier active,PhoneActionReply reply) {
        if(Looper.myLooper()!=Looper.getMainLooper()) { main.post(()->execute(context,action,request,launch,active,reply)); return; }
        if(!active.getAsBoolean()) { reply.accept("Действие отменено."); return; }
        boolean universal=MediaSessions.enabled(context);
        if(!universal && action.target.startsWith("app:")) {
            reply.accept("Для управления этим плеером включите универсальный режим в «Музыка и YouTube».");
            return;
        }
        boolean allowed=permitted(context);
        if((!universal||!allowed)&&action.target.isEmpty()&&(action.value.equals("status")||action.value.equals("player"))) {
            MediaSessions.ensure(context);
            if(unknownPlayback(context,action.value,reply))return;
        }
        if(!allowed) {
            if(!universal && action.target.isEmpty() && Arrays.asList("play","pause","next","previous").contains(action.value)) { legacy(context,action.value); reply.accept("Команда отправлена активному плееру Android. Для выбора плеера и проверки результата подключите «Музыка и YouTube» в Компонентах."); }
            else reply.accept("Подключите управление в «Компоненты → Музыка и YouTube». Android требует доступ к медиасессиям через настройки доступа к уведомлениям.");
            return;
        }
        if(MusicLaunchCoordinator.busy()){reply.accept("Дождитесь результата предыдущего запуска музыки.");return;}
        try {
            if(universal) { universal(context,action,request,launch,active,reply); return; }
            List<MediaController> candidates=sessions(context); String pkg=action.target.isEmpty()?"":PlayerTargets.packageName(context,action.target);
            if(!action.target.isEmpty() && pkg.isEmpty()) { reply.accept("Сначала выберите приложение в «Музыка и YouTube»."); return; }
            if(!pkg.isEmpty()) candidates.removeIf(item->!item.getPackageName().equals(pkg));
            List<MediaController> playing=new ArrayList<>(); for(MediaController item:candidates) if(item.getPlaybackState()!=null && item.getPlaybackState().getState()==PlaybackState.STATE_PLAYING) playing.add(item);
            if(!playing.isEmpty()) candidates=playing;
            if(candidates.size()>1) { reply.accept("Уточните плеер: «пауза в музыке» или «пауза в Ютубе»."); return; }
            if(candidates.isEmpty()) { if(action.target.equals("music")&&action.value.equals("play")&&!pkg.isEmpty()){MusicLaunchCoordinator.start(context,pkg,request,launch,active,reply);return;}reply.accept("Активный плеер не найден. Откройте "+(pkg.isEmpty()?"музыку или YouTube":PlayerTargets.label(context,pkg))+" и запустите трек или видео."); return; }
            if(action.target.equals("music")&&action.value.equals("play")&&!pkg.isEmpty()&&candidates.size()==1){
                PlaybackState state=candidates.get(0).getPlaybackState();
                if(state==null||state.getState()==PlaybackState.STATE_NONE){MusicLaunchCoordinator.start(context,pkg,request,launch,active,reply);return;}
            }
            operate(context,candidates.get(0),action.value,request,reply);
        } catch(SecurityException revoked) { reply.accept("Доступ к медиасессиям отозван. Подключите его снова в «Музыка и YouTube»."); }
        catch(RuntimeException unavailable) { reply.accept("Не удалось связаться с плеером. Откройте его и повторите команду."); }
    }

    private static void universal(Context context,PhoneCommands.Action action,String request,
                                  Consumer<Intent> launch,java.util.function.BooleanSupplier active,PhoneActionReply reply) {
        if(MediaSessions.ensure(context)!=MediaSessions.Access.AVAILABLE) {
            reply.accept("Android пока не предоставил список медиасессий. Проверьте доступ в «Музыка и YouTube».");
            return;
        }
        String verb=action.value, target=action.target;
        String cleaned=PhoneCommands.cleanRequest(request.replaceFirst("(?iu) на (?:телефоне|смартфоне)[.!? ]*$",""));
        String named=MediaCommands.namedPlayer(cleaned);
        String music=PlayerTargets.packageName(context,"music");
        boolean musicRole=target.equals("music") && named.isEmpty() && !cleaned.isEmpty();
        boolean coldStart=musicRole && verb.equals("play")
                && cleaned.toLowerCase(Locale.ROOT).matches("(?:включи(?:ть)?|запусти(?:ть)?) музыку");
        if(target.startsWith("app:")) target=target.substring(4);
        else if(!named.isEmpty()) target=named;
        else if(target.equals("youtube")) {
            target=PlayerTargets.packageName(context,target);
            if(target.isEmpty()) target="YouTube";
        } else if(target.equals("music")) {
            if(!musicRole && music.isEmpty()) {
                reply.accept("Сначала выберите музыкальный плеер по умолчанию.");
                return;
            }
            target=musicRole?"":music;
        }
        // Ordinary music control follows live sessions. Starting a configured music app from cold
        // retains the existing adapter, even when Android has only exposed an empty session for it.
        List<MediaSelection.Session> sources=MediaSessions.snapshot();
        if(target.isEmpty() && sources.stream().noneMatch(source->source.state()==MediaSelection.State.PLAYING)
                &&unknownPlayback(context,verb,reply))return;
        if(coldStart && !music.isEmpty()
                && sources.stream().noneMatch(source->source.state()==MediaSelection.State.PLAYING && source.supports(verb))) {
            target=music;
            List<MediaSelection.Session> configured=sources.stream().filter(source->source.pkg().equals(music)).collect(java.util.stream.Collectors.toList());
            if(configured.isEmpty() || configured.size()==1 && configured.get(0).state()==MediaSelection.State.UNKNOWN) {
                MusicLaunchCoordinator.start(context,music,request,launch,active,reply);
                return;
            }
        }
        List<MediaSelection.Session> choices=MediaSessions.choose(context,verb,target);
        if(choices.size()>1) {
            List<String> names=new ArrayList<>();
            for(MediaSelection.Session candidate:choices) names.add(sourceName(candidate));
            reply.accept("Уточните проигрыватель: "+String.join(", ",names)+". Если у приложения несколько сессий, выберите источник в «Музыка и YouTube».");
            return;
        }
        if(choices.isEmpty()) {
            boolean matched=false;
            for(MediaSelection.Session source:sources) if(target.isEmpty() || MediaSelection.matches(source,target)) matched=true;
            if(matched && verb.startsWith("volume:")) {
                reply.accept("Этот источник не предоставляет отдельную регулировку громкости. Можно изменить общую громкость медиа.");
            } else if(matched) {
                reply.accept("Найденный плеер сейчас не поддерживает эту команду.");
            } else {
                reply.accept("Подходящая медиасессия не найдена. Откройте плеер и запустите трек или видео.");
            }
            return;
        }
        MediaSessions.Entry entry=MediaSessions.entry(choices.get(0).id());
        if(entry==null){reply.accept("Медиасессия закрылась. Команда не отправлена.");return;}
        operate(context,entry.controller,verb,request,reply,entry);
    }

    private static boolean unknownPlayback(Context context,String verb,PhoneActionReply reply) {
        if(MediaSessions.playbackNow(context).state()!=MediaPlayback.State.UNKNOWN_SOURCE)return false;
        String description="Обнаружено воспроизведение. Источник неизвестен.";
        boolean query=verb.equals("status")||verb.equals("player");
        reply.accept(query?description:description+" Откройте нужный проигрыватель для управления.");
        return true;
    }

    static String sourceName(MediaSelection.Session session) {
        return session.app()+(session.title().isEmpty()?"":" · "+session.title());
    }
    static void operate(Context context,MediaController controller,String verb,Consumer<String> reply) {
        operate(context,controller,verb,"",(display,spoken)->reply.accept(display));
    }
    static void operate(Context context,MediaController controller,String verb,String request,PhoneActionReply reply) {
        operate(context,controller,verb,request,reply,null);
    }
    private static void operate(Context context,MediaController controller,String verb,String request,PhoneActionReply reply,MediaSessions.Entry entry) {
        if(verb.equals("player") || verb.equals("status")) {
            MediaSelection.Session session=entry==null?null:entry.session;
            String label=session==null?PlayerTargets.visibleLabel(context,controller.getPackageName()):session.app();
            if(verb.equals("player")){if(entry!=null)MediaSessions.selected(entry.id);reply.confirmed("Текущий плеер: "+label+".", "Сейчас выбран "+label+".");return;}
            MediaMetadata m=session==null?controller.getMetadata():null;
            String title=session==null?safe(m==null?null:m.getString(MediaMetadata.METADATA_KEY_TITLE)):session.title();
            String artist=session==null?safe(m==null?null:m.getString(MediaMetadata.METADATA_KEY_ARTIST)):session.artist();
            String display=session==null?describe(context,controller):describe(session);
            boolean detailed=request.toLowerCase(Locale.ROOT).matches(".*(?:подробно|с подробностями)[.!? ]*$");
            if(entry!=null)MediaSessions.selected(entry.id);
            reply.confirmed(display,detailed?display:MediaSpeech.status(title,artist,"Плеер не сообщил название композиции."));
            return;
        }
        if(changing) { reply.accept("Дождитесь результата предыдущей команды плееру."); return; }
        PlaybackState before=controller.getPlaybackState(); if(before==null) { reply.accept("Плеер не сообщил состояние и доступные команды."); return; }
        if(verb.equals("play") && before.getState()==PlaybackState.STATE_PLAYING || verb.equals("pause") && before.getState()==PlaybackState.STATE_PAUSED) { if(entry!=null)MediaSessions.selected(entry.id);reply.confirmed(describe(context,controller),verb.equals("play")?"Музыка уже играет.":"Уже на паузе."); return; }
        if(verb.startsWith("volume:")) {
            var volume=controller.getPlaybackInfo();
            if(!MediaSessions.adjustable(volume)){reply.accept("Плеер не предоставляет отдельную регулировку громкости.");return;}
            int direction=verb.equals("volume:up")?1:-1;
            int level=volume.getCurrentVolume();
            if(direction>0 && level>=volume.getMaxVolume() || direction<0 && level==0){
                reply.accept(direction>0?"Громкость плеера уже максимальная.":"Громкость плеера уже минимальная.");return;
            }
            activeJob=new Job(context,controller,verb,request,before,-1,reply,entry,level);
            changing=true;activeJob.start();return;
        }
        long required=verb.equals("play")?PlaybackState.ACTION_PLAY:verb.equals("pause")?PlaybackState.ACTION_PAUSE:verb.equals("next")?PlaybackState.ACTION_SKIP_TO_NEXT:verb.equals("previous")?PlaybackState.ACTION_SKIP_TO_PREVIOUS:PlaybackState.ACTION_SEEK_TO;
        boolean playPause=(verb.equals("play")||verb.equals("pause"))&&(before.getActions()&PlaybackState.ACTION_PLAY_PAUSE)!=0;
        if((before.getActions()&required)==0 && !playPause) { reply.accept(PlayerTargets.label(context,controller.getPackageName())+" сейчас не предоставляет эту команду Android. Доступно: "+capabilities(before)+"."); return; }
        long position=-1;
        if(verb.startsWith("seek:")||verb.startsWith("position:")) {
            MediaMetadata metadata=controller.getMetadata(); long duration=metadata==null?0:metadata.getLong(MediaMetadata.METADATA_KEY_DURATION);
            if(before.getPosition()<0 || duration<=0) { reply.accept("Плеер не сообщил длительность. Точная перемотка сейчас недоступна."); return; }
            long value=Long.parseLong(verb.substring(verb.indexOf(':')+1)); position=Math.max(0,Math.min(duration,verb.startsWith("seek:")?position(before)+value:value));
        }
        activeJob=new Job(context,controller,verb,request,before,position,reply,entry,-1);
        changing=true; activeJob.start();
    }
    static void resume(Context context,MediaController controller,Consumer<String> reply){
        resume(context,controller,"",(display,spoken)->reply.accept(display));
    }
    static void resume(Context context,MediaController controller,String request,PhoneActionReply reply){
        PlaybackState state=controller.getPlaybackState();
        if(state!=null&&state.getState()!=PlaybackState.STATE_NONE){operate(context,controller,"play",request,reply);return;}
        if(changing){reply.accept("Дождитесь результата предыдущей команды плееру.");return;}
        // A newly connected browser may not publish state until the first explicit play request.
        activeJob=new Job(context,controller,"play",request,new PlaybackState.Builder().setState(PlaybackState.STATE_NONE,0,0).build(),-1,reply,null,-1);
        changing=true;activeJob.start();
    }
    private static final class Job extends MediaController.Callback {
        final Context context; final MediaController controller; final String verb,request,beforeId; final PlaybackState before; final long target,began=SystemClock.elapsedRealtime(); final PhoneActionReply reply;
        final MediaSessions.Entry entry; final MediaSelection.Session beforeSession; final int beforeVolume;
        boolean done; final Runnable poll=this::check;
        Job(Context context,MediaController controller,String verb,String request,PlaybackState before,long target,PhoneActionReply reply,MediaSessions.Entry entry,int beforeVolume) {
            this.context=context.getApplicationContext(); this.controller=controller; this.verb=verb; this.request=request; this.before=before; this.target=target; this.reply=reply;
            this.entry=entry;this.beforeVolume=beforeVolume;
            beforeSession=entry==null?null:entry.sample(before);
            beforeId=identity(controller.getMetadata());
        }
        void start() {
            try {
                controller.registerCallback(this,main); MediaController.TransportControls controls=controller.getTransportControls();
                if(verb.equals("play")) controls.play(); else if(verb.equals("pause")) controls.pause(); else if(verb.equals("next")) controls.skipToNext(); else if(verb.equals("previous")) controls.skipToPrevious();
                else if(beforeVolume>=0)controller.adjustVolume(verb.equals("volume:up")?AudioManager.ADJUST_RAISE:AudioManager.ADJUST_LOWER,0);
                else controls.seekTo(target);
                Log.i("WileyMedia","transport_ms="+(SystemClock.elapsedRealtime()-began));
                main.postDelayed(poll,150);
            } catch(RuntimeException failed) { finish("Плеер отклонил команду. Повторите после его открытия."); }
        }
        @Override public void onPlaybackStateChanged(PlaybackState state) { check(); }
        @Override public void onMetadataChanged(MediaMetadata metadata) { check(); }
        @Override public void onAudioInfoChanged(MediaController.PlaybackInfo info) { check(); }
        @Override public void onSessionDestroyed() { finish("Плеер завершил медиасессию. Результат команды не подтверждён."); }
        void check() {
            if(done) return; main.removeCallbacks(poll);
            try {
                if(entry!=null && (!permitted(context) || MediaSessions.entry(entry.id)!=entry)){
                    finish("Медиасессия недоступна. Результат команды не подтверждён.");return;
                }
                if(beforeVolume>=0) {
                    var info=controller.getPlaybackInfo();
                    if(MediaSessions.adjustable(info) && (verb.equals("volume:up")?info.getCurrentVolume()>beforeVolume:info.getCurrentVolume()<beforeVolume)){
                        String spoken=verb.equals("volume:up")?"Прибавила громкость.":"Убавила громкость.";
                        finish(spoken+" Громкость удалённой сессии: "+info.getCurrentVolume()+" из "+info.getMaxVolume()+".",spoken);return;
                    }
                }
                PlaybackState state=controller.getPlaybackState();
                if(beforeVolume<0 && state!=null) {
                    if(state.getState()==PlaybackState.STATE_ERROR) { finish("Плеер сообщил ошибку воспроизведения."); return; }
                    String currentId=identity(controller.getMetadata());
                    boolean changed=entry==null?!currentId.isEmpty()&&!beforeId.isEmpty()&&!currentId.equals(beforeId):MediaSelection.trackChanged(beforeSession,entry.sample(state));
                    boolean restarted=verb.equals("previous")&&!currentId.isEmpty()&&currentId.equals(beforeId)&&before.getPosition()>3000&&state.getPosition()>=0&&state.getPosition()<=1500&&state.getLastPositionUpdateTime()>before.getLastPositionUpdateTime()&&(state.getState()==PlaybackState.STATE_PLAYING||state.getState()==PlaybackState.STATE_PAUSED);
                    boolean confirmed=verb.equals("play")?state.getState()==PlaybackState.STATE_PLAYING:verb.equals("pause")?state.getState()==PlaybackState.STATE_PAUSED:
                        verb.equals("next")||verb.equals("previous")?changed||restarted:
                        (state.getLastPositionUpdateTime()>before.getLastPositionUpdateTime() || state.getPosition()!=before.getPosition()) && Math.abs(position(state)-(target+(state.getState()==PlaybackState.STATE_PLAYING?Math.round((SystemClock.elapsedRealtime()-began)*state.getPlaybackSpeed()):0)))<=2500;
                    if(confirmed) { finish((target>=0?"Позиция изменена. ":restarted?"Плеер вернул начало текущего трека. ":verb.equals("next")||verb.equals("previous")?"Трек или видео сменились. ":"")+describe(context,controller),restarted?"Текущий трек сначала.":MediaSpeech.confirmed(verb,request)); return; }
                }
                if(SystemClock.elapsedRealtime()-began>=3500) { finish("Команда передана в «"+PlayerTargets.label(context,controller.getPackageName())+"», но плеер не подтвердил изменение."); return; }
                main.postDelayed(poll,150);
            } catch(RuntimeException gone) { finish("Связь с плеером потеряна. Изменение не подтверждено."); }
        }
        void cancel(){if(done)return;done=true;changing=false;if(activeJob==this)activeJob=null;main.removeCallbacks(poll);try{controller.unregisterCallback(this);}catch(RuntimeException ignored){}}
        void finish(String text) { if(done)return; cancel();Log.i("WileyMedia","unconfirmed_ms="+(SystemClock.elapsedRealtime()-began));reply.accept(text); }
        void finish(String text,String spoken) { if(done)return;cancel();if(entry!=null)MediaSessions.selected(entry.id);Log.i("WileyMedia","confirmed_ms="+(SystemClock.elapsedRealtime()-began));reply.confirmed(text,spoken); }
    }
    static String describe(Context context,MediaController controller) {
        PlaybackState state=controller.getPlaybackState(); MediaMetadata metadata=controller.getMetadata();
        String status=state==null?"состояние неизвестно":state.getState()==PlaybackState.STATE_PLAYING?"воспроизводится":state.getState()==PlaybackState.STATE_PAUSED?"на паузе":state.getState()==PlaybackState.STATE_BUFFERING||state.getState()==PlaybackState.STATE_CONNECTING?"загружается":"остановлено";
        String title=metadata==null?"":safe(metadata.getString(MediaMetadata.METADATA_KEY_TITLE)), artist=metadata==null?"":safe(metadata.getString(MediaMetadata.METADATA_KEY_ARTIST));
        long duration=metadata==null?0:metadata.getLong(MediaMetadata.METADATA_KEY_DURATION);
        return PlayerTargets.label(context,controller.getPackageName())+": "+status+(title.isEmpty()?"":" · "+title)+(artist.isEmpty()?"":" — "+artist)+(state==null||state.getPosition()<0?"":". "+clock(position(state))+(duration>0?" из "+clock(duration):""))+".";
    }
    static String capabilities(PlaybackState state) { List<String> names=new ArrayList<>(); if(state==null)return "нет данных"; long[] bits={PlaybackState.ACTION_PLAY|PlaybackState.ACTION_PLAY_PAUSE,PlaybackState.ACTION_PAUSE|PlaybackState.ACTION_PLAY_PAUSE,PlaybackState.ACTION_SKIP_TO_NEXT,PlaybackState.ACTION_SKIP_TO_PREVIOUS,PlaybackState.ACTION_SEEK_TO}; String[] labels={"продолжение","пауза","следующий","предыдущий","перемотка"}; for(int i=0;i<bits.length;i++) if((state.getActions()&bits[i])!=0)names.add(labels[i]); return names.isEmpty()?"нет команд":String.join(", ",names); }
    private static String identity(MediaMetadata metadata) { if(metadata==null)return ""; String id=metadata.getString(MediaMetadata.METADATA_KEY_MEDIA_ID);String title=safe(metadata.getString(MediaMetadata.METADATA_KEY_TITLE));return id!=null&&!id.isEmpty()?id:title.isEmpty()?"":title+"|"+safe(metadata.getString(MediaMetadata.METADATA_KEY_ARTIST)); }
    static String safe(String text) { if(text==null)return ""; String clean=text.replaceAll("[\\p{Cntrl}]"," ").trim(); return clean.substring(0,Math.min(120,clean.length())); }
    static String describe(MediaSelection.Session session) {
        String status=switch(session.state()){case PLAYING->"воспроизводится";case PAUSED->"на паузе";case STOPPED->"остановлено";case LOADING->"загружается";case ERROR->"ошибка воспроизведения";default->"состояние неизвестно";};
        return session.app()+": "+status+(session.title().isEmpty()?"":" · "+session.title())+(session.artist().isEmpty()?"":" — "+session.artist())
                +(session.position()<0?"":". "+clock(session.position())+(session.duration()>0?" из "+clock(session.duration()):""))+".";
    }
    private static String clock(long ms) { long seconds=Math.max(0,ms)/1000; return seconds>=3600?String.format(Locale.ROOT,"%d:%02d:%02d",seconds/3600,seconds/60%60,seconds%60):String.format(Locale.ROOT,"%d:%02d",seconds/60,seconds%60); }
    static long position(PlaybackState state) { return Math.max(0,state.getPosition()+(state.getState()==PlaybackState.STATE_PLAYING && state.getLastPositionUpdateTime()>0?Math.round(Math.max(0,SystemClock.elapsedRealtime()-state.getLastPositionUpdateTime())*state.getPlaybackSpeed()):0)); }
    private static void legacy(Context context,String verb) { AudioManager audio=(AudioManager)context.getSystemService(Context.AUDIO_SERVICE); int key=verb.equals("play")?KeyEvent.KEYCODE_MEDIA_PLAY:verb.equals("pause")?KeyEvent.KEYCODE_MEDIA_PAUSE:verb.equals("next")?KeyEvent.KEYCODE_MEDIA_NEXT:KeyEvent.KEYCODE_MEDIA_PREVIOUS; audio.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN,key)); audio.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP,key)); }
    private PlayerControl() {}
}
