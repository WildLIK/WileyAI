package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import org.json.JSONArray;
import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import static ru.wildlik.wileyai.mobile.MemoryPeerMerge.DELETED;
import static ru.wildlik.wileyai.mobile.MemoryPeerMerge.WITHDRAWN;

/** Manual category exchange using the existing paired PC and the existing memory database. */
final class MemoryPeerSync {
    private static final int PAGE = 64;
    private static final int RESPONSE_BYTES = 256*1024;
    private static final AtomicBoolean ACTIVE=new AtomicBoolean();

    record CursorState(String epoch,long cursor) {}
    private record Event(String id,String head,String state,String text,boolean pinned) {}
    private record Acknowledgement(String id,String head,boolean applied) {}
    private record Page(CursorState cursor,boolean more,List<Event> events,List<Acknowledgement> acks) {}
    interface Transport { byte[] exchange(JSONObject request) throws Exception; }

    private static String hash(String value) throws Exception {
        byte[] digest=MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
        StringBuilder text=new StringBuilder(64);
        for(byte b:digest)text.append(Character.forDigit((b & 255) >>> 4,16)).append(Character.forDigit(b & 15,16));
        return text.toString();
    }

    private static String digest(String text,boolean pinned) throws Exception {
        return hash((pinned?"1":"0")+text);
    }

    private static String localDigest(SQLiteDatabase db,MemoryRepository.Entry item,String id,String category) throws Exception {
        if(item==null){
            try(Cursor c=db.rawQuery("SELECT 1 FROM memory_tombstones WHERE memory_id=?",new String[]{id})){
                return c.moveToFirst()?DELETED:"";
            }
        }
        if(!item.scope().equals(MemoryRepository.PERSONAL)||!item.category().equals(category)
                ||!item.status().equals("active")||item.expiresAt()!=null)return WITHDRAWN;
        return digest(item.text(),item.pinned());
    }

    private static void schema(SQLiteDatabase db){
        db.execSQL("CREATE TABLE IF NOT EXISTS pc_memory_cursor(peer TEXT,category TEXT,epoch TEXT,cursor INTEGER,PRIMARY KEY(peer,category))");
        db.execSQL("CREATE TABLE IF NOT EXISTS pc_memory_base(peer TEXT, category TEXT,id TEXT,head TEXT,digest TEXT,conflict INTEGER,PRIMARY KEY(peer,category,id))");
        db.execSQL("CREATE TABLE IF NOT EXISTS pc_memory_pending(peer TEXT,category TEXT,id TEXT,base TEXT,digest TEXT,PRIMARY KEY(peer,category,id))");
    }

    private static CursorState position(SQLiteDatabase db,String peer,String category){
        try(Cursor c=db.rawQuery("SELECT epoch,cursor FROM pc_memory_cursor WHERE peer=? AND category=?",new String[]{peer,category})){
            return c.moveToFirst()?new CursorState(c.getString(0),c.getLong(1)):new CursorState("",0);
        }
    }

    private static MemoryPeerMerge.Baseline baseline(SQLiteDatabase db,String peer,String category,String id){
        try(Cursor c=db.rawQuery("SELECT head,digest,conflict FROM pc_memory_base WHERE peer=? AND category=? AND id=?",new String[]{peer,category,id})){
            return c.moveToFirst()?new MemoryPeerMerge.Baseline(c.getString(0),c.getString(1),c.getInt(2)!=0):new MemoryPeerMerge.Baseline("","",false);
        }
    }

    private static MemoryPeerMerge.Pending pending(SQLiteDatabase db,String peer,String category,String id){
        try(Cursor c=db.rawQuery("SELECT base,digest FROM pc_memory_pending WHERE peer=? AND category=? AND id=?",new String[]{peer,category,id})){
            return c.moveToFirst()?new MemoryPeerMerge.Pending(c.getString(0),c.getString(1)):null;
        }
    }

