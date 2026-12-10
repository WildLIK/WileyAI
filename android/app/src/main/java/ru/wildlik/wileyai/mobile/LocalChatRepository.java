package ru.wildlik.wileyai.mobile;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/** Phone-only history. Call on the single storage executor, never the UI thread. */
final class LocalChatRepository extends SQLiteOpenHelper {
    static final String DATABASE_NAME = "phone-chats.db";
    // Keep an unreadable database and its sidecars available for recovery instead of deleting it.
    static final android.database.DatabaseErrorHandler PRESERVE_ON_CORRUPTION = database ->
        android.util.Log.w("WileyHistory","storage_corrupt");
    static final String CHATS = "CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT NOT NULL, draft TEXT NOT NULL DEFAULT '', updated INTEGER NOT NULL)";
    static final String MESSAGES = "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE, role TEXT NOT NULL CHECK(role IN ('user','assistant')), content TEXT NOT NULL, created INTEGER NOT NULL)";
    static final String INDEX = "CREATE INDEX messages_chat ON messages(chat_id, id)";
    static final String RECOVERIES = "CREATE TABLE gateway_recoveries (run_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE)";
    static final String RECOVERY_MESSAGE = "ALTER TABLE gateway_recoveries ADD COLUMN message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE";
    static final String RECOVERY_FINAL = "ALTER TABLE gateway_recoveries ADD COLUMN finalized INTEGER NOT NULL DEFAULT 1";
    static final int SCHEMA_VERSION = 5;
    record Chat(String id, String title, String draft) {}
    record Message(String role, String content) {}

