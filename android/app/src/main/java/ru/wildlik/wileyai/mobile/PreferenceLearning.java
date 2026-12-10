package ru.wildlik.wileyai.mobile;

import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/** Storage for owner-approved reply preferences in phone-chats.db. Access from a storage worker. */
final class PreferenceLearning {
    static final int OFF=0, REVIEW=1, AUTO=2;
    static final long DAY=86_400_000L, TTL=7*DAY;
    static final String SETTINGS="CREATE TABLE preference_learning (id INTEGER PRIMARY KEY CHECK(id=1),mode INTEGER NOT NULL CHECK(mode BETWEEN 0 AND 2),since_ms INTEGER NOT NULL,seed TEXT NOT NULL)";
    static final String CHATS="CREATE TABLE preference_local_chats (chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE)";
    static final String EVIDENCE="CREATE TABLE preference_evidence (message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,chat_id TEXT NOT NULL REFERENCES preference_local_chats(chat_id) ON DELETE CASCADE,choice TEXT NOT NULL,day INTEGER NOT NULL,observed INTEGER NOT NULL,UNIQUE(choice,chat_id,day))";
    static final String DECISIONS="CREATE TABLE preference_decisions (fingerprint TEXT PRIMARY KEY NOT NULL)";
    static final String ORIGINS="CREATE TABLE preference_origins (memory_id TEXT NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,observed INTEGER NOT NULL)";
    static final String INITIAL="INSERT INTO preference_learning VALUES(1,0,0,lower(hex(randomblob(16))))";
    record Candidate(ReplyPreference choice,long firstMessage,int observations,boolean conflict){}
    private record Pair(long first,long second){}
    record View(int mode,List<Candidate> candidates){}

    static void create(SQLiteDatabase db){
        for(String sql:List.of(SETTINGS,CHATS,EVIDENCE,DECISIONS,ORIGINS,INITIAL))db.execSQL(sql);
    }

    private static long number(SQLiteDatabase db,String sql,String...args){
        try(Cursor row=db.rawQuery(sql,args)){return row.moveToFirst()?row.getLong(0):0;}
    }

    private static String fingerprint(SQLiteDatabase db,ReplyPreference choice){
        try(Cursor c=db.rawQuery("SELECT seed FROM preference_learning WHERE id=1",null)){
            if(!c.moveToFirst())throw new IllegalStateException("Нет настроек памяти.");
            return UUID.nameUUIDFromBytes((c.getString(0)+choice.name()).getBytes(StandardCharsets.UTF_8)).toString();
        }
    }

    static void mode(SQLiteDatabase db,int mode,long now){
        if(mode<OFF||mode>AUTO)throw new IllegalArgumentException();
        db.beginTransaction();
        try{
            if(number(db,"SELECT mode FROM preference_learning")!=mode){
                db.delete("preference_local_chats",null,null);
                db.execSQL("UPDATE preference_learning SET mode=?,since_ms=? WHERE id=1",new Object[]{mode,now});
            }
            db.setTransactionSuccessful();
        }finally{db.endTransaction();}
    }

    private static void expire(SQLiteDatabase db,long now){
        db.delete("preference_evidence","observed<? OR observed>?",new String[]{Long.toString(now-TTL),Long.toString(now)});
    }

    static void excludeChat(SQLiteDatabase db,String chat){
        db.delete("preference_local_chats","chat_id=?",new String[]{chat});
    }

    /** Called within the transaction inserting a new user message. There is deliberately no history scanner. */
    static void observe(SQLiteDatabase db,String chat,boolean fresh,long message,String text,boolean local,
                        boolean typed,long sentAt){
        if(!local){excludeChat(db,chat);return;}
        long now=System.currentTimeMillis();
        int mode=(int)number(db,"SELECT mode FROM preference_learning WHERE since_ms<? AND since_ms<=?",
            Long.toString(sentAt),Long.toString(now));
        if(mode==OFF||sentAt>now||sentAt<now-TTL)return;
        expire(db,now);
        if(fresh&&typed)db.execSQL("INSERT OR IGNORE INTO preference_local_chats VALUES(?)",new Object[]{chat});
        ReplyPreference choice=typed?ReplyPreference.match(text):null;
        if(choice==null||number(db,"SELECT 1 FROM preference_local_chats WHERE chat_id=?",chat)==0)return;
        if(number(db,"SELECT 1 FROM messages WHERE id=? AND chat_id=? AND role='user' AND content=? AND created>=? AND created<=?",
                Long.toString(message),chat,text,Long.toString(sentAt),Long.toString(now))==0)return;
        if(number(db,"SELECT 1 FROM preference_decisions WHERE fingerprint=?",fingerprint(db,choice))>0)return;
        if(number(db,"SELECT count(*) FROM preference_evidence WHERE choice=?",choice.name())<64)
            db.execSQL("INSERT OR IGNORE INTO preference_evidence VALUES(?,?,?,?,?)",
                new Object[]{message,chat,choice.name(),sentAt/DAY,sentAt});
        if(mode==AUTO){
            var pair=independentSources(db,choice);
            if(pair!=null&&!competing(db,choice))save(db,choice,pair,now);
        }
    }

