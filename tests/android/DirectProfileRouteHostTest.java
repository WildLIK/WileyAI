package ru.wildlik.wileyai.mobile;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.json.*;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.annotation.Config;
import static org.junit.Assert.*;

/** Actual direct route and provider adapters. All opened connections are in-memory fixtures. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk=34,manifest=Config.NONE)
public class DirectProfileRouteHostTest {
    private static final String QUESTION="Почему море солёное?";
    private static final String SUCCESS="{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"content\":\"Ответ\"}}]}";

    private static final class Fake extends HttpURLConnection {
        final int code;
        final ByteArrayOutputStream body=new ByteArrayOutputStream();
        boolean partial,timeout;
        Runnable beforeWrite=()->{};
        Fake(String address,int code)throws Exception{super(new URL(address));this.code=code;}
        public void disconnect(){}
        public void connect(){}
        public boolean usingProxy(){return false;}
        public OutputStream getOutputStream(){beforeWrite.run();return body;}
        public int getResponseCode()throws IOException{if(timeout)throw new SocketTimeoutException();return code;}
        public String getHeaderField(String name){return "Retry-After".equalsIgnoreCase(name)?"60":null;}
        public InputStream getErrorStream(){return new ByteArrayInputStream(new byte[0]);}
        public InputStream getInputStream(){
            if(!partial)return new ByteArrayInputStream(SUCCESS.getBytes(StandardCharsets.UTF_8));
            return new InputStream(){
                boolean first=true;
                public int read(byte[] b)throws IOException{if(first){first=false;b[0]='{';return 1;}throw new IOException("fixture partial");}
                public int read(byte[] b,int off,int len)throws IOException{throw new IOException("fixture partial");}
                public int read()throws IOException{throw new IOException("fixture partial");}
            };
        }
    }

    private static final class Fixture implements CloudProfileRoutes.Access {
        final JSONArray all=new JSONArray();
        final List<Fake> opened=new ArrayList<>();
        final Queue<Integer> codes=new ArrayDeque<>();
        final JSONObject primary,same,other,extra;
        final BrainProvider.Cancellation cancel=new BrainProvider.Cancellation();
        Runnable onOpen=()->{};
        boolean partial,timeout,cancelBeforeBody;
        Fixture()throws Exception{
            primary=profile("main","https://same.example.test/v1","fixture_a");
            same=profile("same","https://same.example.test/v2","fixture_b");
            other=profile("other","https://other.example.test/v1","");
            extra=profile("extra","https://extra.example.test/v1","fixture_d");
        }
        JSONObject profile(String label,String endpoint,String key)throws Exception{
            var value=new JSONObject().put("id",UUID.randomUUID().toString()).put("revision","r1").put("label",label)
                .put("endpoint",endpoint).put("key",key).put("model","model-"+label);
            all.put(value);return value;
        }
        void grant(JSONObject...targets)throws Exception{
            var refs=new JSONArray();
            for(var t:targets)refs.put(new JSONObject().put("id",t.getString("id")).put("revision",t.getString("revision")));
            primary.put("fallback",new JSONObject().put("revision",UUID.randomUUID().toString()).put("profiles",refs));
        }
        public CloudProfileRoutes.Plan plan(String selection)throws Exception{return CloudProfileRoutes.plan(primary,all);}
        public JSONObject resolve(CloudProfileRoutes.Plan plan,CloudProfileRoutes.Target target)throws Exception{
            return CloudProfileRoutes.resolve(plan,target,primary,all);
        }
        HttpURLConnection open(String address)throws IOException{
            try{
                Fake http=new Fake(address,codes.remove());
                http.partial=partial;http.timeout=timeout;
                if(cancelBeforeBody)http.beforeWrite=cancel::cancel;
                opened.add(http);onOpen.run();return http;
            }catch(RuntimeException invalid){throw invalid;}catch(Exception invalid){throw new IOException(invalid);}
        }
        String ask(String question,Integer...statuses)throws Exception{
            codes.addAll(Arrays.asList(statuses));
            return DirectTextRoute.complete(this,plan(""),question,this::open,cancel,value->{});
        }
    }

    @Test public void prioritizesSameServiceAndUsesOnlyEachProfilesOwnCredentialAndCurrentQuestion()throws Exception{
        Fixture f=new Fixture();f.grant(f.other,f.same,f.extra);
        assertEquals("Ответ",f.ask(QUESTION,429,503,200));
        assertEquals(3,f.opened.size());
        assertEquals("same.example.test",f.opened.get(0).getURL().getHost());
        assertEquals("/v2/chat/completions",f.opened.get(1).getURL().getPath());
        assertEquals("other.example.test",f.opened.get(2).getURL().getHost());
        assertEquals("Bearer fixture_a",f.opened.get(0).getRequestProperty("Authorization"));
        assertEquals("Bearer fixture_b",f.opened.get(1).getRequestProperty("Authorization"));
        assertNull(f.opened.get(2).getRequestProperty("Authorization"));
        for(var connection:f.opened){
            var payload=new JSONObject(connection.body.toString("UTF-8"));
            assertEquals(2,payload.getJSONArray("messages").length());
            assertEquals(QUESTION,payload.getJSONArray("messages").getJSONObject(1).getString("content"));
            assertFalse(payload.has("tools"));assertFalse(connection.getInstanceFollowRedirects());
        }
        f.opened.clear();
        assertEquals("Ответ",f.ask(QUESTION,200));
        assertEquals(1,f.opened.size());assertEquals("other.example.test",f.opened.get(0).getURL().getHost());
    }

    @Test public void capsSendsAndNeverInfersPermissionFromAStoredProfile()throws Exception{
        Fixture f=new Fixture();
        assertThrows(ProviderStatus.Failure.class,()->f.ask(QUESTION,429));
        assertEquals(1,f.opened.size());
        f.opened.clear();f.grant(f.other,f.same,f.extra);
        assertThrows(ProviderStatus.Failure.class,()->f.ask(QUESTION,503,503,503));
        assertEquals(3,f.opened.size());
    }

    @Test public void rejectsPrivateContentStaleConsentAndChangedTargetRevision()throws Exception{
        Fixture f=new Fixture();f.grant(f.other);
        assertThrows(ProviderStatus.Failure.class,()->f.ask("Расскажи о нашем клиенте",429));
        assertEquals(1,f.opened.size());
        f.opened.clear();
        assertThrows(IllegalArgumentException.class,()->f.ask("Пароль: fixture_123",200));
        assertTrue(f.opened.isEmpty());
        f.onOpen=()->{try{f.grant();}catch(Exception error){throw new AssertionError(error);}};
        f.codes.clear();
        assertThrows(IllegalStateException.class,()->f.ask(QUESTION,200));
        assertEquals(0,f.opened.get(0).body.size());
        f.onOpen=()->{};f.grant(f.other);f.other.put("revision","edited");
        assertEquals(1,f.plan("").targets().size());
    }

    @Test public void stopsAfterCancellationPartialDataUnknownDeliveryAndAuthorizationFailures()throws Exception{
        Fixture canceled=new Fixture();canceled.grant(canceled.same);canceled.cancelBeforeBody=true;
        assertThrows(IllegalStateException.class,()->canceled.ask(QUESTION,200));
        assertEquals(0,canceled.opened.get(0).body.size());
        Fixture partial=new Fixture();partial.grant(partial.other);partial.partial=true;
        assertThrows(Exception.class,()->partial.ask(QUESTION,200));
        assertEquals(1,partial.opened.size());assertFalse(partial.cancel.fallbackAllowed());
        Fixture stalled=new Fixture();stalled.grant(stalled.same);stalled.timeout=true;
        assertThrows(ProviderStatus.Failure.class,()->stalled.ask(QUESTION,200));
        assertEquals(1,stalled.opened.size());assertFalse(stalled.cancel.fallbackAllowed());
        for(int code:new int[]{400,401,402,403,404,500,502,504}){
            Fixture f=new Fixture();f.grant(f.same);
            assertThrows(ProviderStatus.Failure.class,()->f.ask(QUESTION,code));
            assertEquals(1,f.opened.size());
        }
    }

    @Test public void brainAdapterExcludesToolRoundsAndSanitizesOrdinaryFallback()throws Exception{
        Fixture f=new Fixture();f.primary.put("key","");f.grant(f.other);
        var direct=new DirectCloudProvider(f.primary,f,f.plan("").primary(),f::open);
        List<Map<String,Object>> messages=List.of(Map.of("role","system","content","PRIVATE_LOCAL_SYSTEM"),
            Map.of("role","user","content",QUESTION));
        f.codes.addAll(List.of(429,200));
        assertEquals("Ответ",direct.complete(messages,List.of(),false,f.cancel,unused->{}).text());
        assertFalse(f.opened.get(1).body.toString("UTF-8").contains("PRIVATE_LOCAL_SYSTEM"));
        f.opened.clear();f.codes.add(503);
        assertThrows(ProviderStatus.Failure.class,()->direct.complete(messages,List.of(),true,f.cancel,unused->{}));
        assertEquals(1,f.opened.size());assertEquals("same.example.test",f.opened.get(0).getURL().getHost());
    }

    /** Android Keystore is hardware/platform owned. Supply only a disposable AES key on the JVM. */
    public static final class TestKeyStore extends java.security.KeyStoreSpi {
        private final javax.crypto.SecretKey key=new javax.crypto.spec.SecretKeySpec(new byte[32],"AES");
        public java.security.Key engineGetKey(String name,char[] pwd){return key;}
        public boolean engineContainsAlias(String name){return "wileyai.mobile.connection.v1".equals(name);}
        public void engineLoad(InputStream in,char[] password){}
        public void engineStore(OutputStream out,char[] password){throw new UnsupportedOperationException();}
        public int engineSize(){return 1;}
        public Enumeration<String> engineAliases(){return Collections.enumeration(List.of("wileyai.mobile.connection.v1"));}
        public boolean engineIsKeyEntry(String name){return engineContainsAlias(name);}
        public boolean engineIsCertificateEntry(String name){return false;}
        public Date engineGetCreationDate(String name){return new Date(0);}
        public String engineGetCertificateAlias(java.security.cert.Certificate c){return null;}
        public java.security.cert.Certificate engineGetCertificate(String name){return null;}
        public java.security.cert.Certificate[] engineGetCertificateChain(String name){return null;}
        public void engineSetCertificateEntry(String name,java.security.cert.Certificate c){throw new UnsupportedOperationException();}
        public void engineSetKeyEntry(String name,byte[] b,java.security.cert.Certificate[] chain){throw new UnsupportedOperationException();}
        public void engineSetKeyEntry(String name,java.security.Key key,char[] password,java.security.cert.Certificate[] chain){throw new UnsupportedOperationException();}
        public void engineDeleteEntry(String name){throw new UnsupportedOperationException();}
    }

    @Test public void cloudChatUsesEncryptedProfileGrantsAndInvalidatesThemWhenEdited()throws Exception{
        var fakeKeys=new java.security.Provider("WileyTestKeys","1","Test-only local key"){
            {put("KeyStore.AndroidKeyStore",TestKeyStore.class.getName());}
        };
        java.security.Security.insertProviderAt(fakeKeys,1);
        var settings=new SettingsRepository(RuntimeEnvironment.getApplication(),"profile-route-fixture-"+UUID.randomUUID());
        var fixture=new Fixture();
        var chat=new CloudChat(settings,fixture::open);
        try{
            var a=settings.saveCloudProfile(null,"First","https://first.example.test/v1","m1","fixture_first",false);
            var b=settings.saveCloudProfile(null,"Second","https://second.example.test/v1","m2","fixture_second",false);
            settings.enableCloudProfile(a);
            assertEquals(1,settings.plan(settings.cloudStamp()).targets().size());
            settings.saveCloudReserves(a,settings.cloudReserves(a).grant(),List.of(b));
            assertFalse(settings.preferences.getString("cloud_profiles_v1","").contains("fixture_second"));
            fixture.codes.addAll(List.of(429,200));
            var done=new java.util.concurrent.CountDownLatch(1);
            var result=new java.util.concurrent.atomic.AtomicReference<String>();
            chat.generate(List.of(new LocalChatRepository.Message("assistant","LOCAL_PRIVATE_HISTORY"),
                new LocalChatRepository.Message("user",QUESTION)),new LocalLlm.Listener(){
                    public void state(String value){}
                    public void partial(String value){}
                    public void done(String text,boolean stopped){result.set(text);}
                    public void error(String text){result.set(text);}
                    public void finished(){done.countDown();}
                });
            for(int i=0;i<200&&done.getCount()!=0;i++){
                Shadows.shadowOf(android.os.Looper.getMainLooper()).idle();
                done.await(20,java.util.concurrent.TimeUnit.MILLISECONDS);
            }
            assertEquals(0,done.getCount());assertEquals("Ответ",result.get());
            assertEquals(2,fixture.opened.size());
            assertEquals("Bearer fixture_second",fixture.opened.get(1).getRequestProperty("Authorization"));
            assertFalse(fixture.opened.get(1).body.toString("UTF-8").contains("LOCAL_PRIVATE_HISTORY"));
            assertEquals(a.id(),settings.readCloud().getString("id"));
            var prior=settings.plan(settings.cloudStamp());
            settings.saveCloudProfile(b,"Second","https://third.example.test/v1","m2","fixture_third",false);
            assertThrows(IllegalStateException.class,()->settings.resolve(prior,prior.targets().get(1)));
            assertEquals(1,settings.plan(settings.cloudStamp()).targets().size());
        }finally{
            chat.close();settings.preferences.edit().clear().commit();
            java.security.Security.removeProvider(fakeKeys.getName());
        }
    }
}
