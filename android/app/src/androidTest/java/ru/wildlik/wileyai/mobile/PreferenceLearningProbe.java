package ru.wildlik.wileyai.mobile;

import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;

/** Uses only isolated tables with synthetic owner statements. Shared Android and host SQLite probe. */
final class PreferenceLearningProbe {
    private static long count(SQLiteDatabase db,String sql){
        try(Cursor row=db.rawQuery(sql,null)){
            if(!row.moveToFirst())throw new AssertionError(sql);
            return row.getLong(0);
        }
    }

    private static long send(SQLiteDatabase db,String chat,String text,boolean fresh,boolean local,boolean typed){
        long now=System.currentTimeMillis();
        db.execSQL("INSERT OR IGNORE INTO chats(id,title,updated) VALUES(?, 'test', ?)",new Object[]{chat,now});
        db.execSQL("INSERT INTO messages(chat_id,role,content,created) VALUES(?,'user',?,?)",new Object[]{chat,text,now});
        long id=count(db,"SELECT last_insert_rowid()");
        PreferenceLearning.observe(db,chat,fresh,id,text,local,typed,now);
        return id;
    }

    private static void check(boolean ok,String what){if(!ok)throw new AssertionError(what);}
    private static int pending(SQLiteDatabase db){return PreferenceLearning.view(db).candidates().size();}
    private static long saved(SQLiteDatabase db){return count(db,"SELECT count(*) FROM memory_items");}

    static void run(SQLiteDatabase db){
        String shortAnswer="Я предпочитаю короткие ответы.",longAnswer="Я предпочитаю подробные ответы.";
        String bullets="Мне нравятся ответы по пунктам.";
        long yesterday=System.currentTimeMillis()-PreferenceLearning.DAY;
        send(db,"old",shortAnswer,true,true,true);
        check(pending(db)==0&&saved(db)==0,"default off");
        PreferenceLearning.mode(db,PreferenceLearning.REVIEW,yesterday);
        send(db,"old",shortAnswer,false,true,true);
        send(db,"gateway",shortAnswer,true,false,true);
        send(db,"gateway",shortAnswer,false,true,true);
        send(db,"pasted",shortAnswer,true,true,false);
        send(db,"pasted",shortAnswer,false,true,true);
        check(pending(db)==0,"old, gateway and restored/pasted chats excluded");
        send(db,"r",shortAnswer,true,true,true);
        var single=PreferenceLearning.view(db).candidates().get(0);
        check(single.observations()==1&&saved(db)==0,"single review");
        PreferenceLearning.excludeChat(db,"r");
        check(pending(db)==0,"conversation opt out purges sources");
        send(db,"r",shortAnswer,false,true,true);
        check(pending(db)==0,"conversation opt out persists");
        boolean stale=false;
        try{PreferenceLearning.review(db,single,true);}catch(IllegalStateException expected){stale=true;}
        check(stale,"stale manual approval rejected");
        send(db,"revoke",shortAnswer,true,true,true);
        PreferenceLearning.mode(db,PreferenceLearning.AUTO,yesterday);
        check(pending(db)==0,"old consent cannot authorize future automatic recording");
        send(db,"a",shortAnswer,true,true,true);
        send(db,"b",shortAnswer,true,true,true);
        check(pending(db)==1&&saved(db)==0,"separate chats on same UTC day are insufficient");
        db.execSQL("UPDATE preference_evidence SET observed=observed-?,day=day-1",new Object[]{PreferenceLearning.DAY});
        send(db,"a",shortAnswer,false,true,true);
        check(saved(db)==1&&pending(db)==0,"independent pair outside the earliest source promotes");
        check(count(db,"SELECT count(*) FROM preference_origins")==2,"both source messages retained");
        check(count(db,"SELECT count(DISTINCT m.chat_id) FROM preference_origins o JOIN messages m ON m.id=o.message_id")==2,"independent chat provenance");
        db.delete("chats","id=?",new String[]{"b"});
        check(count(db,"SELECT count(*) FROM preference_origins WHERE message_id IS NULL")==1,"deleted chat has no dangling message pointer");
        send(db,"c",longAnswer,true,true,true);
        db.execSQL("UPDATE preference_evidence SET observed=observed-?,day=day-1",new Object[]{PreferenceLearning.DAY});
        send(db,"d",longAnswer,true,true,true);
        var conflict=PreferenceLearning.view(db).candidates().get(0);
        check(conflict.conflict()&&saved(db)==1,"competing choice requires review");
        PreferenceLearning.review(db,conflict,false);
        send(db,"e",longAnswer,true,true,true);
        check(pending(db)==0,"rejected preference stays suppressed");
        PreferenceLearning.forget(db,shortAnswer);
        db.delete("memory_items",null,null);
        send(db,"f",shortAnswer,true,true,true);
        check(saved(db)==0&&pending(db)==0&&count(db,"SELECT count(*) FROM preference_origins")==0,"forgotten preference stays suppressed and sources are purged");
        send(db,"h",bullets,true,true,true);
        db.execSQL("UPDATE preference_evidence SET observed=observed-?",new Object[]{PreferenceLearning.TTL+1});
        check(pending(db)==0,"expired candidate is removed");
        send(db,"i",bullets,true,true,true);
        PreferenceLearning.review(db,PreferenceLearning.view(db).candidates().get(0),true);
        check(saved(db)==1&&count(db,"SELECT count(*) FROM preference_origins")==1,"owner confirmed single source");
        long id=send(db,"j","Мы обсуждаем формат",true,true,true);
        PreferenceLearning.observe(db,"j",false,id,"Мне нравятся ответы обычным текстом.",true,true,yesterday);
        check(pending(db)==0,"source message cannot be substituted");
    }
}
