package ru.wildlik.wileyai.mobile;

import android.content.ContentValues;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONException;

/** Local, transactional fact storage. Callers perform I/O on their worker. */
final class MemoryRepository implements AutoCloseable {
    static final String PERSONAL = "personal";
    static final String LEGACY_KEY = "confirmed_memories";
    private static final String MIGRATION = "confirmed_memories_v1";
    private static final Object LEGACY_LOCK = new Object();
    private static final int CAPACITY = 1000;
    private static final String FIELDS = "m.id,m.text,m.scope,m.category,m.source,m.status,m.priority,m.revision,m.created_at,m.updated_at,m.expires_at";
    private static final String ACTIVE = "m.status='active' AND (m.expires_at IS NULL OR m.expires_at>?)";
    private final LocalChatRepository history;
    private final SharedPreferences preferences;

    record Entry(String id, String text, String scope, String category, String source, String status,
                 boolean pinned, int revision, long createdAt, long updatedAt, Long expiresAt) {}
    record Revision(int number, String text, String category, String status, boolean pinned,
                    Long expiresAt, long updatedAt) {}
    record Deletion(String id,String category,int revision) {}
    record ImportPreview(List<MemoryTransfer.Fact> additions,List<Deletion> deletions,
                         int duplicates,int conflicts,int blocked) {
        ImportPreview { additions=List.copyOf(additions);deletions=List.copyOf(deletions); }
        long liveDeletions(){return deletions.stream().filter(deletion->deletion.revision()>0).count();}
    }
    private record Legacy(String id, String text) {}

    /** For the existing diagnostics worker. Never opens a writable helper or reads fact text. */
    static String diagnosticSummary(Context context){
        var preferences=context.getSharedPreferences("wiley-personal",Context.MODE_PRIVATE);
        String selection=preferences.getBoolean("memory_enabled",false)?"включено":"выключено";
        String heading="Память в локальных ответах: "+selection+"; обмен с ПК: по запросу";
        var file=context.getDatabasePath(LocalChatRepository.DATABASE_NAME);
        if(!file.isFile())return heading+"\nХранилище памяти: SQLite ещё не создана";
        try(SQLiteDatabase db=SQLiteDatabase.openDatabase(file.getPath(),null,SQLiteDatabase.OPEN_READONLY,
                LocalChatRepository.PRESERVE_ON_CORRUPTION)){
            if(!exists(db,"SELECT 1 FROM sqlite_master WHERE name='memory_items'",new String[0]))
                return heading+"\nХранилище памяти: предыдущая схема, ожидается перенос";
            boolean fts=exists(db,"SELECT 1 FROM sqlite_master WHERE name='memory_fts'",new String[0]);
            try(Cursor rows=db.rawQuery("SELECT count(*),sum(CASE WHEN status='active' AND (expires_at IS NULL OR expires_at>?) THEN 1 ELSE 0 END) FROM memory_items",
                new String[]{Long.toString(System.currentTimeMillis())})){
                if(!rows.moveToFirst())return heading+"\nПамять: счётчики недоступны";
                return heading+"\nХранилище памяти: SQLite · "+(fts?"FTS4":"лексический поиск")+"; записей: "+rows.getLong(0)
                    +"; актуальных: "+rows.getLong(1)+"; старый формат: "+(preferences.contains(LEGACY_KEY)?"ожидает переноса":"отсутствует");
            }
        }catch(RuntimeException unavailable){return heading+"\nХранилище памяти: диагностика недоступна";}
    }

    MemoryRepository(Context context, SharedPreferences preferences){
        this(new LocalChatRepository(context),preferences);
    }

    MemoryRepository(LocalChatRepository history, SharedPreferences preferences){
        this.history=history;
        this.preferences=preferences;
    }