    LocalChatRepository(Context context) { this(context, DATABASE_NAME); }
    LocalChatRepository(Context context, String name) {
        super(context.getApplicationContext(),name,null,SCHEMA_VERSION,PRESERVE_ON_CORRUPTION);
    }
    @Override public void onConfigure(SQLiteDatabase db) { db.setForeignKeyConstraintsEnabled(true); }
    @Override public void onCreate(SQLiteDatabase db) {
        db.execSQL(CHATS); db.execSQL(MESSAGES); db.execSQL(INDEX);
        db.execSQL(RECOVERIES); db.execSQL(RECOVERY_MESSAGE); db.execSQL(RECOVERY_FINAL);
        MemorySchema.create(db);
        PreferenceLearning.create(db);
    }
    @Override public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        if (oldVersion >= 1 && oldVersion < newVersion && newVersion <= SCHEMA_VERSION) {
            if (oldVersion == 1) db.execSQL(RECOVERIES);
            if (oldVersion < 3 && newVersion >= 3) { db.execSQL(RECOVERY_MESSAGE); db.execSQL(RECOVERY_FINAL); }
            if (oldVersion < 4 && newVersion >= 4) MemorySchema.create(db);
            if (oldVersion < 5 && newVersion >= 5) PreferenceLearning.create(db);
            return;
        }
        throw new IllegalStateException("Для этой версии истории нужна явная миграция. Данные сохранены.");
    }
    void recover(String chatId,String runId,String content) { recover(chatId,runId,content,true); }
    boolean recover(String chatId,String runId,String content,boolean finalized){
        SQLiteDatabase db=getWritableDatabase();db.beginTransaction();try{
            if(chat(chatId)==null)return false;
            Long messageId = null;
            try (Cursor row = db.rawQuery("SELECT chat_id,message_id,finalized FROM gateway_recoveries WHERE run_id=?", new String[]{runId})) {
                if (row.moveToFirst()) {
                    if (!chatId.equals(row.getString(0))) return false;
                    if (row.getInt(2) == 1) return true;
                    messageId = row.getLong(1);
                }
            }
            ContentValues message = new ContentValues(); message.put("content",content);
            ContentValues run = new ContentValues(); run.put("finalized",finalized?1:0);
            if (messageId == null) {
                message.put("chat_id",chatId); message.put("role","assistant"); message.put("created",System.currentTimeMillis());
                run.put("message_id",db.insertOrThrow("messages",null,message));
                run.put("run_id",runId); run.put("chat_id",chatId);
                db.insertOrThrow("gateway_recoveries",null,run);
            } else {
                db.update("messages",message,"id=? AND chat_id=?",new String[]{messageId.toString(),chatId});
                db.update("gateway_recoveries",run,"run_id=?",new String[]{runId});
            }
            ContentValues updated = new ContentValues(); updated.put("updated",System.currentTimeMillis());
            db.update("chats",updated,"id=?",new String[]{chatId});
            db.setTransactionSuccessful();
            return true;
        }finally{db.endTransaction();}
    }
    List<Chat> chats() {
        List<Chat> result = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id,title,draft FROM chats ORDER BY updated DESC, rowid DESC", null)) {
            while (c.moveToNext()) result.add(new Chat(c.getString(0), c.getString(1), c.getString(2)));
        }
        return result;
    }
    Chat chat(String id) {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id,title,draft FROM chats WHERE id=?", new String[]{id})) {
            return c.moveToFirst() ? new Chat(c.getString(0), c.getString(1), c.getString(2)) : null;
        }
    }
    String create(String title) {
        String id = UUID.randomUUID().toString();
        ContentValues values = new ContentValues(); values.put("id", id); values.put("title", title); values.put("updated", System.currentTimeMillis());
        getWritableDatabase().insertOrThrow("chats", null, values); return id;
    }
    List<Message> messages(String id) {
        return messages(id, Integer.MAX_VALUE);
    }
    List<Message> messages(String id, int limit) {
        List<Message> result = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT role,content FROM (SELECT id,role,content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?) ORDER BY id", new String[]{id, Integer.toString(limit)})) {
            while (c.moveToNext()) result.add(new Message(c.getString(0), c.getString(1)));
        }
        return result;
    }
    long append(String id, String role, String content) {
        SQLiteDatabase db = getWritableDatabase(); db.beginTransaction();
        try {
            ContentValues values = new ContentValues(); values.put("chat_id", id); values.put("role", role); values.put("content", content); values.put("created", System.currentTimeMillis());
            long messageId=db.insertOrThrow("messages", null, values);
            ContentValues update = new ContentValues(); update.put("updated", System.currentTimeMillis());
            if (db.update("chats", update, "id=?", new String[]{id}) != 1) throw new IllegalStateException("Чат не найден");
            db.setTransactionSuccessful();
            return messageId;
        } finally { db.endTransaction(); }
    }
    String submit(String existing, String value) {
        return submitComposer(existing,value,false,false,0);
    }
    String submitComposer(String existing,String value,boolean local,boolean typed,long sentAt) {
        SQLiteDatabase db = getWritableDatabase(); db.beginTransaction();
        try {
            // A user can delete the assistant's chat while its service is still alive.
            // Recreate only the missing chat, without discarding any remaining history.
            boolean fresh=existing.isEmpty()||chat(existing)==null;
            String id=fresh?create(value.length()>48?value.substring(0,48)+"…":value):existing;
            long message=append(id,"user",value);
            draft(id,"");
            PreferenceLearning.observe(db,id,fresh,message,value,local,typed,sentAt);
            db.setTransactionSuccessful(); return id;
        } finally { db.endTransaction(); }
    }
    void draft(String id, String text) { update(id, "draft", text); }
    void rename(String id, String title) {
        if (title.trim().isEmpty()) throw new IllegalArgumentException("Введите название чата");
        update(id, "title", title.trim());
    }
    private void update(String id, String column, String value) {
        ContentValues values = new ContentValues(); values.put(column, value);
        if (getWritableDatabase().update("chats", values, "id=?", new String[]{id}) != 1) throw new IllegalStateException("Чат не найден");
    }
    void delete(String id) { getWritableDatabase().delete("chats", "id=?", new String[]{id}); }
}