    private static void remember(SQLiteDatabase db,String peer,String category,String id,String head,String digest,boolean conflict){
        db.execSQL("INSERT OR REPLACE INTO pc_memory_base VALUES(?,?,?,?,?,?)",new Object[]{peer,category,id,head,digest,conflict?1:0});
    }

    private static void clearPending(SQLiteDatabase db,String peer,String category,String id){
        db.delete("pc_memory_pending","peer=? AND category=? AND id=?",new String[]{peer,category,id});
    }

    private static JSONArray outgoing(SQLiteDatabase db,String peer,String category,HashSet<String> attempted) throws Exception {
        JSONArray changes=new JSONArray();
        try(Cursor c=db.rawQuery("SELECT id FROM memory_items WHERE scope='personal' AND status='active' AND category=? AND expires_at IS NULL "
                +"UNION SELECT memory_id FROM memory_tombstones WHERE scope='personal' AND category=?",new String[]{category,category})){
            while(c.moveToNext() && changes.length()<PAGE){
                String id=c.getString(0);
                if(attempted.contains(id))continue;
                var previous=baseline(db,peer,category,id);
                var entry=MemoryRepository.find(db,id);
                String value=localDigest(db,entry,id,category);
                if(!MemoryPeerMerge.canUpload(previous,value,entry!=null))continue;
                JSONObject change=new JSONObject().put("id",id.replace("-","")).put("base",previous.head());
                if(entry!=null){
                    if(!MemoryRetriever.safeToRemember(entry.text()))continue;
                    change.put("text",entry.text()).put("pinned",entry.pinned());
                }
                changes.put(change);
                db.execSQL("INSERT OR REPLACE INTO pc_memory_pending VALUES(?,?,?,?,?)",
                    new Object[]{peer,category,id,previous.head(),value});
                attempted.add(id);
            }
        }
        return changes;
    }

    private static String uuid(String wire){
        if(!wire.matches("[a-f0-9]{32}"))throw new IllegalArgumentException("Некорректный идентификатор обмена");
        return UUID.fromString(wire.substring(0,8)+"-"+wire.substring(8,12)+"-"+wire.substring(12,16)+"-"+
            wire.substring(16,20)+"-"+wire.substring(20)).toString();
    }

    private static void receive(MemoryRepository repo,SQLiteDatabase db,String peer,String category,
                                Event event,boolean useRemote) throws Exception {
        String id=event.id(),head=event.head();
        var old=baseline(db,peer,category,id);
        var item=MemoryRepository.find(db,id);
        String local=localDigest(db,item,id,category);
        String state=event.state();
        if(WITHDRAWN.equals(state)){
            remember(db,peer,category,id,head,WITHDRAWN,false);
            clearPending(db,peer,category,id);
            return;
        }
        if(DELETED.equals(state)){
            // A confirmed deletion also removes a locally archived copy of a known
            // record. A different scope/category or an unrelated local ID stays protected.
            if(item!=null&&(!item.scope().equals(MemoryRepository.PERSONAL)||!item.category().equals(category)
                    ||old.digest().isEmpty()&&!(useRemote&&old.conflict()))){
                remember(db,peer,category,id,head,old.digest(),true);
                clearPending(db,peer,category,id);
                return;
            }
            if(!local.equals(DELETED))repo.forgetFromPeer(id,category,item);
            remember(db,peer,category,id,head,DELETED,false);
            clearPending(db,peer,category,id);
            return;
        }
        String text=event.text();
        boolean pinned=event.pinned();
        String remote=digest(text,pinned);
        switch(MemoryPeerMerge.incoming(old,pending(db,peer,category,id),local,head,remote,useRemote)){
            case ACKNOWLEDGE -> {
                remember(db,peer,category,id,head,remote,false);
                clearPending(db,peer,category,id);
                return;
            }
            case CONFLICT -> {
                remember(db,peer,category,id,head,old.digest(),true);
                clearPending(db,peer,category,id);
                return;
            }
            case REPLAY -> {return;}
            case APPLY -> { }
        }
        if(item==null){
            long now=System.currentTimeMillis();
            var incoming=new MemoryTransfer.Package(List.of(new MemoryTransfer.Fact(id,text,category,now,now,pinned?1:0)),List.of());
            var preview=repo.preview(incoming,MemoryRepository.PERSONAL);
            if(preview.additions().size()!=1){
                remember(db,peer,category,id,head,old.digest(),true);
                return;
            }
            repo.apply(incoming,MemoryRepository.PERSONAL,preview,false);
        }else{
            repo.save(id,item.revision(),text,MemoryRepository.PERSONAL,category,item.source(),"active",pinned,null);
        }
        remember(db,peer,category,id,head,remote,false);
        clearPending(db,peer,category,id);
    }

