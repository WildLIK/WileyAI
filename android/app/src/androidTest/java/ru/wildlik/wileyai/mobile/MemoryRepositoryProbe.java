package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.database.sqlite.SQLiteDatabase;
import android.os.Build;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Isolated emulator suite for the real Android SQLite/prefs adapter. */
final class MemoryRepositoryProbe {
    static String run(Context context) throws Exception {
        require("ranchu".equals(Build.HARDWARE)||"goldfish".equals(Build.HARDWARE),"Disposable emulator required");
        String fixture="memory-r09-"+UUID.randomUUID();
        String database=fixture+".db",id=UUID.randomUUID().toString();
        String preferenceDatabase=fixture+"-preferences.db";
        try(var isolated=new LocalChatRepository(context,preferenceDatabase)){
            PreferenceLearningProbe.run(isolated.getWritableDatabase());
        }finally{context.deleteDatabase(preferenceDatabase);}
        var prefs=context.getSharedPreferences(fixture,Context.MODE_PRIVATE);
        String migrated="Проект Орбита использует локальные модели";
        String legacy=new JSONArray().put(new JSONObject().put("id",id).put("text",migrated)).toString();
        try{
            try(SQLiteDatabase old=context.openOrCreateDatabase(database,Context.MODE_PRIVATE,null)){
                old.setForeignKeyConstraintsEnabled(true);
                for(String ddl:new String[]{LocalChatRepository.CHATS,LocalChatRepository.MESSAGES,LocalChatRepository.INDEX,
                        LocalChatRepository.RECOVERIES,LocalChatRepository.RECOVERY_MESSAGE,LocalChatRepository.RECOVERY_FINAL})old.execSQL(ddl);
                old.execSQL("INSERT INTO chats(id,title,draft,updated) VALUES('qa','Чат QA','Черновик QA',1)");
                old.execSQL("INSERT INTO messages(chat_id,role,content,created) VALUES('qa','user','Реплика QA',1)");
                old.setVersion(3);
            }
            require(prefs.edit().putString(MemoryRepository.LEGACY_KEY,"[").commit(),"Corrupt fixture written");
            try(MemoryRepository memory=repository(context,database,prefs)){
                boolean rejected=false;
                try{memory.list(MemoryRepository.PERSONAL,"",true,5,0);}
                catch(IllegalStateException expected){rejected=true;}
                require(rejected&&"[".equals(prefs.getString(MemoryRepository.LEGACY_KEY,"")),"Invalid source preserved");
            }
            require(prefs.edit().putString(MemoryRepository.LEGACY_KEY,legacy).commit(),"Legacy fixture written");
            try(MemoryRepository memory=repository(context,database,prefs)){
                var existing=memory.list(MemoryRepository.PERSONAL,"",true,5,0);
                require(existing.size()==1&&existing.get(0).id().equals(id)&&existing.get(0).text().equals(migrated),"Legacy ID and content preserved");
                require(!prefs.contains(MemoryRepository.LEGACY_KEY),"Verified migration retired legacy value");
                require(memory.search("об Орбите",MemoryRepository.PERSONAL,"fact",false,5).size()==1,"Russian lexical search");
                var edited=memory.save(id,1,"Проект Орбита использует GigaAM",MemoryRepository.PERSONAL,"project","manual","active",true,null);
                require(edited.revision()==2&&edited.pinned(),"Updated revision");
                require(memory.revisions(id).size()==1&&memory.revisions(id).get(0).text().equals(migrated),"Revision retained");
                require(memory.search("локальные модели",MemoryRepository.PERSONAL,"",false,5).isEmpty(),"Stale text excluded from search");
                var secondary=memory.save(null,0,"Проект Орбита", "other-project","project","manual","active",false,null);
                require(memory.search("Орбита",MemoryRepository.PERSONAL,"project",false,5).size()==1,"Scope isolated");
                var expiring=memory.save(null,0,"Условный срок",MemoryRepository.PERSONAL,"event","manual","active",false,1L);
                require(expiring.expiresAt()==1&&memory.search("условный",MemoryRepository.PERSONAL,"",false,5).isEmpty(),"Expiration checked");
                require(memory.search("условный",MemoryRepository.PERSONAL,"",true,5).size()==1,"Expired result visible manually");
                var closed=memory.save(id,2,edited.text(),MemoryRepository.PERSONAL,"project","manual","archived",true,null);
                require(memory.search("GigaAM",MemoryRepository.PERSONAL,"",false,5).isEmpty(),"Archive excluded from active context");
                boolean stale=false;
                try{memory.forget(id,edited.revision());}catch(IllegalStateException expected){stale=true;}
                require(stale,"Stale confirmation rejected");
                memory.forget(id,closed.revision());
                require(memory.revisions(id).isEmpty()&&memory.search("GigaAM",MemoryRepository.PERSONAL,"",true,5).isEmpty(),"Forget removes versions and FTS");
                require(secondary.scope().equals("other-project"),"Second scope remained intact");
            }
            require(prefs.edit().putString(MemoryRepository.LEGACY_KEY,legacy).commit(),"Old snapshot restored to fixture");
            try(MemoryRepository memory=repository(context,database,prefs)){
                require(memory.list(MemoryRepository.PERSONAL,"",true,5,0).stream().noneMatch(entry->entry.id().equals(id)),"Stale legacy list never reimports");
                require(!prefs.contains(MemoryRepository.LEGACY_KEY),"Restored legacy copy retired");
            }
            try(LocalChatRepository history=new LocalChatRepository(context,database)){
                require(history.chat("qa").draft().equals("Черновик QA")&&history.messages("qa").size()==1,"Existing chat history intact");
            }
            transfer(context,database,prefs,id);
            preserveCorruptFile(context,fixture+"-corrupt.db");
            return "migrated_v3_and_legacy,invalid_input_preserved,revisions,fts,scopes,expiry,archive,tombstone,replay,chat_history,encrypted_import,corruption_preserved";
        }finally{
            context.deleteDatabase(database);
            context.deleteSharedPreferences(fixture);
        }
    }