    List<Entry> list(String scope,String category,boolean includeArchived,int limit,int offset){
        List<String> params=new ArrayList<>(List.of(scope));
        String selection="m.scope=?";
        if(!includeArchived){
            selection+=" AND "+ACTIVE;
            params.add(Long.toString(System.currentTimeMillis()));
        }
        if(!category.isEmpty()){
            selection+=" AND m.category=?";
            params.add(category);
        }
        params.add(Integer.toString(Math.max(1,Math.min(CAPACITY,limit))));
        params.add(Integer.toString(Math.max(0,offset)));
        return query(open(),"SELECT "+FIELDS+" FROM memory_items m WHERE "+selection
            +" ORDER BY m.priority DESC,m.updated_at DESC,m.rowid DESC LIMIT ? OFFSET ?",params);
    }

    List<Entry> search(String request,String scope,String category,boolean includeArchived,int limit){
        List<String> keys=MemoryRetriever.searchKeys(request);
        if(keys.isEmpty()||limit<=0)return List.of();
        SQLiteDatabase db=open();
        boolean fts=exists(db,"SELECT 1 FROM sqlite_master WHERE name='memory_fts'",new String[0]);
        List<String> params=new ArrayList<>();
        String sql="SELECT "+FIELDS+" FROM memory_items m";
        if(fts){
            sql+=" JOIN memory_fts ON memory_fts.docid=m.rowid WHERE memory_fts MATCH ?";
            params.add(MemoryRetriever.matchExpression(keys));
        }else{
            sql+=" WHERE ("+String.join(" OR ",java.util.Collections.nCopies(keys.size(),"m.search_text LIKE ?"))+")";
            for(String key:keys)params.add("% "+key+(MemoryRetriever.prefixMatch(key)?"%":" %"));
        }
        sql+=" AND m.scope=?";
        params.add(scope);
        if(!includeArchived){
            sql+=" AND "+ACTIVE;
            params.add(Long.toString(System.currentTimeMillis()));
        }
        if(!category.isEmpty()){
            sql+=" AND m.category=?";
            params.add(category);
        }
        params.add(Integer.toString(Math.min(CAPACITY,limit)));
        return query(db,sql+" ORDER BY m.priority DESC,m.updated_at DESC,m.rowid DESC LIMIT ?",params);
    }

    List<Revision> revisions(String id){
        List<Revision> result=new ArrayList<>();
        try(Cursor row=open().rawQuery("SELECT revision,text,category,status,priority,expires_at,changed_at"
            +" FROM memory_revisions WHERE memory_id=? ORDER BY revision DESC",new String[]{id})){
            while(row.moveToNext())result.add(new Revision(row.getInt(0),row.getString(1),row.getString(2),
                row.getString(3),row.getInt(4)!=0,row.isNull(5)?null:row.getLong(5),row.getLong(6)));
        }
        return result;
    }

    Entry save(String id,int expectedRevision,String text,String scope,String category,String source,
               String status,boolean pinned,Long expiresAt){
        String clean=text.trim();
        requireText(clean,false);
        if(scope.isBlank()||scope.length()>100)throw new IllegalStateException("Выберите область памяти.");
        long now=System.currentTimeMillis();
        SQLiteDatabase db=open();
        db.beginTransaction();
        try{
            Entry old=id==null?null:required(db,id,expectedRevision);
            if(old==null){
                try(Cursor counts=db.rawQuery("SELECT count(*) FROM memory_items",null)){
                    if(counts.moveToFirst()&&counts.getInt(0)>=CAPACITY)throw new IllegalStateException("Можно хранить до 1000 воспоминаний.");
                }
                for(Entry existing:query(db,"SELECT "+FIELDS+" FROM memory_items m WHERE m.scope=? AND m.category=? AND m.status=? AND m.search_text=?",
                    List.of(scope,category,status,MemoryRetriever.indexedText(clean)))){
                    if(MemoryRetriever.normalized(existing.text()).equals(MemoryRetriever.normalized(clean))){
                        db.setTransactionSuccessful();
                        return existing;
                    }
                }
                id=UUID.randomUUID().toString();
                insert(db,id,clean,scope,category,source,status,pinned,now,expiresAt);
            }else if(!old.text().equals(clean)||!old.category().equals(category)||!old.status().equals(status)
                      ||old.pinned()!=pinned||!java.util.Objects.equals(old.expiresAt(),expiresAt)){
                ContentValues version=new ContentValues();
                version.put("memory_id",old.id());
                version.put("revision",old.revision());
                version.put("text",old.text());
                version.put("category",old.category());
                version.put("status",old.status());
                version.put("priority",old.pinned()?1:0);
                version.put("expires_at",old.expiresAt());
                version.put("changed_at",old.updatedAt());
                db.insertOrThrow("memory_revisions",null,version);
                ContentValues values=content(clean,category,status,pinned,now,expiresAt);
                values.put("revision",old.revision()+1);
                db.update("memory_items",values,"id=?",new String[]{id});
            }
            Entry saved=required(db,id,0);
            db.setTransactionSuccessful();
            return saved;
        }finally{db.endTransaction();}
    }