    static String run(Context context,String category,boolean resolveFromPc,boolean newGrant) throws Exception {
        if(!List.of("fact","preference").contains(category))throw new IllegalArgumentException("Выберите категорию");
        if(!ACTIVE.compareAndSet(false,true))throw new IllegalStateException("Обмен с компьютером уже идёт.");
        try{
            Context app=context.getApplicationContext();
            var settings=new SettingsRepository(app);
            JSONObject profile=settings.readProfile();
            if(profile==null)throw new IllegalStateException("Сначала подключите телефон к ПК по коду WileyAI.");
            String peer=peerKey(profile);
            var gateway=new PcGateway();
            try(var repo=new MemoryRepository(app,app.getSharedPreferences("wiley-personal",Context.MODE_PRIVATE))){
                return exchange(repo,peer,category,resolveFromPc,newGrant,body->{
                    JSONObject paired=settings.readProfile();
                    if(paired==null||!peer.equals(peerKey(paired)))
                        throw new IllegalStateException("Сопряжение изменилось. Обмен остановлен.");
                    return gateway.request(paired,"/memory/exchange","POST",body.toString().getBytes(StandardCharsets.UTF_8),"application/json");
                });
            }
        }finally{ACTIVE.set(false);}
    }

    private static String peerKey(JSONObject profile)throws Exception{
        return hash(profile.getString("fingerprint")+":"+profile.getString("token"));
    }

    static String exchange(MemoryRepository repo,String peer,String category,boolean resolveFromPc,boolean newGrant,
                           Transport transport) throws Exception {
        SQLiteDatabase db=repo.open();
        schema(db);
        var stored=position(db,peer,category);
        // Pull first. A changed grant fails before any local content is sent.
        var pos=newGrant?new CursorState("",0):resolveFromPc?new CursorState(stored.epoch(),0):stored;
        boolean pull=true;
        int sent=0,received=0;
        var attempted=new HashSet<String>();
        for(int index=0;index<96;index++){
            JSONArray changes=new JSONArray();
            if(!pull){
                db.beginTransaction();
                try{
                    changes=outgoing(db,peer,category,attempted);
                    db.setTransactionSuccessful();
                }finally{db.endTransaction();}
            }
            if(!pull&&changes.length()==0){
                try(Cursor c=db.rawQuery("SELECT count(*) FROM pc_memory_base WHERE peer=? AND category=? AND conflict=1",
                    new String[]{peer,category})){
                    c.moveToFirst();
                    return "Обмен завершён. Получено событий ПК: "+received+". Подтверждено на ПК: "+sent+". Спорных записей: "+c.getInt(0)+".";
                }
            }
            var body=new JSONObject().put("version",1).put("epoch",pos.epoch()).put("cursor",pos.cursor())
                .put("category",category).put("changes",changes);
            Page page=parse(transport.exchange(body),pos,changes);
            db.beginTransaction();
            try{
                if(index==0&&!stored.epoch().isEmpty()&&!stored.epoch().equals(page.cursor().epoch())){
                    db.delete("pc_memory_pending","peer=? AND category=?",new String[]{peer,category});
                }
                for(Acknowledgement ack:page.acks()){
                    var queued=pending(db,peer,category,ack.id());
                    if(queued==null)throw malformed();
                    if(ack.applied()){
                        remember(db,peer,category,ack.id(),ack.head(),queued.digest(),false);
                        clearPending(db,peer,category,ack.id());
                        sent++;
                    }else{
                        var old=baseline(db,peer,category,ack.id());
                        remember(db,peer,category,ack.id(),old.head(),old.digest(),true);
                    }
                }
                for(Event event:page.events()){
                    receive(repo,db,peer,category,event,resolveFromPc);
                    received++;
                }
                db.execSQL("INSERT OR REPLACE INTO pc_memory_cursor VALUES(?,?,?,?)",
                    new Object[]{peer,category,page.cursor().epoch(),page.cursor().cursor()});
                db.setTransactionSuccessful();
            }finally{db.endTransaction();}
            pos=page.cursor();
            pull=page.more();
        }
        return "Лимит одного сеанса достигнут. Повторите обмен для продолжения.";
    }

