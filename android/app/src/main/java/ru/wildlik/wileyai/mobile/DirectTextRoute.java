package ru.wildlik.wileyai.mobile;

import java.io.*;
import java.net.HttpURLConnection;
import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;
import org.json.*;

/** Non-streaming ordinary text only. Never retries an unacknowledged send or a started answer. */
final class DirectTextRoute {
    private static final long TOTAL=TimeUnit.SECONDS.toNanos(70);
    private record Hold(long until,ProviderStatus.Code reason){}
    private static final LinkedHashMap<String,Hold> cooldowns=new LinkedHashMap<>();

    static boolean standalone(String text){
        ExternalRequest.validate(text);
        String s=Normalizer.normalize(text,Normalizer.Form.NFKC).toLowerCase(Locale.ROOT).trim();
        return s.length()<=1000&&s.matches("(?:как|почему|зачем|когда|сколько|что|како[йяеие]+|объясни|расскажи|сравни|what|how|why|explain) [\\p{L} ,.!?—–-]+")
            &&!s.matches("(?s).*(?:\\b(?:я|мы|мне|меня|нами|нас|нам|мой|моя|мо[её]\\p{L}*|мои\\p{L}*|наш\\p{L}*|сво\\p{L}*|эт\\p{L}*|выше|ниже|my|mine|our|previous|this|that)\\b|"
                +"почт|письм|парол|секрет|токен|ключ|файл|папк|документ|вложен|памят|переписк|экран|буфер|контакт|проект|клиент|сотрудник|паспорт|адрес|телефон|"
                +"истори[ию]|предыдущ|приват|задач|личн|password|token|key|file|document|email|memory|screen|private|attachment).*")
            &&!StructuredActionAdapter.shouldPlan(s)&&!StructuredActionAdapter.requiresPlan(s);
    }

    private static String key(CloudProfileRoutes.Target target){return target.stamp()+"@"+target.endpoint();}
    private static synchronized Hold held(CloudProfileRoutes.Target t){
        Hold hold=cooldowns.get(key(t));
        if(hold!=null&&hold.until()<=System.nanoTime()){cooldowns.remove(key(t));return null;}
        return hold;
    }
    private static synchronized void cool(CloudProfileRoutes.Target t,ProviderStatus.Failure error){
        long base=error.code==ProviderStatus.Code.RATE_LIMIT?30000:5000;
        long millis=Math.min(900000,Math.max(base,error.retryAfter));
        if(cooldowns.size()>=48)cooldowns.remove(cooldowns.keySet().iterator().next());
        cooldowns.put(key(t),new Hold(System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(millis),error.code));
    }

    private static void budget(long deadline)throws ProviderStatus.Failure{
        if(System.nanoTime()>=deadline)throw new ProviderStatus.Failure(ProviderStatus.Code.TOTAL_TIMEOUT);
    }

    static String complete(CloudProfileRoutes.Access access,CloudProfileRoutes.Plan plan,String current,
                           CloudChat.Connector connector,BrainProvider.Cancellation cancel,Consumer<String> status)throws Exception{
        long deadline=System.nanoTime()+TOTAL;
        boolean reserve=plan.targets().size()>1&&standalone(current);
        ProviderStatus.Failure last=null;
        int attempts=0;
        for(var target:plan.targets()){
            if(attempts==3||!target.stamp().equals(plan.primary())&&!reserve)break;
            cancel.check();
            budget(deadline);
            access.resolve(plan,target);
            Hold hold=reserve?held(target):null;
            if(hold!=null){last=new ProviderStatus.Failure(hold.reason());continue;}
            attempts++;
            if(!target.stamp().equals(plan.primary()))status.accept("Резервный профиль: "+target.label()+" · "+CloudProfileRoutes.group(target.endpoint()));
            try{return attempt(access,plan,target,current,connector,cancel,deadline);}
            catch(Refused refusal){
                cancel.check();
                last=refusal.error;
                if(reserve)cool(target,last);
            }
        }
        if(last!=null)throw last;
        throw new ProviderStatus.Failure(ProviderStatus.Code.CONFIGURATION);
    }