    void forget(String id,int expectedRevision){
        SQLiteDatabase db=open();
        db.beginTransaction();
        try{
            Entry old=required(db,id,expectedRevision);
            tombstone(db,id,old.scope(),old.category());
            db.setTransactionSuccessful();
        }finally{db.endTransaction();}
    }

    void forgetFromPeer(String id,String category,Entry expected){
        SQLiteDatabase db=open();
        db.beginTransaction();
        try{
            Entry current=find(db,id);
            if(expected==null&&current!=null||expected!=null&&(current==null||current.revision()!=expected.revision()
                ||!current.scope().equals(PERSONAL)||!current.category().equals(category)))
                throw new IllegalStateException("Запись изменилась во время обмена. Повторите операцию.");
            if(!removed(db,id))tombstone(db,id,PERSONAL,category);
            db.setTransactionSuccessful();
        }finally{db.endTransaction();}
    }

    MemoryTransfer.Package snapshot(String scope,String category){
        SQLiteDatabase db=open();
        db.beginTransaction();
        try{
            List<String> conditions=category.isEmpty()?List.of(scope):List.of(scope,category);
            String filter=category.isEmpty()?"":" AND m.category=?";
            List<MemoryTransfer.Fact> exported=new ArrayList<>();
            for(Entry entry:query(db,"SELECT "+FIELDS+" FROM memory_items m WHERE m.scope=? AND m.status='active'"
                +" AND m.expires_at IS NULL"+filter+" ORDER BY m.id LIMIT 1001",conditions)){
                exported.add(new MemoryTransfer.Fact(entry.id(),entry.text(),entry.category(),entry.createdAt(),entry.updatedAt(),entry.pinned()?1:0));
            }
            List<String> deleted=new ArrayList<>();
            String deletionFilter=category.isEmpty()?"":" AND category=?";
            try(Cursor row=db.rawQuery("SELECT memory_id FROM memory_tombstones WHERE scope=?"+deletionFilter+" ORDER BY memory_id LIMIT 1001",
                conditions.toArray(new String[0]))){
                while(row.moveToNext())deleted.add(row.getString(0));
            }
            if(exported.size()+deleted.size()>MemoryTransfer.MAX_ENTRIES)
                throw new IllegalStateException("В пакете может быть до 1000 записей и отметок удаления. Выберите категорию.");
            db.setTransactionSuccessful();
            return new MemoryTransfer.Package(exported,deleted);
        }finally{db.endTransaction();}
    }

    ImportPreview preview(MemoryTransfer.Package transfer,String scope){
        MemoryTransfer.validate(transfer);
        SQLiteDatabase db=open();
        db.beginTransaction();
        try{
            ImportPreview preview=preview(db,transfer,scope);
            db.setTransactionSuccessful();
            return preview;
        }finally{db.endTransaction();}
    }

