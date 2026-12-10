package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.database.sqlite.SQLiteDatabase;
import java.util.UUID;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.SQLiteMode;
import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=34, manifest=Config.NONE)
@SQLiteMode(SQLiteMode.Mode.NATIVE)
public class PreferenceLearningHostTest {
    @Test public void migratesExistingChatAndObservesOnlyNewLocalSubmissions(){
        Context context=RuntimeEnvironment.getApplication();
        String fixture="qa-prefs-"+UUID.randomUUID();
        var prefs=context.getSharedPreferences(fixture,Context.MODE_PRIVATE);
        try(var old=context.openOrCreateDatabase(fixture,Context.MODE_PRIVATE,null)){
            for(String sql:new String[]{LocalChatRepository.CHATS,LocalChatRepository.MESSAGES,LocalChatRepository.INDEX,
                    LocalChatRepository.RECOVERIES,LocalChatRepository.RECOVERY_MESSAGE,LocalChatRepository.RECOVERY_FINAL})old.execSQL(sql);
            MemorySchema.create(old);
            old.execSQL("INSERT INTO chats(id,title,draft,updated) VALUES('before','Old','kept',1)");
            old.setVersion(4);
        }
        try(var history=new LocalChatRepository(context,fixture);var memory=new MemoryRepository(history,prefs)){
            var db=memory.open();
            assertEquals(5,db.getVersion());
            assertEquals("kept",history.chat("before").draft());
            assertEquals(PreferenceLearning.OFF,PreferenceLearning.view(db).mode());
            long now=System.currentTimeMillis();
            long earlier=now-PreferenceLearning.DAY;
            PreferenceLearning.mode(db,PreferenceLearning.AUTO,earlier-1);
            String text="Я предпочитаю короткие ответы.";
            history.submitComposer("before",text,true,true,now);
            history.submit("",text);
            history.submitComposer("",text,false,true,now);
            history.submitComposer("",text,true,false,now);
            assertTrue(PreferenceLearning.view(db).candidates().isEmpty());
            String first=history.submitComposer("",text,true,true,earlier);
            history.submitComposer(first,text,true,true,now);
            assertTrue(memory.list("personal","preference",true,10,0).isEmpty());
            String second=history.submitComposer("",text,true,true,now);
            var learned=memory.list("personal","preference",true,10,0);
            assertEquals(1,learned.size());
            assertEquals("auto_preference",learned.get(0).source());
            assertEquals(2,count(db,"SELECT count(*) FROM preference_origins"));
            history.delete(second);
            assertEquals(1,count(db,"SELECT count(*) FROM preference_origins WHERE message_id IS NULL"));
            memory.forget(learned.get(0).id(),learned.get(0).revision());
            assertEquals(0,count(db,"SELECT count(*) FROM preference_origins"));
            history.submitComposer("",text,true,true,earlier);
            history.submitComposer("",text,true,true,now);
            assertTrue(PreferenceLearning.view(db).candidates().isEmpty());
            assertTrue(memory.list("personal","preference",true,10,0).isEmpty());
        }finally{context.deleteDatabase(fixture);}
    }

    private static long count(SQLiteDatabase db,String sql){
        try(var c=db.rawQuery(sql,null)){assertTrue(c.moveToFirst());return c.getLong(0);}
    }

    @Test public void manualFactIsPreservedAcrossLearningAndForgetting(){
        Context context=RuntimeEnvironment.getApplication();
        String fixture="qa-prefs-manual-"+UUID.randomUUID();
        try(var history=new LocalChatRepository(context,fixture);
            var memory=new MemoryRepository(history,context.getSharedPreferences(fixture,Context.MODE_PRIVATE))){
            var manual=memory.save(null,0,"Я предпочитаю короткие ответы.","personal","fact","manual","active",true,null);
            long now=System.currentTimeMillis(),earlier=now-PreferenceLearning.DAY;
            PreferenceLearning.mode(memory.open(),PreferenceLearning.AUTO,earlier-1);
            history.submitComposer("","Мне нравятся краткие ответы.",true,true,earlier);
            history.submitComposer("","Мне нравятся краткие ответы.",true,true,now);
            var entries=memory.list("personal","",true,10,0);
            assertEquals(1,entries.size());
            assertEquals(manual,entries.get(0));
            memory.forget(manual.id(),manual.revision());
            history.submitComposer("","Мне нравятся краткие ответы.",true,true,now);
            assertTrue(PreferenceLearning.view(memory.open()).candidates().isEmpty());
        }finally{context.deleteDatabase(fixture);}
    }
}