    private static Page parse(byte[] packet,CursorState from,JSONArray changes)throws Exception{
        if(packet.length==0||packet.length>RESPONSE_BYTES)throw malformed();
        var lexer=new org.json.JSONTokener(StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(packet)).toString());
        Object value=lexer.nextValue();
        if(!(value instanceof JSONObject response)||lexer.nextClean()!='\0'||response.length()!=7)throw malformed();
        String epoch=head(response.get("epoch"));
        long newCursor=whole(response.get("cursor"));
        boolean more=flag(response.get("more"));
        if(whole(response.get("version"))!=1||(!from.epoch().isEmpty()&&!from.epoch().equals(epoch))||newCursor<from.cursor())
            throw new IllegalStateException("Изменились версия базы или разрешение на обмен.");
        var remoteEvents=response.getJSONArray("events");
        if(remoteEvents.length()>PAGE||((more||remoteEvents.length()>0)&&newCursor==from.cursor()))throw malformed();
        List<Event> events=new ArrayList<>(remoteEvents.length());
        var seen=new HashSet<String>();
        for(int i=0;i<remoteEvents.length();i++){
            JSONObject event=remoteEvents.getJSONObject(i);
            String id=uuid(string(event.get("id"))),version=head(event.get("head"));
            if(!seen.add(id))throw malformed();
            if(event.has("state")){
                String state=string(event.get("state"));
                if(event.length()!=3||!state.equals(DELETED)&&!state.equals(WITHDRAWN))throw malformed();
                events.add(new Event(id,version,state,"",false));
            }else{
                String text=string(event.get("text"));
                if(event.length()!=4||text.isBlank()||!text.equals(text.trim())||text.codePointCount(0,text.length())>400
                    ||!MemoryRetriever.safeToRemember(text))throw malformed();
                events.add(new Event(id,version,"",text,flag(event.get("pinned"))));
            }
        }
        JSONObject results=response.getJSONObject("results"),heads=response.getJSONObject("heads");
        if(results.length()!=changes.length())throw malformed();
        var acks=new ArrayList<Acknowledgement>(changes.length());
        int applied=0;
        for(int i=0;i<changes.length();i++){
            String wire=changes.getJSONObject(i).getString("id"),id=uuid(wire);
            switch(string(results.get(wire))){
                case "applied" -> {acks.add(new Acknowledgement(id,head(heads.get(wire)),true));applied++;}
                case "conflict" -> acks.add(new Acknowledgement(id,"",false));
                default -> throw malformed();
            }
        }
        if(heads.length()!=applied)throw malformed();
        return new Page(new CursorState(epoch,newCursor),more,List.copyOf(events),List.copyOf(acks));
    }

    private static String string(Object value){if(value instanceof String text)return text;throw malformed();}
    private static String head(Object value){String text=string(value);if(!text.matches("[0-9a-f]{32}"))throw malformed();return text;}
    private static boolean flag(Object value){if(value instanceof Boolean flag)return flag;throw malformed();}
    private static long whole(Object value){if(value instanceof Integer||value instanceof Long)return ((Number)value).longValue();throw malformed();}
    private static IllegalStateException malformed(){return new IllegalStateException("ПК вернул некорректный пакет памяти.");}

    private MemoryPeerSync(){}
}