    ImportPreview apply(MemoryTransfer.Package transfer,String scope,ImportPreview expected,boolean deletionsAllowed){
        MemoryTransfer.validate(transfer);
        SQLiteDatabase db=open();
        db.beginTransaction();
        try{
            ImportPreview current=preview(db,transfer,scope);
            if(!current.equals(expected))throw new IllegalStateException("Память изменилась. Выполните предпросмотр импорта снова.");
            for(Deletion deletion:current.deletions()){
                if(deletion.revision()>0&&!deletionsAllowed)continue;
                tombstone(db,deletion.id(),scope,deletion.category());
            }
            try(Cursor counts=db.rawQuery("SELECT count(*) FROM memory_items",null)){
                if(counts.moveToFirst()&&counts.getInt(0)+current.additions().size()>CAPACITY)
                    throw new IllegalStateException("Импорт превысит предел в 1000 записей. Память не изменилась.");
            }
            for(MemoryTransfer.Fact entry:current.additions()){
                ContentValues values=content(entry.text(),entry.category(),"active",entry.priority()==1,entry.updatedAt(),null);
                values.put("id",entry.id());
                values.put("scope",scope);
                values.put("source","import");
                values.put("created_at",entry.createdAt());
                db.insertOrThrow("memory_items",null,values);
            }
            db.setTransactionSuccessful();
            return current;
        }finally{db.endTransaction();}
    }

    private static ImportPreview preview(SQLiteDatabase db,MemoryTransfer.Package transfer,String scope){
        List<MemoryTransfer.Fact> additions=new ArrayList<>();
        List<Deletion> deletions=new ArrayList<>();
        java.util.Set<String> acceptedTexts=new java.util.HashSet<>();
        int duplicates=0,conflicts=0,blocked=0;
        for(MemoryTransfer.Fact entry:transfer.records()){
            if(removed(db,entry.id())){blocked++;continue;}
            Entry local=find(db,entry.id());
            if(local!=null){
                if(local.scope().equals(scope)&&local.text().equals(entry.text())&&local.category().equals(entry.category())
                    &&local.pinned()==(entry.priority()==1))duplicates++;
                else conflicts++;
                continue;
            }
            String normalized=canonicalText(entry.text());
            boolean duplicate=false;
            for(Entry candidate:query(db,"SELECT "+FIELDS+" FROM memory_items m WHERE m.scope=? AND m.search_text=?",
                List.of(scope,MemoryRetriever.indexedText(entry.text())))){
                if(canonicalText(candidate.text()).equals(normalized)){duplicate=true;break;}
            }
            if(duplicate||!acceptedTexts.add(normalized)){duplicates++;continue;}
            additions.add(entry);
        }
        for(String id:transfer.deleted()){
            if(removed(db,id))continue;
            Entry local=find(db,id);
            if(local==null)deletions.add(new Deletion(id,null,0));
            else if(local.scope().equals(scope))deletions.add(new Deletion(id,local.category(),local.revision()));
            else conflicts++;
        }
        return new ImportPreview(additions,deletions,duplicates,conflicts,blocked);
    }

    private static boolean removed(SQLiteDatabase db,String id){
        return exists(db,"SELECT 1 FROM memory_tombstones WHERE memory_id=?",new String[]{id});
    }

    private static String canonicalText(String text){
        return MemoryRetriever.normalized(text).trim().replaceAll("\\s+"," ");
    }

    private static void tombstone(SQLiteDatabase db,String id,String scope,String category){
        Entry previous=find(db,id);
        if(previous!=null&&PERSONAL.equals(scope))PreferenceLearning.forget(db,previous.text());
        ContentValues values=new ContentValues();
        values.put("memory_id",id);
        values.put("scope",scope);
        values.put("category",category);
        values.put("deleted_at",System.currentTimeMillis());
        db.insertOrThrow("memory_tombstones",null,values);
        db.delete("memory_items","id=? AND scope=?",new String[]{id,scope});
    }

    SQLiteDatabase open(){
        SQLiteDatabase db=history.getWritableDatabase();
        if(preferences.contains(LEGACY_KEY))migrateLegacy(db);
        return db;
    }

