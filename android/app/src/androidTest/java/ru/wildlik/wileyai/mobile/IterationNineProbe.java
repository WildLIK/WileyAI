package ru.wildlik.wileyai.mobile;

import android.app.Instrumentation;
import android.content.*;
import android.os.*;
import org.json.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

final class IterationNineProbe {
    static void check(boolean value){if(!value)throw new AssertionError("Iteration nine assertion failed");}
    static String history(Instrumentation runner,Context context)throws Exception{
        SharedPreferences real=context.getSharedPreferences("wiley-mobile",0);boolean exists;String pointer=real.getString("assistant_chat","");
        try(LocalChatRepository repository=new LocalChatRepository(context)){exists=!pointer.isEmpty()&&repository.chat(pointer)!=null;}
        String name="iteration-nine-history.db";context.deleteDatabase(name);SharedPreferences isolated=context.getSharedPreferences("iteration-nine",0);isolated.edit().clear().commit();
        try{
            String deleted,untouched;
            try(LocalChatRepository repository=new LocalChatRepository(context,name)){
                untouched=repository.submit("","Сохранённый чат");deleted=repository.submit("","Удалённый чат");repository.delete(deleted);
            }
            isolated.edit().putString("assistant_chat",deleted).putString("phone_chat",untouched).putString("phone_draft","Черновик").commit();
            AssistantConversation[] history=new AssistantConversation[1];CountDownLatch done=new CountDownLatch(1);AtomicReference<String> id=new AtomicReference<>(),failure=new AtomicReference<>();
            runner.runOnMainSync(()->{history[0]=new AssistantConversation(new LocalChatRepository(context,name),isolated);history[0].submit("включи музыку",(chat,messages)->{id.set(chat);done.countDown();},error->{failure.set(error);done.countDown();});});
            check(done.await(10,TimeUnit.SECONDS));check(failure.get()==null);check(id.get()!=null&&!id.get().equals(deleted));
            runner.runOnMainSync(history[0]::close);
            try(LocalChatRepository repository=new LocalChatRepository(context,name)){check(repository.chat(untouched)!=null);check(repository.messages(untouched).size()==1);check(repository.messages(id.get()).size()==1);}
            check(isolated.getString("phone_chat","").equals(untouched));check(isolated.getString("phone_draft","").equals("Черновик"));
            return new JSONObject().put("production_pointer_present",!pointer.isEmpty()).put("production_chat_exists",exists).put("deleted_chat_recovered",true).put("other_chat_and_draft_preserved",true).toString();
        }finally{isolated.edit().clear().commit();context.deleteDatabase(name);}
    }
    static String cache(Context context)throws Exception{
        java.nio.file.Path path=VerifiedModelInstaller.active(context.getFilesDir().toPath().resolve("speech-models"));check(path!=null);
        long began=SystemClock.elapsedRealtime();org.vosk.Model cached;
        try(SpeechRuntime.Lease first=SpeechRuntime.acquire(path)){cached=first.model();try(SpeechRuntime.Lease second=SpeechRuntime.acquire(path)){check(first.model()==second.model());try(org.vosk.Recognizer a=new org.vosk.Recognizer(first.model(),16000);org.vosk.Recognizer b=new org.vosk.Recognizer(second.model(),16000)){check(a!=b);}}}
        long firstMillis=SystemClock.elapsedRealtime()-began;began=SystemClock.elapsedRealtime();
        try(SpeechRuntime.Lease warm=SpeechRuntime.acquire(path);org.vosk.Recognizer decoder=new org.vosk.Recognizer(warm.model(),16000)){check(warm.model()==cached);}
        return new JSONObject().put("initial_model_and_two_decoders_ms",firstMillis).put("warm_model_and_decoder_ms",SystemClock.elapsedRealtime()-began).put("shared_weights_separate_decoders",true).toString();
    }
    static void parsers()throws Exception{
        String video="var ytInitialData = {\"contents\":[{\"videoRenderer\":{\"videoId\":\"aqz-KE-bpKQ\",\"title\":{\"runs\":[{\"text\":\"Big {Buck} \\\"Bunny\\\"\"}]},\"ownerText\":{\"simpleText\":\"Blender\"}}},{\"videoRenderer\":{\"videoId\":\"aqz-KE-bpKQ\",\"title\":{\"simpleText\":\"Duplicate\"}}},{\"videoRenderer\":{\"videoId\":\"bad;id\",\"title\":{\"simpleText\":\"Bad\"}}}]} ;";
        List<YoutubeSearch.Video> videos=YoutubeSearch.parse(video);check(videos.size()==1);check(videos.get(0).title().equals("Big {Buck} \"Bunny\""));check(YoutubeSearch.parse("consent page").isEmpty());
        JSONObject payload=CloudChat.payload("qwen-test",Arrays.asList(new LocalChatRepository.Message("user","LOCAL_PRIVATE_CONTEXT"),
            new LocalChatRepository.Message("assistant","LOCAL_PRIVATE_REPLY"),new LocalChatRepository.Message("user","Привет")));
        check(!payload.has("tools")&&!payload.toString().contains("LOCAL_PRIVATE_"));check(payload.getJSONArray("messages").getJSONObject(1).getString("content").equals("Привет"));
        for(String endpoint:new String[]{"http://example.com/v1","https://user:pass@example.com/v1","https://example.com/v1?token=secret","https://example.com/#frag"}){boolean rejected=false;try{CloudChat.validate(new JSONObject().put("endpoint",endpoint).put("model","qwen").put("key",""));}catch(Exception expected){rejected=true;}check(rejected);}
        CloudChat.validate(new JSONObject().put("endpoint","https://example.com/v1").put("model","qwen-3").put("key","test"));
        check(CloudChat.httpError(429).contains("лимит"));check(CloudChat.httpError(302).contains("перенаправляет"));
    }
    static String publicYoutube(Context context)throws Exception{
        AtomicReference<List<YoutubeSearch.Video>> result=new AtomicReference<>();CountDownLatch done=new CountDownLatch(1);YoutubeSearch.find("Big Buck Bunny Blender Foundation",videos->{result.set(videos);done.countDown();});check(done.await(22,TimeUnit.SECONDS));
        JSONObject report=new JSONObject().put("results",result.get().size()).put("public_query_only",true);if(!result.get().isEmpty())report.put("first_id",result.get().get(0).id()).put("first_title",result.get().get(0).title());return report.toString();
    }
    static void cloudTransport(Instrumentation runner,Context context)throws Exception{
        runner.runOnMainSync(()->{
            var endpoint=new android.widget.EditText(context);
            var key=new android.widget.EditText(context);
            endpoint.setText("https://first.example.test/v1");
            CloudPanel.clearKeyWhenEndpointChanges(endpoint,key);
            key.setText("fixture_unsaved_key");
            endpoint.setText("https://second.example.test/v1");
            check(key.length()==0);
            key.setText("fixture_second_key");
            check(key.getText().toString().equals("fixture_second_key"));
        });
        SettingsRepository isolated=new SettingsRepository(context,"cloud-iteration-nine");isolated.preferences.edit().clear().commit();
        try{
            var first=isolated.saveCloudProfile(null,"Fixture One","https://example.com/v1","qwen-test","test_secret_123",false);
            var second=isolated.saveCloudProfile(null,"Fixture Two","https://second.example.com/v1","qwen-test","fixture_second_key",false);
            check(isolated.readCloud()==null&&!isolated.preferences.getBoolean("cloud_enabled",false));
            check(!isolated.preferences.getString("cloud_profiles_v1","").contains("test_secret_123"));
            isolated.enableCloudProfile(second);String prior=isolated.cloudStamp();
            check(isolated.readCloud().getString("key").equals("fixture_second_key"));
            isolated.enableCloudProfile(first);
            check(!isolated.cloudCurrent(prior)&&isolated.readCloud().getString("key").equals("test_secret_123"));
            for(int status:new int[]{200,302,401,429}){
                AtomicInteger calls=new AtomicInteger();AtomicReference<FakeConnection> connection=new AtomicReference<>();
                CloudChat chat=new CloudChat(isolated,address->{check(address.equals("https://example.com/v1/chat/completions"));calls.incrementAndGet();FakeConnection fake=new FakeConnection(status);connection.set(fake);return fake;});
                AtomicReference<String> answer=new AtomicReference<>(),error=new AtomicReference<>();CountDownLatch done=new CountDownLatch(1);
                try{
                    runner.runOnMainSync(()->chat.generate(Arrays.asList(new LocalChatRepository.Message("user","Публичная проверка")),new LocalLlm.Listener(){public void state(String value){}public void partial(String value){}public void done(String value,boolean stopped){answer.set(value);}public void error(String value){error.set(value);}public void finished(){done.countDown();}}));
                    check(done.await(5,TimeUnit.SECONDS));check(calls.get()==1);check(!connection.get().getInstanceFollowRedirects());check(connection.get().getRequestProperty("Authorization").equals("Bearer test_secret_123"));
                    JSONObject body=new JSONObject(connection.get().body.toString("UTF-8"));check(!body.has("tools"));check(body.getJSONArray("messages").length()==2);check(!body.getBoolean("stream"));
                    if(status==200)check(answer.get().equals("Готова"));else check(answer.get()==null&&error.get()!=null);
                }finally{runner.runOnMainSync(chat::close);}
            }
            AtomicReference<FakeConnection> switched=new AtomicReference<>();
            CloudChat switching=new CloudChat(isolated,address->{
                check(address.equals("https://example.com/v1/chat/completions"));
                try{isolated.enableCloudProfile(second);}catch(Exception failed){throw new java.io.IOException(failed);}
                FakeConnection fake=new FakeConnection(200);switched.set(fake);return fake;
            });
            CountDownLatch finished=new CountDownLatch(1);
            AtomicReference<String> rejected=new AtomicReference<>();
            try{
                runner.runOnMainSync(()->switching.generate(Arrays.asList(new LocalChatRepository.Message("user","Нейтральный устаревший запрос")),new LocalLlm.Listener(){
                    public void state(String value){}public void partial(String value){}public void done(String value,boolean stopped){}
                    public void error(String value){rejected.set(value);}public void finished(){finished.countDown();}
                }));
                check(finished.await(5,TimeUnit.SECONDS));
                check(rejected.get()!=null&&switched.get()!=null&&switched.get().body.size()==0);
                check(isolated.readCloud().getString("key").equals("fixture_second_key"));
            }finally{runner.runOnMainSync(switching::close);}
        }finally{isolated.preferences.edit().clear().commit();}
    }
    private static final class FakeConnection extends java.net.HttpURLConnection{
        final int status;final java.io.ByteArrayOutputStream body=new java.io.ByteArrayOutputStream();
        FakeConnection(int status)throws java.net.MalformedURLException{super(new java.net.URL("https://example.com"));this.status=status;}
        public void disconnect(){}public boolean usingProxy(){return false;}public void connect(){}public int getResponseCode(){return status;}
        public java.io.OutputStream getOutputStream(){return body;}
        public java.io.InputStream getInputStream(){return new java.io.ByteArrayInputStream("{\"choices\":[{\"message\":{\"content\":\"Готова\"}}]}".getBytes(java.nio.charset.StandardCharsets.UTF_8));}
    }
    private IterationNineProbe(){}
}
