package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.os.*;
import org.json.*;
import java.net.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

/** Opt-in text-only Chat Completions connector. Model output is never executed as phone actions. */
final class CloudChat {
    private final SettingsRepository settings;
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private final Handler main=new Handler(Looper.getMainLooper());
    private final AtomicBoolean busy=new AtomicBoolean();
    private volatile boolean closed;
    private volatile BrainProvider.Cancellation active;
    interface Connector {HttpURLConnection open(String address)throws IOException;}
    private final Connector connector;
    CloudChat(Context context){this(new SettingsRepository(context),address->(HttpURLConnection)new URL(address).openConnection(Proxy.NO_PROXY));}
    CloudChat(SettingsRepository settings,Connector connector){this.settings=settings;this.connector=connector;}
    boolean busy(){return busy.get();}
    static boolean enabled(Context context){return context.getSharedPreferences("wiley-mobile",0).getBoolean("cloud_enabled",false);}
    static void validate(JSONObject config)throws Exception{
        URI uri=new URI(config.getString("endpoint"));
        if(!"https".equalsIgnoreCase(uri.getScheme())||uri.getHost()==null||uri.getUserInfo()!=null||uri.getQuery()!=null||uri.getFragment()!=null||uri.getPort()==0||uri.getPort()>65535)throw new Exception("Нужен HTTPS-адрес API без логина, параметров и фрагмента");
        if(!config.getString("model").matches("[A-Za-z0-9][A-Za-z0-9_./:@+\\-]{0,159}"))throw new Exception("Укажите ID модели из документации сервиса");
        String key=config.optString("key");if(key.length()>4096||key.matches("(?s).*[\\p{Cc}].*"))throw new Exception("Некорректный ключ API");
    }
    static JSONObject payload(String model,List<LocalChatRepository.Message> history)throws JSONException{
        JSONArray messages=new JSONArray();
        String system="Ты Уайли, русскоязычный помощник. Отвечай кратко и по делу. Команды телефону выполняет приложение отдельно. Не заявляй, что открыла приложение, изменила настройки или выполнила действие. У тебя нет доступа к экрану, микрофону и установленным приложениям.";
        String current=history.isEmpty()||!history.get(history.size()-1).role().equals("user")?"":history.get(history.size()-1).content();
        ExternalRequest.validate(current);
        messages.put(new JSONObject().put("role","system").put("content",system));
        messages.put(new JSONObject().put("role","user").put("content",current.substring(0,Math.min(4000,current.length()))));
        return new JSONObject().put("model",model).put("messages",messages).put("stream",false).put("max_tokens",512);
    }
    synchronized void generate(List<LocalChatRepository.Message> messages,LocalLlm.Listener listener){
        if(closed||!busy.compareAndSet(false,true))return;
        var scope=new BrainProvider.Cancellation();
        active=scope;
        String selection=settings.cloudStamp();
        String current=messages.isEmpty()||!messages.get(messages.size()-1).role().equals("user")
            ?"":messages.get(messages.size()-1).content();
        worker.execute(()->{
            String answer=null,error=null;
            ProviderStatus.Failure classified=null;
            try{
                var plan=settings.plan(selection);
                answer=DirectTextRoute.complete(settings,plan,current,connector,scope,value->main.post(()->{
                    if(active==scope&&!closed&&!scope.cancelled())listener.state(value);
                }));
            }catch(ProviderStatus.Failure failure){classified=failure;}
            catch(Exception failure){error=failure.getMessage()==null?"Не удалось завершить запрос к облаку.":failure.getMessage();}
            final String result=answer,problem=error;
            final var failure=classified;
            main.post(()->{
                synchronized(CloudChat.this){active=null;busy.set(false);}
                if(closed)return;
                if(scope.cancelled())listener.done("",true);
                else if(failure!=null)listener.failure(failure);
                else if(problem!=null)listener.error(problem);
                else listener.done(result,false);
                listener.finished();
            });
        });
    }
    static String httpError(int status){return switch(status){case 401,403->"Сервис отклонил авторизацию. Проверьте ключ и разрешение на модель.";case 402->"У сервиса закончился бесплатный лимит или баланс. Автоматического перехода на оплату нет.";case 429->"Сервис ограничил частоту запросов или исчерпан лимит. Повторите позже.";case 301,302,307,308->"API перенаправляет запрос. Укажите конечный HTTPS-адрес вручную.";default->"Ошибка облачного сервиса HTTP "+status+". Повторите позже.";};}
    synchronized void cancel(){var scope=active;if(scope!=null)scope.cancel();}
    synchronized void close(){closed=true;cancel();worker.shutdown();}
}