    private void migrateLegacy(SQLiteDatabase db){
        synchronized(LEGACY_LOCK){
            if(!preferences.contains(LEGACY_KEY))return;
            if(!exists(db,"SELECT 1 FROM memory_migration WHERE name=?",new String[]{MIGRATION})){
                List<Legacy> records=legacyRecords(preferences.getString(LEGACY_KEY,"[]"));
                db.beginTransaction();
                try{
                    for(Legacy record:records){
                        insert(db,record.id(),record.text(),PERSONAL,"fact","legacy","active",false,0L,null);
                        Entry saved=required(db,record.id(),1);
                        if(!record.text().equals(saved.text()))throw new IllegalStateException("Не удалось подтвердить перенос памяти.");
                    }
                    ContentValues marker=new ContentValues();
                    marker.put("name",MIGRATION);
                    db.insertOrThrow("memory_migration",null,marker);
                    db.setTransactionSuccessful();
                }finally{db.endTransaction();}
            }
            // The marker and all records committed together. Never re-import an old list after edits or forgetting.
            if(!preferences.edit().remove(LEGACY_KEY).commit())
                throw new IllegalStateException("Перенос памяти завершён, но старая копия ещё не очищена. Повторите попытку.");
        }
    }

    private static List<Legacy> legacyRecords(String raw){
        try{
            JSONArray entries=new JSONArray(raw);
            List<Legacy> result=new ArrayList<>();
            for(int i=0;i<entries.length();i++){
                var entry=entries.getJSONObject(i);
                String id=entry.getString("id"),text=entry.getString("text");
                if(!UUID.fromString(id).toString().equals(id))throw new IllegalArgumentException();
                requireText(text,true);
                result.add(new Legacy(id,text));
            }
            return result;
        }catch(JSONException|IllegalArgumentException invalid){
            throw new IllegalStateException("Не удалось прочитать старые записи памяти. Исходные данные сохранены.");
        }
    }

    private static void requireText(String text,boolean legacy){
        if(text.isBlank()||text.codePointCount(0,text.length())>400)throw new IllegalStateException(legacy
            ?"В старой памяти есть запись неверной длины. Исходные данные сохранены."
            :"Введите от 1 до 400 символов.");
        if(!MemoryRetriever.safeToRemember(text))throw new IllegalStateException(legacy
            ?"В старой памяти найдены похожие на секрет сведения. Исходные данные сохранены, перенос остановлен."
            :"Пароли, токены и ключи нельзя сохранять в памяти.");
    }

    private static ContentValues content(String text,String category,String status,boolean pinned,long updated,Long expiresAt){
        ContentValues values=new ContentValues();
        values.put("text",text);
        values.put("search_text",MemoryRetriever.indexedText(text));
        values.put("category",category);
        values.put("status",status);
        values.put("priority",pinned?1:0);
        values.put("updated_at",updated);
        values.put("expires_at",expiresAt);
        return values;
    }

    static void insert(SQLiteDatabase db,String id,String text,String scope,String category,String source,
                               String status,boolean pinned,long now,Long expiresAt){
        ContentValues values=content(text,category,status,pinned,now,expiresAt);
        values.put("id",id);
        values.put("scope",scope);
        values.put("source",source);
        values.put("created_at",now);
        db.insertOrThrow("memory_items",null,values);
    }

    private static boolean exists(SQLiteDatabase db,String sql,String[] params){
        try(Cursor row=db.rawQuery(sql,params)){return row.moveToFirst();}
    }

    private static Entry required(SQLiteDatabase db,String id,int expectedRevision){
        Entry entry=find(db,id);
        if(entry==null)throw new IllegalStateException("Воспоминание уже удалено.");
        if(expectedRevision>0&&entry.revision()!=expectedRevision)
            throw new IllegalStateException("Запись уже изменилась. Откройте её снова.");
        return entry;
    }

    static Entry find(SQLiteDatabase db,String id){
        List<Entry> result=query(db,"SELECT "+FIELDS+" FROM memory_items m WHERE m.id=?",List.of(id));
        return result.isEmpty()?null:result.get(0);
    }

    private static List<Entry> query(SQLiteDatabase db,String sql,List<String> params){
        List<Entry> result=new ArrayList<>();
        try(Cursor row=db.rawQuery(sql,params.toArray(new String[0]))){
            while(row.moveToNext())result.add(new Entry(row.getString(0),row.getString(1),row.getString(2),
                row.getString(3),row.getString(4),row.getString(5),row.getInt(6)!=0,row.getInt(7),
                row.getLong(8),row.getLong(9),row.isNull(10)?null:row.getLong(10)));
        }
        return result;
    }

    @Override public void close(){history.close();}
}