    private static final class Refused extends Exception{
        final ProviderStatus.Failure error;
        Refused(ProviderStatus.Failure error){this.error=error;}
    }

    private static String attempt(CloudProfileRoutes.Access access,CloudProfileRoutes.Plan plan,CloudProfileRoutes.Target target,
                                  String text,CloudChat.Connector connector,BrainProvider.Cancellation cancel,long deadline)throws Exception{
        cancel.check();
        JSONObject config=access.resolve(plan,target);
        CloudChat.validate(config);
        if(!target.stamp().equals(plan.primary())&&!standalone(text))throw new ProviderStatus.Failure(ProviderStatus.Code.CONFIGURATION);
        byte[] body=CloudChat.payload(config.getString("model"),List.of(new LocalChatRepository.Message("user",text)))
            .toString().getBytes(StandardCharsets.UTF_8);
        String base=config.getString("endpoint").replaceAll("/+$","");
        HttpURLConnection conn=null;
        boolean acquired=false,answerStarted=false;
        try{
            conn=connector.open(base.endsWith("/chat/completions")?base:base+"/chat/completions");
            cancel.onCancel(conn::disconnect);
            long remaining=Math.max(1,TimeUnit.NANOSECONDS.toMillis(deadline-System.nanoTime()));
            conn.setConnectTimeout((int)Math.min(12000,remaining));conn.setReadTimeout((int)Math.min(45000,remaining));
            conn.setInstanceFollowRedirects(false);conn.setRequestMethod("POST");conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type","application/json; charset=utf-8");conn.setRequestProperty("Accept","application/json");
            if(!config.optString("key").isEmpty())conn.setRequestProperty("Authorization","Bearer "+config.getString("key"));
            conn.setFixedLengthStreamingMode(body.length);
            access.resolve(plan,target);
            cancel.check();budget(deadline);
            try(OutputStream output=conn.getOutputStream()){
                acquired=true;cancel.check();output.write(body);
            }
            int http=conn.getResponseCode();
            if(http!=200){
                var classified=ProviderStatus.http(conn,http);
                if((http==429&&classified.code==ProviderStatus.Code.RATE_LIMIT)||(http==503&&classified.code==ProviderStatus.Code.SERVER))
                    throw new Refused(classified);
                // Other HTTP errors have unknown processing state. Keep them terminal to outer routing.
                cancel.blockFallback();
                throw classified;
            }
            answerStarted=true;
            cancel.blockFallback();
            try(InputStream input=conn.getInputStream();var bytes=new ByteArrayOutputStream()){
                byte[] buffer=new byte[4096];int n;
                while((n=input.read(buffer))!=-1){
                    cancel.check();budget(deadline);
                    if(bytes.size()==0&&n>0)cancel.firstOutput();
                    if(bytes.size()+n>256*1024)throw new ProviderStatus.Failure(ProviderStatus.Code.FORMAT);
                    bytes.write(buffer,0,n);
                }
                cancel.check();budget(deadline);
                JSONObject choice=new JSONObject(bytes.toString("UTF-8")).getJSONArray("choices").getJSONObject(0);
                JSONObject msg=choice.getJSONObject("message");Object content=msg.opt("content");
                if(!"stop".equals(choice.optString("finish_reason","stop"))||msg.has("function_call")
                        ||msg.has("tool_calls")&&!msg.isNull("tool_calls")&&msg.getJSONArray("tool_calls").length()!=0
                        ||!(content instanceof String value)||value.isBlank())throw new ProviderStatus.Failure(ProviderStatus.Code.FORMAT);
                return value.trim();
            }
        }catch(JSONException error){throw new ProviderStatus.Failure(ProviderStatus.Code.FORMAT);}
        catch(IOException error){
            cancel.check();
            var failure=ProviderStatus.fromNetwork(error,answerStarted);
            if(!acquired&&(failure.code==ProviderStatus.Code.CONNECTION||failure.code==ProviderStatus.Code.OFFLINE))
                throw new Refused(failure);
            if(acquired)cancel.blockFallback();
            throw failure;
        }finally{if(conn!=null)conn.disconnect();}
    }

    private DirectTextRoute(){}
}