    private static long firstSource(SQLiteDatabase db,ReplyPreference choice){
        return number(db,"SELECT min(message_id) FROM preference_evidence WHERE choice=?",choice.name());
    }

    private static Pair independentSources(SQLiteDatabase db,ReplyPreference choice){
        try(Cursor row=db.rawQuery("SELECT a.message_id,b.message_id FROM preference_evidence a JOIN preference_evidence b ON a.choice=b.choice AND a.message_id<b.message_id AND a.chat_id<>b.chat_id AND a.day<>b.day WHERE a.choice=? ORDER BY a.message_id,b.message_id LIMIT 1",new String[]{choice.name()})){
            return row.moveToFirst()?new Pair(row.getLong(0),row.getLong(1)):null;
        }
    }

    private static boolean competing(SQLiteDatabase db,ReplyPreference choice){
        for(var other:ReplyPreference.values())if(other!=choice&&choice.topic.equals(other.topic)&&firstSource(db,other)>0)return true;
        try(Cursor c=db.rawQuery("SELECT text FROM memory_items WHERE scope='personal' AND status='active' AND (expires_at IS NULL OR expires_at>?)",
                new String[]{Long.toString(System.currentTimeMillis())})){
            while(c.moveToNext()){
                ReplyPreference other=ReplyPreference.match(c.getString(0));
                if(other!=null&&other!=choice&&other.topic.equals(choice.topic))return true;
            }
        }
        return false;
    }

    private static void decide(SQLiteDatabase db,ReplyPreference choice){
        db.execSQL("INSERT OR IGNORE INTO preference_decisions VALUES(?)",new Object[]{fingerprint(db,choice)});
        db.delete("preference_evidence","choice=?",new String[]{choice.name()});
    }

    static void forget(SQLiteDatabase db,String oldText){
        ReplyPreference choice=ReplyPreference.match(oldText);
        if(choice!=null)decide(db,choice);
    }

    private static void save(SQLiteDatabase db,ReplyPreference choice,Pair pair,long now){
        try(Cursor c=db.rawQuery("SELECT text FROM memory_items WHERE scope='personal'",null)){
            while(c.moveToNext())if(ReplyPreference.match(c.getString(0))==choice){decide(db,choice);return;}
        }
        if(number(db,"SELECT count(*) FROM memory_items")>=1000){
            if(pair!=null)return;
            throw new IllegalStateException("Можно хранить до 1000 воспоминаний.");
        }
        String id=UUID.randomUUID().toString();
        MemoryRepository.insert(db,id,choice.text,"personal","preference",pair!=null?"auto_preference":"reviewed_preference","active",false,now,null);
        long first=pair==null?firstSource(db,choice):pair.first(),second=pair==null?0:pair.second();
        db.execSQL("INSERT INTO preference_origins SELECT ?,message_id,observed FROM preference_evidence WHERE message_id IN (?,?)",
            new Object[]{id,first,second});
        decide(db,choice);
    }

    static View view(SQLiteDatabase db){
        db.beginTransaction();
        try{
            expire(db,System.currentTimeMillis());
            List<Candidate> result=new ArrayList<>();
            try(Cursor c=db.rawQuery("SELECT choice,min(message_id),count(*) FROM preference_evidence GROUP BY choice ORDER BY min(message_id)",null)){
                while(c.moveToNext()){
                    var choice=ReplyPreference.valueOf(c.getString(0));
                    result.add(new Candidate(choice,c.getLong(1),c.getInt(2),competing(db,choice)));
                }
            }
            var view=new View((int)number(db,"SELECT mode FROM preference_learning"),List.copyOf(result));
            db.setTransactionSuccessful();
            return view;
        }finally{db.endTransaction();}
    }

    static void review(SQLiteDatabase db,Candidate seen,boolean accept){
        db.beginTransaction();
        try{
            long now=System.currentTimeMillis();
            expire(db,now);
            if(number(db,"SELECT mode FROM preference_learning")==OFF||firstSource(db,seen.choice())!=seen.firstMessage())
                throw new IllegalStateException("Предложение изменилось или истекло. Откройте список снова.");
            if(accept&&competing(db,seen.choice())!=seen.conflict())
                throw new IllegalStateException("Появилось другое предпочтение. Проверьте предложение заново.");
            if(accept)save(db,seen.choice(),null,now);else decide(db,seen.choice());
            db.setTransactionSuccessful();
        }finally{db.endTransaction();}
    }

    private PreferenceLearning(){}
}
