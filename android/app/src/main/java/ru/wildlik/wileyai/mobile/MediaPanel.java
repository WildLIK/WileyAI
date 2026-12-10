package ru.wildlik.wileyai.mobile;

import android.app.Activity;
import android.content.*;
import android.os.*;
import android.provider.Settings;
import android.widget.*;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.BooleanSupplier;

final class MediaPanel {
    static final String SETTINGS="wiley.assistant.MEDIA_SETTINGS";
    private final Activity activity; private final MobileUi ui; private final AppCatalog catalog; private final BooleanSupplier foreground;
    private boolean closed;
    private String target="music";
    private TextView access,result,playbackStatus;
    private LinearLayout sources;
    private final Map<String,Button> transport=new LinkedHashMap<>();
    private final java.util.function.Consumer<MediaSessions.Event> observer=event->renderSources();
    private final java.util.function.Consumer<MediaSessions.Event> playbackObserver=event->{
        if(event.kind()==MediaSessions.Kind.PLAYBACK_STATE)renderSources();
    };
    MediaPanel(Activity activity,MobileUi ui,AppCatalog catalog,BooleanSupplier foreground){this.activity=activity;this.ui=ui;this.catalog=catalog;this.foreground=foreground;}
    void render(LinearLayout parent,Runnable defaults){
        access=ui.text("",15,ui.theme.accentText);parent.addView(access);
        playbackStatus=ui.text("",16,ui.theme.text);parent.addView(playbackStatus);
        parent.addView(ui.button("Подключить управление плеерами",this::permission));
        Switch universal=new Switch(activity);
        universal.setText("Автовыбор проигрывателя");
        universal.setTextColor(ui.theme.text);
        universal.setMinHeight(ui.dp(48));
        universal.setChecked(MediaSessions.enabled(activity));
        universal.setOnCheckedChangeListener((view,on)->{
            MediaSessions.prefs(activity).edit().putBoolean("universal_media",on).apply();
            refresh();
        });
        ui.styleControl(universal);
        parent.addView(universal);
        sources=new LinearLayout(activity); sources.setOrientation(LinearLayout.VERTICAL); parent.addView(sources);
        ui.link(parent,"Плееры по умолчанию",catalog.preferredLabel("music")+" · "+catalog.preferredLabel("video"),defaults);
        LinearLayout tabs=ui.row();tabs.addView(ui.button("Музыка",()->{target="music";refresh();}),new LinearLayout.LayoutParams(0,-2,1));tabs.addView(ui.button("YouTube",()->{target="youtube";refresh();}),new LinearLayout.LayoutParams(0,-2,1));parent.addView(tabs);
        result=ui.text("Выберите плеер и команду",16,ui.theme.text);result.setMaxLines(5);parent.addView(result);
        row(parent,"Пауза","pause","Продолжить","play");row(parent,"Предыдущий","previous","Следующий","next");row(parent,"−30 секунд","seek:-30000","+30 секунд","seek:30000");
        parent.addView(ui.button("Что сейчас играет?",()->command("status")));
        EditText query=ui.field("Название песни, исполнителя или видео");query.setSingleLine(true);parent.addView(query);
        query.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH);
        query.setOnEditorActionListener((v,action,event)->{if(action!=android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH)return false;String value=query.getText().toString().trim();if(value.isEmpty()||value.length()>200){query.setError("Введите запрос до 200 символов");return true;}new PhoneActionEngine(activity,text->{if(!closed)result.setText(text);},catalog,foreground).execute(new PhoneCommands.Action("media_search",value,target));return true;});
        LinearLayout search=ui.row();for(String kind:new String[]{"media_search","media_play_search"})search.addView(ui.button(kind.equals("media_search")?"Найти":"Включить",()->{
            String value=query.getText().toString().trim();if(value.isEmpty()||value.length()>200){query.setError("Введите запрос до 200 символов");return;}
            new PhoneActionEngine(activity,text->{if(!closed)result.setText(text);},catalog,foreground).execute(new PhoneCommands.Action(kind,value,target));
        }),new LinearLayout.LayoutParams(0,-2,1));parent.addView(search);
        LinearLayout help=ui.disclosure(parent,"Голосовые команды и доступ Android");
        Switch autoplay=new Switch(activity);autoplay.setText("Сразу включать первое найденное видео");autoplay.setTextColor(ui.theme.text);autoplay.setMinHeight(ui.dp(56));android.content.SharedPreferences preferences=activity.getSharedPreferences("wiley-mobile",0);autoplay.setChecked(preferences.getBoolean("youtube_first_result",false));autoplay.setOnCheckedChangeListener((v,on)->preferences.edit().putBoolean("youtube_first_result",on).apply());ui.styleControl(autoplay); parent.addView(autoplay);
        parent.addView(ui.text("«Включи видео … на Ютуб» предлагает найденные ролики: скажите «да» или номер. Автозапуск выше пропускает выбор. Если публичный поиск недоступен, откроется поиск самого YouTube.",14,ui.theme.secondary));
        help.addView(ui.text("«Пауза в Ютубе», «продолжи музыку», «следующее видео», «перемотай видео вперёд на тридцать секунд», «перемотай на 2:30 в Ютубе», «какая песня играет», «найди песню Вальс цветов», «найди видео про космос». Управление зависит от команд, которые предоставляет плеер.",14,ui.theme.secondary));
        help.addView(ui.text("Доступ к медиасессиям включается в настройках уведомлений Android. Их содержание WileyAI не читает. Кнопки «Музыка» и «YouTube» выбирают источник поиска и управления, пока автовыбор выключен.",14,ui.theme.secondary));
        MediaSessions.observe(observer);
        refresh();
    }
    private void row(LinearLayout parent,String a,String first,String b,String second){
        LinearLayout row=ui.row();
        Button left=ui.button(a,()->command(first)),right=ui.button(b,()->command(second));
        transport.put(first,left);transport.put(second,right);
        row.addView(left,new LinearLayout.LayoutParams(0,-2,1));row.addView(right,new LinearLayout.LayoutParams(0,-2,1));parent.addView(row);
    }
    private void command(String verb){
        if(verb.equals("status") && MediaSessions.manualTarget().isEmpty()){
            var summary=MediaSessions.playbackSnapshot().playback();
            if(summary.state()==MediaPlayback.State.UNKNOWN_SOURCE || summary.state()==MediaPlayback.State.NOT_DETECTED
                    || summary.state()==MediaPlayback.State.INSUFFICIENT){
                result.setText(playbackLabel(MediaSessions.playbackSnapshot()));
                return;
            }
        }
        result.setText("Проверяю результат…");
        PlayerControl.execute(activity,new PhoneCommands.Action("media",verb,MediaSessions.enabled(activity)?MediaSessions.manualTarget():target),text->{if(!closed)result.setText(text);});
    }
    private static void text(TextView view,String value){if(!view.getText().toString().equals(value))view.setText(value);}
    void refresh(){
        if(closed||access==null||!foreground.getAsBoolean())return;
        MediaSessions.observePlayback(activity,playbackObserver);
        renderSources();
    }
    void pause(){MediaSessions.unobservePlayback(playbackObserver);}
    private void renderSources(){
        if(closed||sources==null||!foreground.getAsBoolean())return;
        boolean universal=MediaSessions.enabled(activity);
        var snapshot=MediaSessions.playbackSnapshot();
        text(playbackStatus,playbackLabel(snapshot));
        String state=!PlayerControl.permitted(activity)?"Подключите доступ к медиасессиям":
                MediaSessions.available()?"Управление медиасессиями подключено":"Android пока не предоставил список плееров";
        text(access,state+"\n"+(universal?"Управление: автовыбор · ":"")+"Поиск: "+(target.equals("youtube")?"YouTube":"музыка"));
        String manual=MediaSessions.manualTarget();
        String explicit=universal?manual:PlayerTargets.packageName(activity,target);
        boolean routable=MediaSessions.available()&&(universal||!explicit.isEmpty())
                &&(snapshot.playback().state()!=MediaPlayback.State.UNKNOWN_SOURCE||!explicit.isEmpty());
        for(var button:transport.entrySet()){
            var chosen=routable?MediaSessions.choose(activity,button.getKey(),explicit):java.util.List.<MediaSelection.Session>of();
            button.getValue().setEnabled(chosen.size()==1);
        }
        sources.removeAllViews();
        if(!universal||!MediaSessions.available())return;
        var selected=MediaSessions.choose(activity,"status",manual);
        var discovered=snapshot.sessions();
        boolean unrelated=snapshot.playback().state()==MediaPlayback.State.UNKNOWN_SOURCE&&manual.isEmpty();
        String summary=selected.size()==1&&!unrelated?(manual.isEmpty()?"Текущий источник: ":"Выбранный источник: ")+PlayerControl.describe(selected.get(0)):
                discovered.isEmpty()?"Откройте плеер и включите трек или видео.":"Найдено несколько источников. Выберите нужный.";
        if(unrelated)summary="Выберите медиасессию, если хотите управлять другим плеером.";
        sources.addView(ui.text(summary,15,ui.theme.text));
        if(discovered.isEmpty())return;
        String preferred=MediaSessions.preferred(activity);
        if(!preferred.isEmpty())sources.addView(ui.button("Вернуть автовыбор",()->{MediaSessions.prefer(activity,0);renderSources();}));
        for(var source:discovered) {
            String label=PlayerControl.describe(source);
            if(discovered.stream().anyMatch(other->other.id()!=source.id() && other.app().equals(source.app())
                    && other.title().equals(source.title()))) label+=" · Сессия "+source.id();
            sources.addView(ui.button(label,()->{MediaSessions.prefer(activity,source.id());renderSources();}));
        }
        sources.addView(ui.text("Нажмите источник, чтобы сделать его предпочтительным. Громкость отдельных локальных приложений Android через медиасессии не открывает.",13,ui.theme.secondary));
    }
    private static String playbackLabel(MediaSessions.PlaybackSnapshot snapshot){
        return switch(snapshot.playback().state()){
            case KNOWN_SOURCE -> {
                var names=new java.util.LinkedHashSet<String>();
                for(var session:snapshot.sessions())if(snapshot.playback().sources().contains(session.id()))names.add(session.app());
                yield names.isEmpty()?"Недостаточно данных":"Воспроизводится: "+String.join(", ",names);
            }
            case UNKNOWN_SOURCE -> "Обнаружено воспроизведение. Источник неизвестен";
            case PAUSED -> "Проигрыватель приостановлен";
            case NOT_DETECTED -> "Воспроизведение не обнаружено";
            case INSUFFICIENT -> "Недостаточно данных";
        };
    }
    private void permission(){ui.dialog().setTitle("Управление музыкой и YouTube").setMessage("Для выбора конкретного плеера, перемотки и проверки результата Android требует доступ к медиасессиям через «Доступ к уведомлениям». WileyAI не читает и не сохраняет содержимое уведомлений. Разрешение можно отозвать в системных настройках.").setNegativeButton("Отмена",null).setPositiveButton("Настройки Android",(d,w)->{
        try{Intent intent=new Intent(Build.VERSION.SDK_INT>=30?Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS:Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS);if(Build.VERSION.SDK_INT>=30)intent.putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,PlayerControl.listener(activity).flattenToString());activity.startActivity(intent);}catch(RuntimeException unsupported){activity.startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS));}
    }).show();}
    void close(){closed=true;pause();MediaSessions.unobserve(observer);}
}