    private static void preserveCorruptFile(Context context,String name) throws Exception {
        var path=context.getDatabasePath(name).toPath();
        byte[] fixture="isolated invalid sqlite header".getBytes(java.nio.charset.StandardCharsets.UTF_8);
        java.nio.file.Files.write(path,fixture);
        try{
            boolean rejected=false;
            try(LocalChatRepository history=new LocalChatRepository(context,name)){history.chats();}
            catch(android.database.sqlite.SQLiteException expected){rejected=true;}
            require(rejected,"Corrupt file detected");
            require(java.util.Arrays.equals(fixture,java.nio.file.Files.readAllBytes(path)),"Corrupt source remains available for recovery");
        }finally{context.deleteDatabase(name);}
    }

    private static void transfer(Context context,String database,android.content.SharedPreferences prefs,String forgotten) throws Exception {
        String scope=MemoryRepository.PERSONAL,id=UUID.randomUUID().toString();
        char[] testPassword="Изолированный-пакет🔒".toCharArray();
        var source=new MemoryTransfer.Package(java.util.List.of(
            new MemoryTransfer.Fact(id,"Предпочитаю короткие ответы","preference",100,200,1),
            new MemoryTransfer.Fact(forgotten,"Это удалённая старая запись","fact",100,100,0)),java.util.List.of());
        byte[] cipher=MemoryTransfer.encrypt(source,testPassword);
        boolean rejected=false;
        try{MemoryTransfer.decrypt(cipher,"wrong fixture".toCharArray());}
        catch(java.security.GeneralSecurityException expected){rejected=true;}
        require(rejected,"Wrong password rejects package");
        var transfer=MemoryTransfer.decrypt(cipher,testPassword);
        require(transfer.equals(source),"Portable round trip");
        try(MemoryRepository memory=repository(context,database,prefs)){
            var preview=memory.preview(transfer,scope);
            require(preview.additions().size()==1&&preview.blocked()==1,"Preview observes tombstone");
            memory.apply(transfer,scope,preview,false);
            var replay=memory.preview(transfer,scope);
            require(replay.additions().isEmpty()&&replay.duplicates()==1&&replay.blocked()==1,"Repeated package idempotent");
            var deletion=new MemoryTransfer.Package(java.util.List.of(),java.util.List.of(id));
            var removal=memory.preview(deletion,scope);
            require(removal.liveDeletions()==1,"Removal visible in preview");
            memory.apply(deletion,scope,removal,false);
            require(memory.search("короткие ответы",scope,"preference",false,5).size()==1,"No deletion without approval");
            memory.apply(deletion,scope,removal,true);
            require(memory.search("короткие ответы",scope,"preference",false,5).isEmpty(),"Removal applied");
            require(memory.preview(transfer,scope).blocked()==2,"Both tombstones prevent resurrection");
        }finally{java.util.Arrays.fill(testPassword,'\0');}
    }

    private static MemoryRepository repository(Context context,String database,android.content.SharedPreferences prefs){
        return new MemoryRepository(new LocalChatRepository(context,database),prefs);
    }

    private static void require(boolean value,String label){if(!value)throw new AssertionError(label);}
}
