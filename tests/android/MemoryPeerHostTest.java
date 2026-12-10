package ru.wildlik.wileyai.mobile;

import android.content.Context;
import java.io.IOException;
import java.net.Proxy;
import java.net.ProxySelector;
import java.net.SocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.SQLiteMode;
import static org.junit.Assert.*;

/** Real Android repository/merge code and real Python Gateway, in a disposable Windows JVM. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk=34, manifest=Config.NONE)
@SQLiteMode(SQLiteMode.Mode.NATIVE)
public class MemoryPeerHostTest {
    private final int port = Integer.parseInt(System.getenv("QA_PEER_PORT"));
    private String token = "";

    private byte[] post(String path, JSONObject request, int expectedStatus) throws Exception {
        var connection = PinnedTls.open("127.0.0.1",port,System.getenv("QA_PEER_PIN"),path,"POST",token);
        try {
            byte[] data = request.toString().getBytes(StandardCharsets.UTF_8);
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type","application/json");
            connection.setFixedLengthStreamingMode(data.length);
            try(var out=connection.getOutputStream()){out.write(data);}
            assertEquals(expectedStatus,connection.getResponseCode());
            if (expectedStatus!=200) {
                try(var error=connection.getErrorStream()) {
                    if(error!=null) error.readAllBytes();
                }
                return new byte[0];
            }
            try(var input=connection.getInputStream()){return input.readAllBytes();}
        } finally { connection.disconnect(); }
    }

    private byte[] send(JSONObject request) throws Exception {
        return post("/memory/exchange",request,200);
    }

    private static void ownerAction(String request,String response) throws Exception {
        Files.createFile(Path.of(request));
        long deadline=System.nanoTime()+15_000_000_000L;
        while (!Files.exists(Path.of(response)) && System.nanoTime()<deadline) Thread.sleep(25);
        assertTrue("Owner-side test action did not complete",Files.exists(Path.of(response)));
    }

    @Test public void exchangesIndependentDatabasesOverPinnedTls() throws Exception {
        Context context=RuntimeEnvironment.getApplication();
        String scope=MemoryRepository.PERSONAL;
        var name="qa-"+UUID.randomUUID();
        var preferences=context.getSharedPreferences(name,Context.MODE_PRIVATE);
        ProxySelector previous=ProxySelector.getDefault();
        ProxySelector.setDefault(new ProxySelector(){
            @Override public List<Proxy> select(URI uri){
                boolean webTransport="http".equals(uri.getScheme()) || "https".equals(uri.getScheme());
                if (webTransport && "127.0.0.1".equals(uri.getHost()) && uri.getPort()==port)
                    throw new AssertionError("Paired LAN request consulted the system HTTP proxy");
                return previous==null ? List.of(Proxy.NO_PROXY) : previous.select(uri);
            }
            @Override public void connectFailed(URI uri,SocketAddress address,IOException error){
                if(previous!=null)previous.connectFailed(uri,address,error);
            }
        });
        try(var repo=new MemoryRepository(new LocalChatRepository(context,name+".db"),preferences)){
            var exchange=new JSONObject().put("version",1).put("category","fact");
            post("/memory/exchange",exchange,401);
            var invite=new JSONObject().put("code",System.getenv("QA_PEER_CODE")).put("name","Host Android");
            var paired=new JSONObject(new String(post("/pair",invite,200),StandardCharsets.UTF_8));
            token=paired.getString("token");
            String peer=paired.getString("device_id");
            post("/pair",invite,403);
            post("/memory/exchange",exchange,403);
            ownerAction("requested-grant","granted");
            post("/memory/exchange",new JSONObject().put("version",1).put("category","preference"),403);
            var first=repo.save(null,0,"Первый тестовый факт с телефона",scope,"fact","manual","active",false,null);
            MemoryPeerSync.exchange(repo,peer,"fact",false,false,this::send);
            var pcFact=repo.list(scope,"fact",false,20,0).stream()
                .filter(x->x.text().equals("Факт с компьютера")).findFirst().orElseThrow();
            var second=repo.save(first.id(),first.revision(),"Второй тестовый факт с телефона",scope,"fact","manual","active",false,null);
            var drop=new AtomicBoolean(true);
            try {
                MemoryPeerSync.exchange(repo,peer,"fact",false,false,request->{
                    byte[] reply=send(request);
                    if(request.getJSONArray("changes").length()>0 && drop.getAndSet(false))throw new IOException("fixture lost ack");
                    return reply;
                });
                fail("Expected the lost acknowledgement");
            } catch(IOException expected){assertEquals("fixture lost ack",expected.getMessage());}
            var third=repo.save(first.id(),second.revision(),"Принятая новая версия с телефона",scope,"fact","manual","active",false,null);
            MemoryPeerSync.exchange(repo,peer,"fact",false,false,this::send);
            assertEquals(third.text(),MemoryRepository.find(repo.open(),third.id()).text());
            var retired=repo.save(null,0,"Временный маркер для удаления",scope,"fact","manual","active",false,null);
            MemoryPeerSync.exchange(repo,peer,"fact",false,false,this::send);
            repo.forget(retired.id(),retired.revision());
            MemoryPeerSync.exchange(repo,peer,"fact",false,false,this::send);
            assertNull(MemoryRepository.find(repo.open(),retired.id()));
            var oldArchive=repo.snapshot(scope,"fact");
            repo.save(pcFact.id(),pcFact.revision(),pcFact.text(),scope,"fact",
                pcFact.source(),"archived",false,null);
            ownerAction("requested-regrant","regranted");
            try {
                MemoryPeerSync.exchange(repo,peer,"fact",false,true,request->{
                    var reply=new JSONObject(new String(send(request),StandardCharsets.UTF_8));
                    var events=reply.getJSONArray("events");
                    JSONObject deletion=null;
                    for(int i=0;i<events.length();i++){
                        var event=events.getJSONObject(i);
                        if(pcFact.id().replace("-","").equals(event.getString("id"))) deletion=event;
                    }
                    assertNotNull("Reissued permission must still deliver the deletion",deletion);
                    assertEquals("deleted",deletion.getString("state"));
                    assertFalse(deletion.has("text"));
                    throw new IOException("fixture lost deletion reply");
                });
                fail("Expected the deletion reply to be lost");
            } catch(IOException expected){assertEquals("fixture lost deletion reply",expected.getMessage());}
            assertNotNull(MemoryRepository.find(repo.open(),pcFact.id()));
            MemoryPeerSync.exchange(repo,peer,"fact",false,true,this::send);
            assertNull("A deleted PC fact was retained after regrant",MemoryRepository.find(repo.open(),pcFact.id()));
            assertEquals(1,repo.preview(oldArchive,scope).blocked());
            assertEquals(third.text(),MemoryRepository.find(repo.open(),third.id()).text());
        } finally { ProxySelector.setDefault(previous); }
    }
}
