package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.os.Build;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Exercises the actual SQLite exchange on disposable Android; the PC wire is simulated. */
final class MemoryPeerProbe {
    static String run(Context context)throws Exception{
        require("ranchu".equals(Build.HARDWARE)||"goldfish".equals(Build.HARDWARE),"Disposable emulator required");
        String fixture="memory-peer-qa-"+UUID.randomUUID(),database=fixture+".db",scope=MemoryRepository.PERSONAL;
        var prefs=context.getSharedPreferences(fixture,Context.MODE_PRIVATE);
        try(var repo=new MemoryRepository(new LocalChatRepository(context,database),prefs)){
            var original=repo.save(null,0,"Первая версия пробы",scope,"fact","manual","active",false,null);
            var pc=new Pc(original.id().replace("-",""));
            exchange(repo,pc,false);
            require(pc.text.equals(original.text())&&pc.uploads==1,"First upload");

            var second=edit(repo,original,"Вторая версия пробы");
            pc.loseNextAck=true;
            boolean lost=false;
            try{exchange(repo,pc,false);}catch(IOException expected){lost=true;}
            require(lost&&pc.text.equals(second.text())&&pc.uploads==2,"PC committed before ACK loss");
            var third=edit(repo,second,"Телефон изменил запись после обрыва");
            exchange(repo,pc,false);
            require(pc.text.equals(third.text())&&pc.uploads==3,"Newer phone edit survived replay reconciliation");
            exchange(repo,pc,false);
            require(pc.uploads==3,"Clean replay made no upload");

            var competing=edit(repo,third,"Независимая правка телефона");
            pc.change("Независимая правка компьютера");
            String result=exchange(repo,pc,false);
            require(result.contains("Спорных записей: 1")&&fact(repo,original.id()).text().equals(competing.text()),"Concurrent edit surfaced as conflict");
            exchange(repo,pc,true);
            require(fact(repo,original.id()).text().equals(pc.text),"Explicit PC revision accepted");

            pc.badPage=true;
            boolean bad=false;
            try{exchange(repo,pc,false);}catch(IllegalStateException expected){bad=true;}
            require(bad&&fact(repo,original.id()).text().equals(pc.text),"Nonadvancing cursor rejected without mutation");
            pc.badPage=false;
            var confirmed=fact(repo,original.id());
            repo.forget(confirmed.id(),confirmed.revision());
            exchange(repo,pc,false);
            require(pc.text==null&&fact(repo,original.id())==null,"Forget propagated");
            pc.change("Устаревший снимок компьютера");
            exchange(repo,pc,false);
            require(pc.text==null&&fact(repo,original.id())==null,"Old mirror never resurrected a forgotten ID");
            return "two_edits_preserved,lost_ack_reconciled,stale_replay,idempotence,conflict_resolution,invalid_cursor,delete_wins";
        }finally{context.deleteDatabase(database);context.deleteSharedPreferences(fixture);}
    }

    private static String exchange(MemoryRepository repo,Pc pc,boolean preferPc)throws Exception{
        return MemoryPeerSync.exchange(repo,"isolated-peer","fact",preferPc,false,pc::handle);
    }

    private static MemoryRepository.Entry fact(MemoryRepository repo,String id){
        return MemoryRepository.find(repo.open(),id);
    }

    private static MemoryRepository.Entry edit(MemoryRepository repo,MemoryRepository.Entry old,String text){
        return repo.save(old.id(),old.revision(),text,old.scope(),old.category(),"manual","active",false,null);
    }

    private static final class Pc {
        private final String id;
        private final String epoch="a".repeat(32);
        private long revision;
        private String text;
        private int uploads;
        private boolean loseNextAck,badPage;

        Pc(String id){this.id=id;}

        void change(String text){this.text=text;revision++;}

        byte[] handle(JSONObject request)throws Exception{
            require("fact".equals(request.getString("category")),"Only selected category sent");
            var changes=request.getJSONArray("changes");
            var results=new JSONObject();
            var heads=new JSONObject();
            for(int i=0;i<changes.length();i++){
                JSONObject entry=changes.getJSONObject(i);
                require(entry.getString("id").equals(id),"Record scoped by ID");
                require(entry.getString("base").equals(revision==0?"":head()),"Next upload uses observed PC head");
                uploads++;
                change(entry.has("text")?entry.getString("text"):null);
                if(loseNextAck){loseNextAck=false;throw new IOException("Isolated ACK loss");}
                results.put(id,"applied");heads.put(id,head());
            }
            long cursor=request.getLong("cursor");
            var events=new JSONArray();
            if(cursor<revision){
                var event=new JSONObject().put("id",id).put("head",head());
                if(text==null)event.put("state","deleted");else event.put("text",text).put("pinned",false);
                events.put(event);
            }
            return new JSONObject().put("version",1).put("epoch",epoch).put("cursor",badPage?cursor:revision)
                .put("more",badPage).put("events",events).put("results",results).put("heads",heads).toString().getBytes(StandardCharsets.UTF_8);
        }

        private String head(){return String.format(java.util.Locale.ROOT,"%032x",revision);}
    }

    private static void require(boolean value,String label){if(!value)throw new AssertionError(label);}
}
